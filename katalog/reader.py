"""Каталог листини ўқиш (базага тегмайди — фақат қаторлар): сарлавҳа, завод ва гуруҳ қаторлари, маҳсулот нархлари.

Каталог тузилиши («Каталог цен РУз 2026 2 квартал»)::

    № п/п | Наименование | Ед. изм | Отпускная цена … (бирлашган сарлавҳа)
                                   | с НДС × 3          | без НДС × 3
                                   | 01.05 01.06 01.07  | 01.05 01.06 01.07
    1 | 2 | 3 | 4 …                              ← устун рақамлари
    1. ООО "…" (НДС 12%) Руководитель: …        ← завод (бутун қатор бир матн)
    Плиты перекрытий …                           ← гуруҳ (бутун қатор бир матн)
    1 | Плиты 1 ПК 63.12-8 | шт | 1834560 | - | …  ← маҳсулот; «-» — шу ойда нарх йўқ

Аниқлик қоидалари (тахмин йўқ):
* нарх — фақат катакдаги сон; «-», бўш, 0 — нарх йўқ;
* НДС'сиз нарх йўқ, НДС билан бор ва ставка маълум бўлса — ҳисобланади ва ``calc`` белгиланади (ва аксинча);
* иккаласи бор, лекин ставкага мос келмаса (1% дан ортиқ) — ``warn``;
* сарлавҳа топилмаса — лист каталог эмас (``NotCatalog``).
"""
import datetime as dt
import re

from resbase.regions import guess_region


class NotCatalog(ValueError):
    pass


_NAME = re.compile(r"наименован|номи", re.I)
_UNIT = re.compile(r"ед\.?\s*изм|бирлиг|^ед\.?$", re.I)
_GROSS = re.compile(r"\bс\s*н\.?\s*д\.?\s*с|ндс\s*билан|ққс\s*билан", re.I)
_NET = re.compile(r"без\s*н\.?\s*д\.?\s*с|ндс\s*сиз|ққс\s*сиз", re.I)
_DATE = re.compile(r"^\s*(\d{1,2})[./](\d{1,2})[./](\d{4})\s*$")
_FOREIGN = re.compile(r"доллар|\busd\b|\$|у\.\s*е\.", re.I)
_EUR = re.compile(r"евро|\beur\b", re.I)
# завод қатори: «1. ООО "…"», «12) АО …», ёки «(НДС 12%)» / «Руководитель» бор
_FIRM_NUM = re.compile(r"^\s*\d{1,4}\s*[.)]\s*\S")
_FIRM_MARK = re.compile(r"\b(ООО|АО|ОАО|ЗАО|ЧП|СП|ИП|ЧФ|ДП|УП|ГУП|МЧЖ|АЖ|ХК|ХТ|OOO|LLC|JV|QK|XK|MCHJ)\b|руковод|ндс\s*\d|\bндс\b",
                        re.I)
_RATE = re.compile(r"(?:ндс|ққс|qqs)\s*[-–:]?\s*(\d{1,2}(?:[.,]\d+)?)\s*%", re.I)
_NO_VAT = re.compile(r"без\s*ндс|ндс\s*не\s*облага|не\s*является\s*плательщик|ндссиз|ққс\s*тўламайди", re.I)
_HEAD = re.compile(r"руководитель\s*[:\-–]?\s*(.+?)(?:\s*(?:тел|т\.|\+?998|e-?mail|адрес)\b.*)?$", re.I)
_HEAD_MARK = re.compile(r"руководитель\s*:", re.I)  # «… руководителя» (гуруҳ номи) — завод эмас
_NUMS_ROW = re.compile(r"^\d{1,2}$")
TOL = 0.015  # НДС ставкаси бўйича нархлар фарқи шундан ошса — огоҳлантириш
DEFAULT_RATE = None  # ставка ёзилмаган заводда НДС'сиз нарх ҳисобланмайди (тахмин йўқ)

_GENERIC_SHEET = re.compile(r"^(лист|sheet|varaq)\s*\d*$", re.I)


def text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%d.%m.%Y")
    return re.sub(r"\s+", " ", str(v)).strip()


