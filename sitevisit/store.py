"""SQLite is the authoritative CRM record and durable delivery queue."""
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
import secrets
import time

from .domain import ACK_PREFIX, CHOOSE_SLOT, respond, IST
from .catalog import HOMES, browse, confirmation, search
from .management import menu, resolve
from .qualification import capture, missing, QUESTIONS

LEADS_SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    chat_id TEXT PRIMARY KEY,
    first_message TEXT NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('New','Engaged','Booked')),
    last_reply TEXT NOT NULL,
    booking_slot TEXT,
    created_at TEXT NOT NULL,
    offered_slots TEXT NOT NULL,
    property_type TEXT,
    location TEXT,
    budget TEXT,
    booking_token TEXT,
    manage_mode TEXT,
    timeline_id TEXT,
    home_id TEXT,
    offer_token TEXT,
    visit_id TEXT UNIQUE,
    agent_id INTEGER NOT NULL DEFAULT -1,
    UNIQUE(agent_id, booking_slot),
    CHECK((stage = 'Booked') = (booking_slot IS NOT NULL))
);
"""
SCHEMA = LEADS_SCHEMA + """
CREATE TABLE IF NOT EXISTS retired_updates (event_id TEXT PRIMARY KEY);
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

LEAD_QUERY = """
SELECT leads.*,
    COALESCE((SELECT MAX(seq) FROM jobs WHERE chat_id=leads.chat_id), 0) AS revision,
    EXISTS(SELECT 1 FROM lead_events WHERE chat_id=leads.chat_id AND kind='details') AS viewed,
    EXISTS(SELECT 1 FROM lead_events WHERE chat_id=leads.chat_id AND kind='request') AS requested
FROM leads
"""


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            # Rebuild legacy leads in one transaction to replace global slot uniqueness.
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("BEGIN IMMEDIATE")
            for table, required in {
                "leads": {"property_type": "TEXT", "location": "TEXT", "budget": "TEXT",
                          "booking_token": "TEXT", "manage_mode": "TEXT", "timeline_id": "TEXT"},
                "jobs": {"gallery": "TEXT", "slots": "TEXT NOT NULL DEFAULT '[]'", "ai_text": "TEXT",
                         "buttons": "TEXT NOT NULL DEFAULT '[]'",
                         "reply_source": "TEXT NOT NULL DEFAULT 'Not tracked'", "calendar": "TEXT"},
            }.items():
                cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                for name, kind in required.items():
                    if name not in cols:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            if "home_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(leads)")}:
                conn.execute(LEADS_SCHEMA.replace("IF NOT EXISTS leads", "leads_new"))
                fields = ("chat_id,first_message,stage,last_reply,booking_slot,created_at,offered_slots,"
                          "property_type,location,budget,booking_token,manage_mode,timeline_id")
                conn.execute(f"INSERT INTO leads_new ({fields}) SELECT {fields} FROM leads")
                conn.execute("DROP TABLE leads")
                conn.execute("ALTER TABLE leads_new RENAME TO leads")
                if conn.execute("PRAGMA foreign_key_check").fetchone():
                    raise sqlite3.IntegrityError("Lead migration failed its reference check")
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
                            previous=old, current=new, home_id=after.get("home_id"),
                            visit_id=after.get("visit_id") or before.get("visit_id"))
        changed = {field: after[field] for field in ("property_type", "location", "budget")
                   if after.get(field) and after[field] != (before or {}).get(field)}
        if changed:
            self._event(conn, chat_id, at, "qualification", **changed)

    def lead_timeline(self, timeline_id):
        with self.db() as conn:
            conn.execute("BEGIN")
            lead = conn.execute(LEAD_QUERY + " WHERE timeline_id=?", (timeline_id,)).fetchone()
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

    @staticmethod
    def _respond(lead, message, choice, now, taken):
        command = choice if isinstance(choice, tuple) else None
        if command and command[0] in {"details", "more", "visit", "tour", "photo"}:
            if not lead:
                return None, None, []
            if lead["stage"] != "Booked":
                return browse(lead, command, now, taken)
            command = None
        managed = resolve(lead, message, command, now, taken)
        if managed is not None:
            return managed

        text = " ".join((message or "").lower().split())
        if lead and lead.get("home_id"):
            if isinstance(choice, str):
                return lead, "Use the current property's visit buttons.", []
            token = lead["offer_token"]
            pick = CHOOSE_SLOT.fullmatch(text)
            if pick and token and lead["offered_slots"]:
                index = int(pick[1]) - 1
                slots = lead["offered_slots"]
                value = slots[index] if index < len(slots) else None
                return browse(lead, ("tour", token, value), now, taken)
            if text in ("book", "book visit", "book a visit", "yes", "show more", "view details"):
                action = {"show more": "more", "view details": "details"}.get(text, "visit")
                if not token:
                    lead = dict(lead, offer_token=secrets.token_hex(5))
                return browse(lead, (action, lead["offer_token"], None), now, taken)

        slot = choice if isinstance(choice, str) else None
        update, reply = respond(lead, message, now, taken, slot)
        if update is None:
            return None, None, []
        prev = lead or {}
        enquiry = message if not lead or reply.startswith(ACK_PREFIX) else None
        update.update(capture(enquiry, prev, allow_short_area=prev.get("stage") == "Engaged"))
        unfilled = missing(update)
        if reply.startswith("No booking made."):
            update.update(home_id=None, offer_token=None, offered_slots=[])
            return update, reply, []
        if enquiry and not unfilled:
            return search(update)
        if reply.startswith(ACK_PREFIX) and unfilled:
            reply += " " + QUESTIONS[unfilled] + " You can also book now."
        if not unfilled and update["stage"] == "Engaged" and "Tap a slot below" in reply:
            return search(update)
        return update, reply, []

    def ingest(self, messages, now=None):
        now = now or datetime.now(IST)
        inserted = 0
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for event in messages:
                event_id, chat_id, message = event[:3]
                choice = event[3] if len(event) == 4 else None
                management = choice if isinstance(choice, tuple) else None
                if conn.execute("SELECT 1 FROM jobs WHERE event_id=? UNION ALL "
                                "SELECT 1 FROM retired_updates WHERE event_id=?", (event_id, event_id)).fetchone():
                    continue
                row = conn.execute("SELECT * FROM leads WHERE chat_id=?", (chat_id,)).fetchone()
                lead = dict(row) if row else None
                if lead:
                    lead["offered_slots"] = json.loads(lead["offered_slots"])
                home = HOMES.get((lead or {}).get("home_id"))
                agent = home.agent if home else -1
                taken = {r[0] for r in conn.execute(
                    "SELECT booking_slot FROM leads WHERE booking_slot IS NOT NULL AND chat_id<>? "
                    "AND agent_id=?", (chat_id, agent)
                )}
                update, reply, buttons = self._respond(lead, message, choice, now, taken)
                if update is None:
                    continue
                update.setdefault("home_id", None)
                update.setdefault("offer_token", None)
                update.setdefault("visit_id", None)
                update.setdefault("booking_token", None)
                update.setdefault("manage_mode", None)
                home = HOMES.get(update["home_id"])
                update["agent_id"] = home.agent if home else -1
                if update["stage"] == "Booked":
                    if not lead or lead["stage"] != "Booked":
                        update["booking_token"] = secrets.token_hex(5)
                        buttons = menu(update["booking_token"])
                        if home:
                            update["visit_id"] = "SV-" + secrets.token_hex(5).upper()
                            reply = confirmation(update)
                    elif home and lead["booking_slot"] != update["booking_slot"]:
                        reply = confirmation(update, moved=True)
                else:
                    update["visit_id"] = None
                show_slots = not home and "Tap a slot below" in reply
                ai_text = message if reply.startswith(ACK_PREFIX) else None
                update["chat_id"] = chat_id
                update["timeline_id"] = lead["timeline_id"] if lead else secrets.token_hex(12)
                conn.execute(
                    """INSERT INTO leads
                    (chat_id,first_message,stage,last_reply,booking_slot,created_at,offered_slots,
                     property_type,location,budget,booking_token,manage_mode,timeline_id,
                     home_id,offer_token,visit_id,agent_id)
                    VALUES (:chat_id,:first_message,:stage,:last_reply,:booking_slot,:created_at,:offered_slots,
                            :property_type,:location,:budget,:booking_token,:manage_mode,:timeline_id,
                            :home_id,:offer_token,:visit_id,:agent_id)
                    ON CONFLICT(chat_id) DO UPDATE SET stage=excluded.stage,
                    last_reply=excluded.last_reply, booking_slot=excluded.booking_slot,
                    offered_slots=excluded.offered_slots, property_type=excluded.property_type,
                    location=excluded.location, budget=excluded.budget,
                    booking_token=excluded.booking_token, manage_mode=excluded.manage_mode,
                    home_id=excluded.home_id, offer_token=excluded.offer_token,
                    visit_id=excluded.visit_id, agent_id=excluded.agent_id""",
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
                                           "home_id": lead["home_id"], "uid": f"{lead['timeline_id']}-{anchor}", "sequence": sequence})
                elif management and management[0] == "calendar" and lead and lead["stage"] == "Booked" and management[1] == lead["booking_token"]:
                    reply = "That visit has already passed and cannot be added as an upcoming visit."
                gallery = json.dumps(update["_gallery"]) if "_gallery" in update else None
                if "_activity" in update:
                    self._event(conn, chat_id, now.isoformat(), update["_activity"], home_id=update["home_id"])
                conn.execute(
                    "INSERT INTO jobs(event_id,chat_id,reply,slots,ai_text,buttons,reply_source,calendar,gallery) VALUES(?,?,?,?,?,?,?,?,?)",
                    (event_id, chat_id, reply, json.dumps(update["offered_slots"] if show_slots else []),
                     ai_text, json.dumps(buttons), "Rules", calendar, gallery),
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

    def reset_demo(self, timeline_id, revision):
        """Clear a single demo chat. Preserve update IDs so Telegram retries stay inert."""
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            lead = conn.execute(LEAD_QUERY + " WHERE timeline_id=?", (timeline_id,)).fetchone()
            if lead is None or lead["revision"] != revision:
                return False
            args = (lead["chat_id"],)
            conn.execute("INSERT INTO retired_updates SELECT event_id FROM jobs WHERE chat_id=?", args)
            conn.execute("DELETE FROM jobs WHERE chat_id=?", args)
            conn.execute("DELETE FROM lead_events WHERE chat_id=?", args)
            conn.execute("DELETE FROM leads WHERE chat_id=?", args)
            return True

    def booking_counts(self, since):
        with self.db() as conn:
            return dict(conn.execute(
                "SELECT substr(recorded_at,1,10), count(*) FROM lead_events "
                "WHERE kind='booked' AND recorded_at>=? GROUP BY 1", (since,)
            ))

    def dashboard(self):
        with self.db() as conn:
            leads = [dict(row) for row in conn.execute(LEAD_QUERY + " ORDER BY created_at DESC")]
            jobs = [dict(row) for row in conn.execute(
                "SELECT seq,status,attempts,error,reply_source FROM jobs ORDER BY seq DESC LIMIT 15"
            )]
            return leads, jobs
