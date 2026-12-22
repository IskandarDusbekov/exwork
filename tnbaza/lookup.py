"""Бошқа бўлимлар учун: TN каталогидан нима олса бўлади (Расценка базаси шуни чақиради).

* ``table_for(shifr)`` — сметадаги шифр қайси ШНК жадвалига тегишли (номи, иш таркиби, йўли).
* ``book_titles()`` — тўплам номлари: {«Е08»: «Конструкции из кирпича и блоков»}.
* ``rate_counts()`` — ҳар жадвалга Расценка базасида нечта расценка тўғри келади.
Каталог юкланмаган бўлса ҳаммаси бўш қайтади — ҳеч нарса бузилмайди."""
import re
from decimal import Decimal

from django.core.cache import cache

from . import codes
from .models import Node
from .services import CACHE_VER

ROOT_ORDER = {"shnk": 0, "kmk": 1}  # бир калит иккала гуруҳда бўлса — амалдаги ШНК олдин
_BOOK_TITLE = re.compile(r"^\s*[ЕЦУECY]\s?\d{1,3}\s*[-–.]\s*", re.I)


def _ver():
    return cache.get(CACHE_VER) or 0


def tables_by_key(key: str) -> list:
    if not key:
        return []
    found = list(Node.objects.filter(key=key, kind=Node.Kind.TABLE).exclude(root="res"))
    found.sort(key=lambda n: (ROOT_ORDER.get(n.root, 9), n.pos))
    return found


def path_of(node) -> list:
    """Илдиздан шу тугунгача (ўзисиз) — «ШНК › ШНК 4.02.00-04 … › Е08-… › 03-…»."""
    out, cur = [], node.parent
    while cur is not None:
        out.append(cur)
        cur = cur.parent
    return list(reversed(out))


def table_for(shifr):
    """Шифрнинг жадвали ёки None. {"node", "path", "others"} — others: шу калитли бошқа (эски КМК) жадваллар."""
    found = tables_by_key(codes.rate_table_key(shifr))
    if not found:
        return None
    return {"node": found[0], "path": path_of(found[0]), "others": found[1:]}


def book_titles() -> dict:
    """ШНК тўпламлари номи (коди олиб ташланган): {«Е08»: «Конструкции из кирпича и блоков»}. Кешда."""
    ck = f"tnbaza:books:{_ver()}"
    out = cache.get(ck)
    if out is None:
        out = {}
        # тўплам тугуни — ШНК'нинг 2-даражаси, номи «Е08-Конструкции…»
        for book, name in Node.objects.filter(root="shnk", kind=Node.Kind.GROUP, depth=2).exclude(book="") \
                .order_by("pos").values_list("book", "name"):
            title = _BOOK_TITLE.sub("", name, count=1).strip()
            if title and book not in out:
                out[book] = title[:200]
        cache.set(ck, out, 3600)
    return out


def coverage() -> dict:
    """Расценка базасидаги шифрларнинг нечтаси каталогдаги жадвалга уланади: {"rates", "matched", "tables"}."""
    from rassenka.models import Rate
    ck = f"tnbaza:cover:{_ver()}"
    out = cache.get(ck)
    if out is None:
        keys = set(Node.objects.filter(kind=Node.Kind.TABLE).exclude(key="").values_list("key", flat=True))
        counts = rate_counts()
        out = {"rates": Rate.objects.count(), "matched": sum(n for k, n in counts.items() if k in keys),
               "tables": Node.objects.filter(kind=Node.Kind.TABLE, root="shnk").count()}
        cache.set(ck, out, 600)
    return out


def rate_counts() -> dict:
    """{жадвал калити: нечта расценка} — Расценка базасидаги шифрлардан. Кешда (база ўзгарса 10 дақиқада)."""
    from rassenka.models import Rate
    ck = f"tnbaza:ratecounts:{_ver()}"
    out = cache.get(ck)
    if out is None:
        out = {}
        for s in Rate.objects.values_list("shifr", flat=True):
            k = codes.rate_table_key(s)
            if k:
                out[k] = out.get(k, 0) + 1
        cache.set(ck, out, 600)
    return out


# ===================== 2-бўлим: ДОПОЛНЕНИЕ нормалари =====================
def full_key(shifr) -> str:
    """Сметадаги шифрнинг тўлиқ калити (қатори билан): «Е0101-197-02» → «Е1-1-197-2»."""
    return codes.key(codes.numbers(shifr))


def dop_for(shifr):
    """Шифрнинг ДОПОЛНЕНИЕ нормаси: {"norm": амалдагиси, "others": шу шифрнинг бошқа ёзувлари} ёки None."""
    from .models import DopNorm
    k = full_key(shifr)
    if not k:
        return None
    rows = list(DopNorm.objects.filter(key=k).order_by("-current", "-dop", "change"))
    current = next((n for n in rows if n.current), None)
    if not rows:
        return None
    return {"norm": current, "others": [n for n in rows if n is not current]}


