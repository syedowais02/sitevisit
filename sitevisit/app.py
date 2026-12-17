"""Read-only dashboard and lead timelines, served on localhost."""
from datetime import datetime
from html import escape

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from . import BUILD
from .domain import IST, label
from .store import Store

CSS = """
*{box-sizing:border-box} body{margin:0;background:#f1f5f9;color:#18253a;font:16px system-ui,sans-serif}
main{margin:0 auto;padding:34px 20px;max-width:1180px} h1{margin:0;font-size:36px;letter-spacing:-.03em}
h2{margin:0 0 14px;font-size:20px} p{margin:8px 0 18px;color:#475569} section{background:#fff;border:1px solid #dbe3ed;
border-radius:16px;padding:22px;margin:16px 0;overflow-x:auto}
table{width:100%;border-collapse:collapse;text-align:left;font-size:14px} th,td{padding:12px 10px;border-bottom:1px solid #e2e8f0;overflow-wrap:anywhere}
th{color:#475569} .badge{padding:4px 9px;border-radius:999px;font-weight:700}
.new{background:#dbeafe;color:#1e40af} .engaged{background:#fef3c7;color:#92400e}
.booked{background:#dcfce7;color:#166534} small{color:#475569}
a{color:#1e40af;font-weight:650} .back{display:inline-block;margin-bottom:14px}
a:focus-visible,button:focus-visible,textarea:focus-visible{outline:3px solid #2563eb;outline-offset:3px}
.meta{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0}.pill{background:#e9eff8;padding:7px 12px;border-radius:10px}
.timeline{list-style:none;margin:0;padding:0 0 0 14px;border-left:2px solid #cbd5e1}
.timeline li{position:relative;padding:0 0 19px 15px}.timeline li::before{content:"";position:absolute;left:-21px;top:5px;
width:10px;height:10px;background:#1d4ed8;border:2px solid #fff;border-radius:50%}
.timeline li:last-child{padding-bottom:0}.timeline time{display:block;margin:3px 0;color:#475569;font-size:13px}
.timeline p{white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0 0}
textarea{display:block;width:100%;border:1px solid #cbd5e1;border-radius:8px;padding:10px;color:#18253a;background:#f8fafc;font:inherit}
button{background:#1e40af;color:white;border:0;border-radius:8px;font:inherit;font-weight:650;cursor:pointer;padding:8px 12px;margin-top:10px}
"""

def layout(title, body, *, live=False, script=""):
    live_tag = '<meta http-equiv="refresh" content="2">' if live else ""
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
{live_tag}<title>{escape(title)}</title><style>{CSS}</style></head><body><main>{body}
<small>Build: {BUILD} · Demo bookings only. No calendar invitation is sent automatically.</small>
</main>{script}</body></html>""", headers={"Cache-Control": "no-store"})

def summary(lead):
    lines = ["SiteVisit broker handoff", f"Stage: {lead['stage']}"]
    missing = []
    for key, name in (("property_type","Property"), ("location","Area"), ("budget","Budget")):
        value = lead.get(key)
        if value:
            lines.append(f"{name}: {value}")
        else:
            missing.append(name.lower())
    lines.append("Demo visit: " + (label(lead["booking_slot"]) if lead["booking_slot"] else "Not booked"))
    if missing:
        lines.append("Still to ask: " + ", ".join(missing))
    return "\n".join(lines)

def event_copy(event):
    data = event["details"]
    kind = event["kind"]
    if kind == "enquiry":
        return "Enquiry received", data["message"]
    if kind == "stage":
        old = data["previous"]
        return "Stage changed" if old else "Lead created", f"{old} → {data['current']}" if old else data["current"]
    if kind == "qualification":
        names = {"property_type": "Property", "location": "Area", "budget": "Budget"}
        return "Lead details updated", " · ".join(f"{names[k]}: {v}" for k, v in data.items())
    if kind == "booked":
        return "Visit booked", label(data["current"])
    if kind == "rescheduled":
        return "Visit rescheduled", f"{label(data['previous'])} → {label(data['current'])}"
    if kind == "cancelled":
        return "Visit cancelled", f"Released {label(data['previous'])}"
    slot = data.get("booking_slot")
    return "Existing lead snapshot", f"{data.get('stage', 'Unknown')}" + (f" · {label(slot)}" if slot else "") + ". Earlier changes were not recorded."

COPY_SCRIPT = """<script>
const handoff = document.getElementById("handoff");
document.getElementById("copy-handoff").addEventListener("click", async () => {
    const status = document.getElementById("copy-status");
    try {
        await navigator.clipboard.writeText(handoff.value);
        status.textContent = "Copied.";
    } catch {
        handoff.focus();
        handoff.select();
        status.textContent = "Selected. Use Ctrl+C or Cmd+C to copy.";
    }
});
</script>"""

def crm_app(db_path):
    store = Store(db_path)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=HTMLResponse)
    def dashboard():
        leads, jobs = store.dashboard()
        def cells(*values):
            return "".join(f"<td>{escape(str(v))}</td>" for v in values)
        def row(lead):
            masked = escape(f"••••{lead['chat_id'][-4:]}")
            stage = escape(lead["stage"])
            href = f"/leads/{escape(lead['timeline_id'])}"
            link = f'<td><a href="{href}" aria-label="Open timeline for lead {masked}">{masked} ↗</a></td>'
            badge = f'<td><span class="badge {stage.lower()}">{stage}</span></td>'
            return "<tr>" + link + badge + cells(
                lead["property_type"] or "—", lead["location"] or "—", lead["budget"] or "—",
                lead["first_message"], lead["last_reply"] or "—",
                label(lead["booking_slot"]) if lead["booking_slot"] else "—", label(lead["created_at"]),
            ) + "</tr>"
        rows = "".join(map(row, leads)) or '<tr><td colspan="9">No leads yet. Send a Telegram message to begin.</td></tr>'
        history = "".join("<tr>"+cells(j["seq"], j["status"], j["reply_source"], j["attempts"], j["error"] or "—")+"</tr>" for j in jobs)
        history = history or '<tr><td colspan="5">No outgoing replies yet.</td></tr>'
        return layout("SiteVisit CRM", f"""
