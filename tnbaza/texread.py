"""Техник қисм матнини (``texnik_qism/*.txt``) бандларга ажратиш. Django'сиз — алоҳида синаш осон.

Матн тузилиши (TN экспорти):

* сарлавҳа: «1. Общие указания», «3. УКАЗАНИЯ О ПРИМЕНЕНИИ …» — қисқа, нуқта билан тугамайди, рақами кетма-кет;
* банд: «1.4. При устройстве стяжек …» (кейинги қаторлар — шу банднинг давоми: «– к затратам труда …»);
* изоҳ: «1. Классификация моренных грунтов …» — битта рақам ва узун гап;
* жадвал: «Таблица 1-2», кейин ҳар катак алоҳида қаторда (олдида табуляция) — қайта тикланмайди,
  катаклар « · » билан бир қаторга йиғилади (ўқиса бўлади, қидирилади).

``parse(text, letter, book)`` → {"shnk", "replaces", "blocks": [{kind, num, section, text, coef, refs}]}.
``refs`` — бандда тилга олинган жадвал калитлари («табл. 01-011» Е11 тўпламида → «Е11-1-11»); қайси бири ҳақиқатан
каталогда борлигини ``parts/texqism.py`` текширади."""
import re

_HEAD = re.compile(r"^\s*(\d{1,2})\.\s+([А-ЯЁA-Z][^.]{2,118})$")
_POINT = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,3}){1,3})\.?\s+(\S.*)$")
_NOTE = re.compile(r"^\s*(\d{1,2})\.\s+(\S.{39,})$")
_TABLE = re.compile(r"^\s*Таблица\s+(\S.{0,150})$")
_CELL = re.compile(r"^\s*\t")
_SHNK = re.compile(r"\b(ШНК|КМК)\s*(\d\.\d{2}\.\d{2}\s*-\s*\d{2})")
_REF3 = re.compile(r"(?<![\d.,])(\d{1,2})\s*-\s*(\d{2})\s*-\s*(\d{3})(?![\d])")
_REF2 = re.compile(r"(?<![\d.,-])(\d{1,2})\s*-\s*(\d{3})(?![\d-])")
_HEAD_WORDS = re.compile(r"^(общ|правил|коэффициент|указани|положени|содержани|порядок|исчислени|особенност|"
                         r"техническ|определени|учет|состав|перечень|услови)", re.I)
# титул саҳифасининг блоки (матн ўртасида ҳам такрорланади — Word'дан олинганда саҳифа пастидан тушиб қолган)
_NOISE = re.compile(r"^(Внесены\b|Издание официальное|«?Узшахарсозлик|ОАО\s*$|Утвержден[ыо]?\b|Срок введения|Государственн\w* [Кк]омитет|"
                    r"по архитектуре и|строительству\s*$|Республики Узбекистан по|\d{4}\s*г\.?\s*$|"
                    r"\d{1,2}[.\s]\w+\s+\d{4}\s*г)", re.I)
_COEF = re.compile(r"коэффициент|\bК\s*=\s*\d", re.I)
SERIES = {"02": "Е", "17": "Ц"}  # «ШНК 4.02…» — қурилиш, «ШНК 4.17…» — монтаж


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _clean(s) -> str:
    return " ".join(str(s).split())


def series_letter(shnk: str) -> str:
    m = re.search(r"4\.(\d{2})\.", shnk or "")
    return SERIES.get(m.group(1), "") if m else ""


def refs_of(text, letter, book_num) -> list:
    """Матндаги жадвал ҳаволалари → каталог калитлари (тартиб сақланади, такрорсиз)."""
    out = []
    if letter:
        for a, b, c in _REF3.findall(text):
            out.append(f"{letter}{int(a)}-{int(b)}-{int(c)}")
        if book_num:
            for a, b in _REF2.findall(_REF3.sub(" ", text)):
                out.append(f"{letter}{int(book_num)}-{int(a)}-{int(b)}")
    return list(dict.fromkeys(out))


