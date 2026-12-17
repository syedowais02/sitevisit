"""Fictional Bengaluru listings. Prices are in lakh rupees."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import secrets

from .domain import ACK_PREFIX, IST, available_slots, label, offer

PHOTOS = (("living.png", "Living room"), ("kitchen.png", "Kitchen"), ("bedroom.png", "Bedroom"))
AGENTS = ("Rahul Sharma", "Ananya Rao", "Imran Khan", "Priya Nair", "Kiran Das")


@dataclass(frozen=True)
class Home:
    name: str
    area: str
    kind: str
    price: int
    sqft: int
    amenities: str
    agent: int
    meeting: str
    units: int


HOMES = {
    "gh": Home("Greenview Heights", "Whitefield", "2BHK", 72, 1250, "Covered parking, swimming pool and gym", 0, "Main sales office", 4),
    "bm": Home("Birch Meadows", "Whitefield", "2BHK", 78, 1310, "Balcony, clubhouse and jogging track", 0, "Tower B lobby", 2),
    "sl": Home("Silverleaf Court", "Whitefield", "3BHK", 112, 1710, "Gym and two covered parking spaces", 0, "East gate", 5),
    "sk": Home("Skyline Residency", "Sarjapur", "3BHK", 115, 1740, "Pool, gym and rooftop garden", 1, "Sales pavilion", 2),
    "ot": Home("Olive Terraces", "Sarjapur", "2BHK", 69, 1180, "Play area and covered parking", 1, "Clubhouse lobby", 3),
    "cc": Home("Cedar Commons", "Sarjapur", "Villa", 218, 2630, "Private lawn and two parking spaces", 1, "Model villa 1", 1),
    "lg": Home("Lakewood Gardens", "Electronic City", "2BHK", 65, 1150, "Indoor games and gym", 2, "Block A reception", 6),
    "fc": Home("Fern Court", "Electronic City", "1BHK", 42, 720, "Gym and coworking lounge", 2, "Sales office", 3),
    "pp": Home("Palm Park", "Electronic City", "3BHK", 88, 1530, "Pool and basketball court", 2, "North gate", 4),
    "uc": Home("Urban Crest", "Marathahalli", "2BHK", 78, 1220, "Gym and basement parking", 3, "Main lobby", 3),
    "jh": Home("Jasmine Hill", "Marathahalli", "3BHK", 124, 1670, "Library and swimming pool", 3, "Tower 2 lobby", 2),
    "as": Home("Amber Studios", "Marathahalli", "Studio", 38, 520, "Furnished kitchenette and gym", 3, "Reception", 7),
    "oh": Home("Orchid Haven", "Hebbal", "2BHK", 76, 1200, "Balcony and gym", 4, "West gate", 4),
    "np": Home("North Pines", "Hebbal", "3BHK", 136, 1840, "Pool and clubhouse", 4, "Sales gallery", 2),
    "mv": Home("Maple Villas", "Hebbal", "Villa", 245, 2900, "Terrace and private garden", 4, "Model villa 2", 1),
}


def matches(lead):
    value, _, unit = lead["budget"].replace("₹", "").replace(",", "").partition(" ")
    limit = Decimal(value) * {"crore": 10000000, "lakh": 100000, "thousand": 1000, "": 1}[unit]
    area = lead["location"].casefold().removesuffix(" road")
    kind = lead["property_type"]
    return [key for key, h in HOMES.items()
            if h.area.casefold() == area and h.price * 100000 <= limit and h.units
            and (h.kind == kind or (kind in ("Flat", "Apartment") and h.kind.endswith("BHK")))]


def times(now, taken, home):
    """Offer the earliest day with openings, including extra weekend hours."""
    if not home:
        return available_slots(now, taken)
    for offset in range(1, 8):
        day = now.astimezone(IST).date() + timedelta(days=offset)
        hours = [(11, 30), (15, 0), (17, 0)]
        if home.kind == "Villa":
            hours = [(11, 30), (15, 0)]
        if day.weekday() >= 5:
            hours.insert(0, (10, 0))
        slots = [datetime(day.year, day.month, day.day, h, m, tzinfo=IST).isoformat()
                 for h, m in hours]
        free = [s for s in slots if s not in taken]
        if free:
            return free
    return []


def card(lead, options, key, details=False):
    h = HOMES[key]
    token = secrets.token_hex(5)
    lead.update(home_id=key, offer_token=token, stage="Engaged", offered_slots=[])
    body = (f"Demo listing · {options.index(key)+1} of {len(options)}\n\n"
            f"🏢 {h.name}\n📍 {h.area}, Bengaluru\n💰 ₹{h.price} lakh\n"
            f"📐 {h.sqft:,} sq. ft. · {h.kind}\n✨ {h.amenities}")
    if details:
        lead["_activity"] = "details"
        body += (f"\n\n{h.units} units in the demo inventory\n"
                 f"Agent: {AGENTS[h.agent]}\nMeeting point: {h.meeting}\nTour duration: 30 minutes")
    buttons = [] if details else [["View Details", f"details:{token}"]]
    buttons.append(["View Photos", f"photo:{token}:0"])
    buttons.append(["Book Visit", f"visit:{token}"])
    if len(options) > 1:
        buttons.append(["Show More", f"more:{token}"])
    return lead, body + "\n\nWould you like to schedule a site visit?", buttons


def search(lead):
    options = matches(lead)
    if not options:
        lead.update(stage="Engaged", home_id=None, offer_token=None, offered_slots=[])
        return lead, ("No demo properties match all three preferences. Try another area, "
                      "home type or budget, for example 2BHK in Whitefield under ₹80 lakh."), []
    lead, body, buttons = card(lead, options, options[0])
    return lead, ACK_PREFIX + "\n\n" + body, buttons


def browse(lead, action, now, taken):
    verb, token, value = action
    current = dict(lead)
    key = current.get("home_id")
    if not key or token != current.get("offer_token"):
        return current, "That listing button expired. Please use the latest message.", []
    options = matches(current)
    if key not in options:
        return search(current)
    if verb == "photo":
        index, _ = value
        h = HOMES[key]
        count = len(PHOTOS)
        caption = (f"{h.name} · {h.area} · {h.kind} · ₹{h.price} lakh\n"
                   f"{PHOTOS[index][1]} · {index + 1}/{count}\n"
                   "AI illustration of a shared model home")
        buttons = [["‹ Previous", f"photo:{token}:{(index - 1) % count}"],
                   ["Next ›", f"photo:{token}:{(index + 1) % count}"],
                   ["View Details", f"details:{token}"], ["Book Visit", f"visit:{token}"]]
        if len(options) > 1:
            buttons.append(["Show More", f"more:{token}"])
        current["_gallery"] = value
        return current, caption, buttons
    if verb == "more":
        key = options[(options.index(key) + 1) % len(options)]
    h = HOMES[key]
    current["last_reply"] = f"{verb.title()} · {h.name}"
    if verb in ("more", "details"):
        return card(current, options, key, details=verb == "details")
    if verb == "tour" and value in current["offered_slots"] and value not in taken and datetime.fromisoformat(value) > now:
        current.update(stage="Booked", booking_slot=value, offered_slots=[], offer_token=None)
        return current, "", []
    current["_activity"] = "request"
    slots = times(now, taken, h)
    token = secrets.token_hex(5)
    current.update(offer_token=token, offered_slots=slots)
    buttons = [[label(s), f"tour:{token}:{s}"] for s in slots]
    buttons.append(["View Details", f"details:{token}"])
    prefix = "That time is unavailable. " if verb == "tour" else ""
    return current, f"{prefix}{h.name} · {AGENTS[h.agent]}\n{offer(slots)}", buttons


def confirmation(lead, moved=False):
    home = HOMES[lead["home_id"]]
    at = datetime.fromisoformat(lead["booking_slot"]).astimezone(IST)
    heading = "Visit Rescheduled" if moved else "Site Visit Confirmed"
    return (f"✅ {heading} · Demo\n\nBooking ID: {lead['visit_id']}\n"
            f"🏢 {home.name} · {home.area}\n📅 {at:%A, %d %B %Y}\n"
            f"🕒 {at:%I:%M %p} IST · 30 minutes\n"
            f"Assigned agent: {AGENTS[home.agent]}\nMeeting point: {home.meeting}")