<h1>SiteVisit CRM</h1><p>Local Telegram demo · {len(leads)} lead(s) · refreshes every 2 seconds</p>
<section><h2>Property enquiries</h2><p>Click a lead ID to see its timeline and broker handoff.</p>
<table><thead><tr><th>Lead timeline</th><th>Stage</th><th>Property</th><th>Area</th><th>Budget</th><th>First message</th><th>Last reply</th>
<th>Booking</th><th>Created (IST)</th></tr></thead><tbody>{rows}</tbody></table></section>
<section><h2>Reply queue</h2><table><thead><tr><th>#</th><th>Status</th><th>Reply source</th><th>Failed attempts</th><th>Last error</th></tr></thead>
<tbody>{history}</tbody></table><small>Sent means Telegram accepted the reply; use the phone to verify delivery.</small></section>
""", live=True)

    @app.get("/leads/{timeline_id}", response_class=HTMLResponse)
    def timeline(timeline_id: str):
        lead, events = store.lead_timeline(timeline_id)
        if lead is None:
            raise HTTPException(404, "Lead not found")
        masked = escape(f"••••{lead['chat_id'][-4:]}")
        stage = escape(lead["stage"])
        details = [(name, lead[key]) for name, key in (("Property","property_type"), ("Area","location"), ("Budget","budget"))]
        pills = "".join(f'<span class="pill">{escape(name)}: {escape(value or "Not captured")}</span>' for name, value in details)
        items = []
        for event in events:
            title, detail = event_copy(event)
            at = datetime.fromisoformat(event["recorded_at"]).astimezone(IST)
            items.append(f'<li><strong>{escape(title)}</strong><time datetime="{escape(at.isoformat())}">'
                         f'{at:%d %b %Y, %I:%M:%S %p} IST</time><p>{escape(detail)}</p></li>')
        return layout("Lead timeline | SiteVisit", f"""
<a class="back" href="/">← All leads</a><h1>Lead {masked}</h1>
<p><span class="badge {stage.lower()}">{stage}</span></p><div class="meta">{pills}</div>
<section><h2>Activity timeline</h2><p>Oldest first · Refresh the page to see new events.</p>
<ol class="timeline">{''.join(items)}</ol></section>
<section><h2>Broker handoff</h2><p>Only the demo details captured for this lead. Review before sharing.</p>
<textarea id="handoff" aria-label="Broker handoff summary" rows="7" readonly>{escape(summary(lead))}</textarea>
<button type="button" id="copy-handoff">Copy summary</button> <small id="copy-status" role="status"></small></section>
""", script=COPY_SCRIPT)

    return app