def _word(name) -> str:
    """Номнинг биринчи сўзи (ҳарфлари): «БЕТОН (КЛАСС ПО ПРОЕКТУ)» → «БЕТОН»."""
    m = re.match(r"[^\W\d_]+", str(name or "").upper())
    return m.group(0) if m and len(m.group(0)) >= 4 else ""


def _group(category) -> str:
    return {"I": "I", "J": "J"}.get(category or "", "K")  # материал ва ускуна — битта гуруҳ


def _state(t, o) -> str:
    if o is None or (o.norma is None and t.norma is not None):  # сметаларда сони йўқ — норма тўлдиради
        return "theirs"
    if t.norma is None or o.norma is None:
        return "same" if t.norma == o.norma else "diff"
    return "same" if abs(o.norma - t.norma) <= max(abs(t.norma), 1) * Decimal("0.0005") else "diff"


def compare(rate, norm) -> dict:
    """Расценка (сметалардан йиғилган) ва расмий норма ёнма-ён: ҳар ресурс бир қатор.

    1) код бўйича (``codes.res_key``); 2) код мос келмаганлар — бир гуруҳда (меҳнат/машина/материал) номининг
    биринчи сўзи бир хил бўлса («БЕТОН (КЛАСС ПО ПРОЕКТУ)» ↔ «БЕТОН ТЯЖЕЛЫЙ…», «ВОДА» ↔ «ВОДА»): ``by_name=True``.
    state: «same» — тенг; «diff» — фарқ; «ours» — фақат сметаларда; «theirs» — фақат нормада."""
    ours = {}
    for r in rate.res.filter(extra=False):
        ours.setdefault(codes.res_key(r.code, r.name, r.category), r)
    theirs = [(codes.res_key(t.code, t.name, t.category), t) for t in norm.res.all()]
    used = {k for k, _ in theirs if k in ours}
    rest = {k: o for k, o in ours.items() if k not in used}  # иккинчи қадам учун
    rows = []
    for k, t in theirs:
        o, alike = ours.get(k), []
        if o is None and _word(t.name):
            alike = [(rk, r) for rk, r in rest.items()
                     if _group(r.category) == _group(t.category) and _word(r.name) == _word(t.name)]
            if alike:
                o = next((r for _, r in alike if r.norma == t.norma), alike[0][1])
                for rk, _ in alike:
                    rest.pop(rk, None)
        name = t.name or "(номи топилмади)"
        rows.append({"name": name, "code": t.code, "unit": t.unit, "theirs": t.norma, "raw": t.raw,
                     "ours": o.norma if o else None, "ours_name": o.name if o else "", "by_name": bool(alike),
                     "n_alike": len(alike), "state": _state(t, o)})
    for o in rest.values():
        rows.append({"name": o.name, "code": o.code, "unit": o.unit, "theirs": None, "raw": "", "ours": o.norma,
                     "ours_name": o.name, "by_name": False, "n_alike": 0, "state": "ours"})
    from rassenka.browse import _num
    for r in rows:  # кўриниши: «39.51», «0.0012» (ортиқча нолсиз)
        r["theirs_s"] = _num(r["theirs"]) if r["theirs"] is not None else (r["raw"] or "—")
        r["ours_s"] = _num(r["ours"]) if r["ours"] is not None else "—"
    count = {s: sum(1 for r in rows if r["state"] == s) for s in ("same", "diff", "ours", "theirs")}
    return {"rows": rows, **count}


def shnk_for(shifr):
    """3-бўлим: шифрнинг TN базасидаги нормаси (``ShnkNorm``) ёки None."""
    from .models import ShnkNorm
    k = full_key(shifr)
    return ShnkNorm.objects.filter(key=k).first() if k else None


def rate_full_keys() -> set:
    """Расценка базасидаги шифрларнинг тўлиқ калитлари (ДОПОЛНЕНИЕ рўйхатида «расценкада бор» белгиси учун)."""
    from rassenka.models import Rate
    ck = f"tnbaza:ratekeys:{_ver()}"
    out = cache.get(ck)
    if out is None:
        out = {k for k in (full_key(s) for s in Rate.objects.values_list("shifr", flat=True)) if k}
        cache.set(ck, out, 600)
    return out


# ===================== 4-бўлим: техник қисмлар =====================
def tex_for(shifr) -> dict:
    """Шифр учун техник қисм: {"doc": тўпламнинг ҳужжати, "points": шу жадвални тилга олган бандлар}."""
    from .models import TexDoc, TexPoint
    nums = codes.numbers(shifr)
    if not nums:
        return {"doc": None, "points": []}
    book = codes.book_key(f"{nums[0]}{nums[1]}") if len(nums) > 1 else ""
    tkey = codes.key(nums[:-1]) if len(nums) >= 4 else ""
    doc = TexDoc.objects.filter(book=book).first() if book else None
    points = list(TexPoint.objects.filter(refs__table_key=tkey).select_related("doc").distinct()
                  .order_by("doc__pos", "order")[:20]) if tkey else []
    return {"doc": doc, "points": points}
