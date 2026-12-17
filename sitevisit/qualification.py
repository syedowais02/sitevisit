"""Extract a few explicit demo lead facts without guessing missing values."""
import re
from decimal import Decimal, InvalidOperation

TYPE = re.compile(r"\b([1-9])\s*[- ]?\s*bhk\b|\b(studio|villa|plot|office|shop|apartment|flat)\b", re.I)
BUDGET = re.compile(r"(?:₹\s*|\b(?:rs\.?|inr)\s*)?(\d+(?:,\d+)*(?:\.\d+)?)\s*(crores?|cr|lakhs?|lacs?|l|thousand|k)\b", re.I)
CURRENCY = re.compile(r"(?:₹\s*|\b(?:rs\.?|inr)\s*)(\d[\d,]*(?:\.\d+)?)", re.I)
AREA = re.compile(r"\b(?:near|around|in|at)\s+([a-z][a-z0-9 .'-]{1,47}?)(?=\s+(?:under|below|within|up to|upto|max|budget|with|for|please|and|cost)\b|[?,!₹]|$)", re.I)
AREA_WORDS = re.compile(r"[a-z][a-z0-9.'-]*(?:\s+[a-z0-9][a-z0-9.'-]*){0,5}", re.I)
NOT_AN_AREA = re.compile(r"\b(?:budget|price|book|visit|slot|instead|not|yes|no|thanks|tomorrow|today|morning|evening|afternoon|parking|bedroom|school|schools|quiet|nearby|range|this|that|city|hi|hello|prefer|want|work|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)
FIELDS = ("property_type", "location", "budget")
QUESTIONS = {
    "property_type": "What kind of property are you looking for?",
    "location": "Which area would you prefer?",
    "budget": "What’s your budget? You can say, for example, ₹80 lakh.",
}

def missing(fields):
    return next((k for k in FIELDS if not fields.get(k)), None)

def capture(message, existing, *, allow_short_area=False):
    fields = {k: existing.get(k) for k in FIELDS}
    if not message:
        return fields
    text = " ".join(message[:600].strip().split())
    kind = next((m for m in TYPE.finditer(text) if m[1]), None) or TYPE.search(text)
    if kind:
        fields["property_type"] = f"{kind[1]}BHK" if kind[1] else kind[2].title()
    budget = BUDGET.search(text)
    if budget:
        try:
            value = Decimal(budget[1].replace(",", ""))
            unit = budget[2].lower()
            unit = "crore" if unit.startswith("cr") else "thousand" if unit in {"k","thousand"} else "lakh"
            if 0 < value <= 100000:
                fields["budget"] = f"₹{value.normalize():f} {unit}"
        except InvalidOperation:
            pass
    else:
        currency = CURRENCY.search(text)
        if currency:
            try:
                value = Decimal(currency[1].replace(",", ""))
                if 0 < value <= 10000000000000:
                    fields["budget"] = f"₹{value:,.0f}" if value == int(value) else f"₹{value:,.2f}"
            except InvalidOperation:
                pass
    area = AREA.search(text)
    candidate = area[1] if area else text if allow_short_area and missing(existing) == "location" and len(text.split()) <= 3 and not kind and not budget and not CURRENCY.search(text) else ""
    candidate = candidate.strip(" .")
    if 2 <= len(candidate) <= 48 and AREA_WORDS.fullmatch(candidate) and not NOT_AN_AREA.search(candidate):
        fields["location"] = candidate
    return fields
