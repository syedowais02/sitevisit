"""SQLite is the authoritative CRM record and durable delivery queue."""
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
import time

from .domain import ACK_PREFIX, respond, IST

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    chat_id TEXT PRIMARY KEY,
    first_message TEXT NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('New','Engaged','Booked')),
    last_reply TEXT NOT NULL,
    booking_slot TEXT UNIQUE,
    created_at TEXT NOT NULL,
    offered_slots TEXT NOT NULL,
    CHECK((stage = 'Booked') = (booking_slot IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS jobs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT UNIQUE NOT NULL,
    chat_id TEXT NOT NULL REFERENCES leads(chat_id),
    reply TEXT NOT NULL,
    slots TEXT NOT NULL DEFAULT '[]',
    ai_text TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    due REAL NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS job_order ON jobs(chat_id, status, seq);
"""

class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
            if "slots" not in cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN slots TEXT NOT NULL DEFAULT '[]'")
            if "ai_text" not in cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN ai_text TEXT")

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def ingest(self, messages, now=None):
        now = now or datetime.now(IST)
        inserted = 0
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for event in messages:
                event_id, chat_id, message = event[:3]
                selected_slot = event[3] if len(event) == 4 else None
                if conn.execute("SELECT 1 FROM jobs WHERE event_id=?", (event_id,)).fetchone():
                    continue
                row = conn.execute("SELECT * FROM leads WHERE chat_id=?", (chat_id,)).fetchone()
                lead = dict(row) if row else None
                if lead:
                    lead["offered_slots"] = json.loads(lead["offered_slots"])
                taken = {r[0] for r in conn.execute(
                    "SELECT booking_slot FROM leads WHERE booking_slot IS NOT NULL AND chat_id<>?", (chat_id,)
                )}
                update, reply = respond(lead, message, now, taken, selected_slot)
                if update is None:
                    continue
                show_slots = "Tap a slot below" in reply
                # AI only rephrases the acknowledgement on substantive property texts.
                ai_text = message if reply.startswith(ACK_PREFIX) else None
                update["chat_id"] = chat_id
                conn.execute(
                    """INSERT INTO leads VALUES
                    (:chat_id,:first_message,:stage,:last_reply,:booking_slot,:created_at,:offered_slots)
                    ON CONFLICT(chat_id) DO UPDATE SET stage=excluded.stage,
                    last_reply=excluded.last_reply, booking_slot=excluded.booking_slot,
                    offered_slots=excluded.offered_slots""",
                    {**update, "offered_slots": json.dumps(update["offered_slots"])},
                )
                conn.execute(
                    "INSERT INTO jobs(event_id,chat_id,reply,slots,ai_text) VALUES(?,?,?,?,?)",
                    (event_id, chat_id, reply, json.dumps(update["offered_slots"] if show_slots else []), ai_text),
                )
                inserted += 1
        return inserted

    def next_job(self):
        with self.db() as conn:
            row = conn.execute(
                """SELECT j.* FROM jobs j WHERE j.status='pending' AND j.due<=?
                AND NOT EXISTS (SELECT 1 FROM jobs p
                    WHERE p.chat_id=j.chat_id AND p.seq<j.seq AND p.status='pending')
                ORDER BY j.seq LIMIT 1""", (time.time(),)
            ).fetchone()
            return dict(row) if row else None

    def prepared(self, seq, text):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET reply=?,ai_text=NULL WHERE seq=?", (text, seq))

    def sent(self, seq):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET status='sent',error='' WHERE seq=?", (seq,))

    def failure(self, job, reason, retryable=True, retry_after=0):
        attempts = job["attempts"] + 1
        pending = retryable and attempts < 5
        with self.db() as conn:
            conn.execute(
                "UPDATE jobs SET attempts=?,status=?,due=?,error=? WHERE seq=?",
                (attempts, "pending" if pending else "failed", time.time()+max(2**attempts,retry_after), reason, job["seq"]),
            )

    def dashboard(self):
        with self.db() as conn:
            leads = [dict(row) for row in conn.execute("SELECT * FROM leads ORDER BY created_at DESC")]
            jobs = [dict(row) for row in conn.execute(
                "SELECT seq,status,attempts,error FROM jobs ORDER BY seq DESC LIMIT 15"
            )]
            return leads, jobs

