"""Нархлашда каталогдан таклиф (ҳозирча фақат админ учун).

Тартиб: смета нархлашда аввал RES, кейин «Нарх базаси» (танланган вилоят ва **йил**) — бу ўзгармайди. Шундан
кейин ҳам нархсиз қолган қаторларга шу вилоят заводларининг **шу йилги** каталог нашридан нарх таклиф қилинади:
энг янги чоракдан бошлаб, топилмаса олдинги чорак нашри. Бошқа йил ёки бошқа вилоят нархи олинмайди.

Фақат ишончли мослик — «номи бир хил» ёки «параметрлари бир хил» (қисман — йўқ). Нарх — шу мос
таклифлар медианаси (НДС'сиз, сметадаги бирликка ўгирилган). Бу фақат таклиф: нархни админ қўяди.
"""
from .match import best_matches
from .models import Edition

SURE = ("name", "exact")
QUALITY_WORD = {"name": "номи бир хил", "exact": "параметрлари бир хил"}


def allowed(user) -> bool:
    return bool(user and user.is_active and user.is_superuser)


def editions_for(year) -> list:
    """Шу йилнинг ўқилган нашрлари — энг янги чорак биринчи."""
    if not year:
        return []
    return list(Edition.objects.filter(year=int(year), status__in=(Edition.Status.READY, Edition.Status.REVIEW))
                .order_by("-quarter", "-created"))


def _median(vals):
    vals = sorted(vals)
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def suggest(rows, period) -> dict:
    """``rows``: смета натижасидаги қаторлар (row, name, unit). → {қатор: near} — «Топилмаганлар»даги таклиф
    шаклида (``catalog``=True, ``src`` — қайси нашр, нечта завод). Давр тўлиқ эмас ёки нашр йўқ — {}."""
    region, year = (period or {}).get("region"), (period or {}).get("year")
    rows = [r for r in rows if r.get("name") and str(r.get("unit") or "").strip()]
    if not (region and year and rows):
        return {}
    out = {}
    for ed in editions_for(year):
        left = [r for r in rows if r["row"] not in out]
        if not left:
            break
        q = [{"name": str(r["name"]), "unit": str(r["unit"])} for r in left]
        for r, (_sg, best) in zip(left, best_matches(q, region=region, edition=ed)):
            if not best or best["quality"] not in SURE or not best.get("used"):
                continue
            prices = [u["price"] for u in best["used"]]
            mid = round(_median(prices), 2)
            firms = len({u["offer"].firm_id for u in best["used"]})
            prod = min(best["used"], key=lambda u: abs(u["price"] - mid))["product"]
            period_word = f"{ed.year}" + (f" · {ed.quarter}-чорак" if ed.quarter else "")
            spread = f"{_fmt(prices[0])}…{_fmt(prices[-1])}" if len(prices) > 1 else ""
            out[r["row"]] = {
                "name": prod.name, "unit": str(r["unit"]), "price": mid, "score": 1, "same_unit": True,
                "catalog": True, "edition": ed.pk, "quality": best["quality"],
                "src": f"Каталог {period_word} · {QUALITY_WORD[best['quality']]} · {firms} завод, "
                       f"{len(prices)} нарх{' (' + spread + ')' if spread else ''} · медиана, НДС'сиз",
            }
    return out


def _fmt(v) -> str:
    return f"{v:,.0f}".replace(",", " ")
