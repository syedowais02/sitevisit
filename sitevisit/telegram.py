"""Telegram long polling and reply delivery. No public server is required."""
from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
from pathlib import Path

from .catalog import PHOTOS
import re

import httpx

from .domain import IST, label
from .calendar_export import calendar_bytes
from .groq_ai import DEFAULT_MODEL, GroqWording

log = logging.getLogger("sitevisit.telegram")
# Telegram credentials are in API URLs; never let the HTTP library log them.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    groq_key: str = field(default="", repr=False)
    groq_model: str = DEFAULT_MODEL

    def __post_init__(self):
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", self.token):
            raise ValueError("Put your @BotFather token in TELEGRAM_BOT_TOKEN in .env.")

    @property
    def bot_id(self):
        return self.token.split(":", 1)[0]

class TelegramError(Exception):
    def __init__(self, code, retry_after=0):
        self.code = code
        self.retry_after = retry_after
        super().__init__(f"Telegram API error {code}")

class Telegram:
    def __init__(self, settings, client):
        self.base_url = f"https://api.telegram.org/bot{settings.token}"
        self.client = client

    def call(self, method, *, files=None, **fields):
        try:
            url = f"{self.base_url}/{method}"
            response = (self.client.post(url, data=fields, files=files) if files
                        else self.client.post(url, json=fields))
        except httpx.RequestError:
            raise TelegramError(503) from None
        try:
            data = response.json()
        except ValueError:
            raise TelegramError(response.status_code if not response.is_success else 503) from None
        if not isinstance(data, dict):
            raise TelegramError(503)
        if not response.is_success or data.get("ok") is not True:
            code = data.get("error_code", response.status_code)
            params = data.get("parameters") or {}
            retry = params.get("retry_after", 0) if isinstance(params, dict) else 0
            raise TelegramError(code if type(code) is int else 503, retry if type(retry) is int else 0)
        return data.get("result")

    def poll(self, offset, seconds=4):
        return self.call("getUpdates", offset=offset, timeout=seconds, allowed_updates=["message", "callback_query"])

    def send(self, chat_id, body, slots, buttons=()):
        fields = {"chat_id": chat_id, "text": body}
        choices = [(label(slot), f"book:{slot}") for slot in slots] + list(buttons)
        if choices:
            fields["reply_markup"] = {"inline_keyboard": [[{
                "text": title, "callback_data": data,
            }] for title, data in choices]}
        return self.call("sendMessage", **fields)

    def gallery(self, chat_id, body, buttons, photo):
        index, message_id = photo
        filename = PHOTOS[index][0]
        items = [{"text": name, "callback_data": data} for name, data in buttons]
        keyboard = {"inline_keyboard": [items[:2], items[2:4]] + [[b] for b in items[4:]]}
        try:
            data = Path(__file__).with_name("photos").joinpath(filename).read_bytes()
        except OSError:
            return self.send(chat_id, "Photo unavailable. " + body, [], buttons[2:])
        fields = {"chat_id": str(chat_id), "reply_markup": json.dumps(keyboard)}
        if message_id:
            media = {"type": "photo", "media": "attach://image", "caption": body}
            try:
                return self.call("editMessageMedia", message_id=str(message_id), media=json.dumps(media),
                                 files={"image": (filename, data, "image/png")}, **fields)
            except TelegramError as exc:
                if exc.code != 400:
                    raise
        try:
            return self.call("sendPhoto", caption=body, files={"photo": (filename, data, "image/png")}, **fields)
        except TelegramError as exc:
            if exc.code != 400:
                raise
            return self.send(chat_id, "Photo unavailable. " + body, [], buttons[2:])

    def send_calendar(self, chat_id, body, content):
        return self.call("sendDocument", chat_id=str(chat_id), caption=body,
                         files={"document": ("site-visit.ics", content, "text/calendar")})

    def acknowledge(self, callback_id):
        return self.call("answerCallbackQuery", callback_query_id=callback_id)

def callback_choice(update):
    callback = update.get("callback_query") or {}
    message = callback.get("message") or {}
    chat = message.get("chat") or {}
    cid = chat.get("id")
    if chat.get("type") != "private" or type(cid) is not int or callback.get("from", {}).get("id") != cid:
        return None
    data = callback.get("data")
    if not isinstance(data, str) or len(data.encode()) > 64:
        return None
    verb, _, args = data.partition(":")
    if verb in {"details", "more", "visit", "move", "cancel", "confirm", "keep", "calendar"} and re.fullmatch(r"[a-f0-9]{10}", args):
        return cid, (verb, args, None)
    if verb == "photo":
        token, _, index = args.partition(":")
        if not re.fullmatch(r"[a-f0-9]{10}", token) or index not in {str(i) for i in range(len(PHOTOS))}:
            return None
        mid = message.get("message_id") if message.get("photo") else None
        return cid, (verb, token, (int(index), mid if type(mid) is int and mid > 0 else None))
    if verb == "book":
        token, slot = None, args
    elif verb in {"replace", "tour"}:
        token, _, slot = args.partition(":")
        if not re.fullmatch(r"[a-f0-9]{10}", token):
            return None
    else:
        return None
    try:
        date = datetime.fromisoformat(slot)
    except ValueError:
        return None
    if date.tzinfo is None or date.isoformat() != slot:
        return None
    return cid, slot if verb == "book" else (verb, token, slot)

