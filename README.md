# SiteVisit | Telegram booking demo

**₹0 demo.** One Telegram bot token, one local app, and optional Groq wording using your existing free-tier key. No Meta account, card, tunnel, or webhook. Telegram is an accepted alternate channel for the assessment; it does not earn the 2 WhatsApp points.

## 1. Get your Telegram bot token

Open the official [@BotFather](https://t.me/BotFather) in Telegram. Send **/newbot**, choose a display name and an available username ending in **bot**, then copy the token. Use a fresh bot for this demo. Never share the token or include it in your video, code repo, or email. [Telegram's official setup guide](https://core.telegram.org/bots/tutorial#obtain-your-bot-token)

## 2. Run on your laptop

Clone this repository or unzip the source and open a terminal in the project folder. Use Python 3.11 or newer.

**Linux/macOS**

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    cp .env.example .env

Open .env in a text editor and paste your token after TELEGRAM_BOT_TOKEN=. To turn on AI, add your existing free-tier key after GROQ_API_KEY=. Keep GROQ_MODEL at its default (openai/gpt-oss-20b) unless that model isn't enabled for your account. Don't upgrade or enable billing for this demo. Save, then run:

    .venv/bin/python -m sitevisit

**Windows (PowerShell)**

    py -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    Copy-Item .env.example .env
    notepad .env

Paste your token after TELEGRAM_BOT_TOKEN= and optionally your free-tier key after GROQ_API_KEY=. Save, then run:

    .\.venv\Scripts\python.exe -m sitevisit

Leave the terminal open. It prints the bot's chat link and the CRM URL, **http://127.0.0.1:8001**. Open the bot, tap **Start** once, then type **Hi**. Start itself is ignored so the first real enquiry creates the lead.

| Send in Telegram | Watch the same CRM row |
|---|---|
| Hi | **New**: stores the first message and asks what you want and your budget. |
| 2BHK near Whitefield under ₹80L | **Engaged**: shows Greenview Heights and captures the preferences. |
| View Details → Show More → Book Visit | Compare the two matches, then see the selected agent’s openings in IST. |
| Tap the first slot (or type Book slot 1) | **Booked**: saves the chosen time and replies with confirmation. |
| Tap Reschedule, then choose another time | The old booking stays until the new time is saved. |
| Tap Cancel visit, then Yes, cancel visit | The lead returns to **Engaged** and frees the old slot. |

Run once to rehearse. To record on a clean database, stop with Ctrl+C, then append `--db data/recording.sqlite3` to the run command and use a new filename if that file already exists. No deletion needed. If port 8001 is taken, append `--port 8002`. If Telegram reports a conflict, stop any other process using that token; if the token once had a webhook, create a fresh bot. If you cannot create the Python venv on Ubuntu/Debian, install the distribution's Python venv package first (for example, `python3-venv`).

## Lead details and booking management

The CRM maps explicit property type, area and budget into separate fields (e.g. “2BHK near Whitefield under ₹80L”). On a substantive reply it asks for one missing detail, while still letting you book. The 15 listings and five agents in `sitevisit/catalog.py` are fictional. The app matches the home type, area and maximum budget locally. Unit counts are sample figures. Visits reserve the agent’s time only. Groq can phrase the acknowledgment. Existing SQLite files are upgraded in place when you start the app. Stop older bot processes first. Legacy visits keep their original times and remain unassigned. New property bookings have an SV reference that survives rescheduling. Different agents can host visits at the same time.

If you already booked, send “I need to cancel” or “Can I reschedule?” to get a fresh set of controls. Older Telegram messages won’t acquire buttons retroactively. Rescheduling checks that the replacement is still available before releasing the old time. Cancellation asks for confirmation. Management buttons only act on the booking they were issued for, so old messages cannot change a newer booking. These are demo visits. After booking or moving a visit, **Add to calendar** sends a 30-minute `.ics` file in Telegram. Import it manually. If you reschedule or cancel, some calendar apps may require you to remove the old imported event yourself; no calendar account is connected.

## CRM analytics and demo controls

The dashboard shows current stages and the percentage of leads currently booked. The charts use captured areas, budget ranges and the last seven IST dates of new booking events. A reschedule does not count as a new booking. Cancellations change the current conversion rate but leave the original booking in the trend.

A lead earns 10 points for an enquiry, 20 for a budget, 15 for an area, 15 for opening details, 20 for requesting a visit and 20 for an active booking. Each signal counts once. Scores below 40 are cold, 40–69 warm and 70 or above hot. Scores reflect activity only.

Tap **View Photos** on a matching property to browse three shared AI illustrations of a model home. Use **Previous** and **Next**, then **Book Visit**. The illustrations and generation prompts are in `sitevisit/photos/`.

For another rehearsal, open the masked lead ID and confirm **Reset this lead**. This permanently removes that lead, releases its slot and clears its local timeline and reply queue. Telegram messages remain. Update IDs are retained to prevent duplicate delivery. If the lead changes, reload before confirming. Use the local CRM only.

## CRM timeline and broker handoff

Open the CRM and click the masked lead ID. The timeline shows the first enquiry, stage changes, captured fields, and booked, moved, or cancelled times in order. It records changes in the same SQLite transaction as the lead update. Existing leads retain their saved enquiry and show a migration snapshot rather than invented historical events. **Copy summary** copies only the current stage, booking, property, area, budget and what is still missing. It does not send it anywhere.

## AI and buttons

- On a property message like “Do you have a quiet 2BHK under ₹80 lakh?”, Groq can acknowledge what's important or explain that the demo doesn't know live listing details. The app appends its own slot choices. Try a property question, not just “Hi”, to see the AI step.
- Only the current demo message (up to 600 characters) goes to Groq, not the phone/chat ID or CRM data. Use fictional demo information, not actual customer details. Leave the key blank to keep replies rule-based.
- If Groq is slow, its model/key is unavailable, or you hit a limit, the app uses a normal reply after a brief timeout. The CRM reply queue shows **Groq**, **Groq fallback**, or **Rules** for each new reply. A welcome message or booking confirmation normally uses Rules. Check your [Groq account limits](https://console.groq.com/settings/limits) or [model list](https://console.groq.com/docs/models) if necessary.
- Each time button represents a specific date and time. The booking code rechecks that the slot was offered and is still available. An old button can't accidentally choose a newly offered slot. Groq never receives booking buttons, controls a stage, or sends the final confirmation.

## Verify you started the current version

Stop the old bot with Ctrl+C in its terminal. From your GitHub clone, run `git pull --ff-only`, then start it with `.venv/bin/python -m sitevisit` on Linux/macOS. The terminal and CRM should show **demo-insights-v5**. If not, check that you aren't running an older ZIP or a second bot process. Test a property reply before checking the Groq indicator: booking and cancellation intentionally do not call AI.

## Architecture

    Telegram chat
         ↕  Telegram Bot API: getUpdates / sendMessage
    Python polling + reply worker ← Groq (optional wording only)
         ↕
    SQLite: leads + scheduled replies
         ↓
    Local FastAPI CRM page (localhost:8001)

Your laptop **starts the connection** by long-polling Telegram for updates. No third party connects in to the laptop. Every new chat has one lead row, keyed by chat ID; Telegram's update ID makes repeat deliveries safe. In one transaction, the app saves the new stage and queues the reply before asking Telegram for the next set of updates. It then sends the queued replies through Telegram. The CRM refreshes independently every two seconds. Bookings are demo records, not real calendar invites.

- `sitevisit/domain.py`: lead stages, offered slots, and confirmations.
- `sitevisit/store.py`: SQLite and deduplication.
- `sitevisit/telegram.py`: Telegram API, polling, and inline buttons.
- `sitevisit/groq_ai.py`: optional wording and short fallback.
- `sitevisit/app.py`: dashboard and confirmed single-lead reset.
- `tests/test_telegram.py`: simulated Telegram API plus real SQLite tests.

Run the tests with your venv Python and `-m unittest discover -s tests -v`. They simulate both Telegram and Groq without sending data to either service. For the submission video, run it live from your Telegram account following [DEMO.md](DEMO.md). Update the personal details and honest results in [WRITEUP.md](WRITEUP.md).
