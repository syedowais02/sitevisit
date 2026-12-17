from datetime import datetime, timezone
import unittest

from sitevisit.calendar_export import calendar_bytes


class CalendarExport(unittest.TestCase):
    now = datetime(2026, 12, 17, 17, 0, tzinfo=timezone.utc)

    def test_calendar_uses_crlf_and_converts_ist_to_utc(self):
        data = calendar_bytes("2026-12-18T16:00:00+05:30", "booking-123", now=self.now)
        fields = data.split(b"\r\n")
        for line in (
            b"BEGIN:VCALENDAR",
            b"VERSION:2.0",
            b"BEGIN:VEVENT",
            b"UID:booking-123@sitevisit.invalid",
            b"DTSTAMP:20261217T170000Z",
            b"DTSTART:20261218T103000Z",
            b"DTEND:20261218T110000Z",
            b"SEQUENCE:0",
            b"END:VEVENT",
            b"END:VCALENDAR",
        ):
            self.assertIn(line, fields)
        self.assertEqual(fields[-1], b"")
        self.assertTrue(all(len(line) <= 75 and b"\n" not in line for line in fields))

    def test_reschedule_preserves_uid_and_updates_sequence(self):
        data = calendar_bytes("2026-12-19T11:00:00+05:30", "booking-123", 1, self.now)
        self.assertIn(b"UID:booking-123@sitevisit.invalid\r\n", data)
        self.assertIn(b"SEQUENCE:1\r\n", data)
        self.assertIn(b"DTSTART:20261219T053000Z\r\n", data)

    def test_invalid_inputs_cannot_inject_new_properties(self):
        slot = "2026-12-18T16:00:00+05:30"
        for uid in ("", "a" * 49, "a\r\nSUMMARY:surprise", "a,b", "a@example.com"):
            with self.subTest(uid=uid), self.assertRaises(ValueError):
                calendar_bytes(slot, uid, now=self.now)
        for sequence in (-1, 2_147_483_648, True, "1"):
            with self.subTest(sequence=sequence), self.assertRaises(ValueError):
                calendar_bytes(slot, "opaque", sequence, self.now)
        with self.assertRaises(ValueError):
            calendar_bytes("2026-12-18T16:00:00", "opaque", now=self.now)


if __name__ == "__main__":
    unittest.main()
