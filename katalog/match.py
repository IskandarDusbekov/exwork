"""Смета ↔ каталог: ҳар материал қаторининг нархи заводлар нархи билан (2-босқич).

Фақат далил: ҳар қатор учун қайси каталог маҳсулоти, қайси завод, қайси сана ва нега мос деб топилгани
кўрсатилади. Мослик уч хил:

* **ном** — номи + бирлиги каталогдагидек (``name_unit_key``);
* **аниқ** — тури ва ҳамма ўқилган параметрлари бир хил (``params.compare`` → exact);
* **қисман** — асосийлари бир хил, лекин бир томонда баъзи белги ёзилмаган (масалан SDR) — алоҳида
  ҳисобланади, жамига аралаштирилмайди.

Нархлар: смета нархи НДС'сиз (НДС сводкада) — каталогнинг ҳам НДС'сиз нархи; бирлик сметаникига ўгирилади
(1 км → 1 м). Бирлиги ўгирилмайдиган таклиф (шт ↔ м) олинмайди.
"""
import re
import statistics
from collections import defaultdict

from core.normalize import name_unit_key
from resbase.regions import REGION_LABELS

from . import params as P
from .models import Edition, Product
from .services import DUP_WARN, live_offers

MATERIAL_KINDS = ("other", "equipment", "cable")
QUALITY = {"name": "номи бир хил", "exact": "параметрлари бир хил", "partial": "қисман (баъзи белги номаълум)"}


def material_rows(job) -> list:
    out = []
    for r in (job.result or {}).get("rows", []):
        g, q = r.get("g"), r.get("qty_total")
        if r.get("kind") not in MATERIAL_KINDS or r.get("is_heading") or r.get("cleared") or not r.get("unit"):
            continue
        if not isinstance(g, (int, float)) or isinstance(g, bool) or g <= 0:
            continue
        q = q if isinstance(q, (int, float)) and not isinstance(q, bool) else None
        out.append({"row": r.get("row"), "name": str(r.get("name") or ""), "unit": str(r.get("unit")), "price": float(g),
                    "qty": q, "amount": float(r["h"]) if isinstance(r.get("h"), (int, float)) else (g * q if q else None)})
    return out


def latest_edition():
    return (Edition.objects.filter(status__in=(Edition.Status.READY, Edition.Status.REVIEW))
            .order_by("-year", "-quarter", "-created").first())


def _stats(vals):
    vals = sorted(vals)
    if not vals:
        return None
    return {"n": len(vals), "low": vals[0], "mid": statistics.median(vals), "high": vals[-1]}


def compare_job(job, *, region="", edition=None) -> dict:
    region = region or (job.base_period or {}).get("region", "") or ""
    return compare_rows(material_rows(job), region=region, edition=edition)


