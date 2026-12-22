"""ДОПОЛНЕНИЕ ҳужжатидан нормаларни ажратиш (Django'сиз — алоҳида синаш осон).

Ҳужжат тартиби (ҳар жадвал учун):
    «Таблица 01-03-016 Планировка откосов …»      ← жадвал коди ва номи (код ёки ном кейинги бандда бўлиши ҳам мумкин)
    «Состав работ: 01. … 02. …»                     ← иш таркиби
    «Измеритель: 1000 м» «2» «спланированной …»     ← ўлчов бирлиги (бир неча бандга бўлинган)
    «Планировка … с ковшом вместимостью:»           ← қаторлар сарлавҳаси (кейинги қатор номларига қўшилади)
    «01-03-016-01 0,4 м3» (банд ёки кичик жадвал)   ← ҳар норма қаторининг изоҳи
    Жадвал: Код ресурса | Наименование | Ед. измер. | 01-03-016-01 | 01-03-016-02 | …
            2 | Затраты труда машинистов | чел.-ч | 13,80 | 13,20
            3 МАШИНЫ И МЕХАНИЗМЫ                    ← гуруҳ сарлавҳаси
            02257 | Экскаваторы … | маш.-ч | 13,80 | -   ← «-» — шу нормада йўқ
Ҳарф (Е/Ц) кодда ёзилмайди — бўлим сарлавҳасидан: «ШНК 4.02…» — Е (қурилиш), «ШНК 4.17…» — Ц (монтаж).
"""
import re
from decimal import Decimal, InvalidOperation

SERIES = {"02": "Е", "17": "Ц"}
_SERIES = re.compile(r"ШНК\s*4\s*\.\s*(\d\d)\s*\.\s*\d\d")
_TABLE = re.compile(r"^Таблица\s*(?:№\s*)?(.*)$", re.I)
# норма коди: 1-01-156-1, 01-03-016-01, 05-01-185(ф)-01, 68-28-1 (таъмирлаш тўпламлари)
_NCODE = r"\d{1,2}\s*-\s*\d{1,2}\s*(?:-\s*\d{1,3}\s*(?:\(ф\)|ф)?\s*)?-\s*\d{1,3}"
_NORM = re.compile(rf"^({_NCODE})(?:\s+(.*))?$", re.I)
_TCODE = re.compile(r"^(\d{1,2}\s*-\s*\d{1,3}(?:\s*-\s*\d{1,3}(?:\(ф\)|ф)?)?)(?:\s+(.*))?$", re.I)
_WORKS = re.compile(r"^Состав\s+работ\s*:?\s*(.*)$", re.I)
_UNIT = re.compile(r"^Измеритель\s*:?\s*(.*)$", re.I)
_OLD = re.compile(r"^Напечатано\s*:?\s*$", re.I)  # тузатиш: эски (хато) вариант — олинмайди
_NEW = re.compile(r"^Следует\s+читать\s*:?\s*$", re.I)  # тузатиш: тўғри вариант — «тузатиш» белгиси билан
# мавжуд нормага ўзгартириш: кейинги ресурс жадвали — фақат қўшиладиган ёки олиб ташланадиган ресурслар
_ADD = re.compile(r"^(Дополнить\s+таблицу|Добавить|Дополнить)\s*:\s*$", re.I)
_EXCL = re.compile(r"^Исключить\s*:\s*$", re.I)
# норма тури (``change``): "" — янги норма; "fix" — тузатилган («Следует читать»); "add" — ресурс қўшилади; "excl" — олинади
_RES_HEAD = re.compile(r"(Код|Шифр)\s+ресурс", re.I)
CATS = [("МАШИН", "J"), ("МЕХАНИЗМ", "J"), ("МАТЕРИАЛ", "K"), ("ОБОРУДОВАН", "M"), ("ТРУД", "I")]


def code_of(raw) -> str:
    """Норма кодидан бўшлиқ ва «(ф)» белгиси олиб ташланади: «05-01-185(ф)-01» → «05-01-185-01»."""
    return re.sub(r"\(ф\)|ф|\s", "", str(raw or ""), flags=re.I)


def number(raw):
    """«13,80» → Decimal; «-», бўш — None (нормада йўқ); бошқа матн («П») — сақланади, норма йўқ."""
    t = str(raw or "").replace(" ", "").replace(",", ".")
    if t in ("", "-", "–", "—", "_") or _NORM.match(t):  # «_» — ҳам «йўқ»; норма коди — сарлавҳанинг давоми
        return None
    try:
        return Decimal(t)
    except InvalidOperation:
        return t[:20]


