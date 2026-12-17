"""Pure rules: no networking or database imports."""
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ACK_ONLY = {"hi", "hello", "hey", "ok", "okay", "yes", "no", "thanks", "thank you"}
BOOKING_WORDS = re.compile(r"\b(book(?:ing)?|schedule|reserve|appointment|site visit)\b")
CHOOSE_SLOT = re.compile(r"^(?:(?:yes\s+)?(?:book|choose|confirm|select)\s+)?(?:slot\s*)?([1-9])(?:\s+please)?[.!]?$")
ACK_PREFIX = "Thanks, I’ve noted your requirements. "
WELCOME = "Hi! What kind of property are you looking for, in which area, and what is your budget?"

def available_slots(now, taken):
    for offset in range(1, 8):
        day = now.astimezone(IST).date() + timedelta(days=offset)
        candidates = [
            datetime(day.year, day.month, day.day, hour, tzinfo=IST).isoformat()
            for hour in (11, 16)
        ]
        available = [slot for slot in candidates if slot not in taken]
        if available:
            return available
    return []

def label(slot):
    value = datetime.fromisoformat(slot)
    return f"{value:%a, %d %b} at {value:%I:%M %p} IST"

def offer(slots):
    if not slots:
        return "No demo slots are available this week. Please try again later."
    choices = "; ".join(f"{i}. {label(s)}" for i, s in enumerate(slots, 1))
    return f"Available for a property site visit: {choices}. Tap a slot below or reply with a slot number."

def respond(lead, message, now, taken, selected_slot=None):
    """Return updated lead fields and the reply. A booking is never guessed."""
    raw = (message or "").strip()
    words = " ".join(raw.casefold().split())
    normalized = words.strip(" .!?")
    if lead is None:
        if selected_slot is not None:
            return None, None
        return dict(
            first_message=raw or "[non-text message]",
            stage="New", last_reply="", booking_slot=None,
            created_at=now.isoformat(), offered_slots=[],
        ), WELCOME
    next_lead = dict(lead)
    if selected_slot is not None:
        next_lead["last_reply"] = f"Tapped slot {label(selected_slot)}"
        if lead["stage"] == "Booked":
            return next_lead, f"Your demo visit is already booked for {label(lead['booking_slot'])}."
        if lead["stage"] != "Engaged":
            return next_lead, WELCOME
        if (selected_slot in lead["offered_slots"] and selected_slot not in taken
                and datetime.fromisoformat(selected_slot) > now):
            next_lead.update(stage="Booked", booking_slot=selected_slot, offered_slots=[])
            return next_lead, f"Confirmed! Your demo property visit is booked for {label(selected_slot)}."
        next_lead["offered_slots"] = available_slots(now, taken)
        return next_lead, "That button is out of date. " + offer(next_lead["offered_slots"])
    if not words:
        return next_lead, "I can read text messages only. Please type your reply."
    next_lead["last_reply"] = raw
    if lead["stage"] == "Booked":
        return next_lead, f"Your demo visit is already booked for {label(lead['booking_slot'])}."
    if lead["stage"] == "New" and (len(normalized) < 4 or normalized in ACK_ONLY):
        return next_lead, WELCOME
    if re.search(r"\b(no thanks|not interested|do not book|don't book|dont book|cancel)\b", words):
        return next_lead, "No booking made. You can message me again if you change your mind."
    next_lead["stage"] = "Engaged"
    slots = lead["offered_slots"]
    pick = CHOOSE_SLOT.fullmatch(words)
    if lead["stage"] == "Engaged" and pick and slots:
        number = int(pick.group(1))
        if 1 <= number <= len(slots):
            slot = slots[number - 1]
            if slot not in taken and datetime.fromisoformat(slot) > now:
                next_lead.update(stage="Booked", booking_slot=slot, offered_slots=[])
                return next_lead, f"Confirmed! Your demo property visit is booked for {label(slot)}."
            next_lead["offered_slots"] = available_slots(now, taken)
            return next_lead, "That slot is no longer available. " + offer(next_lead["offered_slots"])
    next_lead["offered_slots"] = available_slots(now, taken)
    prefix = "" if BOOKING_WORDS.search(words) or pick else ACK_PREFIX
    return next_lead, prefix + offer(next_lead["offered_slots"])

