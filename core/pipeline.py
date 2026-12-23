"""Narxlash jarayoni: ``run(local, res, opts) -> Result`` va CLI.

python -m core.pipeline local.xlsx res.xlsx -o out.xlsx --fuzzy 95 [--mode smart|compat]

Ikki rejim:
* ``compat`` — eski ``.pyw`` dastur bilan aynan bir xil natija (etalon testlar uchun);
* ``smart`` — reja §4 tuzatishlari: ustunlar va ma'lumot oralig'i sarlavha bo'yicha topiladi,
  ish sarlavhalari va mashinist mehnati 0, H formulasi xatoga chidamli, svodka smeta pastidagi
  «СОСТАВИЛ» qatorlaridan keyin yoziladi. Narx QAT'IY: faqat nom aynan mos kelsa va birlik bir
  xil bo'lsa. Ўхшаш / ШАБҲАЛИ / boshqa birlik / narxsiz / topilmagan qatorlarda G ga matn
  yoziladi va Excel'da qizil bo'ladi (taklif faqat LOG'da) — smetachi narxni o'zi kiritadi.
"""
import argparse
import json
from copy import copy
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.cell import coordinate_from_string

from . import convert
from .brand import stamp_file
from .classify import (
    CABLE, COLUMN_KIND, EQUIPMENT, KIND_COLUMN, OTHER, is_chel_ch, is_machinists_labor, is_workers_row, name_hint, row_kind,
)
from .columns import LayoutError, detect_local_columns, num as as_number, prepare_local
from .detect import _is_numbering_row, cell_value, detect_layout, override_layout
from .xlfast import lean_load
from .log_sheet import LOG_TITLE, log_row, write_log
from .matcher import AMBIGUOUS, EXACT, FUZZY, NOT_FOUND, Match, ResourceIndex
from .normalize import fold_name, name_unit_key, norm_cipher, norm_code, norm_name, norm_unit, unit_key
from .tender import tender_prices
from .baselookup import BaseLookup
from .blocks import find_blocks, pick_by_block
from .svodka import (
    DEFAULT_PERCENTS, XlError, make_evaluator, parse_text_number, resolve_percents, write_svodka,
)
from .writer import (
    AMOUNT_COL, AMOUNT_HEADER, copy_sheet, PRICE_COL, PRICE_HEADER, SMART_NUM_FMT, SUM_COLS, SheetWriter, amount_formula, target_column, fit_number_columns, mark_unpriced, restore_header_footer, write_cached_values, restore_merged_styles, safe_amount_formula,
    write_priced_rows, write_sum_row,
)
from django.utils.translation import gettext_noop as _noop

NOT_FOUND_TEXT = "ТОПИЛМАДИ"  # i18n: ok
AMBIGUOUS_TEXT = "ШАБҲАЛИ"  # i18n: ok
CHECK_TEXT = "ТЕКШИРИНГ"   # smart: aniq mos kelmadi, smetachi narxni o'zi kiritadi · i18n: ok
NO_PRICE_TEXT = "НАРХ ЙЎҚ"  # i18n: ok

# smart rejimdagi qo'shimcha statuslar
NO_PRICE = "NO_PRICE"          # resursda bor, lekin narx raqam emas («--»)
WORK_HEADER = "WORK_HEADER"    # ish sarlavhasi: ostida resurslar bor, o'zi narxlanmaydi
MACHINIST = "MACHINIST"        # mashinist mehnati: narxi mashina-soat narxi ichida
UNIT_MISMATCH = "UNIT_MISMATCH"  # nom aniq, lekin birlik boshqa — narx yozilmaydi
MANUAL = "MANUAL"              # smetachi narxni o'zi kiritgan yoki taklifni tasdiqlagan
CLEARED = "CLEARED"            # birligi yo'q «ТОПИЛМАДИ» (bo'lim nomi va sh.k.) — smetachi tozalagan: G/H bo'sh
BASE = "BASE"                  # RES narxlay olmadi — ресурс базасидан (kod bo'yicha, viloyat va davr medianasi)

# smart: G da yozuv qoladigan (narxlanmagan) holatlar — 1-bosqichda smetachi ko'rib chiqadi
UNPRICED_STATUSES = (NOT_FOUND, FUZZY, AMBIGUOUS, UNIT_MISMATCH, NO_PRICE)
NEAR_SECTION_SCORE = 0.85  # topilmaganning yaqin resursi shunchalik o'xshash bo'lsa — uning RES bo'limi L/M taklifi

MODES = ("smart", "compat")
EMPTY_ROWS_AFTER = 5  # smart: svodkadan keyin shuncha bo'sh qator ko'rinadi, pasti yashiriladi
LOCAL_NAME_COL = 3  # C, birlik D (compat)
RES_NAME_COL = "D"  # birlik E (compat: foydalanuvchi C oldiga bo'sh ustun qo'shadi)
RES_PRICE_COL = "G"


@dataclass
class Options:
    fuzzy_percent: int = 95
    ambiguity_delta: float = 0.01
    mode: str = "compat"            # "compat" | "smart"
    local_sheet: Optional[str] = None  # None -> 1-list (eski dastur kabi)
    res_sheet: Optional[str] = None
    soffice: Optional[str] = None      # LibreOffice yo'li (.xls uchun)
    output_path: Optional[Path] = None
    percents: Optional[Dict[str, float]] = None  # smart: svodka foizlari (ulush), None -> standart
    categories: Optional[Dict[int, str]] = None  # smart: qo'lda kategoriya {qator: "I".."M"}
    prices: Optional[Dict[int, float]] = None    # smart: qo'lda narx / tasdiqlangan taklif {qator: narx}
    log_title: Optional[str] = None              # LOG list nomi (bir faylda bir nechta lokal narxlanganda)
    active_sheet: Optional[str] = None           # smart: fayl qaysi listda ochilsin (standart: narxlangan lokal)
    column_names: Optional[Dict[str, str]] = None  # smart: ustun nomlari {"K": "…", "N": "Монтаж"}; N.. — qo'shilgan
    cleared: Optional[List[int]] = None  # smart: «ТОПИЛМАДИ» so'zi olib tashlangan qatorlar (birligi bor — qizil qoladi)
    marked: Optional[List[int]] = None  # smart: sariq — so'z olinadi, G qizil emas sariq («ko'rib chiqildi»)
    auto_clear: bool = False  # smart: birligi ham, taklifi ham yo'q qatorlar (bo'lim nomlari) o'zi tozalanadi
    local_columns: Optional[dict] = None  # smart: smetachi ko'rsatgan lokal ustun/qatorlari (detect.override_layout)
    res_columns: Optional[dict] = None    # smart: resurs listi uchun xuddi shunday
    # smart: ресурс базаси {kod: {"price", "n", "unit_key", "category"}} — RES narxlay olmagan qatorlar kod bo'yicha
    base_prices: Optional[Dict[str, dict]] = None
    base_label: str = ""  # «Тошкент ш. · 2026-4» — LOG izohi uchun
    # smart: базадан қидириш (core.baselookup): тиниш белгиларисиз мослик — нарх ёзилади; ўхшаш ном (0..1, 0 —
    # ўчиқ) — фақат «яқин ресурс» таклифи. Панел «Созламалар» → «Ресурс базаси»
    base_loose: bool = True
    base_near_min: float = 0.0
    # smart: ускуна ва кабель базаси (core.lmbase.LMBase) — L/M таклифи учун (RES бўлими бўлмаганда)
    lm_base: Optional[object] = None
    # smart: ресурс базасида L/M (кабель, ускуна) деб белгиланган қатор: True — дарҳол шу устунга (сукут),
    # False — фақат таклиф: 2-босқичда кўрсатилади, фойдаланувчи ўзи ўтказади (созламалар «Ускуна ва кабель»)
    lm_auto: bool = True
    # LOG листида «mhisobot.uz тизимида тайёрланди» ёзуви (панел «Созламалар» → «Тайёр файллар»); файл
    # хусусиятларидаги белги (core.brand.stamp_file) эса доим
    brand: bool = False
    # moslashtirish natijalari fayli (JSON): qayta hisoblashda RES bilan solishtirish takrorlanmaydi. Natija
    # o'zgarmaydi — RES mazmuni yoki moslashtirish kodi o'zgarsa, saqlangani ishlatilmaydi (matcher.fingerprint)
    match_cache: Optional[Path] = None
    # жараён: ``progress(босқич, бажарилди, жами)`` — саҳифада «12 400 / 20 855 қатор» (чақирувчи сийраклаштиради)
    progress: Optional[Callable[[str, int, int], None]] = None


READING, PRICING, WRITING, SAVING = "read", "price", "write", "save"


@dataclass
class Result:
    output_path: Path
    stats: Dict[str, int]
    problems: List[dict]
    totals: Dict[str, object]  # son yoki XlError ("#VALUE!" ...)
    local_sheet: str = ""
    start_row: int = 0
    end_row: int = 0
    sum_row: int = 0
    svodka_start: int = 0
    log: List[list] = field(default_factory=list)
    rows: List[dict] = field(default_factory=list)  # start..end: g, h (hisoblangan), kind, status
    mode: str = "compat"
    warnings: List[str] = field(default_factory=list)
    columns: Dict[str, str] = field(default_factory=dict)  # qaysi ustunlar ishlatildi
    percents: Dict[str, float] = field(default_factory=dict)  # svodkada ishlatilgan foizlar
    categories: Dict[int, str] = field(default_factory=dict)  # qo'llangan qo'lda kategoriyalar
    prices: Dict[int, float] = field(default_factory=dict)  # qo'llangan qo'lda narxlar
    cached_values: Dict[str, Dict[str, object]] = field(default_factory=dict)  # {list: {manzil: natija}}
    res_sections: List[dict] = field(default_factory=list)  # smart: RES bo'limlari tartibda (sayt jadvali uchun)
    extra_columns: List[Tuple[str, str]] = field(default_factory=list)  # smart: smetachi qo'shgan ustunlar
    tail_removed: int = 0  # smart: «ИТОГО ПО ЛОКАЛЬНОЙ…» qismidan o'chirilgan qatorlar soni
    cleared: List[int] = field(default_factory=list)  # smart: «ТОПИЛМАДИ» olib tashlangan qatorlar
    marked: List[int] = field(default_factory=list)  # smart: ulardan sariq belgilanganlari
    checks: List[dict] = field(default_factory=list)  # narxlashdan keyingi tekshiruv: {"row", "problem"} — bo'sh bo'lishi kerak
    # smart: natija faylini qayta narxlamasdan yamash uchun (``core.patch``): biz yozgan kataklar, formulalar o'qigan
    # asl qiymatlar, svodka manzillari … Narx o'zgarsa, formulalar shu bilan qayta hisoblanadi
    calc_kit: dict = field(default_factory=dict)


