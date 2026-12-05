"""Каталог → «Статистика»: вилоятлар бўйича харита ва «Тозалаш»даги кўриб чиқиш рўйхати.

Битта нашр (чорак) бўйича, одатда энг янгиси: чораклар аралашса нарх даражаси нотўғри чиқади.

* Нархлар / маҳсулотлар / заводлар — шу вилоят листларидаги ҳисобга кирадиган таклифлар.
* Нарх даражаси — бир маҳсулот камида 2 вилоятда бўлса: вилоятдаги медиана ÷ вилоятлар медианаси; вилоят
  кўрсаткичи — шу нисбатларнинг геометрик ўртачаси (нарх базасидаги каби; −5% — мамлакатдан 5% арзон).
* Четда — шу нашр, шу вилоят, шу маҳсулотда камида 3 та нарх бўлса, медианадан 3 баробардан кўп фарқ қилгани.
"""
import math
from collections import defaultdict
from statistics import median

from narxbaza.stats import DARK_TEXT, DIV_HI, DIV_LO, DIV_MID, DIV_STEPS, EMPTY, SEQ, SMALL, div_color, seq_color, short
from narxbaza.uzmap import CENTERS, HEIGHT, PATHS, WIDTH
from resbase.regions import REGIONS

from .models import Edition, Firm, Offer, Product
from .services import DUP_WARN, live_offers

METRICS = [("offers", "Нархлар", "шу вилоят листларидаги нархлар сони"),
           ("products", "Маҳсулотлар", "нархи бор маҳсулотлар сони"),
           ("firms", "Заводлар", "нарх берган заводлар сони"),
           ("index", "Нарх даражаси", "мамлакат бўйича медианага нисбатан: қиммат ёки арзон")]
OUTLIER = 3.0


