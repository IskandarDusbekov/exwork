"""4-бўлим «Техник қисмлар»: ``texnik_qism/*.txt`` → ``TexDoc`` + ``TexPoint`` + ``TexRef``.

Манба — фақат ``tnqurilish-data.zip`` (ёки шу папка): ``TNQurilish_kitoblar.zip``да техник қисмлар йўқ.
Файл номидан: «Е11-Полы.txt» → тўплам Е11 «Полы»; «ШНК 4.02.00-04 Общестроительные работы.txt» → умумий ҳужжат.
Матнни бандларга ажратиш қоидалари — ``tnbaza/texread.py``. Бандда тилга олинган жадваллардан фақат
каталогда борлари (``Node``) сақланади — «1-100» каби тасодифий рақамлар ҳавола бўлиб қолмайди."""
import re

from django.db import transaction

from katalog.services import search_text

from .. import codes, texread
from ..models import Node, TexDoc, TexPoint, TexRef
from ..source import SourceError

FOLDER = "texnik_qism"
_BOOK = re.compile(r"^([ЕЦУECY])(\d{1,2})\s*-\s*(.+)$", re.I)
_GENERAL = re.compile(r"^(ШНК\s*[\d.]+-\d{2})?\s*(.*)$")


def _name_info(file_name: str) -> dict:
    stem = re.sub(r"\.txt$", "", file_name, flags=re.I).strip()
    m = _BOOK.match(stem)
    if m:
        book = codes.book_key(f"{m.group(1)}{m.group(2)}")
        return {"kind": TexDoc.Kind.BOOK, "book": book, "letter": book[:1], "num": m.group(2),
                "title": " ".join(m.group(3).split())}
    m = _GENERAL.match(stem)
    shnk = " ".join((m.group(1) or "").split())
    return {"kind": TexDoc.Kind.GENERAL, "book": "", "letter": texread.series_letter(shnk), "num": "",
            "title": " ".join((m.group(2) or stem).split()), "shnk": shnk}


def read(src) -> dict:
    files = src.files(r".", ext=(".txt",), folder=FOLDER)
    if not files:
        raise SourceError("Файлда техник қисмлар (texnik_qism/*.txt) йўқ. tnqurilish-data.zip керак.")
    catalog = set(Node.objects.filter(kind=Node.Kind.TABLE).exclude(key="").values_list("key", flat=True))
    docs, stats = [], {"files": 0, "points": 0, "tables": 0, "coef": 0, "refs": 0, "refs_dropped": 0}
    for name, raw in files:
        info = _name_info(name)
        parsed = texread.parse(texread.decode(raw), info["letter"], info["num"])
        for b in parsed["blocks"]:
            good = [k for k in b["refs"] if k in catalog] if catalog else []
            stats["refs_dropped"] += len(b["refs"]) - len(good)
            b["refs"] = good
        blocks = parsed["blocks"]
        stats["files"] += 1
        stats["points"] += sum(1 for b in blocks if b["kind"] == "point")
        stats["tables"] += sum(1 for b in blocks if b["kind"] == "table")
        stats["coef"] += sum(1 for b in blocks if b["coef"])
        stats["refs"] += sum(len(b["refs"]) for b in blocks)
        docs.append({**info, "file_name": name, "shnk": parsed["shnk"] or info.get("shnk", ""),
                     "replaces": parsed["replaces"], "blocks": blocks,
                     "text": "\n".join(b["text"] for b in blocks)})
    stats["books"] = sum(1 for d in docs if d["kind"] == TexDoc.Kind.BOOK)
    if not catalog:
        stats["note"] = "Иш каталоги юкланмаган — жадвал ҳаволалари олинмади (аввал 1-бўлимни юкланг)."
    return {"docs": docs, "stats": stats}


def _order(d):
    # аввал умумий ШНК, кейин тўпламлар: Е, Ц, У ва рақам бўйича
    if d["kind"] == TexDoc.Kind.GENERAL:
        return (0, "", 0, d["file_name"])
    return (1, "ЕЦУ".find(d["book"][:1]), int(d["book"][1:] or 0), "")


@transaction.atomic
def save(docs) -> int:
    TexDoc.objects.all().delete()  # бандлари ва ҳаволалари ҳам (CASCADE)
    docs = sorted(docs, key=_order)
    objs = TexDoc.objects.bulk_create([
        TexDoc(kind=d["kind"], book=d["book"], title=d["title"][:300], shnk=d["shnk"][:60], replaces=d["replaces"][:120],
               file_name=d["file_name"][:300], text=d["text"], pos=i,
               n_points=sum(1 for b in d["blocks"] if b["kind"] == "point"),
               n_coef=sum(1 for b in d["blocks"] if b["coef"]))
        for i, d in enumerate(docs)])
    points, refs = [], []
    for o, d in zip(objs, docs):
        for j, b in enumerate(d["blocks"]):
            p = TexPoint(doc=o, order=j, kind=b["kind"], num=b["num"][:20], section=b["section"][:300], text=b["text"],
                         coef=b["coef"], search=search_text(f"{b['num']} {b['text']}"))
            points.append(p)
            refs.append(b["refs"])
    TexPoint.objects.bulk_create(points, batch_size=2000)
    TexRef.objects.bulk_create([TexRef(point=p, table_key=k) for p, ks in zip(points, refs) for k in ks], batch_size=5000)
    return len(points)


def run(src):
    data = read(src)
    return save(data["docs"]), data["stats"]