@dataclass
class _Priced:
    g: Dict[int, object]
    log_rows: List[list]
    start: int
    end: int
    status: Dict[int, str]
    notes: Dict[int, str] = field(default_factory=dict)
    zero_rows: set = field(default_factory=set)
    unit_mismatch: int = 0
    suggestions: Dict[int, object] = field(default_factory=dict)  # smart: taklif narxi (yozilmaydi)
    sections: Dict[int, tuple] = field(default_factory=dict)  # smart: aniq topilgan resursning RES bo'limi
    orig_status: Dict[int, str] = field(default_factory=dict)  # smart: qo'lda narxdan oldingi status
    positions: Dict[int, tuple] = field(default_factory=dict)  # smart: mos resurs RES da qayerda (bo'lim, qator)
    header_row: Optional[int] = None  # smart: jadval sarlavhasi qatori (ustun nomlari shu yerga)
    numbering_row: Optional[int] = None  # smart: «1 2 3 …» qatori (filtr shu yerdan)
    cleared: set = field(default_factory=set)  # smart: «ТОПИЛМАДИ» olib tashlangan qatorlar
    near: Dict[int, dict] = field(default_factory=dict)  # smart: topilmaganga eng yaqin RES resursi
    # smart: aniq topilmagan qatorning o'xshash (taklif qilingan yoki narxi olingan) RES resursi qaysi bo'limda —
    # {qator: (tur, bo'lim sarlavhasi, resurs nomi)}; L/M taklifi uchun (uskuna RES'da «ОБОРУДОВАНИЕ»da tursa)
    near_sections: Dict[int, tuple] = field(default_factory=dict)


def default_output_path(local_path: Path) -> Path:
    ext = ".xlsm" if local_path.suffix.lower() == ".xlsm" else ".xlsx"
    return local_path.with_name(f"{local_path.stem}_narxlandi{ext}")


def _pick_sheet(wb, name: Optional[str]):
    if name is None:
        return wb.worksheets[0]
    if name not in wb.sheetnames:
        raise ValueError(f"'{name}' listi topilmadi. Bor listlar: {', '.join(wb.sheetnames)}")
    return wb[name]


# Katak qiymatini o'qiydi, lekin ws.cell() kabi yangi katak yaratmaydi (aks holda writer
# uni «faylda bor» deb o'ylab, qator uslubini bermay qo'yadi).
_peek = cell_value


def _check_priced(written: Dict[str, object], rows: List[dict], start: int, end: int, ln: int, lu: int) -> List[dict]:
    """Narxlashdan keyingi tekshiruv — xato natija «тайёр» bo'lib ketmasin:
    manba ustunlar (nom, birlik, E/F miqdorlar) ustidan yozilmagan; har bir narxlangan qatorda
    H = miqdor × G; H kategoriya ustuniga (I…M) tushgan."""
    out = []
    keep = {ln, lu, 5, 6}
    for addr in written:
        col, r = coordinate_from_string(addr)
        if start <= r <= end and column_index_from_string(col) in keep:
            out.append({"row": r, "kind": "overwrite", "problem": _noop("{0} — манба устуни (номи, бирлиги ёки миқдори) устидан ёзилди").format(addr)})
    for row in rows:
        r = row["row"]
        g = as_number(row["g"])
        if f"H{r}" not in written or not g:
            continue
        q = as_number(row["qty"])
        if q is None:
            out.append({"row": r, "kind": "no_qty", "problem": _noop("нарх бор ({0}), лекин миқдори йўқ ёки сон эмас ({1!r}) — H = 0").format(row['g'], row['qty'])})
            continue
        h, expected = as_number(row["h"]), q * g
        if h is None or abs(h - expected) > max(0.5, abs(expected) * 1e-6):
            out.append({"row": r, "kind": "amount", "problem": _noop("H = {0}, кутилгани {1:,.2f} (миқдор {2:g} × нарх {3:g})").format(row['h'], expected, q, g)})
        elif written.get(f"{row['category']}{r}") != f"=H{r}":
            out.append({"row": r, "kind": "column", "problem": _noop("сумма {0} устунига тушмади").format(row['category'])})
    return out


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _as_price(v) -> Optional[float]:
    """Smart: son yoki raqamli matn («29818,17») -> son; «--», bo'sh -> None."""
    if _is_number(v):
        return v
    if isinstance(v, str):
        return parse_text_number(v)
    return None


def run(local_path, res_path, opts: Optional[Options] = None) -> Result:
    opts = opts or Options()
    if opts.mode not in MODES:
        raise ValueError(f"Noma'lum rejim: {opts.mode}. Bor rejimlar: {', '.join(MODES)}")
    if res_path is None and opts.mode != "smart":
        raise ValueError(_noop("Ресурс файлисиз фақат smart режимда нархлаш мумкин"))
    local_path = Path(local_path)
    res_path = Path(res_path) if res_path is not None else None
    out_path = Path(opts.output_path) if opts.output_path else default_output_path(local_path)

    with tempfile.TemporaryDirectory(prefix="narxlash_") as tmp:
        local_xlsx = convert.ensure_xlsx(local_path, Path(tmp) / "local", opts.soffice)
        res_xlsx = convert.ensure_xlsx(res_path, Path(tmp) / "res", opts.soffice) if res_path else None
        return _run_xlsx(local_xlsx, res_xlsx, out_path, opts)


