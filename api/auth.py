"""API сўровини ҳимоялаш: калит (панел), токен, ҳуқуқ, чекловлар, хато жавоблари — ҳаммаси шу декораторда.

* Cookie / сессия API'да ишламайди: ``request.user`` фақат токендан — CSRF ҳужуми бўлмайди (шунинг учун csrf_exempt).
* Хато токен: 401, сабаби айтилмайди. Битта IP'дан кўп хато — IP ўзи блокланади (accounts.throttle.flood).
* Ҳар токенга дақиқасига ``PER_MINUTE`` сўров; ошса — 429 ва Retry-After.
* Кутилмаган хато — 500, ичидагиси (stack trace, йўл) жавобга чиқмайди, сервер журналига ёзилади."""
import functools
import logging
import time

from django.core.cache import cache
from django.http import JsonResponse
from django.utils import timezone

from accounts.throttle import client_ip

from . import tokens

log = logging.getLogger(__name__)

PER_MINUTE = 60          # битта токенга дақиқасига сўров
LAST_USED_EVERY = 60     # «охирги ишлатилган» базага шунча сонияда бир марта ёзилади

MESSAGES = {
    "api_disabled": "API ҳозир ўчиқ.",
    "invalid_token": "Токен нотўғри, бекор қилинган ёки муддати ўтган.",
    "insufficient_scope": "Бу токенга шу амал учун рухсат берилмаган.",
    "not_found": "Топилмади.",
    "method_not_allowed": "Бу усул қабул қилинмайди.",
    "rate_limited": "Жуда кўп сўров. Бироздан кейин қайта уриниб кўринг.",
    "bad_request": "Сўров нотўғри.",
    "server_error": "Серверда хато. Қайта уриниб кўринг.",
}
STATUS = {"api_disabled": 503, "invalid_token": 401, "insufficient_scope": 403, "not_found": 404,
          "method_not_allowed": 405, "rate_limited": 429, "bad_request": 400, "server_error": 500}


class ApiError(Exception):
    def __init__(self, code, message="", status=None):
        super().__init__(code)
        self.code, self.message, self.status = code, message or MESSAGES.get(code, ""), status or STATUS.get(code, 400)


def _json(payload, status=200, headers=None):
    r = JsonResponse(payload, status=status, json_dumps_params={"ensure_ascii": False})
    r["Cache-Control"] = "no-store"
    for k, v in (headers or {}).items():
        r[k] = v
    return r


def ok(data, status=200):
    return _json({"ok": True, "data": data}, status)


def error(code, message="", status=None, headers=None):
    e = ApiError(code, message, status)
    if e.status == 401:
        headers = {"WWW-Authenticate": 'Bearer realm="mhisobot"', **(headers or {})}
    return _json({"ok": False, "error": {"code": e.code, "message": e.message}}, e.status, headers)


def enabled() -> bool:
    from panel import conf
    return bool(conf.get("api_on"))


def _bearer(request) -> str:
    h = request.META.get("HTTP_AUTHORIZATION", "")
    kind, _, value = h.partition(" ")
    return value.strip() if kind.lower() == "bearer" else ""


def _rate(tok) -> int:
    """0 — ўтади, акс ҳолда — неча сониядан кейин."""
    window = int(time.time() // 60)
    key = f"api:rate:{tok.pk}:{window}"
    cache.add(key, 0, 70)
    try:
        n = cache.incr(key)
    except ValueError:
        cache.set(key, 1, 70)
        n = 1
    return 0 if n <= PER_MINUTE else 60 - int(time.time()) % 60


def _touch(request, tok):
    if cache.add(f"api:used:{tok.pk}", 1, LAST_USED_EVERY):
        type(tok).objects.filter(pk=tok.pk).update(last_used=timezone.now(), last_ip=client_ip(request))


def api_view(methods=("GET",), scope="read", public=False):
    """``public`` — токенсиз (масалан /ping). ``scope`` — токенда бўлиши керак бўлган ҳуқуқ."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(request, *args, **kwargs):
            try:
                if not enabled():
                    return error("api_disabled")
                if request.method not in methods:
                    return error("method_not_allowed", headers={"Allow": ", ".join(methods)})
                from django.contrib.auth.models import AnonymousUser
                request.user = AnonymousUser()  # сессия cookie'си ҳисобга олинмайди
                if not public:
                    tok = tokens.authenticate(_bearer(request))
                    if tok is None:
                        from accounts.throttle import flood
                        if flood(request, "api_auth"):  # кўп хато токен — IP блокланди
                            return error("invalid_token", status=403)
                        return error("invalid_token")
                    if scope and scope not in tok.scope_list:
                        return error("insufficient_scope")
                    wait = _rate(tok)
                    if wait:
                        return error("rate_limited", headers={"Retry-After": str(max(1, wait))})
                    request.user, request.api_token = tok.user, tok
                    request.track_detail = f"api:{tok.prefix}"
                    _touch(request, tok)
                return fn(request, *args, **kwargs)
            except ApiError as e:
                return error(e.code, e.message, e.status)
            except Exception:  # noqa: BLE001 — ичидагиси жавобга чиқмасин
                log.exception("API хатоси: %s", request.path)
                return error("server_error")
        wrapper.csrf_exempt = True       # cookie ишлатилмайди — CSRF йўқ
        wrapper.login_required = False   # LoginRequiredMiddleware: кириш токен билан
        return wrapper
    return deco
