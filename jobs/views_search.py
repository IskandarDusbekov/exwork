"""Сайтдаги умумий қидирув (/qidiruv/?q=…): бир сўров — ҳамма очиқ базалар: расценкалар, нархлар каталоги, шаблонлар.

Ҳар бўлимдан энг мос бир нечтаси; «Ҳаммаси →» шу базанинг ўз саҳифасига шу сўз билан олиб боради. Кирмаган одамга
ҳар база ўз қоидаси бўйича кўринади (расценка — очиқлари, каталог — сайтда очиқ нашр, шаблон — чоп этилганлари).
Хавфсизлик: фақат GET, IP бўйича сўров чеклови (базани кўчириб олишга қарши)."""
import logging

from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.shortcuts import render
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from accounts.throttle import client_ip

log = logging.getLogger(__name__)
PER = 6  # ҳар бўлимдан нечта
RATE_WINDOW, RATE_ANON, RATE_USER = 600, 60, 300
EXAMPLES = ["Стяжка", "Цемент", "Кабель ВВГ", "Яширин ишлар", "Ф-2", "Кладка кирпич"]  # i18n: ok — қидирув мисоллари


def _limited(request) -> bool:
    key = f"qidiruv:rate:{client_ip(request) or '?'}"
    n = cache.get(key, 0) + 1
    cache.set(key, n, RATE_WINDOW)
    return n > (RATE_USER if request.user.is_authenticated else RATE_ANON)


def search_rassenka(user, q):
    from rassenka import browse as B
    res = B.search(user, q=q, limit=PER)
    return {"items": res["items"], "total": res["total"]}


def search_katalog(q):
    from katalog import browse as KB
    from .views_katalog import _relevance, public_editions
    from katalog import services as K
    eds = public_editions()
    if not eds:
        return {"items": [], "total": 0, "ed": None}
    words = [w for w in K.search_text(q).split() if w][:8]
    res = KB.browse(eds[0], q=q, eds=eds)
    items = sorted(res["items"], key=_relevance(words)) if words else res["items"]
    return {"items": items[:PER], "total": len(items), "ed": eds[0]}


def search_shablon(q):
    from .views_shablon import decorate, published
    words = [w.casefold() for w in q.split()[:6]]
    rows = [s for s in published().select_related("category").order_by("-downloads", "title")
            if all(w in f"{s.title} {s.description}".casefold() for w in words)]
    decorate(rows[:PER])
    return {"items": rows[:PER], "total": len(rows)}


@login_not_required
@require_safe
def qidiruv(request):
    q = " ".join(request.GET.get("q", "").split())[:100]
    ctx = {"q": q, "examples": EXAMPLES, "blocked": False, "groups": [],
           "description": _("Қурилиш маълумотлари бир жойда: расценкалар, материаллар нархлари каталоги ва ҳужжат "
                            "шаблонлари бўйича бепул қидирув.")}
    status = 200
    if q and _limited(request):
        ctx["blocked"], status = True, 429
    elif q:
        enc = urlencode({"q": q})
        parts = [("rassenka", lambda: search_rassenka(request.user, q)), ("katalog", lambda: search_katalog(q)),
                 ("shablon", lambda: search_shablon(q))]
        out = {}
        for key, fn in parts:
            try:  # бир база бузилса ҳам қолганлари чиқади
                out[key] = fn()
            except Exception:  # noqa: BLE001
                log.exception("qidiruv: %s", key)
                out[key] = {"items": [], "total": 0}
        ctx.update(r=out["rassenka"], k=out["katalog"], s=out["shablon"], enc=enc,
                   total=sum(v["total"] for v in out.values()))
    resp = render(request, "jobs/qidiruv.html", ctx, status=status)
    if q:
        resp["X-Robots-Tag"] = "noindex"  # қидирув натижалари индексланмайди — фақат базаларнинг ўз саҳифалари
    return resp
