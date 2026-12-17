"""Local demo dashboard and lead timelines, served on localhost."""
from datetime import datetime
from html import escape

from fastapi import FastAPI, HTTPException, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import HTMLResponse

from . import BUILD
from .analytics import badge as heat, overview
from .domain import IST, label
from .catalog import AGENTS, HOMES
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
body{background:#f3f6f7;color:#172e35}main{max-width:1380px}
header{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
header p{margin:6px 0}header small{border-radius:20px;background:#ddf5ec;color:#086150;padding:7px 14px}
section,.metrics>div{border:1px solid #dce5e7;border-radius:16px;box-shadow:0 2px 4px #102e3805}
.metrics,.charts{display:grid;gap:16px;grid-template-columns:repeat(4,minmax(0,1fr));margin:20px 0}
.metrics>div{background:white;padding:20px;color:#47606a;font-size:14px;font-weight:550}
.metrics strong{display:block;font-size:34px;letter-spacing:-1px;color:#14353e;margin-top:6px}
.metrics>div:last-child{background:#113942;color:#b7dedb}.metrics>div:last-child strong{color:#79edd4}
.charts{grid-template-columns:repeat(3,minmax(0,1fr))}.charts section{margin:0}
.bar{display:grid;align-items:center;grid-template-columns:40% 1fr 12%;gap:6px;font-size:13px;margin-top:10px}
.bar span{overflow-wrap:anywhere}.bar div,.bar i{display:block;background:#ecf2f4;height:8px;border-radius:8px}
.bar i{background:#098174}.bar b{text-align:right;font-variant-numeric:tabular-nums}
.charts section:nth-child(2) i{background:#6979ce}.charts section:last-child i{background:#3984b5}
.heat,.badge{display:inline-block;white-space:nowrap;font-size:13px}
.heat{font-weight:700;border-radius:7px;padding:5px 8px}
.hot{background:#ffebe7;color:#9f3123}.warm{background:#fff1cf;color:#804900}.cold{background:#e5efff;color:#234b93}
tbody tr:hover{background:#f6fafb}td{min-width:80px;max-width:240px}th{font-size:13px;background:#f5f8fa}
a{color:#006a65}button{background:#08665e}button.danger{background:#ae3029}.reset{border-color:#efd1cf}
@media(max-width:900px){.charts{grid-template-columns:1fr}.metrics{grid-template-columns:1fr 1fr}
main{padding:22px 12px}section,.metrics>div{padding:14px}.metrics,.charts{gap:10px}h1{font-size:29px}}
"""

def layout(title, body, *, live=False, script=""):
    live_tag = '<meta http-equiv="refresh" content="2">' if live else ""
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
{live_tag}<title>{escape(title)}</title><style>{CSS}</style></head><body><main>{body}
<small>Build: {BUILD} · Demo bookings only. No calendar invitation is sent automatically.</small>
</main>{script}</body></html>""", headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})

def listing(lead):
    home = HOMES.get(lead.get("home_id"))
    if not home:
        return "—"
    return " · ".join(filter(None, [home.name, AGENTS[home.agent], lead.get("visit_id")]))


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
    home = HOMES.get(lead.get("home_id"))
    if home:
        lines.append("Demo listing: " + listing(lead))
        if lead["booking_slot"]:
            lines.append("Meeting point: " + home.meeting)
    if missing:
        lines.append("Still to ask: " + ", ".join(missing))
    return "\n".join(lines)

def event_copy(event):
    data = event["details"]
    kind = event["kind"]
    if kind in ("details", "request"):
        title = "Listing viewed" if kind == "details" else "Visit times requested"
        return title, listing(data)
    if kind == "enquiry":
        return "Enquiry received", data["message"]
    if kind == "stage":
        old = data["previous"]
        return "Stage changed" if old else "Lead created", f"{old} → {data['current']}" if old else data["current"]
    if kind == "qualification":
        names = {"property_type": "Property", "location": "Area", "budget": "Budget"}
        return "Lead details updated", " · ".join(f"{names[k]}: {v}" for k, v in data.items())
    suffix = " · " + listing(data) if data.get("home_id") else ""
    if kind == "booked":
        return "Visit booked", label(data["current"]) + suffix
    if kind == "rescheduled":
        return "Visit rescheduled", f"{label(data['previous'])} → {label(data['current'])}" + suffix
    if kind == "cancelled":
        return "Visit cancelled", f"Released {label(data['previous'])}" + suffix
    slot = data.get("booking_slot")
    return "Existing lead snapshot", f"{data.get('stage', 'Unknown')}" + (f" · {label(slot)}" if slot else "") + ". Earlier changes were not recorded."

COPY_SCRIPT = """<script>
const reset = document.getElementById("reset");
reset.addEventListener("click", async () => {
    if (!confirm("Reset this demo lead? This permanently clears its booking, history and queued replies.")) return;
    reset.disabled = true;
    try {
        const response = await fetch(location.pathname + "/reset", {
            method: "POST", headers: {"X-Demo-Reset": "confirm", "Content-Type": "application/json"},
            body: JSON.stringify({revision: Number(reset.dataset.revision)})
        });
        if (response.ok) { location.replace("/"); return; }
        document.getElementById("reset-status").textContent = response.status === 409
            ? "This lead changed. Reload before resetting." : "Reset refused. Use the local CRM address.";
    } catch {
        document.getElementById("reset-status").textContent = "Check the CRM and reload to verify the lead.";
    }
    reset.disabled = false;
});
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

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.post("/leads/{timeline_id}/reset")
    def reset(timeline_id: str, request: Request, payload: dict):
        host = request.headers.get("host", "")
        if (request.url.hostname not in {"localhost", "127.0.0.1"}
                or request.headers.get("origin") != f"http://{host}"
                or request.headers.get("x-demo-reset") != "confirm"):
            raise HTTPException(403, "Confirm the reset in the local CRM.")
        revision = payload.get("revision")
        if type(revision) is not int or not store.reset_demo(timeline_id, revision):
            raise HTTPException(409, "Lead changed. Reload the page.")
        return {"reset": True}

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
            return "<tr>" + link + badge + f"<td>{heat(lead)}</td>" + cells(
                lead["property_type"] or "—", lead["location"] or "—", lead["budget"] or "—",
                listing(lead), lead["first_message"], lead["last_reply"] or "—",
                label(lead["booking_slot"]) if lead["booking_slot"] else "—", label(lead["created_at"]),
            ) + "</tr>"
        rows = "".join(map(row, leads)) or '<tr><td colspan="11">No leads yet. Send a Telegram message to begin.</td></tr>'
        history = "".join("<tr>"+cells(j["seq"], j["status"], j["reply_source"], j["attempts"], j["error"] or "—")+"</tr>" for j in jobs)
        history = history or '<tr><td colspan="5">No outgoing replies yet.</td></tr>'
        return layout("SiteVisit CRM", f"""
<header><div><h1>SiteVisit CRM</h1><p>Bengaluru · Telegram demo</p></div>
<small>● Live · Updates every 2 seconds</small></header>
{overview(leads, store)}
<section><h2>Property enquiries</h2><p>Open a lead to see activity, copy a broker handoff or reset a demo.</p>
<table><thead><tr><th>Lead timeline</th><th>Stage</th><th>Score</th><th>Property</th><th>Area</th><th>Budget</th><th>Demo listing / agent / ID</th><th>First message</th><th>Last reply</th>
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
        if lead.get("home_id"):
            details.append(("Demo listing", listing(lead)))
        pills = "".join(f'<span class="pill">{escape(name)}: {escape(value or "Not captured")}</span>' for name, value in details)
        items = []
        for event in events:
            title, detail = event_copy(event)
            at = datetime.fromisoformat(event["recorded_at"]).astimezone(IST)
            items.append(f'<li><strong>{escape(title)}</strong><time datetime="{escape(at.isoformat())}">'
                         f'{at:%d %b %Y, %I:%M:%S %p} IST</time><p>{escape(detail)}</p></li>')
        return layout("Lead timeline | SiteVisit", f"""
<a class="back" href="/">← All leads</a><h1>Lead {masked}</h1>
<p><span class="badge {stage.lower()}">{stage}</span> {heat(lead)}</p>
<details><summary>How scoring works</summary><p>Enquiry +10 · budget +20 · location +15 · details viewed +15 · visit requested +20 · booked +20.
Each counts once. Warm starts at 40 and hot at 70.</p></details><div class="meta">{pills}</div>
<section><h2>Activity timeline</h2><p>Oldest first · Refresh the page to see new events.</p>
<ol class="timeline">{''.join(items)}</ol></section>
<section><h2>Broker handoff</h2><p>Only the demo details captured for this lead. Review before sharing.</p>
<textarea id="handoff" aria-label="Broker handoff summary" rows="7" readonly>{escape(summary(lead))}</textarea>
<button type="button" id="copy-handoff">Copy summary</button> <small id="copy-status" role="status"></small></section>
<section class="reset"><h2>Reset demo lead</h2>
<p>Remove lead {masked}, release its appointment and clear its timeline and replies. Telegram chat messages stay on your device.
The next enquiry starts a fresh lead.</p>
<button class="danger" id="reset" data-revision="{lead['revision']}">Reset this lead</button>
<span id="reset-status" role="status"></span></section>
""", script=COPY_SCRIPT)

    return app
