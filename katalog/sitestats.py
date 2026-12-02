"""Сайтдаги очиқ каталог (/katalog/) статистикаси: нечта одам келди, қаердан, нимани қидирди, қанча вақт қолди.

Ҳар кириш базага алоҳида ёзилмайди: ҳисоблагичлар жараён хотирасида йиғилади ва ``FLUSH_EVERY`` сонияда бир марта
(ёки ``FLUSH_MAX`` ҳодисада) кунлик жамланмага қўшилади (``SiteDay``, ``SiteQuery``). Сервер қайта ёқилса — охирги
дақиқа йўқолиши мумкин, бу статистика учун майда.

Шахсий маълумот сақланмайди: ноёб одамни санаш учун кунлик тузли хеш (IP + браузер) фақат кешда, базада — сонлар.
Ботлар ва ходимлар (панелга кирадиганлар) ҳисобга кирмайди. Саҳифадан келадиган хабарлар (``ping``) текширилади:
вақт — фақат очилган саҳифа учун ва бир марта, қидирув — фақат сервер ўзи берган натижа учун."""
import hashlib
import logging
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.throttle import client_ip

log = logging.getLogger(__name__)

FLUSH_EVERY = 60          # сония
FLUSH_MAX = 500           # шунча ҳодисадан кейин — кутмасдан
DWELL_MAX = 1800          # бир ташрифда ҳисобга олинадиган энг кўп вақт (30 дақиқа)
PING_LIMIT = 120          # бир одамдан 10 дақиқада
BOT_WORDS = ("bot", "spider", "crawl", "slurp", "curl", "wget", "python", "httpx", "headless", "preview",
             "facebookexternalhit", "monitor", "lighthouse")
DWELL_BUCKETS = (("lt10", 10), ("lt60", 60), ("lt300", 300), ("gt300", None))
DWELL_LABELS = {"lt10": "10 сониягача", "lt60": "10–60 сония", "lt300": "1–5 дақиқа", "gt300": "5 дақиқадан кўп"}
SOURCES = {"tg": "Telegram", "home": "Бош саҳифадан", "site": "Сайт ичидан", "google": "Google", "yandex": "Яндекс",
           "other": "Бошқа сайтлар", "direct": "Тўғридан-тўғри (ҳавола ёки хатчўп)"}  # i18n: ok — панел учун
COUNTERS = ("views", "visitors", "searches", "empty", "live", "copies", "expands", "dwell_sec", "dwell_n")

_lock = threading.Lock()
_buf = None
_last = time.monotonic()
_events = 0


def _new():
    return {"day": timezone.localdate(), "n": Counter(), "src": Counter(), "dwell": Counter(), "region": Counter(),
            "q": Counter(), "qempty": Counter()}


def _add(n=None, *, src=None, dwell=None, region=None, query=None, empty=False):
    global _buf, _events
    stale = False
    with _lock:
        if _buf is not None and _buf["day"] != timezone.localdate():
            stale = True
    if stale:
        flush()
    with _lock:
        if _buf is None:
            _buf = _new()
        b = _buf
        for k, v in (n or {}).items():
            b["n"][k] += v
        if src:
            b["src"][src] += 1
        if dwell:
            b["dwell"][dwell] += 1
        if region:
            b["region"][region] += 1
        if query:
            b["q"][query] += 1
            if empty:
                b["qempty"][query] += 1
        _events += 1
        due = _events >= FLUSH_MAX or time.monotonic() - _last >= FLUSH_EVERY
    if due:
        flush()


