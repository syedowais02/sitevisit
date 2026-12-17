"""SQLite is the authoritative CRM record and durable delivery queue."""
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
import secrets
import time

from .domain import ACK_PREFIX, respond, IST
from .management import menu, resolve
from .qualification import capture, missing, QUESTIONS

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    chat_id TEXT PRIMARY KEY,
    first_message TEXT NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('New','Engaged','Booked')),
    last_reply TEXT NOT NULL,
    booking_slot TEXT UNIQUE,
    created_at TEXT NOT NULL,
    offered_slots TEXT NOT NULL,
    property_type TEXT,
    location TEXT,
    budget TEXT,
    booking_token TEXT,
    manage_mode TEXT,
    timeline_id TEXT,
    CHECK((stage = 'Booked') = (booking_slot IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS jobs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT UNIQUE NOT NULL,
    chat_id TEXT NOT NULL REFERENCES leads(chat_id),
    reply TEXT NOT NULL,
    slots TEXT NOT NULL DEFAULT '[]',
    buttons TEXT NOT NULL DEFAULT '[]',
    ai_text TEXT,
    reply_source TEXT NOT NULL DEFAULT 'Rules',
    calendar TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    due REAL NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS job_order ON jobs(chat_id, status, seq);
CREATE TABLE IF NOT EXISTS lead_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL REFERENCES leads(chat_id),
    recorded_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS lead_events_order ON lead_events(chat_id, seq);
"""

class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            for table, required in {
                "leads": {"property_type": "TEXT", "location": "TEXT", "budget": "TEXT",
                          "booking_token": "TEXT", "manage_mode": "TEXT", "timeline_id": "TEXT"},
                "jobs": {"slots": "TEXT NOT NULL DEFAULT '[]'", "ai_text": "TEXT",
                         "buttons": "TEXT NOT NULL DEFAULT '[]'",
                         "reply_source": "TEXT NOT NULL DEFAULT 'Not tracked'", "calendar": "TEXT"},
            }.items():
                cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                for name, kind in required.items():
                    if name not in cols:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS lead_timeline_url ON leads(timeline_id)")
            self._seed_existing_leads(conn)

    @staticmethod
    def _event(conn, chat_id, at, kind, **details):
        conn.execute(
            "INSERT INTO lead_events(chat_id,recorded_at,kind,details) VALUES(?,?,?,?)",
            (chat_id, at, kind, json.dumps(details, ensure_ascii=False)),
        )

    def _seed_existing_leads(self, conn):
        now = datetime.now(IST).isoformat()
        for row in conn.execute("SELECT * FROM leads WHERE timeline_id IS NULL").fetchall():
            chat_id = row["chat_id"]
            conn.execute("UPDATE leads SET timeline_id=? WHERE chat_id=?", (secrets.token_hex(12), chat_id))
            self._event(conn, chat_id, row["created_at"], "enquiry", message=row["first_message"])
            self._event(conn, chat_id, now, "snapshot", stage=row["stage"], booking_slot=row["booking_slot"])

    def _record_changes(self, conn, chat_id, now, before, after):
        at = now.isoformat()
        if before is None:
            self._event(conn, chat_id, at, "enquiry", message=after["first_message"])
            self._event(conn, chat_id, at, "stage", previous=None, current=after["stage"])
        else:
            if before["stage"] != after["stage"]:
                self._event(conn, chat_id, at, "stage", previous=before["stage"], current=after["stage"])
            old, new = before["booking_slot"], after["booking_slot"]
            if old != new:
                self._event(conn, chat_id, at,
                            "rescheduled" if old and new else "booked" if new else "cancelled",
                            previous=old, current=new)
        changed = {field: after[field] for field in ("property_type", "location", "budget")
                   if after.get(field) and after[field] != (before or {}).get(field)}
        if changed:
            self._event(conn, chat_id, at, "qualification", **changed)

    def lead_timeline(self, timeline_id):
        with self.db() as conn:
            lead = conn.execute("SELECT * FROM leads WHERE timeline_id=?", (timeline_id,)).fetchone()
            if lead is None:
                return None, []
            events = conn.execute(
                "SELECT recorded_at,kind,details FROM lead_events WHERE chat_id=? ORDER BY seq",
                (lead["chat_id"],),
            )
            return dict(lead), [{**dict(e), "details": json.loads(e["details"])} for e in events]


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
                choice = event[3] if len(event) == 4 else None
                selected_slot = choice if isinstance(choice, str) else None
                management = choice if isinstance(choice, tuple) else None
                if conn.execute("SELECT 1 FROM jobs WHERE event_id=?", (event_id,)).fetchone():
                    continue
                row = conn.execute("SELECT * FROM leads WHERE chat_id=?", (chat_id,)).fetchone()
                lead = dict(row) if row else None
                if lead:
                    lead["offered_slots"] = json.loads(lead["offered_slots"])
                taken = {r[0] for r in conn.execute(
                    "SELECT booking_slot FROM leads WHERE booking_slot IS NOT NULL AND chat_id<>?", (chat_id,)
                )}
                managed = resolve(lead, message, management, now, taken)
                buttons = []
                if managed is not None:
                    update, reply, buttons = managed
                    if update is None:
                        continue
                else:
                    update, reply = respond(lead, message, now, taken, selected_slot)
                    if update is None:
                        continue
                    update.setdefault("booking_token", None)
                    update.setdefault("manage_mode", None)
                    prev = lead or {}
                    property_message = bool(message and (lead is None or reply.startswith(ACK_PREFIX)))
                    update.update(capture(message if property_message else None, prev,
                                          allow_short_area=bool(lead and lead["stage"] == "Engaged")))
                    if reply.startswith(ACK_PREFIX):
                        unfilled = missing(update)
                        if unfilled:
                            reply += " " + QUESTIONS[unfilled] + " You can also book now."
                    if update["stage"] == "Booked":
                        update["booking_token"] = secrets.token_hex(5)
                        buttons = menu(update["booking_token"])
                show_slots = "Tap a slot below" in reply
                ai_text = message if reply.startswith(ACK_PREFIX) else None
                update["chat_id"] = chat_id
                update["timeline_id"] = lead["timeline_id"] if lead else secrets.token_hex(12)
                conn.execute(
                    """INSERT INTO leads
                    (chat_id,first_message,stage,last_reply,booking_slot,created_at,offered_slots,
                     property_type,location,budget,booking_token,manage_mode,timeline_id)
                    VALUES (:chat_id,:first_message,:stage,:last_reply,:booking_slot,:created_at,:offered_slots,
                            :property_type,:location,:budget,:booking_token,:manage_mode,:timeline_id)
                    ON CONFLICT(chat_id) DO UPDATE SET stage=excluded.stage,
                    last_reply=excluded.last_reply, booking_slot=excluded.booking_slot,
                    offered_slots=excluded.offered_slots, property_type=excluded.property_type,
                    location=excluded.location, budget=excluded.budget,
                    booking_token=excluded.booking_token, manage_mode=excluded.manage_mode""",
                    {**update, "offered_slots": json.dumps(update["offered_slots"])},
                )
                calendar = None
                if (management and management[0] == "calendar" and lead and lead["stage"] == "Booked"
                        and management[1] == lead["booking_token"] and lead["booking_slot"]
                        and datetime.fromisoformat(lead["booking_slot"]) > now):
                    events = conn.execute(
                        "SELECT seq,kind FROM lead_events WHERE chat_id=? "
                        "AND kind IN ('booked','rescheduled','snapshot') ORDER BY seq DESC",
                        (chat_id,),
                    ).fetchall()
                    anchor = next((row["seq"] for row in events if row["kind"] in {"booked", "snapshot"}), 0)
                    sequence = sum(row["kind"] == "rescheduled" and row["seq"] > anchor for row in events)
                    calendar = json.dumps({"slot": lead["booking_slot"], "token": lead["booking_token"],
                                           "uid": f"{lead['timeline_id']}-{anchor}", "sequence": sequence})
                elif management and management[0] == "calendar" and lead and lead["stage"] == "Booked" and management[1] == lead["booking_token"]:
                    reply = "That visit has already passed and cannot be added as an upcoming visit."
                conn.execute(
                    "INSERT INTO jobs(event_id,chat_id,reply,slots,ai_text,buttons,reply_source,calendar) VALUES(?,?,?,?,?,?,?,?)",
                    (event_id, chat_id, reply, json.dumps(update["offered_slots"] if show_slots else []),
                     ai_text, json.dumps(buttons), "Rules", calendar),
                )
                self._record_changes(conn, chat_id, now, lead, update)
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

    def calendar_current(self, chat_id, calendar):
        with self.db() as conn:
            return conn.execute(
                "SELECT 1 FROM leads WHERE chat_id=? AND booking_slot=? AND booking_token=? AND stage='Booked'",
                (chat_id, calendar["slot"], calendar["token"]),
            ).fetchone() is not None

    def prepared(self, seq, text, source):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET reply=?,ai_text=NULL,reply_source=? WHERE seq=?", (text, source, seq))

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
                "SELECT seq,status,attempts,error,reply_source FROM jobs ORDER BY seq DESC LIMIT 15"
            )]
            return leads, jobs

