"""Сайтдаги очиқ «Нархлар каталоги» (/katalog/): завод нархлари каталогидан (``katalog`` app) қидирув.

Ким кўради: ҳамма (кирмаган ҳам). Нима кўринади: фақат панелда «Сайтда очиқ» белгиланган ўқилган нашрлар; ҳар
маҳсулотда — вилоят, чорак, нарх санаси, паст / ўрта / юқори (НДС'сиз) ва заводлар. Файлни юклаб олиш йўқ.

Хавфсизлик: фақат GET; ички маълумот (ким юклади, файл йўли, огоҳлантириш/такрор белгилари) чиқмайди; битта
сўровда чекланган натижа; IP бўйича сўров чеклови (базани бутунлай кўчириб олишга қарши).
"""
from collections import defaultdict

from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_safe

from accounts.throttle import client_ip
from web.framing import telegram_frame
from katalog import browse as B
from katalog import services as K
from katalog import sitestats as S
from katalog.models import Edition
from resbase.regions import REGION_LABELS, REGIONS

LIMIT_ANON, LIMIT_USER = 20, 50          # битта сўровда кўрсатиладиган маҳсулот
RATE_WINDOW = 600                        # сония
RATE_ANON, RATE_USER = 60, 300           # шу ойнада нечта қидирув
DEFAULT_REGION = "toshkent_sh"             # биринчи кирганда кўрсатиладиган вилоят
FEATURED_PER, FEATURED_MAX = 3, 24       # бош ҳолатда: ҳар мисолдан нечтадан, жами нечта
PUBLIC_SORTS = [("", _l("Номи бўйича")), ("cheap", _l("Арзонидан")), ("dear", _l("Қимматидан")),
                ("firms", _l("Заводи кўпидан")), ("up", _l("Кўп қимматлаганидан")), ("down", _l("Кўп арзонлаганидан"))]
EXAMPLES = ["Цемент", "ВВГнг 3х2,5", "Арматура А500С", "Плиты 1ПК", "Щебень", "Профнастил", "Гипсокартон"]  # i18n: ok — каталогдаги номлар (рус)


def public_editions() -> list:
    return list(Edition.objects.filter(public=True, status__in=(Edition.Status.READY, Edition.Status.REVIEW))
                .exclude(year=None).exclude(quarter=None).order_by("-year", "-quarter", "-created"))


def _limited(request) -> bool:
    """Битта IP'дан ойна ичида рухсатдан кўп қидирув бўлса — True (саҳифа очилади, натижа берилмайди)."""
    ip = client_ip(request) or "?"
    key = f"katalog:rate:{ip}"
    n = cache.get(key, 0) + 1
    cache.set(key, n, RATE_WINDOW)
    return n > (RATE_USER if request.user.is_authenticated else RATE_ANON)


def _relevance(words):
    """Номи биринчи сўз билан бошланадиганлар олдин, кейин сўз қанча олдинда ва ном қанча қисқа."""
    w0 = words[0] if words else ""

    def key(i):
        name = K.search_text(i["name"])
        pos = name.find(w0) if w0 else 0
        return (pos != 0, not name.startswith(w0 + " ") and name != w0, pos if pos >= 0 else 999, len(name))
    return key


def _firms(ed, items) -> dict:
    """Кўрсатилган маҳсулотлар учун ҳар заводнинг нархи: (маҳсулот, вилоят, валюта) → қаторлар."""
    want = {(i["pk"], i["region"], i["currency"]) for i in items}
    out = defaultdict(list)
    if not want:
        return out
    qs = (K.live_offers().filter(edition=ed, product_id__in=[i["pk"] for i in items])
          .select_related("firm").order_by("net"))
    seen = set()
    for o in qs:
        k = (o.product_id, o.region, o.currency)
        if k not in want or o.net is None:
            continue
        # шу заводнинг шу нархли такрор қатори — бир марта
        sig = (k, o.firm_id, o.net)
        if sig in seen:
            continue
        seen.add(sig)
        by_date = {p[0]: p for p in (o.prices or []) if p}
        out[k].append({"firm": o.firm.name if o.firm else "—", "nds": o.nds, "net": o.net, "gross": o.gross,
                       "date": o.date, "calc": o.calc, "prices": by_date})
    return out


def _kpi(ed) -> dict:
    """Нашрда нечта маҳсулот, завод, вилоят — бош ҳолатда кўрсатиш учун (кешда, нашр ўзгармагунча)."""
    key = f"katalog:kpi2:{ed.pk}:{ed.updated.timestamp()}"
    hit = cache.get(key)
    if hit is None:
        live = K.live_offers().filter(edition=ed)
        hit = {"products": live.values("product_id").distinct().count(), "offers": live.count(),
               "firms": live.exclude(firm=None).values("firm_id").distinct().count(),
               "regions": live.values("region").distinct().count()}
        cache.set(key, hit, 3600)
    return hit