def flush():
    """Хотирадагини базага қўшади (ҳар жараён ўзиникини; F() — бир вақтда ёзса ҳам йўқолмайди)."""
    global _buf, _last, _events
    with _lock:
        b, _buf, _last, _events = _buf, None, time.monotonic(), 0
    if not b:
        return
    from .models import SiteDay, SiteQuery
    try:
        with transaction.atomic():
            day, _ = SiteDay.objects.select_for_update().get_or_create(day=b["day"])
            upd = {k: F(k) + v for k, v in b["n"].items() if k in COUNTERS and v}
            extra = dict(day.extra or {})
            for name in ("src", "dwell", "region"):
                if b[name]:
                    cur = Counter(extra.get(name) or {})
                    cur.update(b[name])
                    extra[name] = dict(cur)
            SiteDay.objects.filter(pk=day.pk).update(extra=extra, **upd)
            for text, k in b["q"].items():
                q, _ = SiteQuery.objects.get_or_create(day=b["day"], text=text)
                SiteQuery.objects.filter(pk=q.pk).update(n=F("n") + k, empty=F("empty") + b["qempty"].get(text, 0))
    except Exception:  # noqa: BLE001 — статистика саҳифани бузмасин
        log.exception("katalog: статистика ёзилмади")


# ===================== ким =====================
def visitor(request) -> str | None:
    """Кунлик ноёб белги (хеш) ёки None — бот ёки ходим (уларни санамаймиз)."""
    ua = (request.META.get("HTTP_USER_AGENT") or "")[:300]
    low = ua.lower()
    if not ua or any(w in low for w in BOT_WORDS):
        return None
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_staff:
        return None
    raw = f"{timezone.localdate()}|{settings.SECRET_KEY}|{client_ip(request) or '?'}|{ua}"
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def _to_midnight() -> int:
    now = timezone.localtime()
    end = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=now.tzinfo)
    return max(60, int((end - now).total_seconds()))


def norm(q: str) -> str:
    return " ".join((q or "").lower().split())[:60]


def source(request) -> str:
    """Қаердан келди: ``?from=`` белгиси, акс ҳолда Referer'нинг манзили."""
    f = request.GET.get("from", "")
    if f in ("tg", "home"):
        return f
    ref = request.META.get("HTTP_REFERER") or ""
    host = (urlparse(ref).hostname or "").lower()
    if not host:
        return "direct"
    if host == request.get_host().split(":")[0].lower():
        return "site"
    if "t.me" == host or "telegram" in host:
        return "tg"
    if "google." in host:
        return "google"
    if "yandex." in host or host.startswith("ya.ru"):
        return "yandex"
    return "other"


# ===================== сервер томони =====================
def page_view(request, *, region=""):
    """Тўлиқ саҳифа очилди (жонли қидирув қисми эмас)."""
    vid = visitor(request)
    if vid is None:
        return
    n = {"views": 1}
    try:
        if cache.add(f"ks:v:{vid}", 1, _to_midnight()):
            n["visitors"] = 1
        # саҳифадан келадиган «қанча вақт қолди» — шу очилишлар сонидан ортиқ қабул қилинмайди
        if not cache.add(f"ks:open:{vid}", 1, 3 * 3600):
            cache.incr(f"ks:open:{vid}")
    except Exception:  # noqa: BLE001
        log.exception("katalog: кеш")
    _add(n, src=source(request), region=region or "all")


def searched(request, q, total, *, live=False):
    """Қидирув натижаси берилди. Тўлиқ саҳифада — шу заҳоти ҳисобланади; жонли қидирувда — фақат одам ёзишни
    тугатиб натижага қараб қолса (саҳифа ``ping`` юборади): «арм», «армату», «арматура» уч марта санолмасин."""
    vid = visitor(request)
    text = norm(q)
    if vid is None or not text:
        return
    key = hashlib.md5(text.encode()).hexdigest()[:12]
    if live:
        cache.set(f"ks:q:{vid}:{key}", int(total), 600)
        _add({"live": 1})
        return
    if cache.add(f"ks:qd:{vid}:{key}", 1, 600):  # саҳифани янгилаш — қайта санолмайди
        _add({"searches": 1, "empty": int(total == 0)}, query=text, empty=total == 0)


