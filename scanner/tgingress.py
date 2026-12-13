"""One Telegram update ingress for @Tailwinddbot.

The group-calls bot (scanner/callsbot.py) and the DM subscription bot (scanner/subscribers.py) can share ONE bot token. Telegram allows only one
update consumer per token (a webhook OR getUpdates polling, never both; two pollers give HTTP 409), so with a shared token this module sits in
front of both: every update comes in through the calls webhook (or, if that webhook could not be registered, one polling loop) and is routed.

- private chats and inline-button callbacks -> subscribers.Bot (DM alert settings)
- groups, supergroups, channels, my_chat_member (bot added/removed) -> callsbot.handle_update (group calls)

A different token for each bot (the calls bot on its own token) keeps the old behaviour: nothing is shared, nothing is routed here.
No token or secret is ever logged or returned."""
from __future__ import annotations
import os
from . import callsbot, subscribers

POLL_ALLOWED = ["message", "callback_query", "my_chat_member", "channel_post"]
MODE = "off"      # off | polling | webhook | webhook-shared | polling-shared; set at startup, shown by /api/tg/status (never contains a secret)


def shared_token(env=None) -> bool:
    """True when the calls bot and the DM subscription bot would use the same bot token."""
    env = os.environ if env is None else env
    sub = (env.get("TELEGRAM_BOT_TOKEN") or "").strip()
    return bool(sub and callsbot.enabled(env) and callsbot.token(env) == sub and subscribers.token_if_enabled() == sub)


def is_dm_update(update: dict) -> bool:
    """A private-chat message / edit / chat-member change, or an inline-button callback (those only exist on the DM subscription messages)."""
    if not isinstance(update, dict):
        return False
    if isinstance(update.get("callback_query"), dict):
        return True
    for k in ("message", "edited_message", "my_chat_member"):
        v = update.get(k)
        if isinstance(v, dict) and (v.get("chat") or {}).get("type") == "private":
            return True
    return False


def route(db, update: dict, sub_token: str | None = None, calls_path: str | None = None) -> dict:
    """Send one update to the right handler. sub_token is the DM bot's token when it shares the ingress with the calls bot, else None
    (then every update goes to the calls bot, as before). Never raises for a bad payload."""
    if sub_token and is_dm_update(update):
        try:
            subscribers.ensure_schema(db)
            subscribers.Bot(sub_token, db).handle(update)
        except Exception:
            return {"ok": False, "action": "dm_error"}
        return {"ok": True, "action": "dm"}
    return callsbot.handle_update(db, update, path=calls_path)
