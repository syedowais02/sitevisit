"""One command starts both the Telegram bot and the local CRM."""
import argparse
import os
from pathlib import Path
from threading import Event, Thread

from dotenv import load_dotenv
import uvicorn

from . import BUILD
from .app import crm_app
from .groq_ai import DEFAULT_MODEL
from .store import Store
from .telegram import Settings, run

def main():
    parser = argparse.ArgumentParser(description="SiteVisit Telegram demo")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--db", help="Set a separate SQLite filename to start a clean demo")
    args = parser.parse_args()
    load_dotenv()
    try:
        settings = Settings(os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
                            os.getenv("GROQ_API_KEY", "").strip(),
                            os.getenv("GROQ_MODEL", "").strip() or DEFAULT_MODEL)
    except ValueError as exc:
        parser.error(str(exc))
    db = args.db or str(Path("data") / f"telegram-{settings.bot_id}.sqlite3")
    print(f"SiteVisit build: {BUILD}", flush=True)
    print("Groq wording enabled (with rule fallback)." if settings.groq_key else "Rule-based wording; slot buttons are on.", flush=True)
    store = Store(db)
    stop = Event()
    worker = Thread(target=run, args=(store, settings, stop), daemon=True)
    worker.start()
    print(f"CRM: http://127.0.0.1:{args.port}", flush=True)
    try:
        uvicorn.run(crm_app(db), host="127.0.0.1", port=args.port, access_log=False)
    finally:
        stop.set()
        worker.join(timeout=14)

if __name__ == "__main__":
    main()