def _meta(lines) -> tuple:
    shnk = replaces = ""
    head = lines[:60]
    for i, line in enumerate(head):
        m = _SHNK.search(line)
        if m and not shnk and m.group(1) == "ШНК":
            shnk = f"ШНК {m.group(2).replace(' ', '')}"
        if line.strip().startswith("Взамен") and not replaces:
            for nxt in [line[len("Взамен") + line.find("Взамен"):]] + head[i + 1:i + 3]:
                m = _SHNK.search(nxt)
                if m:
                    replaces = f"{m.group(1)} {m.group(2).replace(' ', '')}"
                    break
    return shnk, replaces


def _is_head(m, sec_n, in_table) -> bool:
    """Бўлим сарлавҳасими: КАТТА ҲАРФЛИ ва рақами олдингидан катта, ёки рақами кетма-кет (1 → 2 → 3).
    Рўйхатлар ва жадвал катаклари («2. Средний», «1. С подоконной доской») ҳам шундай кўринади — шунинг учун
    кичик ҳарфли сарлавҳа фақат техник қисмга хос сўз билан («Общие указания», «Правила исчисления …»)."""
    n, title = int(m.group(1)), _clean(m.group(2))
    letters = re.sub(r"[^А-ЯЁа-яёA-Za-z]", "", title)
    if n <= sec_n:
        return False
    return (letters.isupper() and len(letters) > 5 and "," not in title) or bool(_HEAD_WORDS.search(title))


def parse(text: str, letter: str = "", book_num: str = "") -> dict:
    text = text.lstrip("\ufeff")
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    shnk, replaces = _meta(lines)
    letter = letter or series_letter(shnk)
    blocks, cur, section = [], None, ""

    def close():
        nonlocal cur
        if cur and cur["kind"] == "table" and cur["num"] == "Жадвал" and len(cur["parts"]) < 6:
            cur["kind"], cur["num"] = "text", ""  # 1–5 та катак — жадвал эмас (титул саҳифаси қаторлари)
        if cur and cur["parts"]:
            sep = " · " if cur["kind"] == "table" else "\n"
            body = sep.join(cur["parts"])
            blocks.append({"kind": cur["kind"], "num": cur["num"], "section": cur["section"], "text": body,
                           "coef": bool(_COEF.search(body)), "refs": refs_of(body, letter, book_num)})
        cur = None

    def start(kind, num="", first=""):
        nonlocal cur
        close()
        cur = {"kind": kind, "num": num, "section": section, "parts": [first] if first else []}

    sec_n, started = 0, False
    for raw in lines:
        line = _clean(raw)
        if not line:
            continue
        if started and _NOISE.match(line):
            continue  # биринчи банддан кейинги титул қолдиқлари («Внесены ОАО», «Срок введения …»)
        in_table = cur is not None and cur["kind"] == "table"
        if _CELL.match(raw):  # жадвал катаги (олдида табуляция)
            if not in_table:  # «Таблица» сарлавҳасиз жадвал: олдинги қисқа матн қатори — унинг сарлавҳаси
                title = ""
                if cur and cur["kind"] == "text" and cur["parts"] and len(cur["parts"][-1]) <= 80:
                    title = cur["parts"].pop()
                start("table", "Жадвал")
                if title:
                    cur["parts"].append(title)
            cur["parts"].append(line)
            continue
        m = _TABLE.match(raw)
        if m:
            start("table", "Таблица " + _clean(m.group(1))[:60])
            continue
        m = _POINT.match(raw)
        if m:
            start("point", m.group(1), _clean(m.group(2)))
            started = True
            continue
        m = _HEAD.match(raw)
        if m and m.group(2).rstrip().endswith(":"):  # «5. В нормах не учтены:» — сарлавҳа эмас, рўйхатли банд
            start("point", m.group(1), _clean(m.group(2)))
            continue
        if m and _is_head(m, sec_n, in_table):
            close()
            sec_n = int(m.group(1))
            section = f"{m.group(1)}. {_clean(m.group(2))}"
            continue
        if in_table and len(line) <= 60:
            cur["parts"].append(line)  # жадвал ичидаги қисқа қатор («1. Редкий»)
            continue
        m = _NOTE.match(raw)
        if m:
            start("point", m.group(1), _clean(m.group(2)))
            continue
        if cur is None or cur["kind"] == "table":
            start("text", "", line)
        else:
            cur["parts"].append(line)
    close()
    return {"shnk": shnk, "replaces": replaces, "letter": letter, "blocks": blocks}
