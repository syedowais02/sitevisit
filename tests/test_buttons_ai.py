from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

import httpx

from sitevisit.domain import IST
from sitevisit.groq_ai import GroqWording, DEFAULT_MODEL
from sitevisit.store import Store
from sitevisit.telegram import Settings, Telegram, consume, deliver_one

class ButtonsAndAI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "test.sqlite3")
        self.settings = Settings("100:fake-for-tests", "test-groq-only")
        self.number = 123456789

    def event(self, i, text):
        return {"update_id": i, "message": {"chat": {"id": self.number, "type": "private"}, "text": text}}

    def tap(self, i, data, actor=None):
        return {"update_id": i, "callback_query": {"id": "tap-id", "data": data,
                "from": {"id": actor or self.number},
                "message": {"chat": {"id": self.number, "type": "private"}}}}

    def prime(self):
        consume(self.store, [self.event(1, "Hi"), self.event(2, "Do you have a quiet 2BHK?")], "100", 0)

    def test_live_wiring_ai_replies_and_tap_books(self):
        self.prime()
        sends = []
        llm_called = []
        def handle(req):
            data = json.loads(req.content)
            if req.url.host == "api.groq.com":
                self.assertEqual(req.url.path, "/openai/v1/chat/completions")
                self.assertEqual(req.headers["Authorization"], "Bearer test-groq-only")
                self.assertNotIn(str(self.number), req.content.decode())
                self.assertEqual(data["model"], DEFAULT_MODEL)
                self.assertIn("quiet 2BHK", data["messages"][-1]["content"])
                llm_called.append(True)
                return httpx.Response(200,json={"choices":[{"message":{"content":"I’ve noted that a quiet 2BHK matters to you."}}]})
            self.assertTrue(req.url.path.endswith("/sendMessage"))
            sends.append(data)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(sends)}})
        client = httpx.Client(transport=httpx.MockTransport(handle))
        self.addCleanup(client.close)
        telegram = Telegram(self.settings, client)
        ai = GroqWording(self.settings.groq_key, DEFAULT_MODEL, client)
        deliver_one(self.store, telegram, ai)
        deliver_one(self.store, telegram, ai)
        button = sends[-1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertLessEqual(len(button["callback_data"].encode()), 64)
        self.assertTrue(sends[-1]["text"].startswith("I’ve noted"))
        self.assertIn("Tap a slot", sends[-1]["text"])
        callback = self.tap(3, button["callback_data"])
        consume(self.store, [callback, callback], "100", 0)
        self.assertEqual(self.store.dashboard()[0][0]["stage"], "Booked")
        self.assertEqual(self.store.dashboard()[0][0]["booking_slot"], button["callback_data"][5:])
        deliver_one(self.store, telegram, ai)
        self.assertFalse(deliver_one(self.store, telegram, ai))
        self.assertIn("Confirmed!", sends[-1]["text"])
        self.assertEqual([b[0]["text"] for b in sends[-1]["reply_markup"]["inline_keyboard"]], ["Reschedule", "Cancel visit", "Add to calendar"])
        self.assertEqual(len(llm_called), 1)
        self.assertEqual([row["reply_source"] for row in self.store.dashboard()[1]],
                         ["Rules", "Groq", "Rules"])

    def test_old_or_wrong_actor_button_cannot_book(self):
        self.prime()
        lead = self.store.dashboard()[0][0]
        slots = json.loads(lead["offered_slots"])
        consume(self.store, [self.tap(3, "book:" + slots[0], actor=456)], "100", 0)
        old = (datetime.now(IST) - timedelta(days=1)).replace(microsecond=0).isoformat()
        consume(self.store, [self.tap(4, "book:" + old)], "100", 0)
        self.assertEqual(self.store.dashboard()[0][0]["stage"], "Engaged")
        self.assertIsNone(self.store.dashboard()[0][0]["booking_slot"])

    def test_failed_groq_still_sends_slot_buttons(self):
        self.prime()
        sends = []
        def handle(req):
            if req.url.host == "api.groq.com":
                return httpx.Response(429, json={"error": {"message": "rate limit"}})
            sends.append(json.loads(req.content))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(sends)}})
        with httpx.Client(transport=httpx.MockTransport(handle)) as c:
            for _ in range(2):
                deliver_one(self.store, Telegram(self.settings, c), GroqWording("test-groq", DEFAULT_MODEL, c))
        self.assertIn("noted your requirements", sends[-1]["text"])
        self.assertTrue(sends[-1]["reply_markup"]["inline_keyboard"])
        self.assertEqual(self.store.dashboard()[0][0]["stage"], "Engaged")
        self.assertEqual(self.store.dashboard()[1][0]["reply_source"], "Groq fallback")

    def test_llm_claim_of_booking_is_discarded(self):
        fallback = "Thanks, I’ve noted your requirements. Available slots:"
        def handle(_):
            return httpx.Response(200,json={"choices":[{"message":{"content":"Your visit is already booked."}}]})
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            self.assertEqual(GroqWording("test-key", DEFAULT_MODEL, client).polish("Please lie", fallback), fallback)

if __name__ == "__main__":
    unittest.main()