def _grid(row) -> list:
    """colspan очилади: ячейка матни биринчи ўрнида, қолганлари бўш."""
    out = []
    for text, span in row:
        out.append(text)
        out.extend([""] * (span - 1))
    return out


def _category(text) -> str:
    up = text.upper()
    return next((c for word, c in CATS if word in up), "")


class _Doc:
    def __init__(self, dop: int):
        self.dop, self.letter = dop, "Е"
        self.norms, self.order, self.errata = {}, [], 0
        self.table = None
        self.pending = ""  # "code" | "title" — «Таблица» сўзидан кейин келиши керак бўлган
        self.mode = ""  # "works" | "unit"
        self.prefix = ""
        self.rows = {}  # норма коди → изоҳи
        self.fix = ""  # "" | "old" | "new" — «Напечатано / Следует читать» тузатиши ичидами
        self.once = ""  # "add" | "excl" — фақат кейинги битта ресурс жадвалига
        self.skipped = 0  # олинмаган эски (хато) вариант жадваллари
        self.conflicts = 0  # бир норма коди икки хил жадвалда (манбадаги хато) — биринчиси қолди
        self.n_grid = 0  # ресурс жадваллари рақами (давоми ёки зиддиятни ажратиш учун)

    # ---------- матн бандлари ----------
    def para(self, text):
        m = _SERIES.search(text)
        if m and m.group(1) in SERIES:
            self.letter = SERIES[m.group(1)]
        m = _TABLE.match(text)
        if m:
            return self._new_table(m.group(1).strip())
        if _OLD.match(text):
            self.fix, self.mode = "old", ""
            return
        if _NEW.match(text):
            self.fix, self.mode = "new", ""
            return
        if _ADD.match(text) or _EXCL.match(text):
            self.once, self.mode = ("add" if _ADD.match(text) else "excl"), ""
            return
        if self.table is None:
            return
        if self.pending == "code":
            m = _TCODE.match(text)
            if m:
                self.table["code"] = code_of(m.group(1))
                self.table["title"] = (m.group(2) or "").strip()
                self.pending = "" if self.table["title"] else "title"
                return
            self.pending = "title"
        if self.pending == "title":
            self.table["title"], self.pending = text, ""
            return
        m = _WORKS.match(text)
        if m:
            self.mode, self.table["works"] = "works", [m.group(1)] if m.group(1) else []
            return
        m = _UNIT.match(text)
        if m:
            self.mode, self.table["unit"] = "unit", m.group(1).strip()
            return
        m = _NORM.match(text)
        if m:
            self.mode = ""
            self.rows[code_of(m.group(1))] = (m.group(2) or "").strip()
            return
        if self.mode == "works":
            self.table["works"].append(text)
            return
        if self.mode == "unit" and len(text) <= 40 and not text.endswith(":"):
            unit = self.table["unit"]
            # «1000 м» + «2» → «1000 м2» (Word'да даража алоҳида банд бўлиб қолган)
            self.table["unit"] = (unit + text) if re.fullmatch(r"[23]", text) and unit[-1:].isalpha() else f"{unit} {text}"
            return
        self.mode = ""
        self.prefix = text

    def _new_table(self, rest):
        self.table = {"code": "", "title": "", "works": [], "unit": "", "letter": self.letter}
        self.prefix, self.rows, self.mode, self.fix, self.once = "", {}, "", "", ""
        m = _TCODE.match(rest) if rest else None
        if m:
            self.table["code"], self.table["title"] = code_of(m.group(1)), (m.group(2) or "").strip()
            self.pending = "" if self.table["title"] else "title"
        else:
            self.pending = "code"

    # ---------- жадваллар ----------
    def grid(self, rows):
        if not rows:
            return
        head = _grid(rows[0])
        if head and head[0].startswith("Напечатано"):
            self.errata += 1  # хатолар рўйхати («Напечатано / Следует читать») — ҳозир олинмайди
            return
        if head and _RES_HEAD.search(head[0]) and len(head) >= 4:
            return self._resources(head, rows[1:])
        if self.table is None:
            return
        for r in rows:  # кичик жадвал: «01-03-016-01 | 0,4 м3»
            g = [c for c in _grid(r) if c]
            if len(g) >= 2 and _NORM.match(g[0]) and not _NORM.match(g[0]).group(2):
                self.rows[code_of(g[0])] = " ".join(g[1:])
            elif len(g) == 1 and _NORM.match(g[0]):
                m = _NORM.match(g[0])
                self.rows[code_of(m.group(1))] = (m.group(2) or "").strip()

    def _resources(self, head, rows):
        cols = [(i, code_of(c)) for i, c in enumerate(head) if i >= 3 and _NORM.match(code_of(c))]
        if not cols:
            return
        if self.fix == "old":
            self.skipped += 1
            return
        change = self.once or ("fix" if self.fix == "new" else "")
        self.once = ""
        self.n_grid += 1
        t = self.table or {"code": "", "title": "", "works": [], "unit": "", "letter": self.letter}
        cols = self._own(cols, rows, change)
        cat = ""
        for row in rows:
            g = _grid(row)
            inner = [(i, code_of(c)) for i, c in enumerate(g) if i >= 3 and c and _NORM.match(code_of(c))
                     and not _NORM.match(code_of(c)).group(2)]
            if inner and (not g[0] or _RES_HEAD.search(g[0])):  # жадвал ичида янги сарлавҳа — бошқа нормалар
                cols, cat = self._own(inner, rows, change), ""
                continue
            filled = [c for c in g if c]
            values = [g[i] for i, _ in cols if i < len(g)]
            if not any(values) and not (len(g) > 2 and g[2]):  # қиймати ва бирлиги йўқ — гуруҳ сарлавҳаси
                if filled:
                    cat = _category(" ".join(filled)) or cat
                continue
            code, name, unit = (g + ["", "", ""])[:3]
            if not name:
                continue
            kind = "I" if code.strip() in ("1", "2") or "ЗАТРАТЫ ТРУДА" in name.upper() else cat or "K"
            for i, nc in cols:
                if i >= len(g):
                    continue
                val = number(g[i])
                if val is None:
                    continue
                norm = self._norm(nc, t, change)
                norm["grid"] = self.n_grid
                norm["res"].append({"code": code.strip()[:20], "name": name[:500], "unit": unit[:40], "cat": kind,
                                    "norma": val if isinstance(val, Decimal) else None,
                                    "raw": "" if isinstance(val, Decimal) else val})

    def _own(self, cols, rows, change) -> list:
        """Шу кодли норма олдинги жадвалда бор ва бу жадвал унинг ресурсини яна берса — манбадаги хато (бошқа
        жадвалга шу код ёзиб қўйилган): устун ташланади. Фақат янги ресурслар бўлса — давоми, қўшилади."""
        codes_here = {(_grid(r) + [""])[0].strip() for r in rows}
        keep = []
        for i, nc in cols:
            n = self.norms.get((nc, change))
            if n and n.get("grid") != self.n_grid and codes_here & {x["code"] for x in n["res"]}:
                self.conflicts += 1
                continue
            keep.append((i, nc))
        return keep

    def _norm(self, code, t, change=""):
        n = self.norms.get((code, change))
        if n is None:
            desc, title = self.rows.get(code, ""), t["title"]
            if desc and self.prefix:
                name = f"{self.prefix} {desc}"
            elif desc and len(desc) < 30 and title:  # «1 категория грунта» ўзи тушунарсиз — жадвал номи билан
                name = f"{title}: {desc}"
            else:
                name = desc or self.prefix or title
            letter = "Е" if code.count("-") == 2 else t["letter"]  # 68-28-1 — таъмирлаш (Е51–Е69)
            n = self.norms[(code, change)] = {
                "code": code, "letter": letter, "dop": self.dop, "table": t["code"], "table_title": t["title"],
                "name": name[:600], "unit": t["unit"], "works": "\n".join(w for w in t["works"] if w),
                "change": change, "res": []}
            self.order.append((code, change))
        return n


def parse(items, dop: int) -> dict:
    """``mht.read()`` натижаси → {"norms": [норма, …], "errata": n}. Норма: code, letter, dop, table, table_title,
    name, unit, works, change («», «fix», «add», «excl» — ``tnbaza.models.CHANGES``), res: [{code, name, unit, cat, norma, raw}].
    ``errata`` — «Напечатано | Следует читать» матнли жадваллар (олинмайди), ``skipped`` — тузатишнинг эски варианти,
    ``conflicts`` — бир код икки жадвалда (биринчиси олинди)."""
    d = _Doc(dop)
    for kind, value in items:
        if kind == "P":
            d.para(value)
        else:
            d.grid(value)
    norms = [d.norms[k] for k in d.order if d.norms[k]["res"]]
    for n in norms:
        n.pop("grid", None)
    return {"norms": norms, "errata": d.errata, "skipped": d.skipped, "conflicts": d.conflicts}
