"""«Нархлар» кўриниши (нарх базасидаги каби): маҳсулотлар рўйхати — ҳар бирида қайси нашр, қайси вилоят, қайси ой
нархи, неча завод ва паст / медиана / юқори. Ҳеч нарса ўртачаланиб сақланмайди — ҳар сафар таклифлардан ҳисобланади.

Нарх — НДС'сиз, листдаги охирги тўлдирилган ой (``Offer.net`` / ``Offer.date``), ``services.summarize`` қоидаси билан:
нархи бир хил такрор қатор ҳисобга кирмайди. Вилоят танланмаса — маҳсулот энг кўп таклиф берилган вилояти (сўм
листлари олдин) кўрсатилади, бошқа вилоятлар сони қаторда ёзилади.
"""
import statistics
from collections import Counter, defaultdict

from resbase.regions import REGION_LABELS

from . import reader as R
from . import services as K
from .models import Edition, Offer, Product

# маҳсулот тури (params.signature «kind») → бўлим
KINDS = [
    ("cable", "Кабель ва сим", ("cable",)),
    ("pipe", "Труба ва фитинг", ("pipe", "fit")),
    ("model", "Ускуна", ("model",)),
    ("mark", "Маркали буюм (ЖБИ ва б.)", ("mark",)),
    ("metal", "Металл ва профил", ("prof", "gkl", "sheet", "rebar")),
    ("beton", "Бетон ва қоришма", ("beton", "rast")),
    ("other", "Бошқа", ("",)),
]
KIND_OF = {k: key for key, _, ks in KINDS for k in ks}
KIND_LABELS = {k: label for k, label, _ in KINDS}

SORTS = [("", "Номи бўйича"), ("cheap", "Арзонидан"), ("dear", "Қимматидан"), ("firms", "Заводи кўпидан"),
         ("spread", "Фарқи каттасидан"), ("up", "Кўп қимматлаганидан"), ("down", "Кўп арзонлаганидан")]
FLAGS = [("multi", "Бир неча завод"), ("single", "Битта завод"), ("spread", "Заводлар фарқи 30% дан катта"),
         ("changed", "Олдинги нашрдан ўзгарган"), ("new", "Олдинги нашрда йўқ"), ("warn", "Огоҳлантириши бор")]


def editions() -> list:
    """Ўқилган нашрлар — янгиси олдин."""
    return list(Edition.objects.filter(status__in=(Edition.Status.READY, Edition.Status.REVIEW))
                .order_by("-year", "-quarter", "-created"))


def previous(ed, eds):
    """Шу нашрдан олдинги чорак (давр маълум бўлса)."""
    if not (ed and ed.year and ed.quarter):
        return None
    older = [e for e in eds if e.year and e.quarter and (e.year, e.quarter) < (ed.year, ed.quarter)]
    return max(older, key=lambda e: (e.year, e.quarter), default=None)


def _stat(rows) -> dict:
    """``services.summarize``нинг ўзи, лекин ``values()`` қаторлари учун (минглаб таклиф — модел объектисиз)."""
    use = [r for r in rows if r["net"] is not None and not (r["dup"] and not r["warn"].startswith(K.DUP_WARN))]
    nets = [r["net"] for r in use]
    return {"n": len(use), "firms": len({r["firm_id"] for r in use}), "low": min(nets) if nets else None,
            "mid": statistics.median(nets) if nets else None, "high": max(nets) if nets else None,
            "spread": (max(nets) / min(nets) - 1) if len(nets) > 1 and min(nets) else None,
            "calc": any(r["calc"] for r in use), "warn": any(r["warn"] for r in use),
            "date": max((r["date"] for r in use if r["date"]), default=None),
            "dates": sorted({r["date"] for r in use if r["date"]})}


FIELDS = ("product_id", "region", "currency", "net", "dup", "warn", "firm_id", "calc", "date", "group", "sheet_id",
          "row")
_CACHE = {}  # нашр → (из, {маҳсулот: {(вилоят, валюта): статистика}}, маҳсулот маълумоти) — жараён ичида


