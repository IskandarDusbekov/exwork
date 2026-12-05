# i18n: ok-file — Excel ичидаги матн (тендер жадваллари рус тилида)
"""Тендерга киритиладиган 3 жадвал — нархланган сметадан (``Job.output_path``) бир тугма билан.

* **Ведомость объемов работ** (Форма 5) — ҳар иш ва алоҳида материал («С») ўз бирлик нархи билан: иш нархи —
  ўзи ва остидаги ресурслари (1.1, 1.2 …) суммаси / ҳажми. Бўлим номлари сақланади. Охирида — жами ва сводка.
* **Ведомость компонентов** — меҳнат (чел.-ч), ГСМ, металл, цемент, қум, ёғоч, ғишт, бошқа материаллар,
  машиналар, ускуналар. Материал тури — номининг бошидан.
* **Сводная таблица** (Форма 4) — 4 харажат тури, прочие, суғурта, хавф коэффициенти, НДС.

Транспорт фоизлари (материал, кабель, ускуна) бирлик нархларига қўшилади: шунда учала жадвалдаги
«Итого прямые затраты» смета сводкасидаги «Всего прямых затрат» билан бир хил.

Манба — нархланган лист (стандарт тартиб: E — миқдор бирликка, F — жами, G — нарх, H — сумма, I..M — турлар,
N.. — смета­чи қўшган устунлар). Формулалар ўқилмайди: Excel'да сақланган қийматлар олинади.
"""
import re
import tempfile
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import column_index_from_string, get_column_letter

from .classify import is_chel_ch
from .normalize import norm_unit
from .svodka import parse_text_number, resolve_percents
from .writer import write_cached_values

# ---------------------------------------------------------------- компонентлар
LABOR, POWER, FUEL, METAL, CEMENT, SAND, TIMBER, BRICK, OTHER_MAT, RISK, MACHINES, EQUIPMENT = (
    "labor", "power", "fuel", "metal", "cement", "sand", "timber", "brick", "other", "risk", "machines", "equipment")
COMPONENTS: List[Tuple[str, str]] = [
    (LABOR, "Трудовые затраты"),
    (POWER, "Электроэнергия"),
    (FUEL, "Горюче-смазочные материалы"),
    (METAL, "Металл"),
    (CEMENT, "Цемент (цементные заводы)"),
    (SAND, "Песок (заводы, карьеры)"),
    (TIMBER, "Пиломатериалы (биржевые цены)"),
    (BRICK, "Кирпич (заводы-изготовители)"),
    (OTHER_MAT, "Прочие материалы"),
    (RISK, "Коэффициент риска"),
    (MACHINES, "Эксплуатация машин и механизмов"),
    (EQUIPMENT, "Оборудование, мебель и инвентарь"),
]
# Материал тури — номининг бошидан (сўз боши): «ЦЕМЕНТ М400» — цемент, «РАСТВОР ЦЕМЕНТНЫЙ» — бошқа материал
_KIND_RULES: List[Tuple[str, re.Pattern]] = [
    (POWER, re.compile(r"^ЭЛЕКТРОЭНЕРГ")),
    (FUEL, re.compile(r"^(БЕНЗИН|КЕРОСИН|МАЗУТ|СОЛИДОЛ|ЛИТОЛ|ДИЗЕЛЬН\w*\s+ТОПЛИВ|ТОПЛИВ|ГОРЮЧ|СМАЗК|СОЛЯР"
                      r"|МАСЛ[ОА]\s+(МОТОРН|ИНДУСТР|ТРАНСФОРМ|КОМПРЕССОРН|ГИДРАВЛ|ТРАНСМИС|СМАЗ|ДИЗЕЛ|ТУРБИН))")),
    (METAL, re.compile(r"^(АРМАТУР|СТАЛ[ЬИ]|ПРОКАТ|ШВЕЛЛЕР|ДВУТАВР|УГОЛ(ОК|КИ)\s|УГОЛОК$|ПРОВОЛОК|ЧУГУН|ПОКОВК"
                       r"|ЖЕЛЕЗО|МЕТАЛЛОКОНСТРУКЦ|МЕТАЛЛОПРОКАТ|КАТАНКА|ПОЛОС[АЫ]\s+СТАЛЬН|ЛИСТ\w*\s+СТАЛЬН"
                       r"|ТРУБ\w*\s+(\w+\s+)?СТАЛЬН|ТРУБ\w*\s+(\w+\s+)?(ВОДОГАЗОПРОВОДН|ЭЛЕКТРОСВАРН|БЕСШОВН)"
                       r"|СЕТК\w*\s+(\w+\s+)?(СТАЛЬН|АРМАТУРН|СВАРН))")),
    (CEMENT, re.compile(r"^(ПОРТЛАНД)?ЦЕМЕНТ(Ы)?(\s|$|[,.(])")),
    (SAND, re.compile(r"^ПЕС(ОК|КИ)(\s|$|[,.(])")),
    (TIMBER, re.compile(r"^(ДОСК[АИ]|БРУС(ЬЯ|КИ|ОК)?(\s|$|[,.(])|ЛЕСОМАТЕРИАЛ|ПИЛОМАТЕРИАЛ|БРЕВН|ГОРБЫЛ|ЖЕРДИ)")),
    (BRICK, re.compile(r"^КИРПИЧ")),
]
_CAT_COLS = ("I", "J", "K", "L", "M")  # меҳнат, машина, материал, кабель, ускуна
_EXTRA_COLS = tuple(get_column_letter(c) for c in range(column_index_from_string("N"), column_index_from_string("Q") + 1))
_INT_NUM = re.compile(r"^\s*\d+\s*\.?\s*$")
_DOTTED_NUM = re.compile(r"^\s*\d+\s*\.\s*\d+")
DOTTED_MIN = 0.2  # ресурс қаторларининг шунчасида «1.1» — иш + ресурслари (ЛРВ) тузилмаси