def featured(ed, region, eds, *, limit=FEATURED_MAX, per=FEATURED_PER) -> tuple:
    """Қидирувсиз ҳолат учун: шу вилоятда кўп сўраладиган маҳсулотлар (ҳар мисолдан энг кўп заводлилари), (items, prev)."""
    res = B.browse(ed, region=region, sort="firms", eds=eds)
    rows = [(i, K.search_text(i["name"])) for i in res["items"]]
    picked, seen = [], set()
    for x in EXAMPLES:
        ws = K.search_text(x).split()
        n = 0
        # номи шу сўз билан бошланадиганлар олдин (масалан, «Цемент…», «Наливной пол (цементный)» эмас)
        for i, text in sorted(rows, key=lambda r: (not (r[1] + " ").startswith(ws[0] + " "), not r[1].startswith(ws[0]))):
            if n >= per:
                break
            if i["pk"] not in seen and all(w in text for w in ws):
                picked.append(i)
                seen.add(i["pk"])
                n += 1
    for i, _t in rows:
        if len(picked) >= limit:
            break
        if i["pk"] not in seen:
            picked.append(i)
            seen.add(i["pk"])
    return picked[:limit], res["prev"]


def teaser(n=6) -> dict | None:
    """Бош саҳифа учун: энг янги очиқ нашр ва Тошкент шаҳридаги бир нечта нарх."""
    eds = public_editions()
    if not eds:
        return None
    items, _prev = featured(eds[0], DEFAULT_REGION, eds, limit=n, per=1)
    return {"ed": eds[0], "items": items, "region_label": REGION_LABELS[DEFAULT_REGION]}


def _enrich(ed, items):
    """Ҳар маҳсулотга заводлар ва ойлар бўйича нархлар (очиладиган қатор учун)."""
    firms = _firms(ed, items)
    for i in items:
        i["firms"] = firms.get((i["pk"], i["region"], i["currency"]), [])
        i["dates"] = sorted({d for f in i["firms"] for d in f["prices"]})
        for f in i["firms"]:
            f["cols"] = [f["prices"].get(d) for d in i["dates"]]


@login_not_required
@require_safe
@telegram_frame
def katalog_public(request):
    g = request.GET
    eds = public_editions()
    ed = next((e for e in eds if str(e.pk) == g.get("ed", "")), None) or (eds[0] if eds else None)
    q = " ".join(g.get("q", "").split())[:100]
    # биринчи кирганда — Тошкент шаҳри; «all» (ёки бошқа нотаниш қиймат) — ҳамма вилоятлар
    rg = g.get("region")
    region = DEFAULT_REGION if rg is None else (rg if rg in REGION_LABELS else "")
    nds = g.get("nds") == "1"            # нархлар НДС билан (асосийси — НДС'сиз: сметада НДС охирида қўшилади)
    part = g.get("part") == "1"          # жонли қидирув: фақат натижалар қисми
    kind = g.get("kind", "") if g.get("kind", "") in B.KIND_LABELS else ""
    sort = g.get("sort", "") if g.get("sort", "") in dict(PUBLIC_SORTS) else ""
    limit = LIMIT_USER if request.user.is_authenticated else LIMIT_ANON
    words = [w for w in K.search_text(q).split() if w][:8]
    browsing = bool(words or kind or sort)   # бош ҳолат эмас — чекловга ҳисобланади
    f = {"ed": ed.pk if ed and eds and ed.pk != eds[0].pk else "", "q": q, "region": region, "kind": kind,
         "sort": sort, "nds": nds}
    ctx = {"eds": eds, "ed": ed, "q": q, "region": region, "region_label": REGION_LABELS.get(region, ""), "nds": nds,
           "kind": kind, "kind_label": B.KIND_LABELS.get(kind, ""), "sort": sort, "f": f,
           "regions": REGIONS, "examples": EXAMPLES,
           "items": [], "total": 0, "limit": limit, "limit_user": LIMIT_USER, "blocked": False, "searched": bool(words),
           "browsing": browsing, "prev": None,
           "dates": sorted({d for s in (ed.sheets.all() if ed else []) for d in (s.dates or [])}),
           "description": _("Каталог цен РУз: қурилиш материаллари, кабель, ускуна нархлари — вилоят ва чорак "
                            "бўйича бепул қидирув. Ҳар заводнинг нархи, паст / ўрта / юқори.")}
    if ed is not None:
        ctx["kpi"] = _kpi(ed)
    status = 200
    prev = None
    res = None
    if ed is not None and browsing and _limited(request):
        ctx["blocked"], status = True, 429
    elif ed is not None:
        res = B.browse(ed, q=q, region=region, kind=kind, sort=sort, eds=eds)
        prev = res["prev"]
        if browsing:
            items = res["items"] if sort or not words else sorted(res["items"], key=_relevance(words))
            ctx["total"] = len(items)
            ctx["items"] = items[:limit]
        else:
            ctx["items"], prev = featured(ed, region, eds)
            ctx["total"] = len(ctx["items"])
    public_prev = prev if prev and prev.public else None
    if res is not None:
        _filters(ctx, f, res, eds, public_prev)
    if ctx["items"]:
        _enrich(ed, ctx["items"])
        ctx["prev"] = public_prev
        if ctx["prev"] is None:
            for i in ctx["items"]:
                i["growth"] = None
        if nds:
            _with_vat(ctx["items"])
    try:  # статистика (хотирада йиғилади, дақиқада бир марта базага) — саҳифани ҳеч қачон бузмайди
        if not part and ed is not None:
            S.page_view(request, region=region)
        if words and not ctx["blocked"] and ed is not None:
            S.searched(request, q, ctx["total"], live=part)
    except Exception:  # noqa: BLE001
        S.log.exception("katalog: статистика")  # i18n: ok — лог
    resp = render(request, "jobs/_katalog_results.html" if part else "jobs/katalog.html", ctx, status=status)
    if part:
        resp["X-Robots-Tag"] = "noindex"
    return resp


