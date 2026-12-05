"""Сайтдаги «Расценкалар» (/rastsenka/) статистикаси: нечта одам келди, қаердан, нимани қидирди, қайси расценкаларни
очди, нечтаси ёпиққа урилди (кирмаган), нечта Excel олинди.

Каталогдаги (``katalog.sitestats``) каби: ҳисоблагичлар хотирада йиғилиб, дақиқада бир марта кунлик жамланмага
қўшилади; ботлар ва ходимлар санамайди; шахсий маълумот сақланмайди (ноёб одам — кунлик хеш, фақат кешда)."""
import hashlib
import logging
import threading
import time
from collections import Counter
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from katalog.sitestats import SOURCES, _to_midnight, norm, source, visitor

log = logging.getLogger(__name__)

FLUSH_EVERY = 60
FLUSH_MAX = 500
TOP_KEEP = 300  # кунлик жамланмада энг кўп очилган расценка/тўпламлардан шунчаси сақланади
COUNTERS = ("views", "visitors", "rate_views", "searches", "empty", "locked", "excel")
KINDS = ("views", "rate_views", "locked", "excel")

_lock = threading.Lock()
_buf = None
_last = time.monotonic()
_events = 0


def _new():
    return {"day": timezone.localdate(), "n": Counter(), "src": Counter(), "rate": Counter(), "locked_rate": Counter(),
            "book": Counter(), "q": Counter(), "qempty": Counter()}


def _push(n=None, **parts):
    global _buf, _events
    with _lock:
        stale = _buf is not None and _buf["day"] != timezone.localdate()
    if stale:
        flush()
    with _lock:
        if _buf is None:
            _buf = _new()
        for k, v in (n or {}).items():
            _buf["n"][k] += v
        for name, key in parts.items():
            if key:
                _buf[name][key] += 1
        _events += 1
        due = _events >= FLUSH_MAX or time.monotonic() - _last >= FLUSH_EVERY
    if due:
        flush()


def _top(c: Counter) -> dict:
    return dict(c.most_common(TOP_KEEP))


def flush():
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
            for name in ("src", "rate", "locked_rate", "book"):
                if b[name]:
                    cur = Counter(extra.get(name) or {})
                    cur.update(b[name])
                    extra[name] = _top(cur)
            SiteDay.objects.filter(pk=day.pk).update(extra=extra, **upd)
            for text, k in b["q"].items():
                q, _ = SiteQuery.objects.get_or_create(day=b["day"], text=text)
                SiteQuery.objects.filter(pk=q.pk).update(n=F("n") + k, empty=F("empty") + b["qempty"].get(text, 0))
    except Exception:  # noqa: BLE001
        log.exception("rassenka: статистика ёзилмади")  # i18n: ok — лог


def add(request, kind, *, book="", rate=""):
    """``views`` — рўйхат саҳифаси, ``rate_views`` — расценка очилди, ``locked`` — кирмаган ёпиққа урилди,
    ``excel`` — Excel олинди."""
    if kind not in KINDS:
        return
    vid = visitor(request)
    if vid is None:
        return
    n = {kind: 1}
    try:
        if cache.add(f"rs:v:{vid}", 1, _to_midnight()):
            n["visitors"] = 1
    except Exception:  # noqa: BLE001
        log.exception("rassenka: кеш")  # i18n: ok — лог
    parts = {}
    if kind in ("views", "rate_views", "locked"):
        parts["src"] = source(request)
    if kind == "views" and book:
        parts["book"] = book[:20]
    if kind in ("rate_views", "excel") and rate:
        parts["rate"] = rate[:40]
    if kind == "locked" and rate:
        parts["locked_rate"] = rate[:40]
    _push(n, **parts)


def searched(request, q, total):
    vid = visitor(request)
    text = norm(q)
    if vid is None or not text:
        return
    key = hashlib.md5(text.encode()).hexdigest()[:12]
    if cache.add(f"rs:qd:{vid}:{key}", 1, 600):  # «арм», «арматура»… жонли қидирувда бир одам — 10 дақиқада бир марта
        _push({"searches": 1, "empty": int(total == 0)}, q=text, qempty=text if total == 0 else None)


# ===================== панел ҳисоботи =====================
def report(days: int) -> dict:
    from django.db.models import Sum
    from .models import Rate, SiteDay, SiteQuery
    flush()
    today = timezone.localdate()
    since = today - timedelta(days=days - 1)
    rows = {d.day: d for d in SiteDay.objects.filter(day__gte=since)}
    tot, src, rate, locked, book = Counter(), Counter(), Counter(), Counter(), Counter()
    series = []
    for i in range(days):
        day = since + timedelta(days=i)
        d = rows.get(day)
        if d:
            for k in COUNTERS:
                tot[k] += getattr(d, k)
            ex = d.extra or {}
            src.update(ex.get("src") or {})
            rate.update(ex.get("rate") or {})
            locked.update(ex.get("locked_rate") or {})
            book.update(ex.get("book") or {})
        series.append({"day": day, "views": (d.views + d.rate_views) if d else 0,
                       "visitors": d.visitors if d else 0, "searches": d.searches if d else 0})
    peak = max((s["views"] for s in series), default=0) or 1
    for s in series:
        s["h"] = round(s["views"] / peak * 100)
        s["hv"] = round(s["visitors"] / peak * 100)
    qs = SiteQuery.objects.filter(day__gte=since).values("text").annotate(n=Sum("n"), empty=Sum("empty"))
    top = list(qs.order_by("-n", "text")[:15])
    missed = list(qs.filter(empty__gt=0).order_by("-empty", "text")[:15])
    nmax = max((t["n"] for t in top), default=0) or 1
    for t in top:
        t["w"] = round(t["n"] / nmax * 100)
    names = dict(Rate.objects.filter(shifr__in=[k for k, _ in rate.most_common(15)] + [k for k, _ in locked.most_common(15)])
                 .values_list("shifr", "name"))

    def share(c: Counter, labels: dict) -> list:
        total = sum(c.values()) or 1
        return [{"key": k, "label": labels.get(k, k), "n": v, "pct": round(v / total * 100)} for k, v in c.most_common()]

    def ranked(c: Counter) -> list:
        mx = max(c.values(), default=0) or 1
        return [{"shifr": k, "name": names.get(k, ""), "n": v, "w": round(v / mx * 100)} for k, v in c.most_common(15)]
    return {
        "days": days, "since": since, "today": today, "tot": tot, "series": series,
        "empty_pct": round(tot["empty"] / tot["searches"] * 100) if tot["searches"] else None,
        "per_visitor": round(tot["searches"] / tot["visitors"], 1) if tot["visitors"] else None,
        "top": top, "missed": missed, "src": share(src, SOURCES),
        "rates": ranked(rate), "locked": ranked(locked), "books": book.most_common(10),
    }