# Металл: юқоридаги бошланишлардан ташқари — оғирликда (т, кг) ўлчанадиган пўлат/чўян буюмлар («УГЛОВАЯ СТАЛЬ»,
# «БОЛТЫ», «ДЕТАЛИ ЗАКЛАДНЫЕ») ва юпқа лист металл (тунукапон, профнастил) — ўлчов бирлигидан қатъи назар
_METAL_BY_MASS = re.compile(r"(СТАЛ[ЬИ]|СТАЛЬН|ЧУГУН|УГОЛ(ОК|КА|КОВ)|ШВЕЛЛЕР|ДВУТАВР|АРМАТУР|ПРОВОЛОК|ПРОКАТ|БОЛТ"
                            r"|ГВОЗД|ВИНТ|ШПИЛЬК|ГАЙК|ЭЛЕКТРОД|ПОКОВК|ДЕТАЛИ\s+ЗАКЛАДН|АНКЕРН\w*\s+ДЕТАЛ|МЕТАЛЛИЧЕСК"
                            r"|МЕТАЛЛОКОНСТР|ОЦИНКОВАН)")
_SHEET_METAL = re.compile(r"(ТУНУКАПОН|ПРОФНАСТИЛ|ПРОФЛИСТ|МЕТАЛЛОЧЕРЕПИЦ|ЛЮК\w*\s+ЧУГУН)")
_MASS_UNITS = {"Т", "ТН", "ТОНН", "ТОННА", "КГ"}


def material_kind(name, unit="") -> str:
    """Материал номи (ва бирлиги) -> компонент (``POWER`` … ``BRICK``) ёки ``OTHER_MAT``."""
    s = re.sub(r"\s+", " ", str(name or "")).strip().upper().replace("Ё", "Е")
    s = s.lstrip("\"'«( ")
    for kind, rx in _KIND_RULES:
        if rx.search(s):
            return kind
    u = re.sub(r"[\s.]", "", str(unit or "")).upper()
    if _SHEET_METAL.search(s) or (u in _MASS_UNITS and _METAL_BY_MASS.search(s)):
        return METAL
    return OTHER_MAT


# ---------------------------------------------------------------- манба қаторлари
@dataclass
class Row:
    row: int
    num: str
    code: str
    name: str
    unit: str
    qty: Optional[float]           # F (жами) бўлса — у, акс ҳолда E
    amounts: Dict[str, float]      # I..Q — транспорт қўшилмаган
    h: float

    @property
    def dotted(self) -> bool:
        return bool(_DOTTED_NUM.match(self.num))


@dataclass
class Item:
    """Ведомость объемов работ қатори: бўлим номи (``heading``) ёки иш / материал."""
    num: str = ""
    code: str = ""
    name: str = ""
    unit: str = ""
    qty: Optional[float] = None
    total: float = 0.0
    heading: bool = False
    block: bool = False  # бир нечта смета жамланганда — смета сарлавҳаси (офёртадаги сариқ қатор)


