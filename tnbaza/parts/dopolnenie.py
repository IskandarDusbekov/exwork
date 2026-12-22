"""2-бўлим «ДОПОЛНЕНИЕ 01–06 нормалари»: китоблар (``kutubxona/*ДОПОЛНЕНИЕ*.mht``) → ``DopNorm`` + ``DopRes``.

Манба SQLite эмас — китоб файллари: ``tnqurilish-data.zip`` ёки ``TNQurilish_kitoblar.zip`` (ёки папка).
Ҳужжатни ўқиш қоидалари — ``tnbaza/dopread.py``; бу файл фақат: файлларни олади, ҳарфни (Е/Ц) каталог билан
текширади, базага ёзади. Қайта юкланса эски нормалар тўлиқ алмашади."""
import re

from django.db import transaction

from katalog.services import search_text

from .. import codes, dopread, mht
from ..models import DopNorm, DopRes, Node
from ..source import SourceError

PATTERN = r"ДОПОЛНЕНИЕ\s*0*\d+"
_NUM = re.compile(r"ДОПОЛНЕНИЕ\s*0*(\d+)", re.I)
OTHER = {"Е": "Ц", "Ц": "Е"}


def _letter(norm, catalog) -> tuple:
    """Ҳарф бўлим сарлавҳасидан олинган; каталогда шу жадвал бошқа ҳарф билан бўлса (сарлавҳа ўтказиб юборилган) —
    каталогникига алмашади. (ҳарф, алмашдими)."""
    letter = norm["letter"]
    nums = codes.numbers(letter + norm["code"])
    if not nums or len(nums) < 4 or not catalog:
        return letter, False
    own, other = codes.key(nums[:-1]), codes.key((OTHER.get(letter, letter), *nums[1:-1]))
    if own not in catalog and other in catalog:
        return OTHER[letter], True
    return letter, False


def read(src) -> dict:
    files = src.files(PATTERN)
    if not files:
        raise SourceError("Файлда ДОПОЛНЕНИЕ китоблари (.mht) йўқ. tnqurilish-data.zip ёки TNQurilish_kitoblar.zip керак.")
    catalog = set(Node.objects.filter(kind=Node.Kind.TABLE).exclude(key="").values_list("key", flat=True))
    out, stats = {}, {"files": [], "errata": 0, "skipped": 0, "conflicts": 0, "letter_fixed": 0}
    for name, raw in files:
        m = _NUM.search(name)
        dop = int(m.group(1)) if m else 0
        res = dopread.parse(mht.read(raw), dop)
        stats["files"].append([name, len(res["norms"])])
        for k in ("errata", "skipped", "conflicts"):
            stats[k] += res[k]
        for n in res["norms"]:
            letter, fixed = _letter(n, catalog)
            stats["letter_fixed"] += fixed
            nums = codes.numbers(letter + n["code"])
            if not nums:
                continue
            key = codes.key(nums)
            book = codes.book_key(f"{letter}{nums[1]}")
            n.update(letter=letter, key=key, table_key=codes.key(nums[:-1]), book=book, shifr=letter + n["code"])
            out[(key, dop, n["change"])] = n  # бир файлда такрор бўлса — охиргиси
    return {"norms": list(out.values()), "stats": stats}


def _mark_current(norms):
    """Ҳар шифрнинг амалдаги варианти: тўлиқ ёки тузатилганлар орасида энг охирги дополнение."""
    best = {}
    for n in norms:
        if n["change"] in ("", "fix"):
            k = n["key"]
            if k not in best or (n["dop"], n["change"] == "fix") > (best[k]["dop"], best[k]["change"] == "fix"):
                best[k] = n
    for n in norms:
        n["current"] = best.get(n["key"]) is n


def _order(n):
    nums = codes.numbers(n["key"]) or ("",)
    return (nums[0], nums[1:], n["dop"], n["change"])


@transaction.atomic
def save(norms) -> int:
    DopNorm.objects.all().delete()  # ресурслари ҳам (CASCADE)
    norms = sorted(norms, key=_order)
    objs = DopNorm.objects.bulk_create([
        DopNorm(shifr=n["shifr"][:40], code=n["code"][:40], key=n["key"], table_key=n["table_key"], book=n["book"],
                dop=n["dop"], change=n["change"], current=n["current"], table_code=n["table"][:40],
                table_title=n["table_title"][:600], name=n["name"][:600], unit=n["unit"][:200], works=n["works"],
                n_res=len(n["res"]), search=search_text(f"{n['shifr']} {n['name']}"), pos=i)
        for i, n in enumerate(norms)], batch_size=1000)
    if not objs or objs[0].pk is None:  # pk қайтармайдиган база — қайта ўқиймиз
        ids = dict(((k, d, c), pk) for k, d, c, pk in DopNorm.objects.values_list("key", "dop", "change", "pk"))
    else:
        ids = {(o.key, o.dop, o.change): o.pk for o in objs}
    res = []
    for n in norms:
        pk = ids[(n["key"], n["dop"], n["change"])]
        for i, r in enumerate(n["res"]):
            res.append(DopRes(norm_id=pk, order=i, category=r["cat"], code=r["code"], name=r["name"], unit=r["unit"],
                              norma=r["norma"], raw=r["raw"]))
    DopRes.objects.bulk_create(res, batch_size=5000)
    return len(res)


def run(src) -> tuple:
    data = read(src)
    norms = data["norms"]
    _mark_current(norms)
    n_res = save(norms)
    st = data["stats"]
    st.update(norms=len(norms), resources=n_res, new=sum(1 for n in norms if n["change"] == ""),
              fixed=sum(1 for n in norms if n["change"] == "fix"),
              partial=sum(1 for n in norms if n["change"] in ("add", "excl")),
              shifrs=len({n["key"] for n in norms if n["current"]}))
    return len(norms), st
