"""Офёрта: папкадаги нархланган сметалар (``Job.output_path`` — смета­чининг қўлда ўзгаришлари билан) смета­чи
белгилаган тартибда битта «Офёрта» варағида.

Ҳар смета — блок:

* **сариқ сарлавҳа** — бу қайси иш экани (стандарт: сметадаги «на …» қатори, смета­чи ўзгартиради);
* **жадвал** — сметанинг рақамлаш қаторидан («1 2 3 …») кейинги қатордан сумма қаторигача: қиймат, формула
  (қатор силжишига мослаб), шрифт, ранг, чегара, бирлашган катаклар, қатор баландлиги — асл файлдагидек;
* **ўз сводкаси** — асл файлдаги матн ва фоизлар билан; формулалари шу блокнинг сумма қаторига боғланади.
  Асл файлдаги имзолар («Составил / Проверил») олинмайди.

Охирида — **умумий жами**: ҳар смета «Всего с НДС» билан ва барча сводкалар йиғиндиси. Ҳаммаси формула —
Excel'да бирор нарх ўзгарса, блок сводкаси ҳам, умумий жами ҳам ўзи қайта ҳисобланади.

Сметалар тартиби — папкалар дарахти бўйича (``tree``): смета­чи папка ичида сметаларни, папкалар ичида
папкаларни суради; офёрта — дарахтнинг юқоридан пастга ўқилиши.
"""
import re
from copy import copy
from pathlib import Path
from typing import Dict, List, Optional

from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.formula.translate import Translator
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.merge import MergedCellRange

from core.svodka import OLD_SVODKA_TEXTS, SVODKA_ROWS, make_evaluator, svodka_formulas, svodka_layout
from core.brand import stamp_file
from core.writer import write_cached_values

from .models import Job, Project, ProjectOfyorta
from django.utils.translation import gettext as _, gettext_noop as _noop

YELLOW = PatternFill("solid", fgColor="FFFFFF00")
GREY = PatternFill("solid", fgColor="FFD9D9D9")
CYAN = PatternFill("solid", fgColor="FFCCFFFF")  # смета сарлавҳаси — смета­чи офёртасидагидек
BAND_COLS = 8  # сариқ ва сарлавҳа: A..H (жадвалнинг асосий қисми)
THIN = Side(style="thin")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
MAX_COLS = 30  # асл варақда ўнгда тасодифий форматлар бўлса — шунгача
MIN_COLS = 16  # A..P (нарх, сумма ва турлар)
FILE = "ofyorta/ofyorta.xlsx"
NUM_FMT = "#,##0.00"
_LEAD = re.compile(r"^\s*на\b[\s:,]*", re.I)  # i18n: ok
_SPACES = re.compile(r"\s+")


class OfyortaError(Exception):
    pass


