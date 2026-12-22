"""1-бўлим «Иш каталоги»: TN'даги ``ish_katalogi`` жадвали → ``tnbaza.Node``.

Нима олинади: тўплам → бўлим → жадвал дарахти, жадвалнинг расмий номи ва иш таркиби (состав работ).
Норма (ресурс миқдори) бу ерда йўқ — у паролли базада; бу бўлим фақат «қайси жадвал нима ҳақида».

Қайта юкланса эски каталог тўлиқ ўчирилиб, янгиси ёзилади (бир транзакцияда — ярим ёзилиб қолмайди)."""
import re

from django.db import transaction

from katalog.services import search_text

from .. import codes
from ..models import Node
from ..source import require

TABLE = "ish_katalogi"
COLUMNS = ["id", "idparent", "haschild", "name", "tipbook", "koda", "kodtab", "srabot"]
ROOT_NAMES = {"ШНК": "shnk", "КМК": "kmk"}  # қолган илдизлар (Материалы, Оборудование, …) — «res»
_LEAD_CODE = re.compile(r"^\s*[ЕЦУECY]?\s?\d[\d\s-]*\s+", re.I)
_LEAD_NUM = re.compile(r"^\s*(\d+)")


def _clean(text) -> str:
    return " ".join(str(text or "").split())


def _lines(text) -> str:
    """Иш таркиби: ҳар банд битта қаторда, бўш қаторлар ва ортиқча бўшлиқлар йўқ (TN'да «\\r\\n» аралаш)."""
    return "\n".join(" ".join(line.split()) for line in str(text or "").splitlines() if line.strip())


def _title(name, code) -> str:
    """Номдаги бошланғич кодни олиб ташлайди: «E8-3-1 Кладка из …» → «Кладка из …» (код алоҳида устунда)."""
    name = _clean(name)
    if code:
        rest = _LEAD_CODE.sub("", name, count=1)
        return rest or name
    return name


def _sort_key(row):
    """Бир ота остидагилар тартиби: коди бўлса — рақамлари бўйича (Е8-3-2 → Е8-3-10), бўлмаса номидаги бош
    рақам («03-Конструкции…»), кейин TN'даги id."""
    nums = codes.numbers(row["code"]) if row["code"] else None
    if nums:
        return (0, nums[1:], row["id"])
    m = _LEAD_NUM.match(row["name"])
    return (1, (int(m.group(1)),) if m else (), row["id"])


def read(conn) -> list:
    """TN базасидан тугунлар рўйхати (ҳали Django базасига ёзилмаган). Ота-онаси йўқ тугун ташланади."""
    require(conn, TABLE, COLUMNS)
    raw = {}
    for id_, parent, haschild, name, family, koda, kodtab, srabot in conn.execute(
            f"SELECT {', '.join(COLUMNS)} FROM {TABLE}"):
        if id_ is None:
            continue
        raw[int(id_)] = {"id": int(id_), "parent": int(parent) if parent else None, "haschild": str(haschild or ""),
                         "name": _clean(name), "family": _clean(family)[:1], "koda": koda,
                         "code": _clean(kodtab)[:40], "works": _lines(srabot)}
    rows, children = [], {}
    for r in raw.values():
        if r["parent"] is not None and r["parent"] not in raw:
            continue
        children.setdefault(r["parent"], []).append(r)
    # илдиздан пастга: чуқурлик, илдиз гуруҳи, тартиб
    tops = sorted(children.get(None, []), key=lambda r: r["id"])
    stack = [(r, 0, ROOT_NAMES.get(r["name"], "res")) for r in reversed(tops)]
    pos = 0
    while stack:
        r, depth, root = stack.pop()
        kids = sorted(children.get(r["id"], []), key=_sort_key)
        is_table = bool(r["code"]) and not kids
        r.update(depth=depth, root=root, pos=pos, n_children=len(kids),
                 kind=Node.Kind.TABLE if is_table else Node.Kind.GROUP,
                 key=codes.table_key(r["code"]) if is_table and root != "res" else "",
                 book=codes.book_key(r["koda"]) if root != "res" else "",
                 title=_title(r["name"], r["code"]) if is_table else r["name"])
        pos += 1
        rows.append(r)
        stack.extend((k, depth + 1, root) for k in reversed(kids))  # ота ортидан дарҳол болалари (дарахт тартиби)
    return rows


def _search(r) -> str:
    """Номи ва иш таркиби битта қаторда, кичик ҳарфда (``search_text`` 600 белгида кесади — номи олдин)."""
    return " ".join([search_text(r["title"]), search_text(r["works"].replace("\n", " "))])[:1200]


@transaction.atomic
def save(rows) -> None:
    Node.objects.all().delete()
    Node.objects.bulk_create([
        Node(id=r["id"], parent_id=r["parent"], root=r["root"], family=r["family"], kind=r["kind"], depth=r["depth"],
             pos=r["pos"], book=r["book"], code=r["code"], key=r["key"], name=r["title"][:600], works=r["works"],
             search=_search(r) if r["kind"] == Node.Kind.TABLE else "", n_children=r["n_children"])
        for r in rows], batch_size=2000)


def stats(rows) -> dict:
    tables = [r for r in rows if r["kind"] == Node.Kind.TABLE and r["root"] != "res"]
    shnk = [r for r in tables if r["root"] == "shnk"]
    return {"nodes": len(rows), "tables": len(tables), "shnk_tables": len(shnk),
            "with_works": sum(1 for r in tables if r["works"]),
            "books": len({r["book"] for r in shnk if r["book"]})}


def run(src) -> tuple:
    """Бўлимни олади: (қаторлар сони, сонлар). ``src`` — ``tnbaza.source.Source``."""
    rows = read(src.db())
    save(rows)
    return len(rows), stats(rows)