def _qbins(values, n=5) -> list:
    """Квантил чегаралари: Тошкент ш. бошқалардан 30 баробар кўп — тенг оралиқда ҳамма вилоят бир хил рангда бўлади."""
    xs = sorted(v for v in values if v)
    if not xs:
        return []
    out = []
    for i in range(1, n):
        b = xs[min(len(xs) - 1, len(xs) * i // n)]
        if (not out or b > out[-1]) and b < xs[-1]:
            out.append(b)
    return out


def editions():
    return list(Edition.objects.filter(status__in=(Edition.Status.READY, Edition.Status.REVIEW))
                .order_by("-year", "-quarter", "-created"))


def _rows(edition):
    """(маҳсулот, вилоят, завод, НДС'сиз нарх, сана) — ҳисобга кирадиган сўм нархлари."""
    qs = live_offers().filter(edition=edition, currency="UZS", net__isnull=False)
    for pid, region, fid, net, date, dup, warn in qs.values_list("product_id", "region", "firm_id", "net", "date", "dup", "warn"):
        if dup and not warn.startswith(DUP_WARN):
            continue
        yield pid, region, fid, net, date


def overview(edition, metric="offers", region="") -> dict:
    cnt, prods, firms, last = defaultdict(int), defaultdict(set), defaultdict(set), {}
    per = defaultdict(list)  # (маҳсулот, вилоят) → нархлар
    if edition is not None:
        for pid, reg, fid, net, date in _rows(edition):
            cnt[reg] += 1
            prods[reg].add(pid)
            if fid:
                firms[reg].add(fid)
            if date and (reg not in last or date > last[reg]):
                last[reg] = date
            if net > 0:
                per[(pid, reg)].append(net)
    by_prod = defaultdict(list)
    for (pid, reg), vals in per.items():
        by_prod[pid].append((reg, median(vals)))
    ratios = defaultdict(list)  # вилоят → [(нисбат, маҳсулот, вилоят нархи, медиана)]
    for pid, vals in by_prod.items():
        if len(vals) < 2:
            continue
        med = median(v for _, v in vals)
        for reg, v in vals:
            ratios[reg].append((v / med, pid, v, med))
    index = {}
    for reg, rs in ratios.items():
        g = math.exp(sum(math.log(r) for r, *_ in rs) / len(rs))
        index[reg] = {"pct": round((g - 1) * 100, 1), "n": len(rs)}
    vals = {"offers": dict(cnt), "products": {r: len(s) for r, s in prods.items()},
            "firms": {r: len(s) for r, s in firms.items()}, "index": {r: d["pct"] for r, d in index.items()}}[metric]
    bins = _qbins(vals.values()) if metric != "index" else []
    regions = []
    for code, label in REGIONS:
        if code not in PATHS:
            continue
        v = vals.get(code)
        color = div_color(v) if metric == "index" else seq_color(v, bins)
        regions.append({"code": code, "label": label, "short": short(code, label), "path": PATHS[code],
                        "cx": CENTERS[code][0], "cy": CENTERS[code][1], "small": code in SMALL,
                        "offers": cnt.get(code, 0), "products": len(prods.get(code, ())), "firms": len(firms.get(code, ())),
                        "last": last.get(code), "index": index.get(code), "value": v, "color": color,
                        "ink": "#ffffff" if color in DARK_TEXT else "#0f172a", "on": code == region})
    rank = sorted([r for r in regions if r["value"] is not None and (metric == "index" or r["value"])], key=lambda r: -r["value"])
    if metric == "index":
        span = max((abs(r["value"]) for r in rank), default=0) or 1
        for r in rank:
            r["bar"] = round(abs(r["value"]) / span * 50, 1)
        s = DIV_STEPS
        legend = ([{"color": DIV_LO[0], "label": f"−{s[3]}%+"}]
                  + [{"color": DIV_LO[i], "label": f"−{s[3 - i]}…{s[4 - i]}"} for i in (1, 2, 3)]
                  + [{"color": DIV_MID, "label": f"±{s[0]}%"}]
                  + [{"color": DIV_HI[i], "label": f"+{s[i]}…{s[i + 1]}"} for i in (0, 1, 2)]
                  + [{"color": DIV_HI[3], "label": f"+{s[3]}%+"}])
    else:
        top = rank[0]["value"] if rank else 1
        for r in rank:
            r["bar"] = round(r["value"] / top * 100, 1)
        edges = [0] + bins
        legend = [{"color": SEQ[i], "label": (f"{edges[i] + 1}–{edges[i + 1]}" if i < len(bins) else f"> {edges[-1]}")}
                  for i in range(len(bins) + 1)] if bins else []
    return {"regions": regions, "rank": rank, "legend": legend, "width": WIDTH, "height": HEIGHT, "empty": EMPTY,
            "covered": sum(1 for r in regions if r["offers"]), "ratios": dict(ratios),
            "kpi": {"offers": sum(cnt.values()), "products": len(set().union(*prods.values())) if prods else 0,
                    "firms": len(set().union(*firms.values())) if firms else 0, "compared": sum(1 for v in by_prod.values() if len(v) >= 2)}}


def region_detail(edition, code, ratios) -> dict:
    """Танланган вилоят: энг кўп нарх берган заводлар, мамлакатдан энг қиммат ва энг арзон маҳсулотлари."""
    qs = live_offers().filter(edition=edition, region=code)
    by_firm = defaultdict(int)
    for fid in qs.values_list("firm_id", flat=True):
        by_firm[fid] += 1
    top = sorted(by_firm.items(), key=lambda x: -x[1])[:8]
    fn = {f.pk: f for f in Firm.objects.filter(pk__in=[f for f, _ in top if f])}
    mx = top[0][1] if top else 1
    rs = sorted(ratios.get(code, []))
    pick = rs[:5] + rs[-5:]
    names = {p.pk: p for p in Product.objects.filter(pk__in={p for _, p, *_ in pick})}

    def pack(lst):
        return [{"pct": round((r - 1) * 100), "p": names.get(p), "v": v, "med": med} for r, p, v, med in lst]
    return {"firms": [{"firm": fn.get(f), "n": n, "w": round(n / mx * 100, 1)} for f, n in top],
            "n": len(rs), "dear": pack([x for x in reversed(rs[-5:]) if x[0] > 1.02]),
            "cheap": pack([x for x in rs[:5] if x[0] < 0.98])}


# ===================== кўриб чиқиш («Тозалаш») =====================
REVIEW_KINDS = {"out": "Четда (медианадан 3× дан кўп фарқ)", "warn": "НДС ставкасига мос эмас",
                "dup": "Шу завод бир маҳсулотга икки хил нарх", "off": "Ҳисобдан чиқарилганлар"}


def outliers(edition=None) -> dict:
    """{offer_id: (медиана, нисбат)} — шу нашр, вилоят, маҳсулот, валютада камида 3 та нарх бўлса."""
    qs = Offer.objects.filter(edition__status__in=(Edition.Status.READY, Edition.Status.REVIEW), sheet__skip=False,
                              off=False, net__gt=0).exclude(region="")
    if edition is not None:
        qs = qs.filter(edition=edition)
    groups = defaultdict(list)
    for oid, ed, pid, reg, cur, net in qs.values_list("id", "edition_id", "product_id", "region", "currency", "net"):
        groups[(ed, pid, reg, cur)].append((oid, net))
    out = {}
    for vals in groups.values():
        if len(vals) < 3:
            continue
        med = median(v for _, v in vals)
        for oid, v in vals:
            r = v / med
            if r > OUTLIER or r < 1 / OUTLIER:
                out[oid] = (med, r)
    return out


def review_qs(kind, *, edition=None, region="", q=""):
    from .services import search_text
    base = Offer.objects.filter(edition__status__in=(Edition.Status.READY, Edition.Status.REVIEW))
    if edition is not None:
        base = base.filter(edition=edition)
    if region:
        base = base.filter(region=region)
    for w in search_text(q).split()[:8]:
        base = base.filter(product__search__contains=w)
    extra = {}
    if kind == "off":
        qs = base.filter(off=True)
    else:
        base = base.filter(off=False)
        if kind == "warn":
            qs = base.exclude(warn="").exclude(warn__startswith=DUP_WARN).filter(dup=False)
        elif kind == "dup":
            qs = base.filter(warn__startswith=DUP_WARN)
        else:
            extra = outliers(edition)
            qs = base.filter(pk__in=list(extra))
    return qs.select_related("product", "firm", "sheet", "edition").order_by("product__name", "region", "net"), extra


def review_counts(edition=None) -> dict:
    return {k: review_qs(k, edition=edition)[0].count() for k in REVIEW_KINDS}
