"""Telegram: a bot cannot message a phone number - each person opens the bot and sends  /start <ACCESS_CODE>  once.
The bot then sends every signal to all chats that joined. /stop leaves, /status shows the market now."""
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
                    self.send(chat, "Send  /start  followed by the access code to receive the gold signals.")
                else:
                    self.state["chats"][chat] = name
                    self.send(chat, WELCOME)
            elif text.startswith("/stop") and chat in self.state["chats"]:
                self.state["chats"].pop(chat, None); self.send(chat, "You will no longer receive the gold signals. /start CODE to join again.")
            elif text.startswith("/status") and chat in self.state["chats"] and on_status:
                self.send(chat, on_status())
        if res:
            self._save()


WELCOME = ("✅ <b>You will receive the GOLD (XAUUSD) signals</b> - Monday to Friday.\n\n"
           "• <b>TREND</b> (checked every 10 min): buy/sell at market, stop never more than $6, target <b>1:3</b>. "
           "At +1R you get a message to move the stop to entry, so the trade can't lose.\n"
           "• <b>SMC</b> (when the setup forms): a LIMIT order at the fair value gap, valid ~6 h, target <b>1:2</b>.\n\n"
           "Backtest 2022-2026: ~3-4 signals a day. 20% hit the target, 28% closed near entry after the stop move, 52% lost "
           "(never more than $6 per 0.01 lot). Risk the same small amount on every signal.\n"
           "You only get messages when there is a trade: the signal, an update every 10 min while it is open, and how it closed. "
           "/status any time for the market now, /stop to leave.\n"
           "<i>Backtested rules, not financial advice. Demo accounts recommended.</i>")