def number(v):
    """Нарх: мусбат сон ёки None («-», бўш, матн, 0)."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if v > 0 else None
    t = str(v).replace("\xa0", "").replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?", t):
        return None
    f = float(t)
    return f if f > 0 else None


def _date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    m = _DATE.match(text(v))
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def currency_of(title: str, head_text: str = "") -> str:
    if _FOREIGN.search(title) or _FOREIGN.search(head_text):
        return "USD"
    if _EUR.search(title):
        return "EUR"
    return "UZS"


def region_of(sheet: str, file: str = "") -> tuple:
    """(вилоят коди, қайси сўз бўйича) — аввал лист номидан, у умумий («Лист1») бўлса — файл номидан."""
    name = sheet.split(",")[0]
    code, why = guess_region([name]) if not _GENERIC_SHEET.match(sheet.strip()) else ("", "")
    if not code and file:
        stem = re.sub(r"\.(xlsx?|xlsm)$", "", file.rsplit("/", 1)[-1], flags=re.I)
        code, why = guess_region([stem])
    return code, why


def find_header(rows, scan: int = 25):
    """``{name, unit, cols: [(устун, "gross"|"net", сана|None)], start}`` ёки ``NotCatalog``."""
    name_col = unit_col = None
    head_end = 0
    kinds, dates = {}, {}
    for i, row in enumerate(rows[:scan]):
        row = list(row)
        for c, v in enumerate(row):
            t = text(v)
            if not t or len(t) > 120:
                continue
            if name_col is None and _NAME.search(t):
                name_col, head_end = c, max(head_end, i)
            elif unit_col is None and _UNIT.search(t) and len(t) < 30:
                unit_col, head_end = c, max(head_end, i)
            if _NET.search(t) and len(t) < 40:
                kinds[c] = "net"
                head_end = max(head_end, i)
            elif _GROSS.search(t) and len(t) < 40:
                kinds[c] = "gross"
                head_end = max(head_end, i)
            d = _date(v)
            if d and c not in dates and c not in (name_col, unit_col):
                dates[c] = d
                head_end = max(head_end, i)
    if name_col is None or unit_col is None or not kinds:
        raise NotCatalog("каталог сарлавҳаси топилмади (Наименование / Ед. изм / с НДС, без НДС)")
    cols = [(c, kinds[c], dates.get(c)) for c in sorted(kinds) if c not in (name_col, unit_col)]
    start = head_end + 1
    # устун рақамлари қатори («1 2 3 … 9») — ўтказилади
    if start < len(rows):
        vals = [text(v) for v in rows[start] if text(v)]
        if vals and all(_NUMS_ROW.match(v) for v in vals) and len(vals) >= 3:
            start += 1
    return {"name": name_col, "unit": unit_col, "cols": cols, "start": start}


def parse_firm(t: str) -> dict:
    """«1. ООО "Нукус ТББЗ". (НДС 12%) Руководитель: Иванов И.» → {name, nds, head}."""
    rate = None
    m = _RATE.search(t)
    if m:
        rate = round(float(m.group(1).replace(",", ".")) / 100, 4)
    elif _NO_VAT.search(t):
        rate = 0.0
    head = ""
    h = _HEAD.search(t)
    if h:
        head = h.group(1).strip(" .,;")[:200]
    name = re.sub(r"^\s*\d{1,4}\s*[.)]\s*", "", t)
    name = re.split(r"\(\s*(?:ндс|ққс|без)|руковод|\bндс\b", name, maxsplit=1, flags=re.I)[0]
    name = name.strip(" .,;:-–")
    return {"name": name[:300] or t[:300], "nds": rate, "head": head}


def firm_key(name: str) -> str:
    t = name.lower().replace("ё", "е")
    t = re.sub(r"[\"'«»“”„`]", "", t)
    t = re.sub(r"\b(ооо|ао|оао|зао|чп|сп|ип|мчж|аж|ooo|llc)\b", "", t)
    return re.sub(r"[\s.,]+", " ", t).strip()[:300]


def _banner(row, name_col) -> str:
    """Бутун қатор бир матн (бирлашган катак ёки ҳар катакда такрор) — шу матн; бўлмаса ""."""
    vals = [text(v) for v in row]
    full = [v for v in vals if v]
    if not full or number(full[0]) is not None:
        return ""
    if len(set(full)) == 1 and (len(full) > 1 or vals.index(full[0]) <= max(name_col, 1)):
        return full[0]
    return ""


def _pair(prices, rate):
    """Бир сана: (НДС билан, НДС'сиз, ҳисобланганми, огоҳлантириш)."""
    g, n = prices.get("gross"), prices.get("net")
    calc, warn = False, ""
    if rate is not None:
        if g is not None and n is None:
            n, calc = round(g / (1 + rate), 2), True
        elif n is not None and g is None:
            g, calc = round(n * (1 + rate), 2), True
        elif g is not None and n is not None and abs(g - n * (1 + rate)) > TOL * g:
            warn = f"НДС {rate * 100:g}% га мос эмас"
    return g, n, calc, warn


def parse_sheet(rows, title: str = "", file: str = "") -> dict:
    """Лист қаторлари (``values_only``) → ``{dates, currency, firms: [{name, nds, head}], offers: [...], empty, warn}``.
    Таклиф: ``{row, num, name, unit, group, firm (индекс ёки None), nds, prices: [[сана, g, n, calc]],
    date, gross, net, calc, warn}``."""
    rows = [list(r) for r in rows]
    h = find_header(rows)
    nc, uc, cols = h["name"], h["unit"], h["cols"]
    head_text = " ".join(text(v) for r in rows[:h["start"]] for v in r if v is not None)[:2000]
    dates = sorted({d for _c, _k, d in cols if d})
    firms, offers = [], []
    firm = group = None
    empty = 0
    # Excel кўринишида ранг бериш учун: қайси қатор/устун нима деб ўқилди (Excel рақамлари, 1 дан)
    layout = {"name": nc + 1, "unit": uc + 1, "start": h["start"] + 1, "firms": [], "groups": [], "empty": [],
              "cols": [[c + 1, k, d.isoformat() if d else ""] for c, k, d in cols]}
    for i in range(h["start"], len(rows)):
        row = rows[i]
        if not any(text(v) for v in row):
            continue
        b = _banner(row, nc)
        if b:
            if _FIRM_NUM.match(b) and _FIRM_MARK.search(b) or _RATE.search(b) or _HEAD_MARK.search(b):
                firms.append(parse_firm(b))
                firm, group = len(firms) - 1, None
                layout["firms"].append(i + 1)
            else:
                group = b[:300]
                layout["groups"].append(i + 1)
            continue
        name = text(row[nc]) if nc < len(row) else ""
        unit = text(row[uc]) if uc < len(row) else ""
        if not name or not unit or number(name) is not None:
            continue
        by_date = {}
        for c, kind, d in cols:
            p = number(row[c]) if c < len(row) else None
            key = d.isoformat() if d else f"#{c}"
            by_date.setdefault(key, {})
            if p is not None:
                by_date[key][kind] = p
        rate = firms[firm]["nds"] if firm is not None else None
        prices, warns = [], []
        for key in sorted(by_date, key=lambda k: (k.startswith("#"), k)):
            g, n, calc, warn = _pair(by_date[key], rate)
            if g is None and n is None:
                continue
            prices.append([None if key.startswith("#") else key, g, n, calc])
            if warn:
                warns.append(f"{key}: {warn}")
        if not prices:
            empty += 1
            layout["empty"].append(i + 1)
            continue
        last = prices[-1]
        offers.append({"row": i + 1, "num": text(row[0]) if nc > 0 else "", "name": name[:500], "unit": unit[:40],
                       "group": group or "", "firm": firm, "nds": rate, "prices": prices,
                       "date": last[0], "gross": last[1], "net": last[2], "calc": bool(last[3]),
                       "warn": "; ".join(warns)[:200]})
    return {"dates": [d.isoformat() for d in dates], "currency": currency_of(title, head_text), "firms": firms,
            "offers": offers, "empty": empty, "warn": sum(1 for o in offers if o["warn"]), "layout": layout}


_QUARTER = re.compile(r"\b([1-4])\s*[-‑ ]?\s*(?:кв|квартал|чорак|chorak|kv)", re.I)
_QUARTER_RU = re.compile(r"\b(i{1,3}|iv)\s*(?:кв|квартал)", re.I)
_YEAR = re.compile(r"\b(20[1-4]\d)\b")


def period_of(title: str, dates=()) -> tuple:
    """(йил, чорак) — файл номидан («Каталог цен РУз 2026 2 квартал»), бўлмаса саналардан (энг эрта сана чораги)."""
    y = q = None
    m = _YEAR.search(title)
    if m:
        y = int(m.group(1))
    m = _QUARTER.search(title)
    if m:
        q = int(m.group(1))
    else:
        m = _QUARTER_RU.search(title)
        if m:
            q = {"i": 1, "ii": 2, "iii": 3, "iv": 4}[m.group(1).lower()]
    ds = sorted(dt.date.fromisoformat(d) for d in dates if d)
    if ds:
        y = y or ds[0].year
        q = q or (ds[0].month - 1) // 3 + 1
    return y, q


UNIT_SCALE = {"км": ("м", 1000), "т": ("кг", 1000), "тн": ("кг", 1000), "тонна": ("кг", 1000)}


def per_base(price, unit: str):
    """«км» нархи → 1 м нархи (сметада кабель «м» да): (бирлик, нарх) ёки None."""
    u = (unit or "").strip().lower().rstrip(".")
    if price is None or u not in UNIT_SCALE:
        return None
    base, k = UNIT_SCALE[u]
    return base, price / k
