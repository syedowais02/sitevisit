"""CRM metrics calculated from local demo leads and booking events."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from html import escape

from .domain import IST


def score(lead):
    booked = lead["stage"] == "Booked"
    points = (10 + 20 * bool(lead["budget"]) + 15 * bool(lead["location"])
              + 15 * bool(lead["viewed"]) + 20 * bool(lead["requested"] or booked) + 20 * booked)
    return points, "Hot" if points >= 70 else "Warm" if points >= 40 else "Cold"


def badge(lead):
    points, tier = score(lead)
    return f'<span class="heat {tier.lower()}">{tier} · {points}</span>'


def budget_band(budget):
    if not budget:
        return "Unknown"
    amount, _, unit = budget.replace("₹", "").replace(",", "").partition(" ")
    try:
        rupees = Decimal(amount) * {"": 1, "lakh": 100000, "crore": 10000000, "thousand": 1000}[unit]
        if rupees < 5000000:
            return "Below ₹50L"
        if rupees < 10000000:
            return "₹50L – <₹1Cr"
        return "₹1Cr or more"
    except (InvalidOperation, KeyError):
        return "Unknown"


def bars(title, values):
    peak = max([1, *values.values()])
    rows = "".join(
        f'<div class="bar"><span>{escape(name)}</span>'
        f'<div><i style="width:{100 * n / peak:.2f}%"></i></div><b>{n}</b></div>'
        for name, n in values.items()
    )
    return f'<section><h2>{title}</h2>{rows or "<p>No areas captured yet.</p>"}</section>'


def overview(leads, store):
    stages = Counter(lead["stage"] for lead in leads)
    total = len(leads)
    ratio = f"{stages['Booked'] * 100 / total:.1f}%" if total else "—"
    metrics = [("Total leads", total), ("Engaged", stages["Engaged"]), ("Booked", stages["Booked"]),
               ("Booked / total", ratio)]
    cards = "".join(f"<div>{name}<strong>{value}</strong></div>" for name, value in metrics)
    areas = Counter(row["location"].title() for row in leads if row["location"])
    bands = Counter(budget_band(row["budget"]) for row in leads)
    today = datetime.now(IST).date()
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    counts = store.booking_counts(days[0].isoformat())
    trend = {d.strftime("%d %b"): counts.get(d.isoformat(), 0) for d in days}
    return (f'<div class="metrics">{cards}</div><div class="charts">'
            + bars("Top areas", dict(areas.most_common(5)))
            + bars("Budgets", {k: bands[k] for k in ("Below ₹50L", "₹50L – <₹1Cr", "₹1Cr or more", "Unknown")})
            + bars("New bookings · 7 days", trend) + "</div>")
