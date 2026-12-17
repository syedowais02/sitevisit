"""Read-only CRM dashboard, served on localhost."""
from html import escape

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from . import BUILD
from .domain import label
from .store import Store

def crm_app(db_path):
    store = Store(db_path)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=HTMLResponse)
    def dashboard():
        leads, jobs = store.dashboard()
        booking_label = lambda slot: label(slot) if slot else "—"
        def cells(*values):
            return "".join(f"<td>{escape(str(v))}</td>" for v in values)
        def row(lead):
            masked = f"••••{lead['chat_id'][-4:]}"
            stage = lead["stage"]
            badge = f'<td><span class="badge {escape(stage.lower())}">{escape(stage)}</span></td>'
            return "<tr>" + cells(masked) + badge + cells(
                lead["property_type"] or "—", lead["location"] or "—", lead["budget"] or "—",
                lead["first_message"], lead["last_reply"] or "—",
                booking_label(lead["booking_slot"]), label(lead["created_at"]),
            ) + "</tr>"
        rows = "".join(map(row, leads)) or '<tr><td colspan="9">No leads yet. Send a Telegram message to begin.</td></tr>'
        history = "".join("<tr>"+cells(j["seq"], j["status"], j["reply_source"], j["attempts"], j["error"] or "—")+"</tr>" for j in jobs)
        history = history or '<tr><td colspan="5">No outgoing replies yet.</td></tr>'
        return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="2"><title>SiteVisit CRM</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#f1f5f9;color:#18253a;font:16px system-ui,sans-serif}}
main{{margin:0 auto;padding:44px 20px;max-width:1180px}} h1{{margin:0;font-size:36px;letter-spacing:-.03em}}
h2{{margin:0 0 14px;font-size:20px}} p{{margin:8px 0 24px;color:#475569}} section{{background:#fff;border:1px solid #dbe3ed;
border-radius:16px;padding:22px;margin-bottom:18px;overflow-x:auto}}
table{{width:100%;border-collapse:collapse;text-align:left;font-size:14px}} th,td{{padding:12px 10px;border-bottom:1px solid #e2e8f0;overflow-wrap:anywhere}}
th{{color:#475569}} .badge{{padding:4px 9px;border-radius:999px;font-weight:700}}
.new{{background:#dbeafe;color:#1e40af}} .engaged{{background:#fef3c7;color:#92400e}}
.booked{{background:#dcfce7;color:#166534}} small{{color:#475569}}
</style></head><body><main><h1>SiteVisit CRM</h1>
<p>Local Telegram demo · {len(leads)} lead(s) · refreshes every 2 seconds</p>
<section><h2>Property enquiries</h2><table><thead><tr><th>Chat ID</th><th>Stage</th><th>Property</th><th>Area</th><th>Budget</th><th>First message</th><th>Last reply</th>
<th>Booking</th><th>Created (IST)</th></tr></thead><tbody>{rows}</tbody></table></section>
<section><h2>Reply queue</h2><table><thead><tr><th>#</th><th>Status</th><th>Reply source</th><th>Failed attempts</th><th>Last error</th></tr></thead>
<tbody>{history}</tbody></table><small>Sent means Telegram accepted the reply; use the phone to verify delivery.</small></section>
<small>Build: {BUILD} · Demo bookings only. No calendar invite is sent.</small></main></body></html>"""

    return app