def _load_match_cache(index: ResourceIndex, path: Optional[Path]) -> int:
    """Saqlangan moslashtirish natijalari (nechtasi olindi). Fayl yo'q, buzuq yoki boshqa RES niki — 0."""
    if not path:
        return 0
    try:
        return index.import_cache(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return 0


def _save_match_cache(index: ResourceIndex, path: Optional[Path], loaded: int):
    """Yangi natija qo'shilgan bo'lsa yoziladi (vaqtinchalik fayl orqali — yarim yozilgan fayl qolmaydi).
    Yozilmasa ham narxlash to'xtamaydi: keyingi safar shunchaki qayta solishtiriladi."""
    if not path or len(index._cache) <= loaded:
        return
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(index.export_cache(), ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except (OSError, TypeError, ValueError):
        tmp.unlink(missing_ok=True)


def _run_xlsx(local_xlsx: Path, res_xlsx: Path, out_path: Path, opts: Options) -> Result:
    smart = opts.mode == "smart"
    warnings: List[str] = []
    columns: Dict[str, str] = {}
    progress = opts.progress or (lambda *_a: None)
    progress(READING, 0, 0)

    # --- resurs indeksi (RES yo'q — bo'sh: hamma qator ресурс базасидан yoki qo'lda) ---
    wb_res = load_workbook(res_xlsx, data_only=True, keep_links=False) if res_xlsx else None
    ws_res = _pick_sheet(wb_res, opts.res_sheet) if wb_res else None
    res_layout = override_layout(ws_res, detect_layout(ws_res, need_price=True, stop_at_total=False),
                                 opts.res_columns, need_price=True) if smart and ws_res else None
    if ws_res is None:
        index = ResourceIndex({})
    elif smart and (res_layout is None or res_layout.price_col is None):
        # тахмин қилмаймиз (аввал D / E / G олинарди — тасодифан тўғри чиқарди): смета­чи ўзи кўрсатади,
        # кўрсатгани эслаб қолинади ва шундай RES кейин келса ўзи ўқилади
        what = _noop("сарлавҳаси («Наименование», «Ед. изм.»)") if res_layout is None else _noop("нарх устуни")
        raise LayoutError(_noop("«{0}» RES листида {1} топилмади — тахмин билан нархланмади. Объект саҳифасида «Устунларни тузатиш» → шу листнинг «тузатиш» тугмаси: ном, бирлик ва нарх устунини кўрсатинг (Excel кўринишида босиб танлаш мумкин). Кўрсатганингиз эслаб қолинади.").format(ws_res.title, what))
    if ws_res is None:
        pass
    elif res_layout:
        warnings += res_layout.warnings
        # шифр устуни — «Шифр … коды ресурсов» (Форма 5 / 6а: B) — локалда ҳам шу жойда бўлса солиштирилади
        index = ResourceIndex.from_sheet(ws_res, res_layout.name_col, res_layout.price_col,
                                         res_layout.unit_col, res_layout.data_start, res_layout.data_stop,
                                         code_col=CODE_COL if smart and res_layout.name_col > CODE_COL else None)
        columns.update(res_name=get_column_letter(res_layout.name_col), res_unit=get_column_letter(res_layout.unit_col),
                       res_price=get_column_letter(res_layout.price_col))
    else:
        index = ResourceIndex.from_sheet(ws_res, RES_NAME_COL, RES_PRICE_COL)
        columns.update(res_name=RES_NAME_COL, res_unit="E", res_price=RES_PRICE_COL)
    index.fold = smart  # «ВОLIХ» (kirill) = «BOLIX», «Д±5» = «Д=5» — aniq moslik (compat: eski dasturdek)
    if not smart and wb_res:
        wb_res.close()  # smart: RES listi natija fayliga ham qo'shiladi (LOG dan keyin)

    # --- lokal ---
    keep_vba = local_xlsx.suffix.lower() == ".xlsm"
    try:
        wb = load_workbook(local_xlsx, keep_vba=keep_vba)
    except ET.ParseError:
        # boshqa fayllarga havolalar (externalLink) buzuq — LibreOffice o'girgan ayrim .xls'larda. Havolasiz ochiladi:
        # boshqa faylga ishora qilgan formulalar (bo'lsa) natijada xato ko'rsatishi mumkin, qolgani o'zgarmaydi
        wb = load_workbook(local_xlsx, keep_vba=keep_vba, keep_links=False)
    restore_merged_styles(wb, local_xlsx)
    ws = _pick_sheet(wb, opts.local_sheet)
    sheet_titles = list(wb.sheetnames)
    # Excel ko'rsatgan qiymatlar: lokal ustunlari shular bo'yicha aniqlanadi, miqdorlar E/F ga keltiriladi
    # (o'qilgan sarlavha boshqacha yozilgan yoki yo'q bo'lsa ham); keyin svodka hisobi ham shu varaqdan
    wb_vals = lean_load(local_xlsx, data_only=True, keep_links=False)  # фақат қийматлар (чегарасиз — тез)
    ws_vals = wb_vals[ws.title]
    local_cols = detect_local_columns(ws_vals, opts.local_columns if smart else None)
    # тендер таҳлили учун сметанинг ўз нархлари — prepare_local G/H ни тозалашидан олдин
    tender = tender_prices(ws_vals, local_cols) if smart else {}
    if local_cols is not None:
        warnings += prepare_local(ws, ws_vals, local_cols)
    threshold = int(max(80, min(100, opts.fuzzy_percent))) / 100.0

    loaded = _load_match_cache(index, opts.match_cache)
    if smart:
        # sariq belgilangan qator ham «ТОПИЛМАДИ» so'zi olib tashlangan qator — faqat rangi boshqa
        to_clear = sorted({int(r) for r in (opts.cleared or [])} | {int(r) for r in (opts.marked or [])})
        priced, ln, lu = _price_smart(ws, index, threshold, opts.ambiguity_delta, warnings, opts.prices, to_clear,
                                      auto_clear=opts.auto_clear,
                                      layout=local_cols.as_layout() if local_cols else None,
                                      base=opts.base_prices, base_label=opts.base_label,
                                      base_loose=opts.base_loose, base_near_min=opts.base_near_min,
                                      progress=progress,
                                      res_blocks=find_blocks(ws_res, res_layout) if index.alts else None)
    else:
        ln, lu = LOCAL_NAME_COL, LOCAL_NAME_COL + 1
        priced = _price_compat(ws, index, threshold, opts.ambiguity_delta)
    _save_match_cache(index, opts.match_cache, loaded)
    columns.update(local_name=get_column_letter(ln), local_unit=get_column_letter(lu))
    start_r, end_r = priced.start, priced.end

    default_kinds = {r: row_kind(_peek(ws, r, ln), _peek(ws, r, lu)) for r in range(start_r, end_r + 1)}
    lm_from_base = set()
    if smart:
        # Kategoriya (I/J/K/L/M) resurs faylidagi bo'lim bo'yicha joylanadi: aniq topilgan resurs
        # «ОБОРУДОВАНИЕ» da bo'lsa — M, «…МАТЕРИАЛЬНЫЕ/МАТЕРИАЛЫ…» — K, «…МАШИНЫ…» — J,
        # «ТРУДОВЫЕ…» — I, «КАБЕЛ…» — L. Birlik bo'yicha taxmin faqat bo'lim topilmaganda ishlaydi.
        # Ish sarlavhasi va mashinist mehnati (status WORK_HEADER/MACHINIST) 0 bo'lib qoladi.
        # RES bo'limidagi L/M (kabel, uskuna) o'zi qo'yilmaydi — faqat taklif: smetachi tasdiqlab o'tkazadi.
        # Ресурс базасидан нархланган қатор эса базадаги турида (L/M ни админ базада бирма-бир ўзи белгилайди) —
        # дарҳол шу устунга, тасдиқ кутмайди.
        for r, section in priced.sections.items():
            if (start_r <= r <= end_r and priced.status.get(r) not in (WORK_HEADER, MACHINIST)
                    and (section[0] not in (CABLE, EQUIPMENT) or (section[1] == BASE_SECTION and opts.lm_auto))):
                if section[0] in (CABLE, EQUIPMENT) and default_kinds[r] != section[0]:
                    lm_from_base.add(r)  # ресурс базасидаги тури бўйича ўзи ўтди — сайтда шундай кўрсатилади
                default_kinds[r] = section[0]
    kinds = dict(default_kinds)
    applied_categories: Dict[int, str] = {}
    category_hints: Dict[int, tuple] = {}
    extra_columns = extra_columns_of(opts.column_names) if smart else []
    if smart:
        extra_letters = {c for c, _n in extra_columns}
        for r, col in (opts.categories or {}).items():
            r = int(r)
            if col not in COLUMN_KIND and col not in extra_letters:
                raise ValueError(f"Noma'lum kategoriya: {col!r} (I, J, K, L, M yoki qo'shilgan ustun bo'lishi kerak)")
            if start_r <= r <= end_r:
                kinds[r] = COLUMN_KIND.get(col, col)
                applied_categories[r] = col
        category_hints = _category_hints(ws, priced, default_kinds, ln, opts.lm_base, base_lm_auto=opts.lm_auto)

    # L…Q (va qo'shilgan) ustunlarda lokalning o'z yozuvi bor kataklar — Excel'ni yamashda ularga tegilmaydi
    lm_orig = []
    if smart:
        lm_cols = [column_index_from_string(c) for c in SUM_COLS[4:]] + [column_index_from_string(c) for c, _n in extra_columns]
        for r in range(start_r, end_r + 1):
            for c in lm_cols:
                cell = ws._cells.get((r, c))
                if cell is not None and cell.value is not None:
                    lm_orig.append(f"{get_column_letter(c)}{r}")

    # --- yozish ---
    progress(WRITING, 0, 0)
    w = SheetWriter(ws)
    if smart:
        w.num_fmt = SMART_NUM_FMT
    write_priced_rows(w, start_r, end_r, priced.g, kinds, safe_amount_formula if smart else amount_formula,
                      skip={r for r, st in priced.status.items() if st == CLEARED}, keep=getattr(priced, "repeats", ()),
                      progress=lambda done, total: progress(WRITING, done, total))
    progress(WRITING, 0, 0)  # ramka tayyor — qolgani (LOG, svodka) sonsiz: «20 000 / 20 855» da qotib turmasin
    sum_row = end_r + 1
    write_sum_row(w, sum_row, start_r, end_r, extra=[c for c, _n in extra_columns])
    # compat: svodka darhol sum qatoridan keyin (pastki «СОСТАВИЛ» ustiga tushishi mumkin);
    # smart: «ИТОГО ПО ЛОКАЛЬНОЙ РЕСУРСНОЙ ВЕДОМОСТИ» qismi (resurslar ro'yxati, «СОСТАВИЛ») olib
    # tashlanadi va svodka sum qatoridan keyin keladi — smetachi qo'lda shunday qiladi.
    # Bunday qism bo'lmasa — listdagi oxirgi to'ldirilgan qatordan keyin, bitta bo'sh qator qoldirib.
    tail_removed = 0
    if smart:
        tail = _local_total_row(ws, sum_row + 1)
        if tail:
            tail_removed = _drop_rows_from(ws, sum_row + 1)
            svodka_start = sum_row + 1
        else:
            svodka_start = _last_content_row(ws) + 2
    else:
        svodka_start = sum_row + 1
    percents = resolve_percents(opts.percents) if smart else dict(DEFAULT_PERCENTS)
    svodka_cells = write_svodka(w, svodka_start, sum_row, percents, smart=smart, extra=extra_columns)
    if smart:
        # «ТОПИЛМАДИ» so'zi olib tashlangan, birligi bor qatorlar: G bo'sh, lekin narx yozilguncha qizil
        # sariq — smetachi «ko'rib chiqildi» deb belgilagan: narx yozilguncha sariq (qizil emas)
        marked = {int(r) for r in (opts.marked or [])} & priced.cleared
        mark_unpriced(ws, start_r, end_r, blank_rows=sorted(r for r in priced.cleared - marked if priced.status.get(r) == NOT_FOUND),
                      yellow_rows=sorted(marked))
        if priced.header_row:
            names = {PRICE_COL: PRICE_HEADER, AMOUNT_COL: AMOUNT_HEADER}
            given = {col: name for col, name in (opts.column_names or {}).items()
                     if name and (col in names or col in COLUMN_KIND or col in extra_letters)}
            names.update(given)
            head, num = priced.header_row, priced.numbering_row
            last_col = max(SUM_COLS + list(extra_letters), key=column_index_from_string)
            # Sarlavha qatorlari (raqamlashdan yuqori) rangi summa ustunida tugaydi; I.. ustunlarga faqat
            # smetachi bergan nom yoziladi. Raqamlash (filtr) qatori esa oxirgi ustungacha: rang va 7, 8 … 17.
            _write_table_header(w, range(head, num or head + 1), AMOUNT_COL, names, forced=set(given))
            if num and num - 1 > head:
                for col in (PRICE_COL, AMOUNT_COL):
                    _merge_down(ws, col, head, num - 1)  # «Цена»/«Сумма» butun sarlavha balandligida
            for col in sorted(given, key=column_index_from_string):
                if column_index_from_string(col) > column_index_from_string(AMOUNT_COL):
                    _write_table_header(w, range(head, head + 1), col, {col: given[col]}, forced={col}, first_col=col)
            if num:
                _write_table_header(w, range(num, num + 1), last_col, numbering=num)
            # Filtr raqamlash qatorida (bo'lmasa sarlavhada), oxirgi resurs qatorigacha — sum qatori va svodka tashqarida
            ws.auto_filter.ref = f"A{num or head}:{last_col}{end_r}"
    write_log(wb, priced.log_rows, smart=smart, title=opts.log_title or LOG_TITLE, brand=opts.brand)
    if smart:
        # LOG dan keyin — narxlar olingan resurs listi (smetachi Excel'da solishtiradi). Lokal faylning
        # o'zida shu nomli list bo'lsa (lokal va resurs bitta faylda) — u allaqachon bor, qayta qo'shilmaydi.
        if ws_res is not None:
            if ws_res.title not in wb.sheetnames:
                copy_sheet(ws_res, wb, ws_res.title)
            wb_res.close()
    if smart:
        # Fayl narxlangan listda ochilsin: manba fayl boshqa (narxlanmagan) listda saqlangan bo'lishi mumkin,
        # shunda smetachi ochganda «hammasi bo'sh» deb o'ylaydi.
        target = wb[opts.active_sheet] if opts.active_sheet in wb.sheetnames else ws
        # Yashirin list narxlangan bo'lsa — ko'rinadigan qilinadi (aks holda Excel uni faol qila olmaydi
        # va smetachi natijani ko'rmaydi)
        for sheet in {ws, target}:
            if sheet.sheet_state != "visible":
                sheet.sheet_state = "visible"
        for sheet in wb.worksheets:
            sheet.sheet_view.tabSelected = sheet is target
        wb.active = target

    # --- svodka summalari (Excel saqlagan qiymatlar + biz yozgan formulalar) ---
    looked: Dict[str, object] = {}  # formulalar o'qigan asl qiymatlar (E/F miqdorlar …) — ``calc_kit`` uchun

    def lookup(addr):
        v = ws_vals[addr].value
        looked[addr] = v
        return v

    ev = make_evaluator(w.written, lookup)
    totals = {key: ev.value(addr) for key, addr in svodka_cells.items()}

    # Sahifada ko'rsatish uchun: har bir qator Excel'da qanday chiqishi
    log_by_row = {row[0]: row for row in priced.log_rows}
    rows = []
    for r in range(start_r, end_r + 1):
        log = log_by_row.get(r)
        status = priced.status.get(r, "")
        rows.append({
            "row": r,
            "name": _peek(ws, r, ln),
            "unit": _peek(ws, r, lu),
            "qty": _quantity(ws_vals, r),
            # сметадаги кўриниши (смета­чи Excel билан солиштириши учун): № п.п., шифр, миқдор бирликка/жами
            "num": _peek(ws, r, 1) if ln > 1 else None,
            "code": _peek(ws, r, 2) if ln > 2 else None,
            "qty_unit": ws_vals.cell(row=r, column=5).value,
            "qty_total": ws_vals.cell(row=r, column=6).value,
            "g": w.written.get(f"G{r}"),
            "h": ev.value(f"H{r}") if f"H{r}" in w.written else None,
            "kind": kinds[r],
            "category": target_column(kinds[r]),
            "default_category": target_column(default_kinds[r]),
            "override": r in applied_categories,
            "lm_base": r in lm_from_base,
            "suggested_category": None,
            "suggest_reason": "",
            "status": status,
            "picked_name": log[5] if log else "",
            "score": log[6] if log else "",
            "zero": r in priced.zero_rows or status in (WORK_HEADER, MACHINIST),
            "note": priced.notes.get(r, ""),
            "suggested_price": priced.suggestions.get(r),
            "manual": status == MANUAL,
            "orig_status": priced.orig_status.get(r, status),
            "res_section": priced.positions[r][0] if r in priced.positions else None,
            "res_row": priced.positions[r][1] if r in priced.positions else None,
            "cleared": r in priced.cleared,
            "marked": smart and r in marked,
            "near": priced.near.get(r),
            "t_price": tender[r][0] if r in tender else None,  # тендердаги (асл) нарх ва сумма
            "t_amount": tender[r][1] if r in tender else None,
        })
        hint = category_hints.get(r)
        if hint and KIND_COLUMN[hint[0]] != rows[-1]["category"]:
            rows[-1]["suggested_category"], rows[-1]["suggest_reason"] = KIND_COLUMN[hint[0]], hint[1]
            rows[-1]["suggest_sure"] = hint[2]  # «Автоматик» фақат ишончлисини ўзи қўяди
    checks = _check_priced(w.written, rows, start_r, end_r, ln, lu)
    wb_vals.close()

    if smart:
        shown = {f"G{r['row']}": r["g"] for r in rows}
        for r in rows:
            for col in ["H", "I", "J", "K", "L", "M"] + [c for c, _n in extra_columns]:
                if f"{col}{r['row']}" in w.written and w.written[f"{col}{r['row']}"] is not None:
                    shown[f"{col}{r['row']}"] = r["h"]
        for col in SUM_COLS + [c for c, _n in extra_columns if c not in SUM_COLS]:
            shown[f"{col}{sum_row}"] = ev.value(f"{col}{sum_row}")
        shown.update({addr: totals[key] for key, addr in svodka_cells.items()})
        ratios: Dict[str, float] = {}
        widened = fit_number_columns(ws, shown, ratios=ratios)
        if widened:
            columns["widened"] = ", ".join(widened)

    # formulalar natijasi — fayl «Защищённый просмотр»da ham to'liq ko'rinsin
    cached = {addr: ev.value(addr) for addr, v in w.written.items() if isinstance(v, str) and v.startswith("=")}

    if smart:
        _hide_rows_below(ws, _last_content_row(ws) + EMPTY_ROWS_AFTER)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    progress(SAVING, 0, 0)
    wb.save(out_path)
    wb.close()
    restore_header_footer(local_xlsx, out_path, sheet_titles)
    write_cached_values(out_path, {ws.title: cached})
    stamp_file(out_path)  # файл хусусиятлари: mhisobot.uz (жадвалга тегмайди)

    # --- statistika va muammolar ---
    stats = Counter({EXACT: 0, FUZZY: 0, AMBIGUOUS: 0, NOT_FOUND: 0})
    if smart:
        stats.update({NO_PRICE: 0, UNIT_MISMATCH: 0, WORK_HEADER: 0, MACHINIST: 0, MANUAL: 0, CLEARED: 0, BASE: 0})
        stats.update(priced.status.values())
    else:
        stats.update(row[3] for row in priced.log_rows)
        stats["ZERO_RULE"] = len(priced.zero_rows)

    problems = []
    for row in priced.log_rows:
        r = row[0]
        final = priced.g.get(r)
        status = priced.status.get(r, row[3])
        note = priced.notes.get(r, "")
        if not _is_number(final) and status != CLEARED:
            problems.append({
                "row": r, "name": row[1], "unit": row[2], "status": status,
                "picked_name": row[5], "score": row[6], "written": final, "note": note,
                "suggested_price": priced.suggestions.get(r),
            })
    base_warnings = list(warnings)  # ``calc_kit``: hisobot qayta tuziladigan asos
    warnings, checks = final_report(warnings, stats, problems, rows, totals, checks, smart)

    calc_kit = {}
    if smart:
        calc_kit = {
            "version": KIT_VERSION, "sheet": ws.title, "start": start_r, "end": end_r, "sum_row": sum_row,
            "ln": ln, "lu": lu, "written": dict(w.written), "looked": looked, "cached": cached,
            "svodka": svodka_cells, "ratios": ratios, "log_title": opts.log_title or LOG_TITLE,
            "log_rows": {row[0]: i for i, row in enumerate(priced.log_rows, start=2)},
            "base_warnings": base_warnings, "base": priced.base_state, "repeats": sorted(getattr(priced, "repeats", ())),
            "kinds0": {r: k for r, k in default_kinds.items()}, "hints": category_hints, "lm_orig": lm_orig, "lm_auto": opts.lm_auto,
            "extra": [list(c) for c in extra_columns], "skip0": sorted(r for r, st in priced.status.items() if st == CLEARED),
        }

    return Result(
        output_path=out_path, stats=dict(stats), problems=problems, totals=totals, checks=checks[:200],
        local_sheet=ws.title, start_row=start_r, end_row=end_r, sum_row=sum_row,
        svodka_start=svodka_start, log=priced.log_rows, rows=rows, mode=opts.mode,
        warnings=warnings, columns=columns, percents=percents, categories=applied_categories,
        cached_values={ws.title: cached},
        res_sections=[{"kind": k, "column": KIND_COLUMN[k], "title": t} for k, t in index.section_list] if smart else [],
        extra_columns=extra_columns, tail_removed=tail_removed,
        prices={r: priced.g[r] for r, st in priced.status.items() if st == MANUAL},
        cleared=sorted(priced.cleared),
        marked=sorted(marked) if smart else [],
        calc_kit=calc_kit,
    )


def final_report(warnings: List[str], stats: Dict[str, int], problems: List[dict], rows: List[dict],
                 totals: Dict[str, object], checks: List[dict], smart: bool = True) -> Tuple[List[str], List[dict]]:
    """Narxlash oxiridagi hisobot: narxlanmaganlar soni, nol narx / nol summa tekshiruvi va ogohlantirishlar.
    Excel'ga to'g'ridan-to'g'ri yozishda (``core.patch``) ham shu — natija to'liq hisobdagidek bo'lsin."""
    warnings, checks = list(warnings), list(checks)
    stats["NON_NUMERIC"] = len(problems)
    if smart:
        stats["NOT_PRICED"] = len(problems)
        if problems:
            warnings.append(_noop("{0} та қатор нархланмади (Excel'да G қизил): нархни қўлда киритинг — H ва сводка ўзи қайта ҳисобланади. Ҳозирги сумма тўлиқ эмас.").format(len(problems)))

    exact = [r for r in rows if r["status"] == EXACT]
    zero = [r for r in exact if as_number(r["g"]) == 0]
    if len(exact) >= 3 and len(zero) >= 0.8 * len(exact):
        checks.append({"row": None, "kind": "zero_prices", "problem": _noop("{0} / {1} та аниқ топилган ресурснинг нархи 0 — ресурс файли нархланмаган ёки нарх устуни нотўғри").format(len(zero), len(exact))})
    elif stats.get(EXACT) and (as_number(totals.get("s_nds")) or 0) == 0 and any(as_number(r["g"]) for r in rows):
        checks.append({"row": None, "kind": "zero_total", "problem": _noop("аниқ топилган нархлар бор, лекин жами сумма 0 — миқдор ёки сумма устуни нотўғри")})
    elif smart and (free := {(norm_name(r["name"]), norm_unit(r["unit"])) for r in zero if r.get("kind") != "workers"}):
        warnings.append(_noop("RES'да {0} та ресурснинг нархи 0 сўм — жамига қўшилмаган. Нархи бўлиши керак бўлса, қўлда ёзинг.").format(len(free)))
    if checks:
        warnings.insert(0, _noop("Текширувдан ўтмади: {0} та муаммо — натижага ишониб бўлмайди, «Текширув» рўйхатини кўринг").format(len(checks)))

    return warnings, checks


def row_outcome(value, st: str, note: str, orig: Optional[str], real_unit: bool, clear: bool,
                manual: Optional[float], suggestion):
    """Smetachi qarori qatorga: «ТОПИЛМАДИ» olib tashlangan (``clear``) — birligi borida G bo'sh (Excel'da qizil
    qoladi, narx kutadi), birligi yo'g'ida G va H bo'sh; qo'lda narx (``manual``) — har doim ustun.
    ``(qiymat, status, izoh, asl status, tozalandimi)``. To'liq narxlash ham, Excel'ni yamash ham shu bilan."""
    applied = False
    if clear and st in UNPRICED_STATUSES:
        applied = True
        if real_unit:
            value, note = None, _noop("«{0}» олиб ташланди — нарх киритинг").format(value) + (f"; {note}" if note else "")
        else:
            st, value, note = CLEARED, None, _noop("бирлиги йўқ — тозаланди")
    if manual is not None:
        # Smetachi narxni o'zi kiritgan yoki taklifni tasdiqlagan
        accepted = suggestion is not None and _as_price(suggestion) == manual
        orig = st
        st, value = MANUAL, manual
        note = (_noop("таклиф тасдиқланди") if accepted else _noop("нарх қўлда киритилди")) + (f" (асли: {note})" if note else "")  # i18n: ok
    return value, st, note, orig, applied


KIT_VERSION = 2  # ``calc_kit`` tuzilmasi o'zgarsa oshiriladi (eski to'plam bilan yamalmaydi — to'liq hisob)


BASE_SECTION = "ресурс базаси"  # нарх ресурс базасидан — тури базадагидек (L/M ҳам), таклиф эмас · i18n: ok


def _category_hints(ws, priced: "_Priced", default_kinds: Dict[int, str], ln: int, lm_base=None,
                    base_lm_auto: bool = True) -> Dict[int, tuple]:
    """Kategoriya TAKLIFLARI (o'zi o'zgartirmaydi) ``{qator: (tur, sabab, ishonchli)}``. Tartib:
    1) aniq topilgan resursning RES dagi bo'limi (admin o'rgatgan baza yozuvi RES «material»idan ustun);
    2) o'xshash / narxi olingan RES resursining bo'limi (uskuna RES'da «ОБОРУДОВАНИЕ»da);
    3) ускуна ва кабель базаси (kod → nom → o'xshash nom): «ускуна эмас» deyilsa — taklif yo'q;
    4) nomdagi so'z («кабель …», «насос» …).
    ``base_lm_auto=False``: ресурс базасида L/M деб турган қатор устунига ўзи ўтмайди — шу ерда таклиф бўлади."""
    hints = {}
    for r, kind in default_kinds.items():
        if priced.status.get(r) in (WORK_HEADER, MACHINIST, CLEARED) or r not in priced.status:
            continue
        section = priced.sections.get(r)
        if section and section[1] == BASE_SECTION:
            if not base_lm_auto and section[0] in (CABLE, EQUIPMENT) and section[0] != kind:
                hints[r] = (section[0], _noop("ресурс базасида шу турда"), True)
                continue
            section = None  # базадан нархланган: ускуна/кабель ҳақида маълумот йўқ
        if section and section[0] != kind:
            hints[r] = (section[0], _noop("RES'да «{0}» бўлимида").format(section[1]), True)
            continue
        if kind != OTHER:
            continue
        name = _peek(ws, r, ln)
        hit = lm_base.lookup(name, _peek(ws, r, 2) if ln > 2 else None) if lm_base is not None else None
        if section:  # RES'да материал бўлимида — админ ўргатгани бошқа деса ёки номи аниқ кабель бўлса
            if hit and hit.strong and hit.how != "fuzzy" and hit.kind != OTHER:
                hints[r] = (hit.kind, hit.reason, True)
            elif not (hit and hit.strong and hit.kind == OTHER and not hit.res_only):
                # кўп RES'да кабеллар «материалы» бўлимида туради, лекин сводкада кабель-ўтказгич маҳсулоти
                # алоҳида (транспорт 1,5%, материал 3%) — номи «кабель …/провод …» бўлса L таклиф қилинади
                hint = name_hint(name)
                if hint and hint[0] == CABLE:
                    hints[r] = (CABLE, _noop("номида «{0}…» (RES'да материал бўлимида)").format(hint[1]), True)
            continue
        near = priced.near_sections.get(r)
        if near and near[0] in (CABLE, EQUIPMENT):
            hints[r] = (near[0], _noop("RES'даги ўхшаш «{0}» — «{1}» бўлимида").format(near[2], near[1]), True)
            continue
        if hit:
            if hit.kind != OTHER:
                hints[r] = (hit.kind, hit.reason, hit.strong)  # ўхшаш ном ёки кам овоз — фақат таклиф
            continue  # базада «ускуна эмас» — сўзга қараб таклиф қилинмайди
        hint = name_hint(name)
        if hint:
            hints[r] = (hint[0], _noop("номида «{0}…»").format(hint[1]), True)
    return hints


def _quantity(ws_vals, r: int):
    """H formulasidagi miqdor: F (loyiha bo'yicha), bo'sh bo'lsa E — Excel qanday ko'rsa, shunday."""
    f = ws_vals.cell(row=r, column=6).value
    return ws_vals.cell(row=r, column=5).value if f in (None, "") else f


def log_title_for(sheet: str) -> str:
    """«LOG 202611450_БВ» — Excel list nomi 31 belgidan oshmasin, taqiqlangan belgilar olib tashlanadi."""
    return ("LOG " + re.sub(r"[\\/*?:\[\]]", "", sheet))[:31]


def run_many(local_path, steps: List[Tuple[object, Options]], output_path) -> List[Result]:
    """Bitta lokal faylning bir nechta listini ketma-ket narxlaydi: har qadamning natijasi
    keyingisiga kirish bo'ladi. ``steps``: ``[(res_path, Options(local_sheet=…, …)), …]``.
    Har bir list o'z LOG'ini oladi («LOG <list>»). Oxirgi fayl ``output_path`` ga yoziladi."""
    output_path = Path(output_path)
    results = []
    with tempfile.TemporaryDirectory(prefix="narxlash_many_") as tmp:
        current = Path(local_path)
        for n, (res_path, opts) in enumerate(steps, start=1):
            last = n == len(steps)
            out = output_path if last else Path(tmp) / f"step{n}{output_path.suffix}"
            opts = Options(**{**opts.__dict__, "output_path": out,
                              "log_title": opts.log_title or log_title_for(opts.local_sheet or ""),
                              # umumiy fayl birinchi narxlangan listda ochilsin
                              "active_sheet": opts.active_sheet or steps[0][1].local_sheet})
            results.append(run(current, res_path, opts))
            current = out
    # har qadam oldingi listlarning natijalarini openpyxl orqali qayta saqlaganda yo'qotadi — oxirida hammasini yozamiz
    merged: Dict[str, Dict[str, object]] = {}
    for r in results:
        merged.update(r.cached_values)
    write_cached_values(output_path, merged)
    return results


def extra_columns_of(column_names: Optional[Dict[str, str]]) -> List[Tuple[str, str]]:
    """Smetachi qo'shgan ustunlar (M dan keyingi harflar) tartib bilan: ``[("N", "Монтаж"), ...]``."""
    out = []
    for col, name in (column_names or {}).items():
        col = str(col).strip().upper()
        if col.isalpha() and column_index_from_string(col) > column_index_from_string("M"):
            out.append((col, str(name or "").strip()))
    return sorted(out, key=lambda x: column_index_from_string(x[0]))


_LOCAL_TOTAL = re.compile(r"(итого|всего)\s+по\s+локальн", re.I)  # i18n: ok


def _local_total_row(ws, start: int) -> Optional[int]:
    """«ИТОГО ПО ЛОКАЛЬНОЙ РЕСУРСНОЙ ВЕДОМОСТИ» qatori (``start`` dan pastda, birinchi ustunlarda)."""
    for (r, c), cell in sorted(ws._cells.items()):
        if r >= start and c <= 6 and isinstance(cell.value, str) and _LOCAL_TOTAL.search(cell.value):
            return r
    return None


def _drop_rows_from(ws, start: int) -> int:
    """``start`` va undan pastdagi hamma qatorlarni o'chiradi (qiymat, uslub, birlashma, balandlik)."""
    last = max((r for r, _c in ws._cells), default=start - 1)
    for rng in list(ws.merged_cells.ranges):
        if rng.max_row >= start:
            ws.merged_cells.remove(rng)
    for key in [k for k in ws._cells if k[0] >= start]:
        del ws._cells[key]
    for r in [r for r in ws.row_dimensions if r >= start]:
        del ws.row_dimensions[r]
    return max(0, last - start + 1)


def _merge_down(ws, col: str, top: int, bottom: int):
    """``col{top}:col{bottom}`` ni birlashtiradi — pastdagi kataklar bo'sh va boshqa birlashmaga
    tegmasa (lokalda o'zi birlashtirilgan yoki yozuvli sarlavha buzilmaydi)."""
    c = column_index_from_string(col)
    if any(ws.cell(r, c).value not in (None, "") for r in range(top + 1, bottom + 1)):
        return
    if any(m.min_col <= c <= m.max_col and m.min_row <= bottom and m.max_row >= top for m in ws.merged_cells.ranges):
        return
    ws.merge_cells(f"{col}{top}:{col}{bottom}")
    cell = ws[f"{col}{top}"]
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _write_table_header(w: SheetWriter, rows: range, last_col: str, names: Dict[str, str] = None,
                        forced=(), first_col: str = PRICE_COL, numbering: Optional[int] = None):
    """``rows`` qatorlarida ``first_col`` (standart: narx ustuni) dan ``last_col`` gacha kataklar lokal
    jadval sarlavhasi bilan bir xil ko'rinadi: har qatorda narx ustunidan chapdagi katak uslubi olinadi.
    Bo'sh kataklarga ``names`` dagi nomlar, ``numbering`` qatoriga esa raqamlar davomi (7, 8, …) yoziladi.
    Lokalda allaqachon yozilgan katakka tegilmaydi — ``forced`` (smetachi bergan nomlar) bundan mustasno."""
    names = names or {}
    price = column_index_from_string(PRICE_COL)
    for r in rows:
        src = w.ws._cells.get((r, price - 1))
        start = src.value if r == numbering and src is not None and isinstance(src.value, int) else None
        for c in range(column_index_from_string(first_col), column_index_from_string(last_col) + 1):
            col = get_column_letter(c)
            number = start + c - price + 1 if start is not None else None
            cell = w.cell(f"{col}{r}")
            if isinstance(cell, MergedCell):
                continue
            named = r == rows[0] and col in names  # nom faqat birinchi (sarlavha) qatoriga
            if cell.value not in (None, "") and not (named and col in forced):
                continue
            value = number if r == numbering else names.get(col) if named else None
            if value is not None:
                w.set(f"{col}{r}", value)
            if src is not None:
                cell._style = copy(src._style)


def _hide_rows_below(ws, last: int):
    """``last`` dan pastdagi hamma qatorlar yashirin (list cheksiz pastga ketmaydi). Excel usuli:
    ``zeroHeight`` — faylda yozilmagan qatorlar yashirin; shuning uchun 1..``last`` dagi bo'sh qatorlarga
    standart balandlik beriladi. Faylda bor qatorlar balandligi o'zgarmaydi (Excel o'zi moslaydi)."""
    with_cells = {r for r, _c in ws._cells}
    default = ws.sheet_format.defaultRowHeight
    for r in range(1, last + 1):
        if r not in with_cells and r not in ws.row_dimensions:
            ws.row_dimensions[r].height = default
    ws.sheet_format.zeroHeight = True


def _last_content_row(ws) -> int:
    last = 0
    for (r, _c), cell in ws._cells.items():
        if r > last and cell.value is not None and str(cell.value).strip() != "":
            last = r
    return last


# ===================== compat: eski dastur mantig'i =====================
def _price_compat(ws, index: ResourceIndex, threshold: float, delta: float) -> _Priced:
    ln, lu = LOCAL_NAME_COL, LOCAL_NAME_COL + 1
    max_l = ws.max_row
    g_values: Dict[int, object] = {}
    log_rows: List[list] = []
    zero_rows = set()
    first_priced_row: Optional[int] = None
    last_data_row = 1

    for r in range(1, max_l + 1):
        name_raw = _peek(ws, r, ln)
        unit_raw = _peek(ws, r, lu)

        if name_raw is not None and str(name_raw).strip() != "":
            last_data_row = r
        # Nol qoidasi: ishchilar mehnati qatoridan oldingi qator (ish sarlavhasi) = 0
        if r > 1 and is_workers_row(name_raw, unit_raw):
            zero_rows.add(r - 1)

        local_name = norm_name(name_raw)
        if not local_name:
            continue
        m = index.match(local_name, norm_unit(unit_raw), threshold, delta)
        if m.status in (EXACT, FUZZY):
            value = m.price
        elif m.status == AMBIGUOUS:
            value = f"{AMBIGUOUS_TEXT} ({round(m.score, 3)})"
        else:
            value = NOT_FOUND_TEXT
        g_values[r] = value
        if first_priced_row is None:
            first_priced_row = r
        log_rows.append(log_row(r, name_raw, unit_raw, m, value))

    for rr in zero_rows:
        g_values[rr] = 0
        if first_priced_row is None:
            first_priced_row = rr

    if first_priced_row is None:
        first_priced_row = 2 if max_l >= 2 else 1
    start_r = first_priced_row
    end_r = last_data_row if last_data_row >= start_r else max_l
    status = {row[0]: row[3] for row in log_rows}
    return _Priced(g_values, log_rows, start_r, end_r, status, zero_rows=zero_rows)


# ===================== smart =====================
_TOP_ID = re.compile(r"\d+")


def _row_id(v) -> str:
    """№ ustuni: «1», «1.1», 1.0 -> «1»."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _work_headers(ws, start: int, stop: int, ln: int, lu: int) -> set:
    """Ish sarlavhalari (T5): № da nuqta yo'q («12») va keyingi raqamli qator «12.1…» bilan
    boshlanadi. Raqamlash bo'lmasa — eski qoida: ishchilar mehnatidan oldingi qator."""
    ids = [(r, _row_id(_peek(ws, r, 1))) for r in range(start, stop)]
    ids = [(r, i) for r, i in ids if i]
    headers = set()
    for (r, i), (_r2, i2) in zip(ids, ids[1:]):
        if _TOP_ID.fullmatch(i) and i2.startswith(i + "."):
            headers.add(r)
    for r in range(start + 1, stop):
        if is_workers_row(_peek(ws, r, ln), _peek(ws, r, lu)) and norm_name(_peek(ws, r - 1, ln)):
            headers.add(r - 1)
    return headers


def _smart_log_row(r, name_raw, unit_raw, m: Match, status: str, written, note: str) -> list:
    unit = "" if unit_raw is None else str(unit_raw)
    if m.status == NOT_FOUND:
        return [r, str(name_raw), unit, status, "", "", "", "", "", written, note]
    score = 1.0 if m.status == EXACT else round(m.score, 4)
    return [r, str(name_raw), unit, status, m.unit, m.name, score, m.second_name or "",
            round(m.second_score, 4) if m.second_name else "", written, note]


def _real_unit(ws, r: int, ln: int, lu: int) -> bool:
    """Qatorda haqiqiy birlik bor: bo'sh emas va nom bilan bir xil emas (C:D birlashgan katak emas)."""
    name_raw, unit_raw = _peek(ws, r, ln), _peek(ws, r, lu)
    return bool(norm_unit(unit_raw)) and str(unit_raw).strip() != str(name_raw).strip()


def _local_qty(ws, r: int):
    """Lokal qator miqdori — H formulasidagidek: F (loyiha bo'yicha), bo'sh bo'lsa E."""
    for c in (6, 5):
        v = ws.cell(row=r, column=c).value
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return v
    return None


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _same_qty(a, b) -> bool:
    return _num(a) and _num(b) and abs(a - b) <= 1e-4 * max(1.0, abs(a), abs(b))


QTY_SPLIT_MAX_ROWS = 24  # бундан кўп қатор бўлса — тақсимлаб кўрилмайди (смета­чи танлайди)


def _split_by_quantity(qtys: List[float], targets: List[tuple]) -> Optional[List[int]]:
    """Смета қаторларини RES вариантларига тақсимлаш: ``qtys`` — қаторлар миқдори, ``targets`` —
    ``[(нарх, жами миқдор), …]`` (бир хил нархлилари қўшилган). Ҳар вариантдаги қаторлар йиғиндиси унинг
    миқдорига тенг бўлиши керак. Ягона ечим бўлса — ҳар қатор учун вариант рақами; йўқ ёки бир нечта — None.
    Миқдори бир хил қаторларнинг ўрни алмашгани — битта ечим (нархлар жами бир хил)."""
    n, k = len(qtys), len(targets)
    if not n or n > QTY_SPLIT_MAX_ROWS or k < 2 or k ** n > 4_000_000 and n > 12:
        return None
    goal = [t[1] for t in targets]
    # миқдорлар вергулдан кейин 4 хонагача яхлитланган: ҳар қаторда хато ≤ 0,00005 — кенгроқ чегара
    # тасодифий бошқа йиғиндиларни ҳам «тенг» деб, ечимни бир нечта қилиб қўяди
    tol = 6e-5 * n + 1e-6 * max(1.0, max(abs(g) for g in goal))
    if abs(sum(qtys) - sum(goal)) > tol:
        return None
    order = sorted(range(n), key=lambda i: -qtys[i])
    found, pick, seen = [], [0] * n, set()

    def go(pos, left):
        if len(found) > 1:
            return
        if pos == n:
            if all(abs(x) <= tol for x in left):
                key = tuple(sorted((round(qtys[i], 6), pick[i]) for i in range(n)))
                if key not in seen:
                    seen.add(key)
                    found.append(pick[:])
            return
        i = order[pos]
        for v in range(k):
            if left[v] - qtys[i] >= -tol:
                pick[i] = v
                left[v] -= qtys[i]
                go(pos + 1, left)
                left[v] += qtys[i]

    go(0, goal[:])
    return found[0] if len(found) == 1 else None


CODE_COL = 2       # «Шифр номера нормативов и коды ресурсов»
CODE_SCORE = 0.99  # шифр бўйича топилган таклиф: аниқ эмас (номи бошқа), лекин энг ишончли таклиф


def _by_code(index: ResourceIndex, ws, r: int, ln: int, local_unit: str, real_unit: bool) -> Optional[str]:
    """RES'да шу шифр ва бирликли ягона ресурс номи (нархи рақам бўлса); йўқ бўлса ``None``."""
    if ln <= CODE_COL or not real_unit or not index.codes:
        return None
    name = index.by_code(norm_cipher(_peek(ws, r, CODE_COL)), local_unit)
    if name is None or _as_price(index.by_unit.get(local_unit, {}).get(name)) is None:
        return None
    return name


def _price_smart(ws, index: ResourceIndex, threshold: float, delta: float, warnings: List[str],
                 prices: Optional[Dict[int, float]] = None, cleared=None, layout=None,
                 base: Optional[Dict[str, dict]] = None, base_label: str = "", auto_clear: bool = False,
                 base_loose: bool = True, base_near_min: float = 0.0, progress=None,
                 res_blocks=None):
    """``base`` — ресурс базаси narxlari (kod bo'yicha): RES aniq narxlay olmagan qator (topilmadi, o'xshash,
    birlik boshqa, narxsiz) kodi va birligi mos kelsa, shu narx bilan BASE bo'ladi; qo'lda narx baribir ustun.
    ``cleared`` — smetachi «ТОПИЛМАДИ» so'zini olib tashlagan qatorlar: birligi borida G bo'sh
    (Excel'da qizil qoladi, narx kutadi), birligi yo'g'ida (bo'lim nomi va sh.k.) G va H bo'sh."""
    layout = layout or detect_layout(ws)
    if layout is None:
        warnings.append("Lokal jadval sarlavhasi («Наименование…», «Ед. изм.») topilmadi — butun list ko'rildi")  # i18n: ok
        ln, lu, start, stop = LOCAL_NAME_COL, LOCAL_NAME_COL + 1, 1, ws.max_row + 1
    else:
        warnings += layout.warnings
        ln, lu, start, stop = layout.name_col, layout.unit_col, layout.data_start, layout.data_stop
        if (ln, lu) != (LOCAL_NAME_COL, LOCAL_NAME_COL + 1):
            warnings.append(f"Lokalda nom {get_column_letter(ln)}, birlik {get_column_letter(lu)} ustunida; "
                            "H formulasi baribir E/F miqdorlardan foydalanadi")

    # Oxirgi birligi bor qatordan keyingi birliksiz qatorlar — imzolar («ГИП», «СОСТАВИЛ», «Составил: ____»),
    # izohlar: resurs emas, narxlanmaydi (aks holda «ТОПИЛМАДИ» bo'lib, natijada qizil chiqadi)
    last_unit = max((r for r in range(start, stop) if norm_name(_peek(ws, r, ln)) and _real_unit(ws, r, ln, lu)), default=None)
    if last_unit is not None:
        stop = last_unit + 1
    headers = _work_headers(ws, start, stop, ln, lu)
    g: Dict[int, object] = {}
    status: Dict[int, str] = {}
    notes: Dict[int, str] = {}
    log_rows: List[list] = []
    named = []
    unit_mismatch = 0
    suggestions: Dict[int, object] = {}
    sections: Dict[int, tuple] = {}
    near_sections: Dict[int, tuple] = {}
    orig_status: Dict[int, str] = {}
    positions: Dict[int, tuple] = {}
    to_clear = {int(r) for r in (cleared or [])}
    near: Dict[int, dict] = {}
    applied_clear = set()
    base_state: Dict[int, list] = {}  # tozalash / qo'lda narxdan oldingi holat (``calc_kit``)
    manual_prices = {int(r): float(v) for r, v in (prices or {}).items()}
    for r, v in manual_prices.items():
        if v < 0:
            raise ValueError(f"{r}-qator: narx manfiy bo'lishi mumkin emas ({v})")

    # har sahifada qaytarilgan jadval sarlavhasi («Наименование… | Единица измерения») va «1 2 3 …» qatori —
    # resurs emas: narxlanmaydi, fayldagidek tegilmay qoladi
    head = layout.header_row if layout else None
    head_sig = (norm_name(_peek(ws, head, ln)), norm_unit(_peek(ws, head, lu))) if head else None

    # RES'да бир хил ном ва бирлик ҳар хил нархда бир неча марта: шу номли смета қаторлари миқдори бўйича
    # вариантларга тақсимланади (йиғиндилари RES'даги миқдорларга тенг бўлса). Ягона тақсимот — нарх ёзилади;
    # бўлмаса — ТЕКШИРИНГ, иккала нарх таклиф.
    variant_pick: Dict[int, object] = {}
    block_pick: Dict[int, tuple] = {}  # қатор -> (нарх, қисм номи): нарх шу қисмнинг ўз рўйхатидан (core.blocks)
    block_used: set = set()  # ўша қисмлар ишлатган RES қаторлари — бошқа қисмга берилмайди
    if index.alts:
        local_blocks = find_blocks(ws, layout, [b.key for b in res_blocks]) if res_blocks else []
        groups: Dict[tuple, List[int]] = {}
        for r in range(start, stop):
            nm = norm_name(_peek(ws, r, ln))
            if not nm or r in headers:
                continue
            mm = index.match(nm, norm_unit(_peek(ws, r, lu)), threshold, delta)
            if mm.status == EXACT and index.alts_of(mm.unit, mm.name):
                groups.setdefault((mm.unit, mm.name), []).append(r)
        for key, rows_ in groups.items():
            variants = index.alts_of(*key)
            if local_blocks and all(_as_price(vp) is not None and _num(vq) for vp, vq, _vr in variants):
                with_qty = [(r, _local_qty(ws, r)) for r in rows_]
                if all(_num(q) for _r, q in with_qty):
                    picked, used = pick_by_block(with_qty, [(_as_price(vp), vq, vr) for vp, vq, vr in variants],
                                                 local_blocks, res_blocks)
                    block_pick.update(picked)
                    block_used |= used
                    # қисми аниқланганлари чиқади: пастда фақат қолган қаторлар қолган вариантларга тақсимланади
                    rows_ = [r for r in rows_ if r not in picked]
                    variants = [v for v in variants if v[2] not in used]
            merged: Dict[object, float] = {}
            for vp, vq, _vr in variants:
                if _as_price(vp) is None or not _num(vq):
                    merged = {}
                    break
                merged[_as_price(vp)] = merged.get(_as_price(vp), 0) + vq
            qtys = [_local_qty(ws, r) for r in rows_]
            if not rows_ or not all(_num(q) for q in qtys):
                continue
            if len(merged) == 1:
                # бошқа қисмлар чиқарилгач битта нарх қолди: миқдорлар йиғиндиси ҳам тенг бўлса — шу нарх
                (only, goal), = merged.items()
                if abs(sum(qtys) - goal) <= 6e-5 * len(qtys) + 1e-6 * max(1.0, abs(goal)):
                    variant_pick.update(dict.fromkeys(rows_, only))
                continue
            if len(merged) < 2:
                continue
            targets = list(merged.items())
            split = _split_by_quantity(qtys, targets)
            if split is not None:
                for r, v in zip(rows_, split):
                    variant_pick[r] = targets[v][0]

    lookup = BaseLookup(base) if base else None
    repeats = set()
    max_col = ws.max_column  # бир марта (``_is_numbering_row`` ҳар қаторда сўрамасин)
    total = max(0, stop - start)
    for r in range(start, stop):
        if progress and (r - start) % 250 == 0:
            progress(PRICING, r - start, total)
        name_raw, unit_raw = _peek(ws, r, ln), _peek(ws, r, lu)
        local_name = norm_name(name_raw)
        if not local_name:
            continue
        if head_sig and r != head and ((local_name, norm_unit(unit_raw)) == head_sig or _is_numbering_row(ws, r, max_col)):
            repeats.add(r)
            continue
        named.append(r)
        local_unit = norm_unit(unit_raw)
        m = index.match(local_name, local_unit, threshold, delta)
        machinist = is_chel_ch(unit_raw) and is_machinists_labor(name_raw)
        note = ""
        # nomi bilan bir xil «birlik» — C:D birlashtirilgan katak, haqiqiy birlik emas
        real_unit = bool(local_unit) and str(unit_raw).strip() != str(name_raw).strip()

        price = _as_price(m.price)
        suggestion = None
        # RES'да шу ном бир неча марта, ҳар хил нархда — қайсиниси: миқдори локал қатор миқдорига тенги
        variants = index.alts_of(m.unit, m.name) if m.status == EXACT else None
        variant_note, variant_clash = "", None
        if variants:
            listed = ", ".join(f"{vp} ({vq if vq is not None else '?'} {unit_raw})" for vp, vq, _vr in variants)
            q = _local_qty(ws, r)
            same = {_as_price(vp) for vp, vq, vr in variants if vr not in block_used and _same_qty(vq, q)} - {None}
            if r in block_pick:
                price, block_title = block_pick[r]
                variant_note = (_noop("RES'да шу ном {0} марта ҳар хил нархда: {1} — «{2}» қисмининг ўз рўйхатидан олинди: {3}").format(len(variants), listed, block_title, price))
            elif r in variant_pick:
                price = variant_pick[r]
                variant_note = (_noop("RES'да шу ном {0} марта ҳар хил нархда: {1} — смета қаторлари миқдори бўйича тақсимланди, бу қаторга {2}").format(len(variants), listed, price))
            elif len(same) == 1:  # гуруҳ тақсимланмади, лекин шу қатор миқдори битта RES қаторига айнан тенг
                price = next(iter(same))
                variant_note = (_noop("RES'да шу ном {0} марта ҳар хил нархда: {1} — миқдори ({2}) тенги олинди").format(len(variants), listed, q))
            else:
                variant_clash = variants
                variant_note = (_noop("RES'да шу ном {0} марта ҳар хил нархда: {1} — қайсиниси аниқланмади, текширинг").format(len(variants), listed))
        # Qat'iy qoida: narx faqat nom AYNAN mos kelsa va birlik bir xil bo'lsa yoziladi.
        # Qolgan hammasi G da matn (Excel'da qizil) — smetachi narxni o'zi kiritadi.
        if r in headers:
            st, value, note = WORK_HEADER, 0, _noop("иш сарлавҳаси: остидаги ресурслар нархланади")
        elif machinist and not (m.status == EXACT and price is not None):
            st, value, note = MACHINIST, 0, _noop("машинист меҳнати машина нархи ичида")
        elif m.status == EXACT and local_unit and m.unit != local_unit:
            st, value, suggestion = UNIT_MISMATCH, CHECK_TEXT, m.price
            note = _noop("ном аниқ, лекин бирлик бошқа: локал «{0}», ресурс «{1}» ({2})").format(unit_raw, m.unit, m.price)
            unit_mismatch += 1
        elif variant_clash:
            st, value, suggestion, note = AMBIGUOUS, CHECK_TEXT, m.price, variant_note
        elif m.status == EXACT and price is None:
            st, value, note = NO_PRICE, NO_PRICE_TEXT, _noop("ресурсда нарх рақам эмас: «{0}»").format(m.price)
        elif m.status == EXACT and price <= 0 and is_workers_row(name_raw, unit_raw):
            # ишчилар меҳнати 0 сўм бўлмайди — RES'да 0 турса ҳам смета­чи соат нархини ўзи қўйсин
            st, value, note = NO_PRICE, NO_PRICE_TEXT, _noop("ресурсда иш ҳақи нархи 0 — соат нархини киритинг")
        elif m.status == EXACT:
            st, value = EXACT, price
            if m.name != local_name:
                same_letters = fold_name(m.name) == fold_name(local_name)
                note = (_noop("ҳарфлари бошқача ёзилган (лотин/кирилл): ресурсда «{0}»") if same_letters else
                        _noop("белгилари бошқача ёзилган: ресурсда «{0}»")).format(index.raw_of(m.unit, m.name)[0])
            if variant_note:
                note = f"{note}; {variant_note}" if note else variant_note
            section = index.section_of(m.unit, m.name)
            if section:
                sections[r] = section
        elif m.status == FUZZY:
            st, value, suggestion = FUZZY, CHECK_TEXT, m.price
            note = _noop("таклиф (аниқ эмас): «{0}» {1} — {2}").format(m.name, round(m.score, 3), m.price)
        elif m.status == AMBIGUOUS:
            st, value, suggestion = AMBIGUOUS, CHECK_TEXT, m.price
            note = (_noop("2 та номзод: «{0}» ({1}) ва «{2}» ({3}), ўхшашлик {4}").format(m.name, m.price, m.second_name, m.second_price, round(m.score, 3)))
        elif (code_name := _by_code(index, ws, r, ln, local_unit, real_unit)) is not None:
            # номи бошқача ёзилган (смета­чи RES'да тавсифни ўзгартирган), лекин шифр ва бирлик айнан бир хил —
            # ўша ресурс. Нарх ўзи ёзилмайди: «ТЕКШИРИНГ» + таклиф, смета­чи тасдиқлайди
            m = Match(FUZZY, local_unit, code_name, index.by_unit[local_unit][code_name], CODE_SCORE)
            st, value, suggestion = FUZZY, CHECK_TEXT, m.price
            note = (_noop("шифр бир хил («{0}»), номи бошқача: ресурсда «{1}» — {2}, текширинг").format(_peek(ws, r, CODE_COL), index.raw_of(m.unit, m.name)[0], m.price))
        else:
            st, value = NOT_FOUND, NOT_FOUND_TEXT
            # aniq ham, o'xshash ham emas — lekin RES dagi eng yaqin resurs narxi taklif qilinadi
            # (G ga yozilmaydi; smetachi tasdiqlasa, narx RES dan aynan ko'chiriladi)
            if real_unit and m.near_name and _as_price(m.near_price) is not None:
                suggestion = m.near_price
                raw_name, raw_unit = index.raw_of(m.near_unit, m.near_name)
                near[r] = {"name": raw_name, "unit": raw_unit, "price": m.near_price,
                           "score": round(m.near_score, 3), "same_unit": m.near_unit == local_unit}
                note = (_noop("яқин ресурс: «{0}» ({1}) {2}% — {3}").format(raw_name, raw_unit, round(m.near_score * 100), m.near_price)
                        + ("" if m.near_unit == local_unit else _noop("; бирлик бошқа (локал «{0}»)").format(unit_raw)))

        # RES narxlay olmadi — ресурс базасидан, kod va birlik mos kelsa (taklif emas, narx yoziladi)
        # (эски база — миллий код бўйича; янги нарх базаси — номи + бирлиги бўйича)
        entry, loose_note = None, ""
        if lookup and st in UNPRICED_STATUSES and real_unit:
            entry = lookup.exact(_peek(ws, r, 2) if ln > 2 else None, name_raw, unit_raw)
            if entry is None and base_loose:
                # «КОЛЕНО/ОТВОД 90°/» = «КОЛЕНО(ОТВОД 90°)»: фақат тиниш белгилари бошқа — базада битта бўлса
                entry, loose_note = lookup.loose(name_raw, unit_raw)
                if entry is None and loose_note:
                    note = f"{note}; {loose_note}" if note else loose_note
        if entry and entry["unit_key"] == unit_key(unit_raw):
            orig_status[r] = st
            st, value, suggestion = BASE, entry["price"], None
            note = (_noop("база: {0}, {1}").format(base_label, entry.get('note') or str(entry['n']) + ' та смета медианаси')  # i18n: ok
                    + (f"; {loose_note}" if loose_note else "") + (f" (RES: {note})" if note else ""))
            if entry.get("category") in COLUMN_KIND:
                sections[r] = (COLUMN_KIND[entry["category"]], _noop("ресурс базаси"))
            near.pop(r, None)
        elif entry:
            note = (f"{note}; " if note else "") + _noop("базада бор ({0}), лекин бирлик бошқа: «{1}»").format(entry['price'], entry['unit'])

        # o'xshash / shubhali / birligi boshqa: taklif qilingan RES resursi (1-bosqich jadvali uchun, asl yozuvda)
        if st in (FUZZY, AMBIGUOUS, UNIT_MISMATCH) and m.name and _as_price(m.price) is not None:
            raw_name, raw_unit = index.raw_of(m.unit, m.name)
            near[r] = {"name": raw_name, "unit": raw_unit, "price": m.price,
                       "score": round(m.score or 0, 3), "same_unit": m.unit == local_unit}
        if r in near:
            # RES listidagi qatori — saytda resurs faylini shu qatorda ochish uchun
            key = (m.near_unit, m.near_name) if st == NOT_FOUND else (m.unit, m.name)
            near[r]["res_row"] = (index.position_of(*key) or (None, None))[1]
            # «Батафсил»: энг ўхшаш 3 та (нархи борлари) — смета­чи бошқасини танлаши мумкин
            alts, alt_keys = [], []
            for score, u, name in index.top(local_name, 3):
                price = index.by_unit[u][name]
                if _as_price(price) is None:
                    continue
                raw_name, raw_unit = index.raw_of(u, name)
                alts.append({"name": raw_name, "unit": raw_unit, "price": price, "score": round(score, 3),
                             "same_unit": u == local_unit, "res_row": (index.position_of(u, name) or (None, None))[1]})
                alt_keys.append((_as_price(price), u, name, raw_name))
            if variant_clash:  # «Батафсил»: RES'даги ҳар бир нарх варианти
                raw_name, raw_unit = index.raw_of(m.unit, m.name)
                alts = [{"name": f"{raw_name} — {vq if vq is not None else '?'} {raw_unit}", "unit": raw_unit, "price": vp,
                         "score": 1.0, "same_unit": True, "res_row": vr}
                        for vp, vq, vr in variant_clash if _as_price(vp) is not None]
            near[r]["alts"] = alts
            # o'xshash resursning RES bo'limi: smetachi uning (yoki «Батафсил»dagi boshqasining) narxini olgan
            # bo'lsa — o'sha resurs; olmagan bo'lsa — taklif ishonchli bo'lgandagina (FUZZY/AMBIGUOUS yoki 85%+)
            sec, sec_name = index.section_of(*key), near[r]["name"]
            if r in manual_prices:
                picked = [(u, n, rn) for p_, u, n, rn in alt_keys if p_ == manual_prices[r]]
                if _as_price(near[r]["price"]) != manual_prices[r] and picked:
                    sec, sec_name = index.section_of(picked[0][0], picked[0][1]), picked[0][2]
                elif _as_price(near[r]["price"]) != manual_prices[r]:
                    sec = None  # o'zi yozgan narx — RES resursidan emas
            elif st == NOT_FOUND and (near[r].get("score") or 0) < NEAR_SECTION_SCORE:
                sec = None
            if sec:
                near_sections[r] = (sec[0], sec[1], sec_name)

        # базада аниқ ҳам, тинишсиз ҳам йўқ — энг ўхшаш (панелдаги фоиз, бирлиги ва рақамлари бир хил): фақат таклиф
        if lookup and base_near_min and st == NOT_FOUND and real_unit and r not in near:
            hit = lookup.near(name_raw, unit_raw, base_near_min)
            if hit:
                suggestion = hit["price"]
                near[r] = {"name": hit.get("name") or "", "unit": hit.get("unit") or "", "price": hit["price"],
                           "score": hit["score"], "same_unit": True, "res_row": None, "alts": [], "source": "base"}
                near_note = _noop("базада яқин: «{0}» {1}% — {2}").format(hit.get('name') or '', round(hit['score'] * 100), hit['price'])
                note = f"{note}; {near_note}" if note else near_note

        # birligi ham, taklifi ham yo'q (bo'lim nomi, izoh) — narxi bo'lmaydi: «ТОПИЛМАДИ» o'zi olinadi
        if auto_clear and not real_unit and st in UNPRICED_STATUSES and r not in near:
            to_clear.add(r)
        # smetachi G dagi yozuvni («ТОПИЛМАДИ», «ТЕКШИРИНГ» …) olib tashlagan: birligi borida G bo'sh
        # (Excel'da qizil qoladi, narx kutadi), birligi yo'g'ida G va H bo'sh
        # smetachi qarori (tozalash, qo'lda narx)dan oldingi holat — Excel'ni yamashda qator shundan qayta tuziladi
        base_state[r] = [value, st, note, orig_status.get(r), real_unit]
        value, st, note, orig, cleared_now = row_outcome(value, st, note, orig_status.get(r), real_unit,
                                                         r in to_clear, manual_prices.get(r), suggestion)
        if cleared_now:
            applied_clear.add(r)
        if orig is not None:
            orig_status[r] = orig

        g[r], status[r] = value, st
        if note:
            notes[r] = note
        if suggestion is not None:
            suggestions[r] = suggestion
        if m.name and index.position_of(m.unit, m.name):
            positions[r] = index.position_of(m.unit, m.name)
        log_rows.append(_smart_log_row(r, name_raw, unit_raw, m, st, value, note))

    if not named:
        raise ValueError("Lokal listda narxlanadigan qator topilmadi")
    p = _Priced(g, log_rows, named[0], named[-1], status, notes)
    p.unit_mismatch = unit_mismatch
    p.suggestions = suggestions
    p.sections = sections
    p.orig_status = orig_status
    p.positions = positions
    p.header_row = layout.header_row if layout else None
    p.numbering_row = layout.numbering_row if layout else None
    p.cleared = applied_clear
    p.near = near
    p.near_sections = near_sections
    p.repeats = repeats
    p.base_state = base_state
    return p, ln, lu


# ===================== CLI =====================
def _fmt(v) -> str:
    if isinstance(v, XlError):
        return str(v)
    if _is_number(v):
        return f"{v:,.2f}".replace(",", " ")
    return repr(v)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m core.pipeline", description="Смета нархлаш")  # i18n: ok
    p.add_argument("local", type=Path, help="Lokal (БВ) fayl: .xls/.xlsx/.xlsm")  # i18n: ok
    p.add_argument("res", type=Path, help="Resurs (БР) fayl: .xls/.xlsx/.xlsm")  # i18n: ok
    p.add_argument("-o", "--output", type=Path, help="Chiqish fayli (standart: <lokal>_narxlandi.xlsx)")
    p.add_argument("--fuzzy", type=int, default=95, help="Fuzzy chegarasi, 80–100 (standart 95)")
    p.add_argument("--mode", choices=MODES, default="smart",
                   help="smart (standart) yoki compat — eski dastur bilan aynan bir xil")
    p.add_argument("--local-sheet", help="Lokal list nomi (standart: 1-list)")
    p.add_argument("--res-sheet", help="Resurs list nomi (standart: 1-list)")
    p.add_argument("--soffice", help=f"LibreOffice yo'li (yoki {convert.ENV_VAR})")
    p.add_argument("--percent", action="append", default=[], metavar="KALIT=FOIZ",
                   help="smart: svodka foizi, masalan --percent prochie=17,27 --percent s_nds=20 "
                        f"(kalitlar: {', '.join(DEFAULT_PERCENTS)})")
    p.add_argument("--price", action="append", default=[], metavar="QATOR=NARX",
                   help="smart: qo'lda narx, masalan --price 183=4600000")
    args = p.parse_args(argv)
    try:
        prices = {int(k): parse_text_number(v) for k, v in (item.split("=", 1) for item in args.price)}
    except (ValueError, TypeError):
        print("Xato: --price QATOR=NARX ko'rinishida bo'lsin, masalan 183=4600000", file=sys.stderr)
        return 1
    try:
        percents = {k.strip(): parse_text_number(v) / 100 for k, v in (item.split("=", 1) for item in args.percent)}
    except (ValueError, TypeError):
        print("Xato: --percent KALIT=FOIZ ko'rinishida bo'lsin, masalan prochie=17,27", file=sys.stderr)
        return 1

    opts = Options(
        fuzzy_percent=args.fuzzy, mode=args.mode, local_sheet=args.local_sheet, res_sheet=args.res_sheet,
        soffice=args.soffice, output_path=args.output, percents=percents or None, prices=prices or None,
    )
    try:
        res = run(args.local, args.res, opts)
    except (convert.ConversionError, ValueError, FileNotFoundError) as e:
        print(f"Xato: {e}", file=sys.stderr)
        return 1

    print(f"Tayyor: {res.output_path}  (rejim: {res.mode})")
    print(f"List: {res.local_sheet}, qatorlar {res.start_row}..{res.end_row}, "
          f"sum qatori {res.sum_row}, svodka {res.svodka_start}")
    print("Ustunlar: " + ", ".join(f"{k}={v}" for k, v in res.columns.items()))
    for wmsg in res.warnings:
        print(f"Ogohlantirish: {wmsg}")
    print("Statistika: " + ", ".join(f"{k}={v}" for k, v in res.stats.items()))
    for key, value in res.totals.items():
        print(f"  {key:16} {_fmt(value)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