def _sig(ed) -> tuple:
    """Нашр ўзгарганини билиш: лист вилояти/четлатиш, ҳисобдан чиқарилган нархлар, нашр санаси."""
    sheets = tuple(ed.sheets.order_by("pk").values_list("pk", "region", "skip"))
    off = tuple(Offer.objects.filter(edition=ed, off=True).values_list("pk", flat=True))
    return (ed.updated, ed.status, sheets, off)


def _base(ed):
    """Бир нашрнинг ҳамма маҳсулоти: (вилоят, валюта) бўйича статистика. Кешланади (нашр ўзгармагунча)."""
    sig = _sig(ed)
    hit = _CACHE.get(ed.pk)
    if hit and hit[0] == sig:
        return hit[1], hit[2]
    rows = defaultdict(lambda: defaultdict(list))
    for r in K.live_offers().filter(edition=ed).values(*FIELDS).iterator(chunk_size=5000):
        rows[r["product_id"]][(r["region"], r["currency"])].append(r)
    stats = {}
    for pid, keys in rows.items():
        d = {}
        for k, rs in keys.items():
            st = _stat(rs)
            groups = Counter(r["group"] for r in rs if r["group"])
            first = min(rs, key=lambda r: r["row"])
            st.update(n_rows=len(rs), group=groups.most_common(1)[0][0] if groups else "",
                      src=(first["sheet_id"], first["row"]))
            d[k] = st
        stats[pid] = d
    meta = {}
    for pid, name, unit, search, psig in Product.objects.values_list("pk", "name", "unit", "search", "sig").iterator(
            chunk_size=5000):
        if pid not in stats:
            continue
        psig = psig or {}
        meta[pid] = {"name": name, "unit": unit, "search": search, "sig": psig.get("label", ""),
                     "kind": KIND_OF.get(psig.get("kind", ""), "other"), "lname": name.lower().lstrip("\"«»' -.,(")}
    if len(_CACHE) > 6:
        _CACHE.clear()
    _CACHE[ed.pk] = (sig, stats, meta)
    return stats, meta


def browse(ed, *, q="", region="", currency="", kind="", flag="", sort="", eds=None, match=None) -> dict:
    """Маҳсулотлар (бир нашр бўйича): ``{"items", "kind_n", "region_n", "cur_n", "flag_n", "prev"}``.

    ``items`` — ҳар маҳсулот учун битта қатор: кўрсатилган вилоят/валюта статистикаси, бошқа вилоятлар сони, олдинги
    нашрдаги медиана ва ўзгариш. Ҳисоблагичлар — шу қидирув бўйича (чап фильтрда).

    ``match(search) -> бал | None`` — ўз қидирув қоидаси (``narxbaza.qidiruv``): ``q`` ўрнига; натижа балл бўйича."""
    eds = eds if eds is not None else editions()
    out = {"items": [], "kind_n": Counter(), "region_n": Counter(), "cur_n": Counter(), "flag_n": {}, "prev": None}
    if ed is None:
        return out
    stats, meta = _base(ed)
    prev = previous(ed, eds)
    pstats = _base(prev)[0] if prev else None
    out["prev"] = prev
    words = [w for w in K.search_text(q).split() if w][:8]
    items = []
    for pid, keys in stats.items():
        m = meta.get(pid)
        if m is None:
            continue
        sc = match(m["search"]) if match else 0
        if sc is None or (not match and words and not all(w in m["search"] for w in words)):
            continue
        # чап фильтр: вилоят — шу тур ва валюта ичида; валюта — шу тур ва вилоят ичида
        if not kind or m["kind"] == kind:
            for reg in {reg for reg, cur in keys if not currency or cur == currency}:
                out["region_n"][reg] += 1
            for cur in {cur for reg, cur in keys if not region or reg == region}:
                out["cur_n"][cur] += 1
        cand = [k for k in keys if (not region or k[0] == region) and (not currency or k[1] == currency)]
        if not cand:
            continue
        out["kind_n"][m["kind"]] += 1
        if kind and m["kind"] != kind:
            continue
        # кўрсатиладиган вилоят: танланган ёки энг кўп таклифлиси (сўм олдин)
        key = max(cand, key=lambda k: (k[1] == "UZS", keys[k]["n_rows"], k[0]))
        st = keys[key]
        it = {"pk": pid, "name": m["name"], "unit": m["unit"], "sig": m["sig"], "kind": m["kind"], "lname": m["lname"],
              "region": key[0], "region_label": REGION_LABELS.get(key[0], key[0]), "currency": key[1], "st": st,
              "n_regions": len({reg for reg, _ in keys}), "other_cur": len({cur for _, cur in keys}) > 1,
              "base": R.per_base(st["mid"], m["unit"]), "prev": None, "growth": None, "prev_known": prev is not None,
              "score": sc}
        ps = (pstats.get(pid) or {}).get(key) if pstats is not None else None
        if ps and ps["mid"]:
            it["prev"] = ps
            if st["mid"] is not None:
                it["growth"] = st["mid"] / ps["mid"] - 1
        items.append(it)
    out["flag_n"] = {k: sum(1 for i in items if _flag(i, k)) for k, _ in FLAGS}
    if flag:
        items = [i for i in items if _flag(i, flag)]
    big = float("inf")
    keyf = {
        "": lambda i: i["lname"],
        "cheap": lambda i: (i["st"]["mid"] if i["st"]["mid"] is not None else big),
        "dear": lambda i: -(i["st"]["mid"] or 0),
        "firms": lambda i: (-i["st"]["firms"], i["lname"]),
        "spread": lambda i: -(i["st"]["spread"] or 0),
        "up": lambda i: -(i["growth"] if i["growth"] is not None else -big),
        "down": lambda i: (i["growth"] if i["growth"] is not None else big),
    }[sort if sort in dict(SORTS) else ""]
    if match and not sort:
        keyf = lambda i: (-i["score"], -i["st"]["firms"], i["lname"])  # noqa: E731
    items.sort(key=keyf)
    out["items"] = items
    return out


