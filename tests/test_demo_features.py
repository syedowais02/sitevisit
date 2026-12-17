import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx
from fastapi.testclient import TestClient

from sitevisit.analytics import score
from sitevisit.app import crm_app
from sitevisit.store import Store
from sitevisit.telegram import Settings, Telegram, deliver_one, parse_updates


class DemoFeatures(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Path(temp.name) / "demo.sqlite3"
        self.store = Store(db)
        self.client = TestClient(crm_app(db), base_url="http://127.0.0.1:8001")
        self.addCleanup(self.client.close)
        self.seq = 0

    def send(self, text=None, tap=None, mid=None, cid=42):
        self.seq += 1
        event = {"update_id": self.seq}
        message = {"chat": {"type": "private", "id": cid}}
        if tap:
            if mid:
                message.update(message_id=mid, photo=[{"file_id": "example"}])
            event["callback_query"] = {"from": {"id": cid}, "message": message, "data": tap}
        else:
            event["message"] = dict(message, text=text)
        parsed = list(parse_updates([event], "123"))
        self.assertEqual(self.store.ingest(parsed), 1)
        with self.store.db() as conn:
            job = conn.execute("SELECT * FROM jobs ORDER BY seq DESC LIMIT 1").fetchone()
            return dict(json.loads(job["buttons"]))

    def lead(self):
        return next(row for row in self.store.dashboard()[0] if row["chat_id"] == "42")

    def test_score_dashboard_and_cancellation(self):
        self.send("Hi")
        self.assertEqual(score(self.lead()), (10, "Cold"))
        card = self.send("2BHK in Whitefield under 80 lakh")
        self.assertEqual(score(self.lead()), (45, "Warm"))
        details = self.send(tap=card["View Details"])
        self.assertEqual(score(self.lead()), (60, "Warm"))
        slots = self.send(tap=details["Book Visit"])
        self.assertEqual(score(self.lead()), (80, "Hot"))
        self.send(tap=details["Book Visit"])  # stale request
        self.assertEqual(score(self.lead()), (80, "Hot"))
        actions = self.send(tap=next(iter(slots.values())))
        self.assertEqual(score(self.lead()), (100, "Hot"))
        html = self.client.get("/").text
        for snippet in ("Hot · 100", "100.0%", "Top areas", "New bookings", "Whitefield"):
            self.assertIn(snippet, html)
        self.assertEqual(sum(self.store.booking_counts("2000-01-01").values()), 1)
        prompt = self.send(tap=actions["Cancel visit"])
        self.send(tap=prompt["Yes, cancel visit"])
        self.assertEqual(score(self.lead()), (80, "Hot"))
        self.assertIn("0.0%", self.client.get("/").text)

    def test_gallery_edits_existing_message_and_rejects_stale_navigation(self):
        card = self.send("2BHK in Whitefield under 80L")
        first = self.send(tap=card["View Photos"])
        second = self.send(tap=first["Next ›"], mid=50)
        self.send(tap=second["‹ Previous"], mid=50)
        self.send(tap=first["Show More"])
        self.send(tap=first["Next ›"], mid=50)
        self.assertEqual(self.lead()["home_id"], "bm")
        photos = []

        def handle(request):
            method = request.url.path.split("/")[-1]
            if method in ("sendPhoto", "editMessageMedia"):
                photos.append(method)
                self.assertIn(b"image/png", request.content)
                self.assertIn(b"Book Visit", request.content)
                if method == "editMessageMedia":
                    self.assertIn(b"attach://image", request.content)
                    self.assertIn(b"message_id", request.content)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 50}})

        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            bot = Telegram(Settings("123:test"), client)
            while deliver_one(self.store, bot):
                pass
        self.assertEqual(photos, ["sendPhoto", "editMessageMedia", "editMessageMedia"])

    def test_reset_requires_current_confirmation_and_preserves_other_chats(self):
        self.send("Hi")
        self.send("Hi", cid=77)
        lead = self.lead()
        url = "/leads/" + lead["timeline_id"]
        self.assertIn("Reset this lead", self.client.get(url).text)
        headers = {"Origin": "http://127.0.0.1:8001", "X-Demo-Reset": "confirm"}
        payload = {"revision": lead["revision"]}
        self.assertEqual(self.client.post(url + "/reset", json=payload).status_code, 403)
        self.send("2BHK in Whitefield under 80L")
        self.assertEqual(self.client.post(url + "/reset", headers=headers, json=payload).status_code, 409)
        self.send("book a visit")
        self.send("Book slot 1")
        self.assertEqual(self.lead()["stage"], "Booked")
        payload["revision"] = self.lead()["revision"]
        self.assertEqual(self.client.post(url + "/reset", headers=headers, json=payload).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.store.ingest([("tg:123:1", "42", "Hi")]), 0)
        self.assertEqual([r["chat_id"] for r in self.store.dashboard()[0]], ["77"])
        self.assertEqual(self.store.next_job()["chat_id"], "77")
        self.send("Hi")
        self.assertEqual(self.lead()["stage"], "New")
        self.assertNotEqual(self.lead()["timeline_id"], lead["timeline_id"])
