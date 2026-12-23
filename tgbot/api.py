"""Telegram Bot API (https://core.telegram.org/bots/api) — кутубхонасиз, оддий HTTPS сўров.

Токен манзил ичида бўлади — шунинг учун манзил ҳеч қачон логга ёзилмайди (фақат метод номи ва хато)."""
import json
import logging
import secrets
import urllib.error
import urllib.request

from django.conf import settings

log = logging.getLogger(__name__)
TIMEOUT = 10


class ApiError(Exception):
    def __init__(self, code: int, description: str):
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


def enabled() -> bool:
    """Бот созланганми: номи, токени ва webhook сири .env да ёзилган."""
    return bool(settings.TELEGRAM_BOT_NAME and settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_WEBHOOK_SECRET)


def call(method: str, **params) -> dict:
    """Бот методини чақиради; ``ok: false`` ёки тармоқ хатоси — ``ApiError``."""
    return _post(method, json.dumps({k: v for k, v in params.items() if v is not None}).encode(), "application/json")


def _post(method: str, body: bytes, content_type: str, timeout: int = TIMEOUT) -> dict:
    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/{method}"
    req = urllib.request.Request(url, data=body, headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — манзил доим api.telegram.org
            data = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode() or "{}")
        except ValueError:
            data = {}
        raise ApiError(e.code, str(data.get("description") or e.reason)[:200]) from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise ApiError(0, type(e).__name__) from None
    if not data.get("ok"):
        raise ApiError(int(data.get("error_code") or 0), str(data.get("description") or "")[:200])
    return data.get("result") or {}


def buttons(*rows) -> dict:
    """``buttons([("Матн", {"url": …}), …], …)`` → inline клавиатура."""
    return {"inline_keyboard": [[{"text": t, **v} for t, v in row] for row in rows]}


def contact_keyboard(text: str) -> dict:
    """Пастдаги тугма: босилса Telegram одамнинг ўз рақамини юборади (у ўзи тасдиқлайди)."""
    return {"keyboard": [[{"text": text, "request_contact": True}]], "resize_keyboard": True, "one_time_keyboard": True}


REMOVE_KEYBOARD = {"remove_keyboard": True}
MAX_FILE = 2 * 1024 * 1024  # профил расми учун етарли; каттаси юкланмайди


def download(file_path: str, limit: int = MAX_FILE, timeout: int = TIMEOUT) -> bytes:
    """``getFile`` берган файлни юклаб олади (манзилда токен бор — логга ёзилмайди)."""
    url = f"https://api.telegram.org/file/bot{settings.TELEGRAM_BOT_TOKEN}/{file_path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — манзил доим api.telegram.org
            data = r.read(limit + 1)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise ApiError(0, type(e).__name__) from None
    if len(data) > limit:
        raise ApiError(0, "file too large")
    return data


def send_file(chat_id: int, path, name: str) -> dict:
    """Файл юбориш (``sendDocument``, multipart)."""
    mark = secrets.token_hex(16)
    name = name.replace('"', "'").replace("\r", " ").replace("\n", " ")
    head = (f'--{mark}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{int(chat_id)}\r\n'
            f'--{mark}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n").encode()
    with open(path, "rb") as fh:
        body = head + fh.read() + f"\r\n--{mark}--\r\n".encode()
    return _post("sendDocument", body, f"multipart/form-data; boundary={mark}", timeout=120)


def send(chat_id: int, text: str, markup: dict = None, *, html: bool = False) -> dict:
    return call("sendMessage", chat_id=chat_id, text=text, reply_markup=markup, disable_web_page_preview=True,
                parse_mode="HTML" if html else None)