def parse_updates(updates, bot_id):
    """Ignore group messages and Telegram's initial Start action."""
    for update in updates:
        choice = callback_choice(update)
        uid = update.get("update_id")
        if choice and type(uid) is int:
            cid, selected_slot = choice
            yield f"tg:{bot_id}:{uid}", str(cid), None, selected_slot
            continue
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        uid = update.get("update_id")
        cid = chat.get("id")
        if chat.get("type") != "private" or type(cid) is not int or type(uid) is not int:
            continue
        text = message.get("text")
        command = (text or "").strip().lower().split(maxsplit=1) if isinstance(text, str) else []
        if command and command[0].split("@")[0] == "/start":
            continue
        yield f"tg:{bot_id}:{uid}", str(cid), text if isinstance(text, str) else None

def consume(store, updates, bot_id, offset):
    if not isinstance(updates, list):
        raise TelegramError(503)
    if not updates:
        return offset
    messages = list(parse_updates(updates, bot_id))
    if messages:
        store.ingest(messages)
    ids = [u["update_id"] for u in updates if type(u.get("update_id")) is int]
    # Only acknowledge to Telegram (on the next poll) AFTER the SQLite commit.
    return max([offset-1, *ids]) + 1

def deliver_one(store, telegram, wording=None):
    job = store.next_job()
    if not job:
        return False
    body = job["reply"]
    if job["ai_text"] is not None:
        if wording:
            body = wording.polish(job["ai_text"], body)
        # Keep exactly the same text if Telegram needs a retry.
        source = "Groq" if body != job["reply"] else "Groq fallback" if wording else "Rules"
        store.prepared(job["seq"], body, source)
    try:
        cal = json.loads(job["calendar"]) if job["calendar"] else None
        if job["gallery"]:
            telegram.gallery(int(job["chat_id"]), body, json.loads(job["buttons"]), json.loads(job["gallery"]))
        elif cal and store.calendar_current(job["chat_id"], cal) and datetime.fromisoformat(cal["slot"]) > datetime.now(IST):
            telegram.send_calendar(int(job["chat_id"]), body,
                                   calendar_bytes(cal["slot"], cal["uid"], cal["sequence"], home_id=cal.get("home_id")))
        else:
            if cal:
                body = "That visit changed or has passed. Open the current booking to save a new calendar file."
            telegram.send(int(job["chat_id"]), body, json.loads(job["slots"]), json.loads(job["buttons"]))
    except TelegramError as exc:
        store.failure(job, str(exc), retryable=exc.code in (408, 429) or exc.code >= 500,
                      retry_after=exc.retry_after)
        log.warning("Reply #%s: %s", job["seq"], exc)
    else:
        store.sent(job["seq"])
    return True

def run(store, settings, stop, announce=print):
    offset = 0
    with httpx.Client(timeout=12.0) as client:
        telegram = Telegram(settings, client)
        wording = GroqWording(settings.groq_key, settings.groq_model, client) if settings.groq_key else None
        reported = set()
        printed_ready = False
        while not stop.is_set():
            try:
                if not printed_ready:
                    bot = telegram.call("getMe")
                    username = bot.get("username") if isinstance(bot, dict) else None
                    if not username:
                        raise TelegramError(503)
                    announce(f"Bot chat: https://t.me/{username} (press Start, then type Hi)")
                    printed_ready = True
                for _ in range(12):
                    if stop.is_set() or not deliver_one(store, telegram, wording):
                        break
                if stop.is_set():
                    break
                updates = telegram.poll(offset)
                offset = consume(store, updates, settings.bot_id, offset)
                for update in updates:
                    callback_id = (update.get("callback_query") or {}).get("id")
                    if callback_choice(update) and isinstance(callback_id, str):
                        try:
                            telegram.acknowledge(callback_id)
                        except TelegramError:
                            log.warning("Telegram could not acknowledge a button tap; the saved booking is unaffected.")
                reported.clear()
            except TelegramError as exc:
                if exc.code == 401:
                    announce("Telegram rejected the token. Check .env and restart the app.")
                    return
                if exc.code not in reported:
                    if exc.code == 409:
                        announce("Telegram conflict: stop any other process using this bot token. Use a fresh BotFather bot if it already had a webhook.")
                    else:
                        announce(f"{exc}. Retrying; check your internet connection.")
                    reported.add(exc.code)
                stop.wait(max(2, min(exc.retry_after, 90)))