def ping(request):
    """Саҳифадан (``navigator.sendBeacon``): ``e=q`` — жонли қидирув якунланди; ``e=end`` — саҳифадан кетди:
    ``s`` сония (кўриниб турган вақт), ``c`` нусхалашлар, ``x`` «Заводлар» очилиши."""
    vid = visitor(request)
    if vid is None:
        return
    rk = f"ks:p:{vid}"
    try:
        if not cache.add(rk, 1, 600):
            if cache.incr(rk) > PING_LIMIT:
                return
    except Exception:  # noqa: BLE001
        return
    p = request.POST
    e = p.get("e", "")
    if e == "q":
        text = norm(p.get("q", ""))
        key = f"ks:q:{vid}:{hashlib.md5(text.encode()).hexdigest()[:12]}"
        total = cache.get(key)
        if total is None:  # сервер бу қидирувни бермаган — ҳисобга олинмайди
            return
        cache.delete(key)
        if cache.add(f"ks:qd:{vid}:{hashlib.md5(text.encode()).hexdigest()[:12]}", 1, 600):
            _add({"searches": 1, "empty": int(total == 0)}, query=text, empty=total == 0)
    elif e == "end":
        ok = cache.get(f"ks:open:{vid}") or 0
        if ok <= 0:
            return
        cache.decr(f"ks:open:{vid}")
        s = min(max(_int(p.get("s")), 0), DWELL_MAX)
        bucket = next(k for k, lim in DWELL_BUCKETS if lim is None or s < lim)
        _add({"dwell_sec": s, "dwell_n": 1, "copies": min(max(_int(p.get("c")), 0), 200),
              "expands": min(max(_int(p.get("x")), 0), 200)}, dwell=bucket)


def _int(v) -> int:
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


# ===================== панел ҳисоботи =====================
def report(days: int) -> dict:
    from django.db.models import Sum
    from resbase.regions import REGION_LABELS
    from .models import SiteDay, SiteQuery
    flush()
    today = timezone.localdate()
    since = today - timedelta(days=days - 1)
    rows = {d.day: d for d in SiteDay.objects.filter(day__gte=since)}
    tot = Counter()
    src, dwell, region = Counter(), Counter(), Counter()
    series = []
    for i in range(days):
        day = since + timedelta(days=i)
        d = rows.get(day)
        if d:
            for k in COUNTERS:
                tot[k] += getattr(d, k)
            src.update((d.extra or {}).get("src") or {})
            dwell.update((d.extra or {}).get("dwell") or {})
            region.update((d.extra or {}).get("region") or {})
        series.append({"day": day, "views": d.views if d else 0, "visitors": d.visitors if d else 0,
                       "searches": d.searches if d else 0})
    peak = max((s["views"] for s in series), default=0) or 1
    for s in series:
        s["h"] = round(s["views"] / peak * 100)
        s["hv"] = round(s["visitors"] / peak * 100)
    qs = SiteQuery.objects.filter(day__gte=since).values("text").annotate(n=Sum("n"), empty=Sum("empty"))
    top = list(qs.order_by("-n", "text")[:10])
    missed = list(qs.filter(empty__gt=0).order_by("-empty", "text")[:10])
    nmax = max((t["n"] for t in top), default=0) or 1
    for t in top:
        t["w"] = round(t["n"] / nmax * 100)

    def share(c: Counter, labels: dict) -> list:
        total = sum(c.values()) or 1
        return [{"key": k, "label": labels.get(k, k), "n": v, "pct": round(v / total * 100)}
                for k, v in c.most_common()]
    return {
        "days": days, "since": since, "today": today, "tot": tot, "series": series,
        "avg_dwell": round(tot["dwell_sec"] / tot["dwell_n"]) if tot["dwell_n"] else None,
        "per_visitor": round(tot["searches"] / tot["visitors"], 1) if tot["visitors"] else None,
        "empty_pct": round(tot["empty"] / tot["searches"] * 100) if tot["searches"] else None,
        "top": top, "missed": missed,
        "src": share(src, SOURCES),
        "dwell": [{"key": k, "label": DWELL_LABELS[k], "n": dwell.get(k, 0),
                   "pct": round(dwell.get(k, 0) / (sum(dwell.values()) or 1) * 100)} for k, _ in DWELL_BUCKETS],
        "region": share(region, dict(REGION_LABELS, all="Ҳамма вилоятлар"))[:8],  # i18n: ok
    }