def _flag(i, k) -> bool:
    st = i["st"]
    return {"multi": st["firms"] > 1, "single": st["firms"] <= 1, "spread": (st["spread"] or 0) > 0.3,
            "changed": i["growth"] is not None and abs(i["growth"]) >= 0.005,
            "new": i["prev"] is None and i["prev_known"], "warn": st["warn"]}[k]


def passport(product, *, region="") -> dict:
    """Маҳсулот паспорти: ҳар нашр → ҳар вилоят (валюта) → ҳар завод, ойлар бўйича нархлари ва манбаси."""
    qs = (K.live_offers().filter(product=product).select_related("firm", "edition", "sheet")
          .order_by("-edition__year", "-edition__quarter", "-edition__created", "region", "currency", "net"))
    eds, regions = {}, Counter()
    for o in qs:
        regions[o.region] += 1
        if region and o.region != region:
            continue
        e = eds.setdefault(o.edition_id, {"edition": o.edition, "groups": {}})
        e["groups"].setdefault((o.region, o.currency), []).append(o)
    out = []
    for e in eds.values():
        groups = []
        for (reg, cur), offers in e["groups"].items():
            dates = sorted({p[0] for o in offers for p in (o.prices or []) if p and p[0]})
            for o in offers:
                by_date = {p[0]: p for p in (o.prices or []) if p}
                o.cols = [by_date.get(d) for d in dates]
            st = K.summarize(offers)
            groups.append({"region": reg, "region_label": REGION_LABELS.get(reg, reg), "currency": cur,
                           "offers": offers, "stat": st, "dates": dates, "base": R.per_base(st["mid"], product.unit)})
        groups.sort(key=lambda g: (g["currency"] != "UZS", -len(g["offers"]), g["region_label"]))
        out.append({"edition": e["edition"], "groups": groups})
    # бир вилоятнинг нашрлар бўйича ўзгариши (медиана) — паспорт тепасида
    trend = defaultdict(list)
    for e in out:
        for g in e["groups"]:
            trend[(g["region"], g["currency"])].append((e["edition"], g["stat"]["mid"]))
    return {"editions": out, "regions": sorted(regions.items(), key=lambda x: -x[1]),
            "trend": [{"region": k[0], "currency": k[1], "seq": v[::-1],
                       "chg": (v[0][1] / v[-1][1] - 1) if v[0][1] and v[-1][1] else None}
                      for k, v in trend.items() if len(v) > 1]}

