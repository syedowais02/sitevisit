import json
from datetime import datetime
import re
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from fastapi.testclient import TestClient
import httpx

from sitevisit.app import crm_app
from sitevisit.domain import IST
from sitevisit.store import Store
from sitevisit.telegram import Settings, Telegram, deliver_one, parse_updates

class LeadTimeline(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "leads.sqlite3"
        self.store = Store(self.path)
        self.chat_id = 345678901
        self.now = datetime.now(IST)
        self.number = 0

    def record(self, text=None, tap=None):
        self.number += 1
        event = {"update_id": self.number}
        chat = {"id": self.chat_id, "type": "private"}
        if tap:
            event["callback_query"] = {"id": str(self.number), "from": {"id": self.chat_id},
                                      "data": tap, "message": {"chat": chat}}
        else:
            event["message"] = {"chat": chat, "text": text}
        parsed = list(parse_updates([event], "100"))
        self.store.ingest(parsed, now=self.now)
        with self.store.db() as conn:
            return dict(conn.execute("SELECT * FROM jobs ORDER BY seq DESC LIMIT 1").fetchone()), parsed

    def book(self):
        self.record("Hi <script>alert(1)</script>")
        slot_job, _ = self.record("2BHK near Whitefield under ₹80L")
        times, _ = self.record(tap=dict(json.loads(slot_job["buttons"]))["Book Visit"])
        confirmed, _ = self.record(tap=json.loads(times["buttons"])[0][1])
        return dict(json.loads(confirmed["buttons"]))

    def test_clickable_timeline_records_changes_in_order_and_handoff(self):
        actions = self.book()
        moved, _ = self.record(tap=actions["Reschedule"])
        replacement = next(value for _, value in json.loads(moved["buttons"]) if value.startswith("replace:"))
        result, replay = self.record(tap=replacement)
        self.store.ingest(replay, now=self.now)
        options = dict(json.loads(result["buttons"]))
        prompt, _ = self.record(tap=options["Cancel visit"])
        self.record(tap=dict(json.loads(prompt["buttons"]))["Yes, cancel visit"])
        ui = TestClient(crm_app(self.path))
        dashboard = ui.get("/")
        href = re.search(r'href="(/leads/[a-f0-9]{24})"', dashboard.text)[1]
        detail = ui.get(href)
        self.assertEqual(detail.status_code, 200)
        html = detail.text
        expected = ["Enquiry received", "Lead created", "New → Engaged", "Lead details updated",
                    "Engaged → Booked", "Visit booked", "Visit rescheduled", "Booked → Engaged", "Visit cancelled"]
        indices = [html.index(value) for value in expected]
        self.assertEqual(indices, sorted(indices))
        self.assertEqual(html.count("Visit rescheduled"), 1)
        self.assertIn("&lt;script&gt;alert", html)
        self.assertNotIn(str(self.chat_id), html)
        self.assertIn("Copy summary", html)
        self.assertIn("Stage: Engaged", html)
        self.assertIn("Area: Whitefield", html)
        self.assertEqual(ui.get("/leads/unknown").status_code, 404)

    def test_legacy_timeline_snapshot_is_explicit_and_id_stable(self):
        old = self.path.with_name("old.sqlite3")
        with sqlite3.connect(old) as conn:
            conn.executescript("""
                CREATE TABLE leads (chat_id TEXT PRIMARY KEY, first_message TEXT NOT NULL,
                stage TEXT NOT NULL, last_reply TEXT NOT NULL, booking_slot TEXT UNIQUE,
                created_at TEXT NOT NULL, offered_slots TEXT NOT NULL);
                INSERT INTO leads VALUES ('42','Original enquiry','Booked','Book slot 1',
                '2026-12-18T11:00:00+05:30','2026-12-17T10:00:00+05:30','[]');
            """)
        store = Store(old)
        lead = store.dashboard()[0][0]
        name = lead["timeline_id"]
        self.assertEqual(Store(old).dashboard()[0][0]["timeline_id"], name)
        self.assertEqual([e["kind"] for e in store.lead_timeline(name)[1]], ["enquiry", "snapshot"])
        page = TestClient(crm_app(old)).get(f"/leads/{name}").text
        self.assertIn("Original enquiry", page)
        self.assertIn("Earlier changes were not recorded", page)

    def test_calendar_button_sends_ics_and_reschedule_keeps_uid(self):
        actions = self.book()
        first_job, _ = self.record(tap=actions["Add to calendar"])
        first = json.loads(first_job["calendar"])
        moved, _ = self.record(tap=actions["Reschedule"])
        replacement = next(value for _, value in json.loads(moved["buttons"]) if value.startswith("replace:"))
        result, _ = self.record(tap=replacement)
        next_job, _ = self.record(tap=dict(json.loads(result["buttons"]))["Add to calendar"])
        second = json.loads(next_job["calendar"])
        self.assertEqual(first["uid"], second["uid"])
        self.assertEqual(second["sequence"], 1)
        self.assertNotEqual(first["slot"], second["slot"])
        sent = []
        def handle(request):
            if request.url.path.endswith("/sendDocument"):
                sent.append(request.content)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            api = Telegram(Settings("100:fake-token"), client)
            while deliver_one(self.store, api):
                pass
        self.assertEqual(len(sent), 1)  # the old, queued file is now stale
        self.assertIn(b'filename="site-visit.ics"', sent[0])
        self.assertIn(b"BEGIN:VCALENDAR", sent[0])
        self.assertIn(b"SEQUENCE:1", sent[0])
        self.assertIn(b"Greenview Heights", sent[0])

if __name__ == "__main__":
    unittest.main()
