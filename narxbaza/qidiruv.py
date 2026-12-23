"""Сайтдаги «Нарх базаси» саҳифаси учун қидирув: битта қоида — икки база (нарх базаси ва завод каталоги).

Сўров қандай тушунилади:
* лотинча ёзилса ҳам («kabel vvg 3x2,5», «g'isht») — кириллга ўгирилади, иккала шакли ҳам қидирилади;
* сўз охири кесилади («кабели» = «кабель», «трубы» = «труба»);
* халқ тилидаги сўз — базадаги номга: «ғишт» → «кирпич», «сим» → «провод» (``rassenka.smart.SYNONYMS``);
* ҳар сўз (ёки унинг муқобили) номда бўлиши керак; ҳеч нарса чиқмаса ва сўз 3 тадан кўп бўлса — биттаси тушиб
  қолганлари ҳам кўрсатилади («қисман мос»).

Тартиб (мослик): ном биринчи сўз билан бошланса, сўзлар ном ичида сўз бошида турса, ном қисқа бўлса — олдин; тенг
бўлса — кўп нарх (кўп завод) борлари."""
import re
from dataclasses import dataclass, field

from katalog.services import search_text

MAX_WORDS = 6


@dataclass
class Query:
    raw: str
    groups: list = field(default_factory=list)  # [[муқобиллар…], …] — ҳар гуруҳдан биттаси номда бўлсин

    def __bool__(self):
        return bool(self.groups)


def parse(text: str) -> Query:
    from rassenka import smart
    q = Query(" ".join((text or "").split())[:120])
    syn = smart.SYNONYMS
    seen = set()
    for raw in q.raw.split():
        if len(q.groups) >= MAX_WORDS:
            break
        alts = []
        for form in dict.fromkeys((raw, smart.to_cyr(raw))):
            t = search_text(form)
            if not t:
                continue
            for part in t.split():  # «3x2,5» — бир сўз, «ВВГнг(А)» — икки
                alts.append(part)
                low = part.lower()
                if not any(ch.isdigit() for ch in low) and len(low) > 4:
                    alts.append(smart.stem(low))
            w = form.lower().strip(".,;:!?«»\"'")
            means = syn.get(w) or syn.get(w.translate(smart._UZ_SOFT))
            if means and " " not in means:
                alts += [search_text(x) for x in means.split("|")]
        alts = [a for a in dict.fromkeys(alts) if a and (len(a) >= 2 or a.isdigit())]
        key = frozenset(alts)
        if alts and key not in seen and not _filler(raw):
            seen.add(key)
            q.groups.append(alts)
    return q


_FILL = {"и", "в", "на", "для", "с", "по", "ва", "учун", "нархи", "нарх", "narxi", "narx", "қанча", "qancha"}


def _filler(w) -> bool:
    return w.lower().strip(".,?!") in _FILL


def score(q: Query, text: str, *, need=None):
    """Мослик бали ёки None (мос эмас). ``need`` — нечта гуруҳ топилиши шарт (сукут — ҳаммаси)."""
    need = len(q.groups) if need is None else need
    found, bonus = 0, 0.0
    for i, alts in enumerate(q.groups):
        best = 0.0
        for a in alts:
            pos = text.find(a)
            if pos < 0:
                continue
            start = pos == 0 or not text[pos - 1].isalnum()
            end = pos + len(a)
            whole = start and (end == len(text) or not text[end].isalnum())  # сўз тўлиқ: «цемент», «цементная» эмас
            s = (1.0 + (0.6 if start else 0) + (0.8 if whole else 0) + (2.0 if pos == 0 and i == 0 else 0)
                 + min(len(a), 8) * 0.03)
            best = max(best, s)
        if best:
            found += 1
            bonus += best
    if found < need:
        return None
    return bonus + (found - len(q.groups)) * 2 - len(text) / 120


def run(q: Query, rows, text_of, pop_of, limit):
    """``rows`` — қидириладиган рўйхат; (топилганлар [(row, бал)], жами, қисманми)."""
    def go(need):
        out = []
        for r in rows:
            s = score(q, text_of(r), need=need)
            if s is not None:
                out.append((r, s))
        return out
    hits, partial = go(None), False
    if not hits and len(q.groups) >= 3:
        hits, partial = go(len(q.groups) - 1), True
    hits.sort(key=lambda h: (-h[1], -pop_of(h[0]), text_of(h[0])))
    return hits[:limit], len(hits), partial