@dataclass
class Tables:
    title: str
    items: List[Item]
    components: Dict[str, Dict[str, object]]   # {kind: {"sum", "qty", "unit"}}
    costs: Dict[str, float]                    # oborudovanie, materialy, zarplata, mashina, pryamye
    percents: Dict[str, float]
    warnings: List[str] = field(default_factory=list)
    # сметаларнинг фоизлари ҳар хил бўлса — сводка рақам билан (ҳар смета ўз фоизи билан ҳисобланиб, қўшилган)
    fixed: Optional[Dict[str, float]] = None


def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _qty(v) -> Optional[float]:
    """Миқдор: сон ёки сонли матн («0,16» — эски сметаларда шундай)."""
    n = _num(v)
    if n is None and isinstance(v, str):
        n = parse_text_number(v)
    return n


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r"\s+", " ", str(v)).strip()


_ALL_COLS = column_index_from_string(_EXTRA_COLS[-1])


def read_rows(ws, start: int, end: int, name_col: int = 3, unit_col: int = 4) -> List[Row]:
    """Нархланган листнинг start..end қаторлари (``ws`` — data_only; read_only ҳам бўлади: бир ўтишда ўқилади)."""
    num_col = name_col - 2 if name_col > 2 else None
    code_col = name_col - 1 if name_col > 1 else None
    width = max(_ALL_COLS, name_col, unit_col)
    cat_idx = [(col, column_index_from_string(col) - 1) for col in _CAT_COLS + _EXTRA_COLS]
    out = []
    for r, vals in enumerate(ws.iter_rows(min_row=start, max_row=end, max_col=width, values_only=True), start=start):
        vals = tuple(vals) + (None,) * (width - len(vals))
        name, unit = _text(vals[name_col - 1]), _text(vals[unit_col - 1])
        e, f = _qty(vals[4]), _qty(vals[5])
        amounts = {col: v for col, i in cat_idx if (v := _num(vals[i]))}
        h = _num(vals[7]) or 0.0
        num = _text(vals[num_col - 1]) if num_col else ""
        code = _text(vals[code_col - 1]) if code_col else ""
        if not (name or unit or amounts or h) or (not amounts and not h and _repeated_header(num, code, name, unit)):
            continue
        out.append(Row(r, num, code, name, unit, f if f is not None else e, amounts, h))
    return out


def _repeated_header(num: str, code: str, name: str, unit: str) -> bool:
    """Ҳар саҳифа бошида такрорланган жадвал сарлавҳаси («N п.п. | Шифр | Наименование …») ёки рақамлаш
    қатори («1 | 2 | 3») — иш эмас."""
    low_name, low_unit = name.lower(), unit.lower()
    if low_name.startswith("наименование") or low_unit.startswith("единиц") or low_unit.startswith("ед. изм"):
        return True
    return (num, code, name) == ("1", "2", "3")


def object_title(ws, top: int) -> str:
    """Объект номи: жадвалдан юқоридаги энг узун матн (хизмат сўзларисиз)."""
    skip = ("ведомост", "смет", "расчет", "расчёт", "наименование", "форма", "составлен", "основани")
    best = ""
    if top <= 1:
        return best
    for vals in ws.iter_rows(min_row=1, max_row=min(top - 1, 40), max_col=12, values_only=True):
        for v in vals:
            t = _text(v)
            if len(t) > len(best) and len(t) >= 12 and not any(w in t.lower() for w in skip):
                best = t
    return best


# ---------------------------------------------------------------- ҳисоб
def _weighted(amounts: Dict[str, float], p: Dict[str, float]) -> float:
    """Қатор суммаси транспорт фоизлари билан (сводкадаги «Всего прямых затрат» ҳисоби)."""
    return (amounts.get("I", 0) + amounts.get("J", 0) + amounts.get("K", 0) * (1 + p["transport_mat"])
            + amounts.get("L", 0) * (1 + p["transport_kabel"]) + amounts.get("M", 0) * (1 + p["transport_obor"])
            + sum(amounts.get(c, 0) for c in _EXTRA_COLS))


def _is_heading(r: Row) -> bool:
    return bool(r.name) and not r.num and not r.unit and r.qty is None and not r.amounts and not r.h


