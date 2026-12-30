"""Telegram: a bot cannot message a phone number - each person opens the bot and sends  /start <ACCESS_CODE>  once.
The bot then sends every alert to all chats that joined. /stop leaves, /status shows the market now."""
import json
import threading

import requests

from . import config

API = "https://api.telegram.org/bot{token}/{method}"


class Bot:
    def __init__(self, token=None, store=None):
        self.token = token if token is not None else config.get("TELEGRAM_BOT_TOKEN")
        self.store = store or (config.DATA / "subscribers.json")
        self.code = config.get("ACCESS_CODE")
        self._lock = threading.Lock()
        self.state = {"chats": {}, "offset": 0}
        if self.store.exists():
            self.state.update(json.loads(self.store.read_text(encoding="utf-8")))
        for c in config.get("TELEGRAM_CHAT_IDS").replace(";", ",").split(","):   # fixed chats (survive a lost data/ folder)
            if c.strip():
                self.state["chats"].setdefault(c.strip(), "fixed")

    def _save(self):
        self.store.parent.mkdir(parents=True, exist_ok=True)
        self.store.write_text(json.dumps(self.state, indent=1), encoding="utf-8")

    def call(self, method, **params):
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not set in .env")
        r = requests.post(API.format(token=self.token, method=method), json=params, timeout=20)
        return r.json()

    def send(self, chat, text):
        try:
            return self.call("sendMessage", chat_id=chat, text=text, parse_mode="HTML", disable_web_page_preview=True).get("ok", False)
        except Exception:
            return False

    def broadcast(self, text):
        return sum(int(self.send(c, text)) for c in list(self.state["chats"]))

    def poll(self, on_status=None):
        """Read new messages: /start CODE joins, /stop leaves, /status asks for the market reading."""
        try:
            res = self.call("getUpdates", offset=self.state["offset"], timeout=0).get("result", [])
        except Exception:
            return
        for u in res:
            self.state["offset"] = u["update_id"] + 1
            m = u.get("message") or {}; chat = str((m.get("chat") or {}).get("id", "")); text = (m.get("text") or "").strip()
            name = (m.get("chat") or {}).get("first_name") or (m.get("chat") or {}).get("title") or ""
            if not chat:
                continue
            if text.startswith("/start"):
                code = text[len("/start"):].strip()
                if self.code and code != self.code:
                    self.send(chat, "Send  /start  followed by the access code to receive the gold alerts.")
                else:
                    self.state["chats"][chat] = name
                    self.send(chat, WELCOME)
            elif text.startswith("/stop") and chat in self.state["chats"]:
                self.state["chats"].pop(chat, None); self.send(chat, "You will no longer receive the gold alerts. /start CODE to join again.")
            elif text.startswith("/status") and chat in self.state["chats"] and on_status:
                self.send(chat, on_status())
        if res:
            self._save()


WELCOME = ("✅ <b>You will get GOLD alerts</b> (Monday to Friday).\n\n"
           "🔥 <b>GOLD BUSY</b> = a big move is coming in the next few minutes (up or down).\n"
           "😴 <b>GOLD QUIET</b> = the move is over, no buy or sell.\n\n"
           "Send /status any time to see if gold is busy or quiet now · /stop to leave.")
