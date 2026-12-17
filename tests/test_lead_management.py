from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient

from sitevisit.app import crm_app
from sitevisit.domain import IST
from sitevisit.store import Store
from sitevisit.telegram import parse_updates

class LeadManagement(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "leads.sqlite3"
        self.store = Store(self.path)
        self.now = datetime(2026, 12, 17, 10, tzinfo=IST)
        self.counter = 0

    def send(self, text=None, cid=42, tap=None):
        self.counter += 1
        event = {"update_id": self.counter}
        chat = {"id": cid, "type": "private"}
        if tap:
            event["callback_query"] = {"id": str(self.counter), "from": {"id": cid},
                                      "data": tap, "message": {"chat": chat}}
        else:
            event["message"] = {"chat": chat, "text": text}
        self.store.ingest(list(parse_updates([event], "123")), now=self.now)
        with self.store.db() as conn:
            return dict(conn.execute("SELECT * FROM jobs ORDER BY seq DESC LIMIT 1").fetchone())

    def lead(self, cid=42):
        return next(r for r in self.store.dashboard()[0] if r["chat_id"] == str(cid))

    def buttons(self, job):
        return dict(json.loads(job["buttons"]))

    def book(self, cid=42, slot=0):
        self.send("Hi", cid=cid)
        offer = self.send("I want a 2BHK near Whitefield under ₹80L", cid=cid)
        times = self.send(cid=cid, tap=self.buttons(offer)["Book Visit"])
        choice = [v for v in self.buttons(times).values() if v.startswith("tour:")][slot]
        selected = choice.split(":", 2)[2]
        booked = self.send(cid=cid, tap=choice)
        self.assertEqual(self.lead(cid)["stage"], "Booked")
        return selected, self.buttons(booked)

    def test_structured_fields_and_single_missing_question(self):
        self.send("Hi")
        job = self.send("2BHK under ₹80 lakh")
        row = self.lead()
        self.assertEqual((row["property_type"], row["location"], row["budget"]),
                         ("2BHK", None, "₹80 lakh"))
        self.assertIn("Which area would you prefer?", job["reply"])
        job = self.send("Whitefield")
        self.assertNotIn("Which area", job["reply"])
        row = self.lead()
        self.assertEqual((row["property_type"], row["location"], row["budget"], row["stage"]),
                         ("2BHK", "Whitefield", "₹80 lakh", "Engaged"))
        html = TestClient(crm_app(self.path)).get("/").text
        for expected in ("2BHK", "Whitefield", "₹80 lakh"):
            self.assertIn(expected, html)

    def test_all_fields_from_one_message(self):
        self.send("Hi")
        self.send("I want a 2BHK near Whitefield under ₹80L")
        row = self.lead()
        self.assertEqual((row["property_type"], row["location"], row["budget"]),
                         ("2BHK", "Whitefield", "₹80 lakh"))

    def test_reschedule_holds_old_time_and_releases_it_after_success(self):
        first, actions = self.book()
        moving = self.send(tap=actions["Reschedule"])
        self.assertEqual(self.lead()["booking_slot"], first)
        replacement = next(x for x in self.buttons(moving).values() if x.startswith("replace:"))
        job = self.send(tap=replacement)
        new = self.lead()["booking_slot"]
        self.assertNotEqual(new, first)
        self.assertIn("Rescheduled", job["reply"])
        self.send(tap=actions["Cancel visit"])  # an old menu must not cancel a newer visit
        self.assertEqual(self.lead()["booking_slot"], new)
        self.assertNotEqual(self.lead()["manage_mode"], "cancel")
        self.send("Hi", cid=7)
        card = self.send("2BHK near Whitefield under 80L", cid=7)
        offer = self.send(cid=7, tap=self.buttons(card)["Book Visit"])
        self.assertIn(first, json.loads(self.lead(7)["offered_slots"]))
        self.assertIn(first, offer["buttons"])

    def test_cancel_confirmation_releases_slot_and_keeps_lead(self):
        first, actions = self.book()
        asked = self.send(tap=actions["Cancel visit"])
        self.assertEqual(self.lead()["stage"], "Booked")
        confirm = self.buttons(asked)["Yes, cancel visit"]
        self.send(tap=self.buttons(asked)["Keep visit"])
        self.send(tap=confirm)
        self.assertEqual(self.lead()["booking_slot"], first)
        asked = self.send("cancel my visit")
        self.send(tap=self.buttons(asked)["Yes, cancel visit"])
        self.assertEqual(self.lead()["stage"], "Engaged")
        self.assertIsNone(self.lead()["booking_slot"])
        self.assertEqual(len(self.store.dashboard()[0]), 1)
        offer = self.send("book a visit")
        self.assertIn(first, offer["buttons"])

    def test_natural_cancellation_and_negation(self):
        slot, _ = self.book()
        self.send("I don't want to cancel")
        self.assertIsNone(self.lead()["manage_mode"])
        self.send("I need to cancel")
        self.assertEqual(self.lead()["manage_mode"], "cancel")
        self.assertEqual(self.lead()["booking_slot"], slot)
        self.send("yes, cancel my booking")
        self.assertIsNone(self.lead()["booking_slot"])
        self.assertEqual(self.lead()["stage"], "Engaged")

    def test_natural_reschedule_does_not_drop_existing_visit(self):
        first, _ = self.book()
        reply = self.send("Can I reschedule my visit?")
        self.assertEqual(self.lead()["booking_slot"], first)
        self.assertIn("Keep current visit", self.buttons(reply))

    def test_contended_replacement_does_not_drop_the_old_booking(self):
        first, actions = self.book()
        moving = self.buttons(self.send(tap=actions["Reschedule"]))
        replacement = next(v for v in moving.values() if v.startswith("replace:"))
        other, _ = self.book(cid=7)
        self.assertEqual(replacement.split(":", 2)[-1], other)
        result = self.send(tap=replacement)
        self.assertIn("still booked", result["reply"])
        self.assertEqual(self.lead()["booking_slot"], first)

    def test_catalog_and_persistent_confirmation(self):
        job = self.send("I am looking for a 2BHK in Whitefield under 80 lakhs.")
        for detail in ("Greenview Heights", "₹72 lakh", "1,250", "swimming pool"):
            self.assertIn(detail, job["reply"])
        self.assertEqual(json.loads(job["slots"]), [])
        buttons = self.buttons(job)
        details = self.send(tap=buttons["View Details"])
        self.assertIn("Rahul Sharma", details["reply"])
        more = self.send(tap=self.buttons(details)["Show More"])
        self.assertIn("Birch Meadows", more["reply"])
        self.assertIn("expired", self.send(tap=buttons["Book Visit"])["reply"])
        times = self.send(tap=self.buttons(more)["Book Visit"])
        self.assertTrue(all(len(v.encode()) <= 64 for v in self.buttons(times).values()))
        self.assertIn("11:30 AM", times["reply"])
        self.store = Store(self.path)
        job = self.send("Book slot 1")
        visit_id = self.lead()["visit_id"]
        self.assertTrue(visit_id.startswith("SV-"))
        for detail in ("Birch Meadows", "Rahul Sharma", "Tower B lobby", visit_id):
            self.assertIn(detail, job["reply"])
        move = self.send(tap=self.buttons(job)["Reschedule"])
        new = self.send(tap=next(iter(self.buttons(move).values())))
        self.assertIn(visit_id, new["reply"])
        page = TestClient(crm_app(self.path)).get("/leads/" + self.lead()["timeline_id"])
        self.assertIn(visit_id, page.text)
        self.assertIn("Tower B lobby", page.text)

    def test_agent_capacity_and_stale_slots(self):
        requests = {42: "2BHK in Whitefield under 80L", 7: "3BHK in Whitefield under 2 crore",
                    8: "2BHK in Hebbal under ₹80,00,000"}
        choices = {}
        for cid, query in requests.items():
            card = self.send(query, cid=cid)
            job = self.send(cid=cid, tap=self.buttons(card)["Book Visit"])
            choices[cid] = next(iter(self.buttons(job).values()))
        for cid in requests:
            self.send(cid=cid, tap=choices[cid])
        self.assertEqual(self.lead(42)["stage"], "Booked")
        self.assertEqual(self.lead(8)["booking_slot"], self.lead(42)["booking_slot"])
        self.assertEqual(self.lead(7)["stage"], "Engaged")
        self.assertNotIn(self.lead(42)["booking_slot"], self.lead(7)["offered_slots"])

    def test_no_matches_and_revised_budget(self):
        job = self.send("2BHK in Whitefield under 60L")
        self.assertIn("No demo properties", job["reply"])
        self.assertFalse(self.buttons(job))
        self.assertIn("Greenview Heights", self.send("under 75L")["reply"])
        self.assertNotIn("Show More", self.buttons(self.send("view details")))

    def test_old_sqlite_schema_migrates_without_reset(self):
        legacy = self.path.with_name("legacy.sqlite3")
        with sqlite3.connect(legacy) as conn:
            conn.executescript("""
            CREATE TABLE leads (chat_id TEXT PRIMARY KEY, first_message TEXT NOT NULL,
            stage TEXT NOT NULL, last_reply TEXT NOT NULL, booking_slot TEXT UNIQUE,
            created_at TEXT NOT NULL, offered_slots TEXT NOT NULL);
            INSERT INTO leads VALUES ('42','Hi','Booked','Book slot 1',
                '2026-12-18T11:00:00+05:30','2026-12-17T10:00:00+05:30','[]');
            """)
        self.store = Store(legacy)
        result = self.send("reschedule")
        self.assertTrue(any(v.startswith("replace:") for v in self.buttons(result).values()))
        self.assertEqual(self.lead()["booking_slot"], "2026-12-18T11:00:00+05:30")

if __name__ == "__main__":
    unittest.main()