# ===================== сметалар ва тартиб =====================
def _natural(path: str):
    """«10. Благаустройство» «2. Блок-А» дан кейин (рақамлар сон сифатида)."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path)]


def _of(work) -> dict:
    """Ишнинг сметалари: папка — ҳамма ички қисмлари, объект (алоҳида юкланган файллар) — ўзиники."""
    return {"batch__project": work} if isinstance(work, Project) else {"batch": work}


def priced_jobs(work) -> List[Job]:
    """Папка (ёки объект) нинг нархланган сметалари — папкалар тартибида (рақамлари бўйича), папка ичида — жуфтлик тартибида."""
    jobs = list(Job.objects.filter(status=Job.Status.DONE, **_of(work)).exclude(output_path="")
                .select_related("batch"))
    return sorted(jobs, key=lambda j: (_natural(j.batch.folder or ""), j.batch_order, j.created))


def _sheet(wb, job: Job):
    return wb[job.local_sheet] if job.local_sheet in wb.sheetnames else wb.worksheets[0]


def _line(row) -> str:
    return " ".join(_SPACES.sub(" ", str(v)).strip() for v in row if v not in (None, "") and str(v).strip())


def _top_lines(job: Job) -> List[str]:
    """Сметанинг жадвалгача бўлган қаторлари (матн)."""
    start = (job.result or {}).get("start_row") or 20
    try:
        wb = load_workbook(job.abs(job.output_path), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 — файл бузилган бўлса ҳам рўйхат очилсин
        return []
    try:
        ws = _sheet(wb, job)
        return [_line(r) for r in ws.iter_rows(min_row=1, max_row=min(start, 40), max_col=12, values_only=True)]
    finally:
        wb.close()


def _named_above(lines: List[str], marker: str) -> str:
    """«(наименование работ…)» каби изоҳ қаторидан олдинги матн."""
    for i, text in enumerate(lines):
        if i and text.lower().lstrip("(").startswith(marker):
            return next((t for t in reversed(lines[:i]) if t), "")
    return ""


def work_title(job: Job, lines: Optional[List[str]] = None) -> str:
    """Сариқ сарлавҳа: сметадаги «на ФЭС» → «ФЭС»; топилмаса — қисм ёки файл номи."""
    lines = _top_lines(job) if lines is None else lines
    name = _LEAD.sub("", _named_above(lines, "наименование работ")).strip(" ,.;")  # i18n: ok
    return (name or job.batch_label or Path(job.local_name).stem).strip()[:300]


def stroyka_name(lines: List[str]) -> str:
    for marker in ("наименование стройки", "наименование (объекта) стройки"):  # i18n: ok
        name = _named_above(lines, marker)
        if name:
            return name[:500]
    return ""


# сметалар одатда «…/АР/СМЕТА/bv74800.xls» да: «СМЕТА» папкаси ҳеч нима демайди — номга қўшилмайди
_GENERIC = {"смета", "сметы", "сметалар", "smeta", "smety", "локальная смета", "локальные сметы", "лрв"}  # i18n: ok


def _segs(folder: str) -> List[str]:
    return [s.strip() for s in (folder or "").split("/") if s.strip()]


def common_root(jobs) -> List[str]:
    """Ҳамма сметалар учун умумий юқори папкалар («после напу техником / НУРАФШОН SITY (2) / …»)."""
    paths = [_segs(j.batch.folder) for j in jobs]
    if not paths:
        return []
    root = paths[0]
    for p in paths[1:]:
        n = 0
        while n < min(len(root), len(p)) and root[n] == p[n]:
            n += 1
        root = root[:n]
    return root


def folder_title(job: Job, root_len: int) -> str:
    """Сметанинг номи — файл йўли (умумий юқори папкаларсиз): «БЛОК-А / АР / СМЕТА / bv74800»."""
    segs = _segs(job.batch.folder)[root_len:] + [Path(job.local_name).stem]
    return " / ".join(s for s in segs if s)[:300]


def auto_titles(jobs: Dict[str, Job]) -> Dict[str, str]:
    """Стандарт сарлавҳалар — файл йўли; иккита смета бир хил йўлда бўлса — юклаш номи қўшилади."""
    root_len = len(common_root(jobs.values()))
    titles = {k: folder_title(j, root_len) or work_title(j) for k, j in jobs.items()}
    count: Dict[str, int] = {}
    for t in titles.values():
        count[t] = count.get(t, 0) + 1
    for k, j in jobs.items():
        if count[titles[k]] > 1 and j.batch_label:
            titles[k] = f"{titles[k]} — {j.batch_label}"[:300]
    return titles


def tree(parts: List[dict], jobs: Dict[str, Job], group: bool = False) -> List[dict]:
    """Тартибланган рўйхатдан папкалар дарахти: папка ``{"kind": "folder", "name", "path", "children"}``,
    смета ``{"kind": "file", "part", "job", "segs", "where", "label", "folder"}`` (``where`` — файл йўли умумий юқори папкаларсиз). Тартиб ўзгармайди: бир папкадаги сметалар орасига
    бошқаси сурилган бўлса, папка икки жойда кўринади. ``group=True`` — папка биринчи учраган жойида
    (ҳамма сметалари ёнма-ён; стандарт тартиб учун)."""
    skip = len(common_root([jobs[p["job"]] for p in parts if p["job"] in jobs]))
    root = {"children": [], "index": {}}
    chain = []  # ҳозир очиқ папкалар: [(ном, тугун)]
    for p in parts:
        job = jobs.get(p["job"])
        if job is None:
            continue
        segs = _segs(job.batch.folder)
        if group:
            node, path = root, ""
            for seg in segs:
                path = f"{path}/{seg}" if path else seg
                child = node["index"].get(seg)
                if child is None:
                    child = {"kind": "folder", "name": seg, "path": path, "children": [], "index": {}}
                    node["index"][seg] = child
                    node["children"].append(child)
                node = child
        else:
            k = 0
            while k < min(len(chain), len(segs)) and chain[k][0] == segs[k]:
                k += 1
            del chain[k:]
            node = chain[-1][1] if chain else root
            for n, seg in enumerate(segs[k:], start=k):
                child = {"kind": "folder", "name": seg, "path": "/".join(segs[:n + 1]), "children": []}
                node["children"].append(child)
                chain.append((seg, child))
                node = child
        title = (p.get("title") or "").strip()
        node["children"].append({"kind": "file", "part": p, "job": job, "segs": segs,
                                 "where": "/".join(segs[skip:] + [job.local_name]),
                                 # sahifada katta — asl nomi; sarlavha faqat tartib raqami bo'lsa ("1", "2") — ko'rsatilmaydi
                                 "label": job.local_name if not title or title.rstrip(".").isdigit() else title,
                                 "folder": "/".join(segs[skip:])})
    return root["children"]


def flatten(nodes: List[dict]) -> List[dict]:
    out = []
    for n in nodes:
        out += [n["part"]] if n["kind"] == "file" else flatten(n["children"])
    return out


def sync_parts(project, saved: Optional[List[dict]]) -> List[dict]:
    """Сақланган тартиб (сметачи қандай сурган бўлса — шундай) + янги нархланганлар (ўз папкасидаги охирги
    сметадан кейин); ўчирилган ёки нархи йўқолганлари олиб ташланади. Биринчи марта — папкалар бўйича."""
    jobs = {str(j.pk): j for j in priced_jobs(project)}
    auto = auto_titles(jobs)
    out, seen = [], set()
    for p in saved or []:
        key = str(p.get("job", ""))
        if key in jobs and key not in seen:
            seen.add(key)
            title = " ".join(str(p.get("title") or "").split())[:300]
            # смета­чи ёзган ном сақланади; стандарт (эски «файл номи / на …» ҳам) — папкадан олинган номга
            mine = bool(title) and title != auto[key] and (p.get("auto") is False or (
                "auto" not in p and title != work_title(jobs[key])))
            out.append({"job": key, "title": title if mine else auto[key], "auto": not mine,
                        "include": bool(p.get("include", True))})
    if not out:
        out = [{"job": key, "title": auto[key], "auto": True, "include": True} for key in jobs]
        return flatten(tree(out, jobs, group=True))
    for key, job in jobs.items():
        if key in seen:
            continue
        segs, best, at = _segs(job.batch.folder), 0, len(out)
        for i, p in enumerate(out):
            other = _segs(jobs[p["job"]].batch.folder)
            n = 0
            while n < min(len(segs), len(other)) and segs[n] == other[n]:
                n += 1
            if n and n >= best:
                best, at = n, i + 1
        out.insert(at, {"job": key, "title": auto[key], "auto": True, "include": True})
    return out


def for_project(project, save: bool = True) -> ProjectOfyorta:
    """Папка ёки объектнинг офёртаси (биринчи очилганда — стандарт тартиб ва сарлавҳалар билан)."""
    field = "project" if isinstance(project, Project) else "batch"
    doc = ProjectOfyorta.objects.filter(**{field: project}).first()
    if doc is None:
        doc = ProjectOfyorta(owner=project.owner, name=project.name[:300], **{field: project})
    parts = sync_parts(project, doc.parts)
    if parts != doc.parts:
        doc.parts = parts
        if save:
            doc.save()
    elif save and doc.pk is None:
        doc.save()
    return doc


# ===================== Excel =====================
def _int(v) -> Optional[int]:
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else None


def numbering_row(ws, start: int) -> Optional[int]:
    """Жадвал устунлари рақамланган қатор («1 2 3 4 …») — блок ундан кейинги қатордан бошланади."""
    for r in range(start - 1, max(0, start - 16), -1):
        if [_int(ws.cell(r, c).value) for c in (1, 2, 3)] == [1, 2, 3]:
            return r
    return None


def header_top(ws, num_row: int) -> int:
    """Жадвал сарлавҳасининг биринчи қатори («N п.п.», «№ п/п»)."""
    for r in range(num_row - 1, max(0, num_row - 6), -1):
        a = str(ws.cell(r, 1).value or "").lower()
        if "п.п" in a or "п/п" in a or a.startswith(("n ", "№")):  # i18n: ok
            return r
    return num_row


class _Writer:
    def __init__(self, ws):
        self.ws = ws
        self.r = 1
        self.width = MIN_COLS
        self.filter_row = None  # «1 2 3 …» қатори — фильтр шу ерда
        self._styles = {}

    # --- асл варақдан нусха ---
    def _style(self, src, dst):
        if not src.has_style:
            return
        key = id(src.parent.parent), tuple(src._style)
        known = self._styles.get(key)
        if known is not None:
            dst._style = copy(known)
            return
        dst.font, dst.fill, dst.border = copy(src.font), copy(src.fill), copy(src.border)
        dst.alignment, dst.protection, dst.number_format = copy(src.alignment), copy(src.protection), src.number_format
        self._styles[key] = copy(dst._style)

    def copy_rows(self, src, r1: int, r2: int, dest: int, cols: int, cached=None) -> int:
        """``src`` нинг r1..r2 қаторлари ``dest`` дан; формулалар силжишга мослашади. Қайтади: силжиш."""
        delta = dest - r1
        # бирлашмалар аввал: ўрнидаги MergedCell'лар кейин асл услубни олади (merge_cells + format()
        # катта сметада секин — чегаралар барибир ҳар катакдан нусха)
        for mr in list(src.merged_cells.ranges):
            if mr.min_row >= r1 and mr.max_row <= r2 and mr.min_col <= cols:
                self._merge(mr.min_row + delta, mr.min_col, mr.max_row + delta, min(mr.max_col, cols))
        for row in src.iter_rows(min_row=r1, max_row=r2, max_col=cols):
            for c in row:
                t = self.ws.cell(row=c.row + delta, column=c.column)
                self._style(c, t)
                if isinstance(c, MergedCell):
                    continue
                v = c.value
                if isinstance(v, ArrayFormula):
                    v = v.text
                if isinstance(v, str) and v.startswith("="):
                    v = self._formula(v, c, t, cached)
                if v is not None:
                    t.value = v
        for r in range(r1, r2 + 1):
            d = src.row_dimensions.get(r) if hasattr(src.row_dimensions, "get") else None
            if d is not None and (d.height or d.hidden):
                nd = self.ws.row_dimensions[r + delta]
                nd.height, nd.hidden = d.height, d.hidden
        return delta

    def _merge(self, r1: int, c1: int, r2: int, c2: int):
        if r1 == r2 and c1 == c2:
            return
        ws = self.ws
        ws.merged_cells.ranges.add(MergedCellRange(ws, f"{get_column_letter(c1)}{r1}:{get_column_letter(c2)}{r2}"))
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                if (r, c) != (r1, c1):
                    ws._cells[r, c] = MergedCell(ws, r, c)

    def _formula(self, v: str, c, t, cached):
        """Ўз варағидаги формула — силжитилади; бошқа варақ ёки файлга боғланган — асл файлдаги қиймати
        (у варақлар офёртада йўқ)."""
        if "!" in v or "[" in v:
            return cached(c.coordinate) if cached else None
        try:
            return Translator(v, origin=c.coordinate).translate_formula(t.coordinate)
        except Exception:  # noqa: BLE001
            return cached(c.coordinate) if cached else None

    # --- ўзимиз ёзадиган қаторлар ---
    def band(self, text: Optional[str], fill=YELLOW, size=12, height=24, cols=None):
        cols = cols or self.width
        # бирлаштирилмайди: ҳар катак ўзи бўялади (тепадаги катаклардек) — устунни пастга тортганда
        # бирлашма бутун қаторни танлаб юбормайди
        for col in range(1, cols + 1):
            cell = self.ws.cell(self.r, col)
            cell.fill, cell.border = fill, BOX
        if text:
            a = self.ws.cell(self.r, 1, text)
            a.font = Font(name="Times New Roman", size=size, bold=True)
            a.alignment = Alignment(vertical="center", wrap_text=True)
        self.ws.row_dimensions[self.r].height = height
        self.r += 1

    def title(self, text: str, cols=None, size=12, height=24, fill=CYAN):
        """Блок сарлавҳаси (бу қайси иш) — сариқ қатор остида: оч ҳаворанг, қалин, тагига чизилган."""
        cols = cols or self.width
        self._merge(self.r, 1, self.r, cols)
        for col in range(1, cols + 1):
            cell = self.ws.cell(self.r, col)
            cell.border = BOX
            if fill:
                cell.fill = fill
        a = self.ws.cell(self.r, 1, text)
        a.font = Font(name="Times New Roman", size=size, bold=True, underline="single")
        a.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        self.ws.row_dimensions[self.r].height = height
        self.r += 1

    def text(self, text: str, size=11, bold=False, italic=False, center=True, height=None, cols=8):
        a = self.ws.cell(self.r, 1, text)
        a.font = Font(name="Times New Roman", size=size, bold=bold, italic=italic)
        a.alignment = Alignment(horizontal="center" if center else "left", vertical="center", wrap_text=True)
        self.ws.merge_cells(start_row=self.r, end_row=self.r, start_column=1, end_column=cols)
        if height:
            self.ws.row_dimensions[self.r].height = height
        self.r += 1


def _cached(path: Path, job: Job):
    """Асл файлдаги ҳисобланган қийматлар — керак бўлгандагина очилади."""
    state = {}

    def value(coord):
        if "ws" not in state:
            wb = load_workbook(path, data_only=True)
            state["wb"], state["ws"] = wb, _sheet(wb, job)
        return state["ws"][coord].value

    def close():
        if "wb" in state:
            state["wb"].close()

    return value, close


_RANGE = re.compile(r"(\$?[A-Z]{1,3}\$?)(\d+):(\$?[A-Z]{1,3}\$?)(\d+)")


def _clamp_sums(ws, row: int, top: int, cols: int):
    """Сумма қаторидаги диапазон блок бошидан юқорига чиқмасин (тепадаги бўш қаторлар олинмаганда
    ``SUM(H15:…)`` олдинги блок сводкасини қўшиб юбормасин)."""
    for c in range(1, cols + 1):
        cell = ws.cell(row, c)
        v = cell.value
        if isinstance(v, str) and v.startswith("="):
            cell.value = _RANGE.sub(lambda m: f"{m[1]}{max(int(m[2]), top)}:{m[3]}{m[4]}"
                                    if int(m[2]) < top <= int(m[4]) else m[0], v)


def _block(w: _Writer, n: int, title: str, src, job: Job, cached) -> dict:
    res = job.result or {}
    start, sum_row, svod = res.get("start_row"), res.get("sum_row"), res.get("svodka_start")
    if not (start and sum_row and svod):
        raise OfyortaError(_("«{0}»: нархлаш натижаси эски — сметани қайта нархланг").format(title))
    smart = (res.get("mode") or job.mode) == "smart"
    extra = [tuple(x) for x in (res.get("extra_columns") or [])] if smart else []
    layout = svodka_layout(extra or None)
    norm = lambda t: _SPACES.sub(" ", str(t or "")).strip().upper()  # noqa: E731
    if norm(src.cell(svod, 3).value) not in {norm(layout[0][1])} | {norm(t) for t in OLD_SVODKA_TEXTS[layout[0][0]]}:
        raise OfyortaError(_("«{0}»: сводка жойи ўзгарган — сметани қайта нархланг").format(title))
    num = numbering_row(src, start)
    first = num + 1 if num else start
    cols = max(MIN_COLS, min(src.max_column, MAX_COLS))
    if n > 1:
        w.band(None, cols=BAND_COLS, height=12)  # бўш сариқ қатор — блоклар ажратувчиси (биринчисида йўқ)
        # сарлавҳа — сметанинг ўзиники («РАЗДЕЛ 1. …»): сариқ остида бўш жойсиз (смета­чи офёртасидагидек)
        while first < sum_row and all(src.cell(first, c).value in (None, "") for c in range(1, cols + 1)):
            first += 1
    top = w.r
    delta = w.copy_rows(src, first, sum_row, w.r, cols, cached)
    new_sum = sum_row + delta
    _clamp_sums(w.ws, new_sum, top, cols)
    w.r = new_sum + 1
    s = w.r
    formulas = svodka_formulas(s, new_sum, nds_from_cell=smart, extra=extra or None)
    cells = {}
    for k, (key, _text, _pct) in enumerate(layout):
        w.copy_rows(src, svod + k, svod + k, s + k, 8)
        if key in OLD_SVODKA_TEXTS:  # эски файлда «Зарплата» — офёртада янги номи
            w.ws.cell(s + k, 3).value = _text
        w.ws.cell(s + k, 8).value = formulas[k]
        cells[key] = f"H{s + k}"
    w.r = s + len(layout)
    return {"title": title, "cells": cells, "fmt": w.ws.cell(s, 8).number_format or NUM_FMT, "cols": cols}


def _pct_of(ws, addr: Optional[str]):
    """Блок сводкаси қаторидаги фоиз (D катак) — сон бўлса."""
    if not addr:
        return None
    v = ws[f"D{addr[1:]}"].value
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _grand(w: _Writer, blocks: List[dict]):
    """Охирида: битта бўш оқ қатор ва ҳамма сметалар сводкаларининг йиғиндиси (формула) — сариқ ва сарлавҳасиз.
    Кўриниши — сметалар сводкасидек: қаторлар охирги смета сводкасидан нусха (шрифт, бирлашма, D даги фоиз);
    фоиз ҳамма сметада бир хил бўлса кўрсатилади, ҳар хил бўлса — бўш (ёлғон фоиз чиқмасин). H — йиғинди."""
    ws = w.ws
    w.r += 1  # бўш оқ қатор — охирги смета сводкасидан ажратади
    last = blocks[-1]["cells"]
    rows = list(SVODKA_ROWS)
    extra = [c for b in blocks for k, c in b["cells"].items() if k.startswith("extra_")]
    if extra:  # сметачи қўшган устунлар — битта қатор, «Всего прямых затрат» дан олдин
        i = next(k for k, (key, _t, _p) in enumerate(rows) if key == "pryamye")
        rows.insert(i, ("extra", "Қўшимча устунлар", None))  # i18n: ok
    for key, text, _pct in rows:
        like = last.get(key) or last.get("pryamye")
        src_row = int(like[1:])
        w.copy_rows(ws, src_row, src_row, w.r, 8)
        cells = extra if key == "extra" else [b["cells"][key] for b in blocks if key in b["cells"]]
        if key == "extra" or key not in last:
            ws.cell(w.r, 3).value = text
        pcts = {_pct_of(ws, b["cells"].get(key)) for b in blocks} if key != "extra" else {None}
        ws.cell(w.r, 4).value = pcts.pop() if len(pcts) == 1 else None
        ws.cell(w.r, 8).value = "=" + "+".join(cells)
        for col in range(1, 9):  # умумий жами — қалин (смета сводкасининг ўз шрифти, ранги сақланади)
            c = ws.cell(w.r, col)
            if not isinstance(c, MergedCell) and c.font and not c.font.b:
                f = copy(c.font)
                f.b = True
                c.font = f
        w.r += 1


def write(doc: ProjectOfyorta, parts: List[dict], jobs: Dict[str, Job], step=None) -> dict:
    wb = Workbook()
    ws = wb.active
    ws.title = "Офёрта"  # i18n: ok
    w = _Writer(ws)
    blocks, notes = [], []
    for i, p in enumerate(parts, 1):
        job = jobs.get(p["job"])
        if job is None:
            notes.append(_noop("«{0}» — смета ўчирилган ёки нархи йўқ, олинмади").format(p['title']))
            continue
        if step:
            step(_noop("Смета қўшилмоқда: {0}").format(p['title']), i - 1, len(parts), p["job"])
        path = job.abs(job.output_path)
        if not path.is_file():
            raise OfyortaError(_("«{0}»: нархланган файл топилмади — сметани қайта нархланг").format(p['title']))
        src_wb = load_workbook(path)
        cached, close = _cached(path, job)
        try:
            src = _sheet(src_wb, job)
            if not blocks:
                _head(w, doc, src, job, cached)
            blocks.append(_block(w, len(blocks) + 1, p["title"], src, job, cached))
        finally:
            close()
            src_wb.close()
    if not blocks:
        raise OfyortaError(_("Битта ҳам смета олинмади"))
    if step:
        step(_noop("Умумий сводка ва Excel файл ёзилмоқда…"), len(parts), len(parts))
    end = w.r - 1  # охирги смета сводкаси тугади — умумий сводка фильтрга кирмайди
    if w.filter_row and end > w.filter_row:
        ws.auto_filter.ref = f"A{w.filter_row}:{get_column_letter(w.width)}{end}"
    _grand(w, blocks)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    out = doc.work.abs(FILE)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.xlsx")
    wb.save(tmp)
    write_cached_values(tmp, {ws.title: _values(ws)})
    stamp_file(tmp)  # файл хусусиятлари: mhisobot.uz
    tmp.replace(out)
    return {"blocks": len(blocks), "notes": notes}


def _values(ws) -> dict:
    """Ҳамма формулалар натижаси (нархлаш файли билан бир хил баҳолагич)."""
    written = {c.coordinate: c.value for row in ws.iter_rows() for c in row if c.value is not None}
    ev = make_evaluator(written, lambda a: None)
    out = {}
    for addr, v in written.items():
        if isinstance(v, str) and v.startswith("="):
            try:
                out[addr] = ev.value(addr)
            except Exception:  # noqa: BLE001 — қўлда ёзилган тушунилмаган формула: Excel ўзи ҳисоблайди
                pass
    return out


def _head(w: _Writer, doc: ProjectOfyorta, src, job: Job, cached=None):
    """Бош қисм — биринчи сметанинг ўз тепаси ўзгаришсиз («Форма №5», қурилиш номи, «ЛОКАЛЬНАЯ РЕСУРСНАЯ
    ВЕДОМОСТЬ», «на …», «Основание», жадвал сарлавҳаси ва 1 2 3 … қатори) — смета­чи офёртасидагидек."""
    cols = max(MIN_COLS, min(src.max_column, MAX_COLS))
    start = (job.result or {}).get("start_row") or 1
    num = numbering_row(src, start) or start - 1
    if num >= 1:
        w.copy_rows(src, 1, num, 1, cols, cached)
        w.r = num + 1
        top = header_top(src, num)
        w.ws.freeze_panes = f"A{w.r}"
        w.filter_row = num
        w.ws.print_title_rows = f"{top}:{num}"
    else:
        w.text(doc.name, size=12, bold=True, height=20)
    for col in range(1, cols + 1):
        letter = get_column_letter(col)
        d = src.column_dimensions.get(letter) if hasattr(src.column_dimensions, "get") else None
        if d is not None and d.width:
            w.ws.column_dimensions[letter].width = d.width
    w.width = cols


def make(doc: ProjectOfyorta, progress=None) -> ProjectOfyorta:
    """Танланган сметаларни белгиланган тартибда ўқиб, офёрта файлини ёзади."""
    def step(text, done=0, total=0, job=""):
        doc.progress = {"step": text, "done": done, "total": total, "job": job}
        ProjectOfyorta.objects.filter(pk=doc.pk).update(progress=doc.progress)
        if progress:
            progress()

    try:
        parts = [p for p in doc.parts if p.get("include", True)]
        if not parts:
            raise OfyortaError(_("Битта ҳам смета танланмаган"))
        jobs = {str(j.pk): j for j in Job.objects.filter(
            pk__in=[p["job"] for p in parts], status=Job.Status.DONE, **_of(doc.work)).exclude(output_path="")
            .select_related("batch")}
        out = write(doc, parts, jobs, step)
        doc.file = FILE
        doc.total = sum(jobs[p["job"]].sum_total or 0 for p in parts if p["job"] in jobs)
        doc.status, doc.error, doc.built = ProjectOfyorta.Status.READY, "\n".join(out["notes"]), timezone.now()
        doc.progress = {"step": _noop("Тайёр"), "done": len(parts), "total": len(parts)}
        doc.save()
    except Exception as e:  # noqa: BLE001 — сабаб саҳифада кўринади
        doc.status = ProjectOfyorta.Status.FAILED
        doc.error = str(e) if isinstance(e, OfyortaError) else f"{type(e).__name__}: {e}"
        doc.save(update_fields=["status", "error", "updated"])
    return doc
