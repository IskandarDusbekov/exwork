"""AI провайдери — битта функция: ``complete(system, user) -> Reply``. Ҳозир OpenAI (Chat Completions, JSON жавоб).
Бошқа провайдер қўшилса — шу ерга алоҳида функция ва ``AI_PROVIDER`` (.env) бўйича танлов; қолган код ўзгармайди.

Калит ва модель — фақат серверда, .env да: ``OPENAI_API_KEY``, ``OPENAI_MODEL``. Кутубхона керак эмас (urllib)."""
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from django.conf import settings

OPENAI_URL = "https://api.openai.com/v1/chat/completions"


class AIError(Exception):
    pass


@dataclass
class Reply:
    data: dict
    model: str
    tokens_in: int
    tokens_out: int
    ms: int


def ready() -> bool:
    return bool(getattr(settings, "OPENAI_API_KEY", ""))


def model_name(kind: str = "") -> str:
    """Модель номи. ``kind="pro"`` — кўргазмали тушунтириш учун ``OPENAI_MODEL_PRO`` (.env; бўлмаса — асосий модель)."""
    if kind == "pro" and getattr(settings, "OPENAI_MODEL_PRO", ""):
        return settings.OPENAI_MODEL_PRO
    return getattr(settings, "OPENAI_MODEL", "") or "gpt-4o-mini"


def complete(system: str, user: str, *, max_tokens=None, timeout=40, model=None) -> Reply:
    """JSON обект қайтаради (``response_format=json_object``). Тармоқ ёки жавоб хатоси — ``AIError``."""
    if not ready():
        raise AIError("OPENAI_API_KEY йўқ")
    # max_completion_tokens — эски ва янги (reasoning) моделларнинг ҳаммаси қабул қилади; temperature бермаймиз —
    # баъзи моделлар рад этади (бир хил жавобни кеш таъминлайди)
    max_tokens = max_tokens or int(getattr(settings, "OPENAI_MAX_TOKENS", 0) or 800)
    body = {"model": model or model_name(), "max_completion_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(OPENAI_URL, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {settings.OPENAI_API_KEY}", "Content-Type": "application/json"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode()).get("error", {}).get("message", "")
        except Exception:  # noqa: BLE001
            pass
        raise AIError(f"HTTP {e.code}: {detail}"[:200]) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError(f"тармоқ: {e}"[:200]) from None
    ms = int((time.monotonic() - t0) * 1000)
    try:
        text = raw["choices"][0]["message"]["content"]
        data = json.loads(text)
    except (KeyError, IndexError, TypeError, ValueError):
        raise AIError("жавоб JSON эмас") from None
    usage = raw.get("usage") or {}
    return Reply(data=data if isinstance(data, dict) else {}, model=raw.get("model", model_name()),
                 tokens_in=int(usage.get("prompt_tokens", 0)), tokens_out=int(usage.get("completion_tokens", 0)), ms=ms)
