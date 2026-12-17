"""Versioned management actions; cancel/reschedule only the current booking."""
import re
import secrets
from datetime import datetime

from .domain import label
from .catalog import HOMES, times

REQUEST = r"(?:(?:i (?:need|want|would like) to|i(?:'d|’d) like to|(?:can|could|would) (?:i|we|you)|please)(?:\s+please)?\s+)?"
TARGET = r"(?:\s+(?:(?:my|the|this|our)\s+)?(?:(?:demo|site)\s+)?(?:visit|booking|appointment|slot)|\s+it)?"
END = r"(?:\s+please)?\s*[.!?]*$"
MOVE = re.compile(r"^" + REQUEST + r"(?:/?reschedule" + TARGET + r"|change\s+(?:my|the|this)\s+(?:booking|slot|appointment))" + END, re.I)
CANCEL = re.compile(r"^" + REQUEST + r"/?cancel" + TARGET + END, re.I)
CONFIRM = re.compile(r"^(?:confirm cancellation|yes[,\s]+cancel" + TARGET + r")" + END, re.I)


def menu(token):
    return [["Reschedule", f"move:{token}"], ["Cancel visit", f"cancel:{token}"],
            ["Add to calendar", f"calendar:{token}"]]

def replacement_menu(slots, token):
    return [[label(s), f"replace:{token}:{s}"] for s in slots] + [["Keep current visit", f"keep:{token}"]]

def resolve(lead, text, command, now, taken):
    """Return (lead, reply, buttons) for management, or None for the normal flow."""
    text = " ".join((text or "").split())
    verb, token, value = command or (None, None, None)
    if verb and (not lead or lead["stage"] != "Booked"):
        if lead:
            return lead, "There’s no active visit to change. Send your property needs to see visit times.", []
        return None, None, []
    if not lead or lead["stage"] != "Booked":
        return None
    current = dict(lead)
    active_token = current["booking_token"] or secrets.token_hex(5)
    current["booking_token"] = active_token
    active_slot = current["booking_slot"]
    current_buttons = menu(active_token)
    if verb and token != active_token:
        return current, f"That button is out of date. Your current visit is {label(active_slot)}.", current_buttons
    if not verb:
        verb = "move" if MOVE.search(text) else "cancel" if CANCEL.fullmatch(text) else "confirm" if CONFIRM.fullmatch(text) else None
    if not verb:
        return current, f"Your demo visit is already booked for {label(active_slot)}.", current_buttons
    if verb == "calendar":
        return current, "Download this calendar file to save the 30-minute demo visit.", []
    current["last_reply"] = text or {"move":"Tapped Reschedule","cancel":"Tapped Cancel visit",
        "confirm":"Confirmed cancellation","keep":"Kept current visit","replace":"Chose replacement slot"}[verb]
    if verb == "move":
        slots = times(now, taken | {active_slot}, HOMES.get(lead.get("home_id")))
        current.update(manage_mode="move", offered_slots=slots)
        prompt = "Tap a replacement time." if slots else "There aren’t any replacement times left."
        return current, f"Your current visit is still booked for {label(active_slot)}. {prompt}", replacement_menu(slots, active_token)
    if verb == "replace":
        if current["manage_mode"] == "move" and value in current["offered_slots"] and value not in taken and datetime.fromisoformat(value) > now:
            fresh_token = secrets.token_hex(5)
            current.update(booking_slot=value, booking_token=fresh_token, manage_mode=None, offered_slots=[])
            return current, f"Rescheduled to {label(value)}. Your previous time is free again.", menu(fresh_token)
        return current, f"That replacement isn’t available. Your visit is still booked for {label(active_slot)}.", current_buttons
    if verb == "cancel":
        current.update(manage_mode="cancel", offered_slots=[])
        return current, f"Cancel your demo visit for {label(active_slot)}?", [
            ["Yes, cancel visit", f"confirm:{active_token}"], ["Keep visit", f"keep:{active_token}"]]
    if verb == "confirm" and current["manage_mode"] == "cancel":
        current.update(stage="Engaged", booking_slot=None, booking_token=None, manage_mode=None, offered_slots=[])
        return current, "Cancelled. That time is available again. Say “book a visit” if you’d like new choices.", []
    current.update(manage_mode=None, offered_slots=[])
    return current, f"Kept your visit for {label(active_slot)}.", current_buttons