def _url(f, **change) -> str:
    """Фильтр ҳаволаси. Вилоят доим ёзилади: бўлмаса — биринчи кириш (Тошкент), «all» — ҳамма вилоятлар."""
    from django.utils.http import urlencode
    d = {**f, **change}
    out = {"q": d["q"], "region": d["region"] or "all", "kind": d["kind"], "sort": d["sort"],
           "nds": "1" if d["nds"] else "", "ed": d["ed"]}
    return "?" + urlencode({k: v for k, v in out.items() if v})


def _filters(ctx, f, res, eds, prev):
    """Тур плиткалари, вилоятлар (сони билан), чорак, саралаш, НДС — ҳаволалари билан."""
    ctx["all_n"] = sum(res["kind_n"].values())
    ctx["kind_all_url"] = _url(f, kind="")
    ctx["kinds"] = [{"k": k, "label": label, "n": res["kind_n"].get(k, 0), "url": _url(f, kind="" if f["kind"] == k else k)}
                    for k, label, _icon in B.KINDS]
    ctx["region_all_url"] = _url(f, region="")
    ctx["region_opts"] = [{"k": k, "label": label, "n": res["region_n"].get(k, 0), "url": _url(f, region=k)}
                          for k, label in REGIONS if res["region_n"].get(k)]
    ctx["ed_opts"] = [{"e": e, "url": _url(f, ed="" if e.pk == eds[0].pk else e.pk)} for e in eds]
    ctx["nds_urls"] = (_url(f, nds=False), _url(f, nds=True))
    ctx["sort_opts"] = [{"k": k, "label": (_("Мослиги бўйича") if f["q"] and not k else label), "url": _url(f, sort=k)}
                        for k, label in PUBLIC_SORTS if prev or k not in ("up", "down")]
    ctx["clear_url"] = _url({"ed": f["ed"], "q": "", "region": f["region"], "kind": "", "sort": "", "nds": f["nds"]})


def _with_vat(items):
    """Паст / ўрта / юқори — НДС билан (заводлар қаторларидан). ``st`` кешдаги луғат — нусхаси алмаштирилади."""
    def rnd(v):  # НДС'сиздан ҳисобланган нарх тийин билан чиқади — 100 сўмдан катта бўлса бутун сўмгача
        return v if v is None else (round(v) if abs(v) >= 100 else round(v, 2))
    for i in items:
        for f in i["firms"]:
            f["gross"] = rnd(f["gross"])
            f["cols"] = [None if c is None else [c[0], rnd(c[1])] + list(c[2:]) for c in f["cols"]]
        gs = [f["gross"] for f in i["firms"] if f["gross"] is not None]
        if gs:
            i["st"] = dict(i["st"], low=min(gs), mid=rnd(K._median(gs)), high=max(gs), n=len(gs))
        # ўзгариш фоизи НДС'сиз нархдан қолади — НДС ставкаси ўзгармаса, фоиз бир хил


@login_not_required
@csrf_exempt  # navigator.sendBeacon токенсиз; фақат ҳисоблагич, текширилади (katalog/sitestats.py)
@require_POST
def katalog_ping(request):
    try:
        S.ping(request)
    except Exception:  # noqa: BLE001
        S.log.exception("katalog: ping")
    return HttpResponse(status=204)