def group_items(rows: List[Row], p: Dict[str, float], work_rows: Iterable[int] = ()) -> List[Item]:
    """Ведомость қаторлари. «1.1» рақамлаш бўлса — ресурслар ўз ишига қўшилади (С — алоҳида қатор); бўлмаса
    ``work_rows`` (тизим «иш сарлавҳаси» деб топганлар) дан кейинги қаторлар ўша ишники; у ҳам бўлмаса —
    ҳар қатор ўзи."""
    priced = [r for r in rows if r.unit or r.amounts]
    dotted = sum(1 for r in priced if r.dotted)
    by_number = priced and dotted / len(priced) >= DOTTED_MIN
    works = set(work_rows)
    items: List[Item] = []
    cur: Optional[Item] = None
    for r in rows:
        if _is_heading(r):
            items.append(Item(name=r.name, heading=True))
            cur = None
            continue
        weight = _weighted(r.amounts, p)
        child = (r.dotted if by_number else (not by_number and works and r.row not in works))
        if child and cur is not None:
            cur.total += weight
            continue
        cur = Item(num=r.num, code=r.code, name=r.name, unit=r.unit, qty=r.qty, total=weight)
        items.append(cur)
    # охиридаги бўш бўлимлар (остида иш йўқ) — ортиқча
    while items and items[-1].heading:
        items.pop()
    return items


def components_of(rows: List[Row], p: Dict[str, float]) -> Dict[str, Dict[str, object]]:
    """Компонентлар: {kind: {"sum", "qty", "unit"}}. Миқдор — фақат ҳамма қатори бир бирликда бўлса (меҳнат —
    чел.-ч қаторлари); «прочие», машина, ускуна — фақат сумма."""
    out = {k: {"sum": 0.0, "qty": 0.0, "units": {}} for k, _ in COMPONENTS}

    def add(kind, amount, qty=None, unit=""):
        if not amount:
            return
        c = out[kind]
        c["sum"] += amount
        if qty is not None and unit:
            c["qty"] += qty
            c["units"].setdefault(norm_unit(unit), unit.upper())
        else:
            c["units"][""] = ""

    for r in rows:
        a = r.amounts
        if a.get("I"):
            chel = is_chel_ch(r.unit)
            add(LABOR, a["I"], r.qty if chel else None, "ЧЕЛ.-Ч" if chel else "")
        add(MACHINES, a.get("J", 0))
        add(EQUIPMENT, a.get("M", 0) * (1 + p["transport_obor"]))
        mat = a.get("K", 0) * (1 + p["transport_mat"])
        if mat:
            add(material_kind(r.name, r.unit), mat, r.qty, r.unit)
        add(OTHER_MAT, a.get("L", 0) * (1 + p["transport_kabel"]) + sum(a.get(c, 0) for c in _EXTRA_COLS))
    res = {}
    for kind, c in out.items():
        units = dict(c["units"])
        if kind == LABOR:
            units.pop("", None)  # чел.-ч бўлмаган меҳнат қатори — суммада бор, соатларга қўшилмайди
        one = (len(units) == 1 and "" not in units and c["qty"]
               and kind not in (OTHER_MAT, MACHINES, EQUIPMENT, RISK))
        res[kind] = {"sum": c["sum"], "qty": c["qty"] if one else None, "unit": next(iter(units.values())) if one else ""}
    return res


def build(ws, start: int, end: int, percents: Optional[Dict[str, float]] = None, name_col: int = 3,
          unit_col: int = 4, work_rows: Iterable[int] = (), title: str = "",
          expect_pryamye: Optional[float] = None, skip_rows: Iterable[int] = ()) -> Tables:
    """``ws`` — нархланган лист (data_only). ``expect_pryamye`` — смета сводкасидаги «Всего прямых затрат»:
    фарқ бўлса — огоҳлантириш (жадваллар барибир ясалади)."""
    p = resolve_percents({k: v for k, v in (percents or {}).items() if k in resolve_percents(None)})
    skip = set(skip_rows)  # машинист меҳнати: нархи машина ичида — ведомостда алоҳида 0 қатор бўлмасин
    rows = [r for r in read_rows(ws, start, end, name_col, unit_col) if not (r.row in skip and not r.h)]
    items = group_items(rows, p, work_rows)
    comps = components_of(rows, p)
    costs = {
        "oborudovanie": comps[EQUIPMENT]["sum"],
        "zarplata": comps[LABOR]["sum"],
        "mashina": comps[MACHINES]["sum"],
    }
    costs["materialy"] = sum(comps[k]["sum"] for k in (POWER, FUEL, METAL, CEMENT, SAND, TIMBER, BRICK, OTHER_MAT))
    costs["pryamye"] = sum(costs.values())
    warnings = []
    vor_total = sum(i.total for i in items)
    if abs(vor_total - costs["pryamye"]) > 1:
        warnings.append(f"Ведомость жами ({vor_total:,.0f}) ва турлар бўйича жами ({costs['pryamye']:,.0f}) фарқ қилади")
    if expect_pryamye is not None and abs(expect_pryamye - costs["pryamye"]) > max(1.0, abs(expect_pryamye) * 1e-6):
        warnings.append(f"Смета сводкасидаги «Всего прямых затрат» ({expect_pryamye:,.0f}) ва жадваллардаги "
                        f"({costs['pryamye']:,.0f}) фарқ қилади")
    return Tables(title or object_title(ws, start), items, comps, costs, p, warnings)


