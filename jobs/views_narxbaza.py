"""Сайтдаги «Нарх базаси» (/narx-baza/): нарх базаси ва завод каталогидан битта жонли қидирув.

Ким кўради: панел → «Созламалар» → «Нарх базаси (сайт)» (``narxbaza_page``):
* «Ўчиқ» — ҳеч ким (админ ҳам);
* «Рухсат берилганлар» (сукут) — админлар ва панелда «Нарх базасига рухсат» берилган фойдаланувчилар
  (``GROUP`` гуруҳи, фойдаланувчи саҳифасидаги тугма);
* «Ҳамма кирганлар».
Рухсати йўққа саҳифа йўқдек (404) ва менюда кўринмайди. Нарх базаси сметалардан йиғилган ёпиқ маълумот — шунинг
учун очиқ сайтдаги «Нархлар каталоги»дан алоҳида.

Қидирув қоидаси — ``narxbaza.qidiruv`` (лотин/кирилл, сўз охири, синонимлар, мослик бўйича тартиб).
Манба: ``src`` = "" (иккаласи), "narx" ёки "zavod"; вилоят — ``region``; ``year`` — нарх базаси йили (сукут — ҳар
ресурснинг охирги йили); ``ed`` — завод каталоги чораги (сукут — энг янгиси). Ким нимани қидиргани —
``panel.narxquery`` (панел → «Нарх базаси» → «Қидирувлар»). ``part=1`` — фақат натижалар (жонли қидирув).
"""
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST, require_safe

from accounts.throttle import client_ip
from katalog import browse as B
from narxbaza import qidiruv as Q
from panel import narxquery as NQ
from resbase.regions import REGION_LABELS, REGIONS

GROUP = "Нарх базаси (сайт)"
SOURCES = [("", "Иккаласи"), ("narx", "Нарх базаси"), ("zavod", "Завод нархлари")]
LIMIT_BOTH, LIMIT_ONE = 12, 40  # битта манбада нечта қатор кўрсатилади
RATE_WINDOW, RATE_MAX = 600, 400  # 10 дақиқада нечта қидирув (базани кўчириб олишга қарши)
EXAMPLES = ["Цемент", "Кабель ВВГнг 3х2,5", "Арматура А500С 12", "Ғишт", "Щебень", "Труба ПЭ 110"]


def allowed(user) -> bool:
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    from panel import conf as C
    who = C.get("narxbaza_page")
    if who == "off":
        return False
    if who == "members" or user.is_staff:
        return True
    return user.groups.filter(name=GROUP).exists()


def _limited(request) -> bool:
    key = f"narxbaza:rate:{request.user.pk}:{client_ip(request) or '?'}"
    n = cache.get(key, 0) + 1
    cache.set(key, n, RATE_WINDOW)
    return n > RATE_MAX


def _ed_label(ed) -> str:
    return f"{ed.year} йил, {ed.quarter}-чорак" if ed.year and ed.quarter else str(ed.year or ed.title)


@require_safe
def narxbaza_page(request):
    if not allowed(request.user):
        raise Http404
    g = request.GET
    text = " ".join(g.get("q", "").split())[:120]
    src = g.get("src", "") if g.get("src", "") in dict(SOURCES) else ""
    region = g.get("region", "") if g.get("region", "") in REGION_LABELS else ""
    years, eds = Q.narx_years(), B.editions()
    year = next((y for y in years if str(y) == g.get("year", "")), None)
    ed = next((e for e in eds if str(e.pk) == g.get("ed", "")), None)
    part = g.get("part") == "1"
    q = Q.parse(text)
    limit = LIMIT_ONE if src else LIMIT_BOTH
    ctx = {"nav": "narxbaza", "q": text, "src": src, "region": region, "region_label": REGION_LABELS.get(region, ""),
           "sources": SOURCES, "regions": REGIONS, "examples": EXAMPLES, "searched": bool(q), "blocked": False, "years": years, "year": year,
           "eds": [(e.pk, _ed_label(e)) for e in eds], "ed": ed or (eds[0] if eds else None), "seen": "",
           "narx": None, "zavod": None, "limit": limit}
    status = 200
    if q and _limited(request):
        ctx["blocked"], status = True, 429
    elif q:
        if src in ("", "narx"):
            ctx["narx"] = Q.narx(q, region=region, year=year, limit=limit)
        if src in ("", "zavod"):
            ctx["zavod"] = z = Q.zavod(q, region=region, ed=ed, limit=limit)
            ctx["zavod_sub"] = " · ".join(["«Каталог цен РУз»"] + ([_ed_label(z["ed"])] if z["ed"] else [])
                                          + ["НДС'сиз"])
        ctx["seen"] = NQ.token(request.user, text=text, src=src, region=region,
                               year=year if src != "zavod" else None,
                               edition=_ed_label(ed)[:60] if ed and src != "narx" else "",
                               n_narx=ctx["narx"] and ctx["narx"]["total"],
                               n_zavod=ctx["zavod"] and ctx["zavod"]["total"])
    resp = render(request, "jobs/_narxbaza_results.html" if part else "jobs/narxbaza.html", ctx, status=status)
    resp["X-Robots-Tag"] = "noindex"
    return resp


@require_POST
def narxbaza_seen(request):
    """Одам натижага қараб қолди (ёки нархни нусхалади) — қидирувни панел учун ёзиб қўямиз."""
    if not allowed(request.user):
        raise Http404
    NQ.save(request.user, request.POST.get("t", "")[:2000])
    return HttpResponse(status=204)
