"""3-бўлим «Қисман ШНК нормалари»: TN SQLite'даги ``normalar_ish`` + ``normalar_resurs`` → ``ShnkNorm`` + ``ShnkRes``.

Дастурнинг тўлиқ норма базаси паролли (очилмайди ва очилмайди ҳам) — бу ерда фақат экспорт ичида очиқ келган
≈700 та норма. Ресурслар фақат код билан келади, шунинг учун:

* ресурс номи ва бирлиги — ``resurs_lugati``дан (TN коди ``kodr`` бўйича, топилмаса СНК коди ``kodm`` бўйича);
* норманинг бирлиги — ``ish_normalari``дан (шу шифр); топилмаса TN'нинг бирлик рақами (``kodi``) бўйича —
  шу файлнинг ўзидан ўрганилади: қайси рақамда қайси бирлик кўп учраган (``unit_guess=True``);
* эски нарх устунлари (``przatr``, ``zpstr`` …) олинмайди; ``D`` тури (38 та материал қатори) — норма эмас.
"""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from django.db import transaction

from katalog.services import search_text

from .. import codes
from ..models import ShnkNorm, ShnkRes
from ..source import require

LABOR = {"000001": "Затраты труда рабочих-строителей", "000003": "Затраты труда машинистов"}


def _str(v) -> str:
    return " ".join(str(v or "").split())


def _shifr(raw, letter) -> str:
    """«E01-01-001-01» → «Е01-01-001-01»: ҳарф ``codes.numbers`` берган кирилл ҳарфга алмашади."""
    s = _str(raw).replace(" ", "")
    return letter + s[1:] if s[:1].isalpha() else s


def _dec(v):
    try:
        return Decimal(str(v)).quantize(Decimal("0.000001"))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _category(kodr, unit) -> str:
    if kodr in LABOR:
        return "I"
    return "J" if "МАШ" in (unit or "").upper() else "K"


def read(conn) -> dict:
    require(conn, "normalar_ish", ["kode", "kodeindex", "tipbook", "namep", "kodi"])
    require(conn, "normalar_resurs", ["kode", "kodr", "kodm", "normar"])
    has = {t for (t,) in conn.execute("select name from sqlite_master where type='table'")}
    lug, lug_alt = {}, {}
    if "resurs_lugati" in has:
        for kodr, alt, name, unit in conn.execute("select resurs_kodi, asos_kodi, nomi, birlik from resurs_lugati"):
            lug[_str(kodr)] = (_str(name), _str(unit))
            if alt:
                lug_alt[_str(alt)] = (_str(name), _str(unit))
    alts = {}
    if "resurs_kodlari" in has:
        alts = {_str(r): _str(m) for r, m in conn.execute("select kodr, kodm from resurs_kodlari where kodm is not null")}
    units = {}
    if "ish_normalari" in has:
        for k, u in conn.execute("select ish_kodi, ish_birligi from ish_normalari"):
            if _str(u):
                units.setdefault(codes.key(codes.numbers(k)), _str(u))

    res = defaultdict(list)
    for kode, kodr, kodm, norma in conn.execute(
            "select kode, kodr, kodm, normar from normalar_resurs order by kod"):
        res[_str(kode)].append((_str(kodr), _str(kodm), norma))

    rows, by_kodi = [], defaultdict(Counter)
    stats = Counter()
    for kode, idx, kind, name, kodi in conn.execute(
            "select kode, kodeindex, tipbook, namep, kodi from normalar_ish order by kod"):
        kode, kind = _str(kode), _str(kind)
        if kode not in res:  # ресурси йўқ (``D`` — материал қаторлари)
            stats["no_res"] += 1
            continue
        nums = codes.numbers(kode)
        if not nums:
            stats["bad_code"] += 1
            continue
        key = codes.key(nums)
        unit = units.get(key, "")
        if unit:
            by_kodi[_str(kodi)][unit.upper()] += 1
        rows.append({"key": key, "shifr": _shifr(idx or kode, nums[0]), "kind": kind, "name": _str(name),
                     "kodi": _str(kodi), "unit": unit, "nums": nums, "res": res[kode]})
    learned = {k: c.most_common(1)[0][0] for k, c in by_kodi.items() if c}

    out = {}
    for r in rows:
        if not r["unit"] and r["kodi"] in learned:
            r["unit"], r["unit_guess"] = learned[r["kodi"]], True
        items = []
        for kodr, kodm, norma in r["res"]:
            alt = kodm or alts.get(kodr, "")
            name, unit = lug.get(kodr) or lug_alt.get(alt) or (LABOR.get(kodr, ""), "чел.-ч" if kodr in LABOR else "")
            stats["res"] += 1
            stats["res_named"] += bool(name)
            items.append({"code": kodr, "alt": alt, "name": name, "unit": unit, "norma": _dec(norma),
                          "category": _category(kodr, unit)})
        r["res"] = items
        out[r["key"]] = r  # такрор шифр бўлса — охиргиси
    stats = dict(stats, norms=len(out), unit_exact=sum(1 for r in out.values() if r["unit"] and not r.get("unit_guess")),
                 unit_guess=sum(1 for r in out.values() if r.get("unit_guess")),
                 kinds=dict(Counter(r["kind"] for r in out.values())))
    return {"norms": list(out.values()), "stats": stats}


@transaction.atomic
def save(norms) -> int:
    ShnkNorm.objects.all().delete()
    norms = sorted(norms, key=lambda n: (n["nums"][0], n["nums"][1:]))
    objs = ShnkNorm.objects.bulk_create([
        ShnkNorm(shifr=n["shifr"], key=n["key"], table_key=codes.key(n["nums"][:-1]) if len(n["nums"]) >= 4 else "",
                 book=codes.book_key(f"{n['nums'][0]}{n['nums'][1]}") if len(n["nums"]) > 1 else "",
                 kind=n["kind"], name=n["name"][:800], unit=n["unit"][:200], unit_guess=bool(n.get("unit_guess")),
                 n_res=len(n["res"]), search=search_text(f"{n['shifr']} {n['name']}"), pos=i)
        for i, n in enumerate(norms)], batch_size=1000)
    ShnkRes.objects.bulk_create([
        ShnkRes(norm=o, order=j, category=x["category"], code=x["code"][:20], alt=x["alt"][:30], name=x["name"][:500],
                unit=x["unit"][:40], norma=x["norma"])
        for o, n in zip(objs, norms) for j, x in enumerate(n["res"])], batch_size=5000)
    return len(objs)


def run(src):
    data = read(src.db())
    n = save(data["norms"])
    return n, data["stats"]