def combine(parts: List[Tuple[str, Tables]], title: str = "") -> Tables:
    """Бир нечта смета — битта тендер жадвали: ведомостда ҳар смета ўз сарлавҳаси остида (тартиб — берилгандек),
    компонентлар ва сводка — йиғинди. Фоизлар ҳамма сметада бир хил бўлса — сводка формула билан, акс ҳолда
    ҳар смета ўз фоизи билан ҳисобланиб қўшилади (рақам)."""
    if not parts:
        raise ValueError("сметалар йўқ")
    if len(parts) == 1 and not title:
        return parts[0][1]
    items: List[Item] = []
    for name, t in parts:
        items.append(Item(name=name or t.title, heading=True, block=True))
        items.extend(t.items)
    comps = {}
    for kind, _label in COMPONENTS:
        cs = [t.components[kind] for _n, t in parts if t.components[kind]["sum"]]
        units = {norm_unit(c["unit"]) for c in cs}
        one = bool(cs) and all(c["qty"] for c in cs) and len(units) == 1
        comps[kind] = {"sum": sum(c["sum"] for c in cs), "qty": sum(c["qty"] for c in cs) if one else None,
                       "unit": cs[0]["unit"] if one else ""}
    costs = {k: sum(t.costs[k] for _n, t in parts) for k in parts[0][1].costs}
    first = parts[0][1].percents
    same = all(t.percents == first for _n, t in parts)
    fixed = None
    if not same:
        fixed = {}
        for _n, t in parts:
            for k, v in totals_of(t).items():
                fixed[k] = fixed.get(k, 0.0) + v
    titles = {t.title for _n, t in parts if t.title}
    warnings = [f"{name}: {w}" for name, t in parts for w in t.warnings]
    return Tables(title or (titles.pop() if len(titles) == 1 else parts[0][1].title), items, comps, costs,
                  dict(first), warnings, fixed)


# ---------------------------------------------------------------- Excel
FONT = "Times New Roman"
_THIN = Side(style="thin")
BOX = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
MONEY = "#,##0.00"
QTY = "#,##0.0000"
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
RIGHT = Alignment(horizontal="right", vertical="center")
YELLOW = PatternFill("solid", fgColor="FFFFFF00")


def _pct(v: float) -> str:
    t = f"{round(v * 100, 4):.4f}".rstrip("0").rstrip(".")
    return t.replace(".", ",")


def _cache(ws) -> Dict[str, object]:
    """Формула катакларининг тайёр натижаси: Excel'сиз кўрувчилар (телефон, Telegram) ҳам суммани кўрсин."""
    if not hasattr(ws, "tt_cache"):
        ws.tt_cache = {}
    return ws.tt_cache


def _put(ws, addr, value, *, bold=False, align=LEFT, fmt=None, box=True, size=11, cached=None):
    if cached is not None and isinstance(value, str) and value.startswith("="):
        _cache(ws)[addr] = cached
    c = ws[addr]
    if isinstance(c, MergedCell):  # бирлашган катакнинг қолган қисми — фақат чегара
        if box:
            c.border = BOX
        return c
    c.value = value
    c.font = Font(name=FONT, size=size, bold=bold)
    c.alignment = align
    if fmt:
        c.number_format = fmt
    if box:
        c.border = BOX
    return c


def _widths(ws, widths: Dict[str, float]):
    for col, w in widths.items():
        ws.column_dimensions[col].width = w