def best_matches(rows, *, region, edition) -> list:
    """``rows``: [{name, unit, …}] → ҳар бирига (имзо, энг яхши мослик ёки None) — шу вилоят, шу нашр.
    Мослик: {"quality", "used": [{offer, product, price (сметадаги бирликда, НДС'сиз), why}], "unknown"}
    ёки бошқа вилоятдагина бўлса {"quality", "used": [], "elsewhere"}."""
    sigs = [P.signature(r["name"]) for r in rows]
    nkeys = {name_unit_key(r["name"], r["unit"]) for r in rows}
    skeys = {s["key"] for s in sigs if s}
    prods = {}
    for part in _chunks(nkeys):
        prods.update({p.pk: p for p in Product.objects.filter(key__in=part)})
    for part in _chunks(skeys):
        prods.update({p.pk: p for p in Product.objects.filter(sig_key__in=part)})
    by_key = {p.key: p for p in prods.values()}
    by_sig = defaultdict(list)
    for p in prods.values():
        if p.sig_key:
            by_sig[p.sig_key].append(p)
    offers = defaultdict(list)  # product_id → offers (шу вилоят, шу нашр)
    elsewhere = defaultdict(set)  # product_id → бошқа вилоятлар
    if edition is not None and prods:
        qs = live_offers().filter(edition=edition, product_id__in=list(prods), currency="UZS").select_related("firm", "sheet")
        for o in qs:
            if o.net is None or (o.dup and not o.warn.startswith(DUP_WARN)):
                continue
            if o.region == region:
                offers[o.product_id].append(o)
            else:
                elsewhere[o.product_id].add(o.region)
    found = []
    for r, sg in zip(rows, sigs):
        cands = []  # (сифат, маҳсулот, номаълум белгилар)
        p = by_key.get(name_unit_key(r["name"], r["unit"]))
        if p is not None:
            # «Заглушка д. 110 мм» — номи бир хил, лекин материали ёзилмаган: қисман (жамга кирмайди)
            vague = not sg and len(re.findall(r"[а-яёa-z]{3,}", r["name"].lower())) < 3
            cands.append(("partial", p, ["номи жуда умумий (материали ёзилмаган)"]) if vague else ("name", p, []))
        if sg:
            for cp in by_sig.get(sg["key"], []):
                if p is not None and cp.pk == p.pk:
                    continue
                q, why = P.compare(sg, cp.sig or {"key": cp.sig_key, "attrs": {}})
                if q:
                    cands.append((q, cp, why))
        best = None
        for rank in ("name", "exact", "partial"):
            got = [(cp, why) for q, cp, why in cands if q == rank]
            if not got:
                continue
            used, other = [], set()
            for cp, why in got:
                mass = (sg or {}).get("mass") or (cp.sig or {}).get("mass")
                kit = bool((sg or {}).get("kit"))
                for o in offers.get(cp.pk, []):
                    price = P.convert(o.net, cp.unit, r["unit"], mass=mass, kit=kit)
                    if price is not None:
                        used.append({"offer": o, "product": cp, "price": price, "why": why})
                if P.convert(1, cp.unit, r["unit"], mass=mass, kit=kit) is not None:
                    other |= elsewhere.get(cp.pk, set())
            if used:
                best = {"quality": rank, "used": sorted(used, key=lambda u: u["price"]),
                        "unknown": sorted({w for u in used for w in u["why"]})}
                break
            if best is None and other:
                best = {"quality": rank, "used": [], "elsewhere": sorted(REGION_LABELS.get(x, x) for x in other)}
        found.append((sg, best))
    return found


def compare_rows(rows, *, region, edition=None) -> dict:
    """``rows``: [{row, name, unit, price, qty, amount}] — нарх НДС'сиз; ҳар бири шу вилоят заводлари нархи билан."""
    edition = edition or latest_edition()
    found = best_matches(rows, region=region, edition=edition)
    sigs = [sg for sg, _b in found]
    out, totals = [], defaultdict(lambda: {"rows": 0, "smeta": 0.0, "catalog": 0.0})
    for r, (sg, best) in zip(rows, found):
        item = {**r, "sig": sg, "match": best}
        if best and best.get("used"):
            st = _stats([u["price"] for u in best["used"]])
            item["stat"] = st
            item["firms"] = len({u["offer"].firm_id for u in best["used"]})
            item["diff"] = r["price"] / st["mid"] - 1
            item["pos"] = "low" if r["price"] < st["low"] else "high" if r["price"] > st["high"] else "in"
            if r["qty"]:
                item["gap"] = (r["price"] - st["mid"]) * r["qty"]
                t = totals[best["quality"]]
                t["rows"] += 1
                t["smeta"] += r["price"] * r["qty"]
                t["catalog"] += st["mid"] * r["qty"]
        out.append(item)
    mat_sum = sum(r["price"] * r["qty"] for r in rows if r["qty"])
    sure = [totals[k] for k in ("name", "exact")]
    summary = {"rows": len(rows), "with_sig": sum(1 for s in sigs if s), "material_sum": mat_sum,
               "matched": sum(1 for i in out if i.get("stat")), "sure_rows": sum(t["rows"] for t in sure),
               "sure_smeta": sum(t["smeta"] for t in sure), "sure_catalog": sum(t["catalog"] for t in sure),
               "partial": dict(totals["partial"]), "by_quality": {k: dict(v) for k, v in totals.items()},
               "elsewhere": sum(1 for i in out if i["match"] and not i["match"].get("used"))}
    summary["sure_gap"] = summary["sure_smeta"] - summary["sure_catalog"]
    summary["coverage"] = summary["sure_smeta"] / mat_sum if mat_sum else 0
    return {"region": region, "region_label": REGION_LABELS.get(region, ""), "edition": edition, "rows": out,
            "summary": summary}


def _chunks(seq, n=500):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]