def highlight(name: str, q: Query) -> list:
    """Номни бўлакларга: [(матн, топилганми)] — шаблонда <mark> билан. Ном ҳарфма-ҳарф ``fold_name`` қилинади
    (узунлиги ўзгармайди), шунинг учун топилган жой асл номда ҳам шу ўринда; «3х2,5» каби рақамли сўзлар —
    вергул/нуқта фарқи билан ҳам."""
    from core.normalize import fold_name
    low = fold_name(name.lower().replace("ё", "е"))
    low = re.sub(r"(?<=\d),(?=\d)", ".", low)
    marks = [False] * len(name)
    for alts in q.groups:
        for a in alts:
            a = a.lower()
            for m in re.finditer(re.escape(a), low):
                end = m.end()
                while end < len(low) and low[end].isalpha():  # «кабел» → «Кабель»: сўз охиригача
                    end += 1
                for i in range(m.start(), end):
                    marks[i] = True
    out, cur, on = [], "", None
    for ch, mk in zip(name, marks):
        if on is None or mk == on:
            cur += ch
        else:
            out.append((cur, on))
            cur = ch
        on = mk
    if cur:
        out.append((cur, bool(on)))
    return out


# ===================== икки база =====================
_INDEX = {}  # жараён ичида: нарх базаси рўйхати (имзо ўзгармагунча)


def _narx_index():
    """Нарх базасидаги ҳамма ном (нархи борлари): [{pk, name, unit, cat, text, n}] ва {(вилоят, йил): {item_id}}."""
    from django.db.models import Count, Max

    from .models import CATEGORY_LABELS, Item, Stat
    sig = (Stat.objects.aggregate(m=Max("updated"), c=Count("id")).values(), Item.objects.aggregate(m=Max("updated")).values())
    sig = tuple(sig[0]) + tuple(sig[1])
    hit = _INDEX.get("narx")
    if hit and hit[0] == sig:
        return hit[1], hit[2]
    n_of = dict(Stat.objects.values_list("item_id").annotate(n=Count("id")))
    prices = {}
    for iid, n in Stat.objects.values_list("item_id", "n"):
        prices[iid] = prices.get(iid, 0) + n
    rows = [{"pk": pk, "name": name, "unit": unit, "cat": CATEGORY_LABELS.get(cat, ""), "text": search_text(name),
             "n": prices.get(pk, 0)}
            for pk, name, unit, cat in Item.objects.filter(deleted_at=None, pk__in=list(n_of))
            .values_list("pk", "name", "unit", "category")]
    where = {}
    for iid, reg, year in Stat.objects.values_list("item_id", "region", "year"):
        where.setdefault((reg, year), set()).add(iid)
    _INDEX["narx"] = (sig, rows, where)
    return rows, where


def narx_years() -> list:
    """Нарх базасида нархи бор йиллар — янгиси олдин."""
    return sorted({y for _reg, y in _narx_index()[1]}, reverse=True)


def narx(q: Query, *, region="", year=None, limit=30) -> dict:
    """Нарх базасидан: {"items", "total", "partial"}; ҳар қаторда — паст / ўрта / юқори (вилоят ва йил).
    Йил танланмаса — ҳар ресурснинг энг охирги йили."""
    from resbase.regions import REGION_LABELS

    from . import services
    rows, where = _narx_index()
    if region or year:
        keep = set().union(*(ids for (reg, y), ids in where.items()
                             if (not region or reg == region) and (not year or y == year)))
        rows = [r for r in rows if r["pk"] in keep]
    hits, total, partial = run(q, rows, lambda r: r["text"], lambda r: r["n"], limit)
    best = services.best_stat([r["pk"] for r, _s in hits], region, year)
    items = []
    for r, _s in hits:
        st = best.get(r["pk"])
        items.append({**r, "st": st, "region_label": REGION_LABELS.get(st.region, st.region) if st else "",
                      "parts": highlight(r["name"], q)})
    return {"items": items, "total": total, "partial": partial}


def zavod(q: Query, *, region="", ed=None, limit=30) -> dict:
    """Завод каталогидан (``ed`` — танланган нашр, сукут — энг янгиси): {"items", "total", "partial", "ed"}."""
    from katalog import browse as B
    eds = B.editions()
    if not eds:
        return {"items": [], "total": 0, "partial": False, "ed": None}
    ed = ed or eds[0]
    res = B.browse(ed, region=region, eds=eds, match=lambda t: score(q, t))
    items, partial = res["items"], False
    if not items and len(q.groups) >= 3:
        res = B.browse(ed, region=region, eds=eds, match=lambda t: score(q, t, need=len(q.groups) - 1))
        items, partial = res["items"], True
    for i in items[:limit]:
        i["parts"] = highlight(i["name"], q)
    return {"items": items[:limit], "total": len(items), "partial": partial, "ed": ed}
