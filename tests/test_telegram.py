import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
import httpx

from sitevisit.app import crm_app
from sitevisit.store import Store
from sitevisit.telegram import Settings, Telegram, TelegramError, consume, deliver_one

class TelegramDemo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "demo.sqlite3")
        self.store = Store(self.db)
        self.settings = Settings("101:test-fake-token")

    def update(self, uid, text, cid=123456789, kind="private"):
        return {"update_id": uid, "message": {"chat": {"id": cid, "type": kind}, "text": text}}

    def test_end_to_end_poll_send_and_live_crm_route(self):
        texts = ["Hi", "2BHK under ₹80 lakh", "Book slot 1"]
        batches = [[self.update(i, text)] for i, text in enumerate(texts, 12)]
        replies = []
        offsets = []
        def handle(request):
            self.assertEqual(request.url.host, "api.telegram.org")
            data = json.loads(request.content)
            if request.url.path.endswith("/getUpdates"):
                offsets.append(data["offset"])
                self.assertEqual(data["allowed_updates"], ["message", "callback_query"])
                return httpx.Response(200, json={"ok": True, "result": batches.pop(0)})
            self.assertTrue(request.url.path.endswith("/sendMessage"))
            self.assertEqual(data["chat_id"], 123456789)
            replies.append(data["text"])
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(replies)}})
        crm = TestClient(crm_app(self.db))
        html = crm.get("/").text
        self.assertIn("No leads yet", html)
        self.assertIn("booking-controls-v2", html)
        self.assertIn("Reply source", html)
        offset = 0
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            api = Telegram(self.settings, client)
            for expected in ["New", "Engaged", "Booked"]:
                updates = api.poll(offset)
                offset = consume(self.store, updates, "101", offset)
                self.assertTrue(deliver_one(self.store, api))
                self.assertIn(f">{expected}</span>", crm.get("/").text)
        leads, jobs = self.store.dashboard()
        self.assertEqual(offsets, [0, 13, 14])
        self.assertEqual([r["stage"] for r in leads], ["Booked"])
        self.assertTrue(all(r["status"] == "sent" for r in jobs))
        self.assertIn("Confirmed!", replies[-1])
        self.assertTrue(leads[0]["booking_slot"])
        self.assertNotIn("123456789", crm.get("/").text)

    def test_ignore_start_and_group_chat_and_advance_offset(self):
        events = [self.update(4, "/start demo"), self.update(5, "hi", kind="group")]
        self.assertEqual(consume(self.store, events, "101", 0), 6)
        self.assertEqual(self.store.dashboard(), ([], []))

    def test_replayed_update_is_deduped_across_restart(self):
        events = [self.update(42, "Hi")]
        consume(self.store, events, "101", 0)
        restarted = Store(self.db)
        consume(restarted, events, "101", 0)
        self.assertEqual(tuple(map(len, restarted.dashboard())), (1, 1))

    def test_vague_or_invalid_booking_doesnt_book(self):
        for i, body in enumerate(["Hi", "Book a visit", "Book slot 9", "do not book"]):
            consume(self.store, [self.update(i, body)], "101", 0)
        self.assertEqual(self.store.dashboard()[0][0]["stage"], "Engaged")

    def test_contended_slot_is_not_booked_twice(self):
        pairs = [(1, "Hi"), (2, "Hi"), (1, "Two bedrooms"), (2, "2BHK under ₹80 lakh"),
                 (1, "Book slot 1"), (2, "Book slot 1")]
        events = [self.update(uid, txt, cid) for uid, (cid, txt) in enumerate(pairs, 1)]
        consume(self.store, events, "101", 0)
        stages = {row["chat_id"]: row["stage"] for row in self.store.dashboard()[0]}
        self.assertEqual(stages, {"1": "Booked", "2": "Engaged"})

    def test_rate_limit_retries_and_does_not_echo_token(self):
        consume(self.store, [self.update(1, "Hi")], "101", 0)
        data = {"ok": False, "error_code": 429, "parameters": {"retry_after": 10}}
        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(429, json=data))) as client:
            api = Telegram(self.settings, client)
            self.assertTrue(deliver_one(self.store, api))
            self.assertFalse(deliver_one(self.store, api))
        self.assertEqual(self.store.dashboard()[1][0]["status"], "pending")
        self.assertNotIn(self.settings.token, repr(self.settings))

    def test_dashboard_escapes_user_input(self):
        consume(self.store, [self.update(1, "<script>alert(1)</script>")], "101", 0)
        page = TestClient(crm_app(self.db)).get("/").text
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>alert", page)

if __name__ == "__main__":
    unittest.main()