def _title(ws, text: str, last: str, row: int):
    ws.merge_cells(f"A{row}:{last}{row}")
    _put(ws, f"A{row}", text, bold=True, align=CENTER, box=False, size=12)
    ws.row_dimensions[row].height = max(30, 15 * (len(text) // 90 + 1))


def _svodka_lines(p: Dict[str, float], mixed: bool = False) -> List[Tuple[str, str]]:
    pct = (lambda key: "") if mixed else (lambda key: f" - {_pct(p[key])}%")  # noqa: E731
    return [
        ("oborudovanie", "ЗАТРАТЫ НА ОБОРУДОВАНИЕ, МЕБЕЛЬ И ИНВЕНТАРЬ"),
        ("materialy", "ЗАТРАТЫ НА СТРОИТЕЛЬНЫЕ МАТЕРИАЛЫ, ИЗДЕЛИЯ И КОНСТРУКЦИИ"),
        ("zarplata", "ЗАТРАТЫ НА ОСНОВНУЮ ЗАРАБОТНУЮ ПЛАТУ С УЧЕТОМ НАЧИСЛЕНИЙ НА СОЦИАЛЬНОЕ СТРАХОВАНИЕ"),
        ("mashina", "ЗАТРАТЫ НА ЭКСПЛУАТАЦИЮ МАШИН И МЕХАНИЗМОВ"),
        ("pryamye", "ИТОГО ПРЯМЫЕ ЗАТРАТЫ"),
        ("prochie", f"ПРОЧИЕ ЗАТРАТЫ И РАСХОДЫ ПОДРЯДЧИКА{pct('prochie')}"),
        ("strahovanie", "ЗАТРАТЫ НА СТРАХОВАНИЕ СТРОИТЕЛЬСТВА ОБЪЕКТОВ"),
        ("risk", "КОЭФФИЦИЕНТ РИСКА, ОПРЕДЕЛЯЕМЫЙ ИСХОДЯ ИЗ ПРОГНОЗИРУЕМОГО ИНДЕКСА РОСТА ЦЕН В СТРОИТЕЛЬСТВЕ НА ОЧЕРЕДНОЙ ГОД"),
        ("bez_nds", "ИТОГО СТОИМОСТЬ СТРОИТЕЛЬСТВА В ТЕКУЩИХ ЦЕНАХ"),
        ("nds", f"НДС{pct('s_nds') if not mixed else ''}"),
        ("s_nds", "ВСЕГО СТОИМОСТЬ СТРОИТЕЛЬСТВА В ТЕКУЩИХ ЦЕНАХ"),
    ]


def _svodka_values(t: Tables, col: str, first: int) -> Dict[str, object]:
    """Сводка катаклари: формула (фоизлар бир хил) ёки рақам (``t.fixed``)."""
    if t.fixed is not None:
        return dict(t.fixed)
    return {**t.costs, **_svodka_formulas(col, first, t.percents)}


def _svodka_formulas(col: str, first: int, p: Dict[str, float]) -> Dict[str, str]:
    """Сводка қаторлари формулалари; ``first`` — «оборудование» қатори."""
    r = {k: first + i for i, (k, _t) in enumerate(_svodka_lines(p))}
    c = lambda k: f"{col}{r[k]}"  # noqa: E731
    return {
        "pryamye": f"=SUM({c('oborudovanie')}:{c('mashina')})",
        "prochie": f"=({c('pryamye')}-{c('oborudovanie')})*{p['prochie']!r}",
        "strahovanie": f"=({c('pryamye')}+{c('prochie')})*{p['strahovanie']!r}",
        "risk": 0,
        "bez_nds": f"={c('pryamye')}+{c('prochie')}+{c('strahovanie')}+{c('risk')}",
        "nds": f"={c('bez_nds')}*{p['s_nds']!r}",
        "s_nds": f"={c('bez_nds')}+{c('nds')}",
    }


def totals_of(t: Tables) -> Dict[str, float]:
    """Сводка қийматлари (Python'да — текширув ва саҳифа учун)."""
    if t.fixed is not None:
        return dict(t.fixed)
    p, k = t.percents, dict(t.costs)
    k["prochie"] = (k["pryamye"] - k["oborudovanie"]) * p["prochie"]
    k["strahovanie"] = (k["pryamye"] + k["prochie"]) * p["strahovanie"]
    k["risk"] = 0.0
    k["bez_nds"] = k["pryamye"] + k["prochie"] + k["strahovanie"]
    k["nds"] = k["bez_nds"] * p["s_nds"]
    k["s_nds"] = k["bez_nds"] + k["nds"]
    return k


def vor_workbook(t: Tables) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Ведомость объемов работ"
    _widths(ws, {"A": 6, "B": 16, "C": 70, "D": 12, "E": 14, "F": 18, "G": 20})
    _put(ws, "G1", "Форма N 5", align=RIGHT, box=False)
    _title(ws, t.title, "G", 2)
    ws.merge_cells("A3:G3")
    _put(ws, "A3", "ВЕДОМОСТЬ ОБЪЕМОВ РАБОТ", bold=True, align=CENTER, box=False, size=12)
    heads = {"A": "№ п/п", "B": "Шифр номера нормативов и коды ресурсов", "C": "Тип работы", "D": "Единица измерения",
             "E": "Объем работ по проекту"}
    for col, text in heads.items():
        ws.merge_cells(f"{col}4:{col}5")
        _put(ws, f"{col}4", text, bold=True, align=CENTER)
        _put(ws, f"{col}5", None)
    ws.merge_cells("F4:G4")
    _put(ws, "F4", "Стоимость", bold=True, align=CENTER)
    _put(ws, "G4", None)
    _put(ws, "F5", "на единицу измерения", bold=True, align=CENTER)
    _put(ws, "G5", "сумма", bold=True, align=CENTER)
    for i, col in enumerate("ABCDEFG", 1):
        _put(ws, f"{col}6", i, align=CENTER)
    r = 7
    subtotals: List[str] = []
    block: Optional[Tuple[str, int]] = None  # (смета номи, биринчи қатори)
    block_sum = 0.0

    def close_block():
        nonlocal r, block_sum
        if block is None:
            return
        for col in "ABCDEF":
            _put(ws, f"{col}{r}", None)
        _put(ws, f"C{r}", f"Итого: {block[0]}", bold=True)
        _put(ws, f"G{r}", f"=SUM(G{block[1]}:G{r - 1})" if r > block[1] else 0, bold=True, align=RIGHT, fmt=MONEY,
             cached=block_sum)
        subtotals.append(f"G{r}")
        block_sum = 0.0
        r += 1

    for it in t.items:
        if it.block:
            close_block()
            ws.merge_cells(f"A{r}:G{r}")
            _put(ws, f"A{r}", it.name, bold=True, align=CENTER, size=12)
            for col in "BCDEFG":
                _put(ws, f"{col}{r}", None)
            ws[f"A{r}"].fill = YELLOW
            ws.row_dimensions[r].height = max(18, 16 * (len(it.name) // 100 + 1))
            r += 1
            block = (it.name, r)
            continue
        if it.heading:
            for col in "ABCDEFG":
                _put(ws, f"{col}{r}", None)
            _put(ws, f"C{r}", it.name, bold=True, align=CENTER)
            r += 1
            continue
        _put(ws, f"A{r}", it.num or None, align=CENTER)
        _put(ws, f"B{r}", it.code or None, align=CENTER)
        _put(ws, f"C{r}", it.name)
        _put(ws, f"D{r}", it.unit or None, align=CENTER)
        if it.qty:
            _put(ws, f"E{r}", it.qty, align=RIGHT, fmt=QTY)
            _put(ws, f"F{r}", it.total / it.qty, align=RIGHT, fmt=MONEY)
            _put(ws, f"G{r}", f"=E{r}*F{r}", align=RIGHT, fmt=MONEY, cached=it.total)
        else:  # ҳажми йўқ — фақат сумма
            _put(ws, f"E{r}", it.qty, align=RIGHT, fmt=QTY)
            _put(ws, f"F{r}", None)
            _put(ws, f"G{r}", it.total, align=RIGHT, fmt=MONEY)
        block_sum += it.total
        r += 1
    close_block()
    last = r - 1
    for col in "ABCDEF":
        _put(ws, f"{col}{r}", None)
    _put(ws, f"C{r}", "ИТОГО", bold=True)
    if len(subtotals) > 300:  # формула узунлиги чегараси (8192 белги) — «Итого: …» қаторлари йиғиндиси
        total = f'=SUMIF(C7:C{last},"Итого: *",G7:G{last})'
    elif subtotals:
        total = "=" + "+".join(subtotals)
    else:
        total = f"=SUM(G7:G{last})" if last >= 7 else 0
    _put(ws, f"G{r}", total, bold=True, align=RIGHT, fmt=MONEY, cached=sum(i.total for i in t.items))
    r += 2
    tot = totals_of(t)
    first = r
    lines = _svodka_lines(t.percents, t.fixed is not None)
    forms = _svodka_values(t, "G", first)
    for key, text in lines:
        _put(ws, f"C{r}", text, bold=key in ("pryamye", "bez_nds", "s_nds"))
        _put(ws, f"G{r}", forms.get(key), bold=key in ("pryamye", "bez_nds", "s_nds"),
             align=RIGHT, fmt=MONEY, cached=tot.get(key))
        r += 1
    ws.freeze_panes = "A7"
    _print(ws, "G")
    return wb


def components_workbook(t: Tables) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Ведомость компонентов"
    _widths(ws, {"A": 6, "B": 44, "C": 14, "D": 16, "E": 18, "F": 20})
    _title(ws, t.title, "F", 1)
    ws.merge_cells("A2:F2")
    _put(ws, "A2", "ВЕДОМОСТЬ КОМПОНЕНТОВ", bold=True, align=CENTER, box=False, size=12)
    heads = ["№ п/п", "Наименование компонента", "Единица измерения", "Объем работ по проекту",
             "на единицу измерения", "сумма"]
    for i, text in enumerate(heads):
        _put(ws, f"{'ABCDEF'[i]}4", text, bold=True, align=CENTER)
        _put(ws, f"{'ABCDEF'[i]}5", i + 1, align=CENTER)
    r = 6
    for n, (kind, label) in enumerate(COMPONENTS, 1):
        c = t.components[kind]
        _put(ws, f"A{r}", n, align=CENTER)
        _put(ws, f"B{r}", label)
        _put(ws, f"C{r}", c["unit"] if c["qty"] else None, align=CENTER)
        _put(ws, f"D{r}", c["qty"], align=RIGHT, fmt=QTY)
        _put(ws, f"E{r}", f"=F{r}/D{r}" if c["qty"] else None, align=RIGHT, fmt=MONEY,
             cached=c["sum"] / c["qty"] if c["qty"] else None)
        _put(ws, f"F{r}", c["sum"], align=RIGHT, fmt=MONEY)
        r += 1
    for col in "ACDE":
        _put(ws, f"{col}{r}", None)
    _put(ws, f"B{r}", "ИТОГО ПРЯМЫЕ ЗАТРАТЫ", bold=True)
    _put(ws, f"F{r}", f"=SUM(F6:F{r - 1})", bold=True, align=RIGHT, fmt=MONEY,
         cached=sum(c["sum"] for c in t.components.values()))
    _print(ws, "F")
    return wb


def svodka_workbook(t: Tables) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Сводная таблица"
    _widths(ws, {"A": 8, "B": 60, "C": 22})
    _put(ws, "C1", "Форма 4", align=RIGHT, box=False)
    _title(ws, t.title, "C", 2)
    ws.merge_cells("A4:C4")
    _put(ws, "A4", "СВОДНАЯ ТАБЛИЦА", bold=True, align=CENTER, box=False, size=12)
    _put(ws, "A6", "№ п/п", bold=True, align=CENTER)
    _put(ws, "B6", "Наименование расходов", bold=True, align=CENTER)
    _put(ws, "C6", "Стоимость\nв текущих ценах", bold=True, align=CENTER)
    ws.row_dimensions[6].height = 32
    for i, col in enumerate("ABC", 1):
        _put(ws, f"{col}7", i, align=CENTER)
    ws.merge_cells("A8:C8")
    _put(ws, "A8", "Общая стоимость строительно-монтажных работ", bold=True, align=CENTER)
    _put(ws, "B8", None)
    _put(ws, "C8", None)
    first = 9
    forms = _svodka_values(t, "C", first)
    tot = totals_of(t)
    for n, (key, text) in enumerate(_svodka_lines(t.percents, t.fixed is not None)):
        r = first + n
        bold = key in ("pryamye", "bez_nds", "s_nds")
        _put(ws, f"A{r}", n + 1, align=CENTER)
        _put(ws, f"B{r}", text, bold=bold)
        _put(ws, f"C{r}", forms.get(key), bold=bold, align=RIGHT, fmt=MONEY, cached=tot.get(key))
    _print(ws, "C")
    return wb


def _print(ws, last: str):
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True


FILES = (
    ("Ведомость объемов работ.xlsx", vor_workbook),
    ("Ведомость компонентов.xlsx", components_workbook),
    ("Сводная таблица.xlsx", svodka_workbook),
)


def workbooks_bytes(t: Tables) -> List[Tuple[str, bytes]]:
    """Учта .xlsx; формулаларнинг натижаси ҳам ёзилади (Excel очмасдан кўрилганда сумма бўш чиқмасин)."""
    out = []
    with tempfile.TemporaryDirectory(prefix="tender_tables_") as tmp:
        for n, (name, make) in enumerate(FILES):
            wb = make(t)
            path = Path(tmp) / f"{n}.xlsx"
            wb.save(path)
            write_cached_values(path, {ws.title: _cache(ws) for ws in wb.worksheets})
            out.append((name, path.read_bytes()))
    return out


def from_file(path, sheet: str, start: int, end: int, **kw) -> Tables:
    wb = load_workbook(path, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
    return build(ws, start, end, **kw)
