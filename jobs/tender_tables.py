"""Тендер жадваллари (Ведомость объемов работ, Ведомость компонентов, Сводная таблица) — нархланган
сметадан, смета­чининг ҳамма тузатишлари билан (``Job.output_path``). Ҳисоб — ``core.tender_tables``.

Битта смета — ўзидан. Папка ёки объект — офёртадаги тартиб, белгиланганлари ва сариқ сарлавҳалари билан:
ведомостда ҳар смета ўз сарлавҳаси ва «Итого» си билан, компонентлар ва сводка — умумий."""
import re
import zipfile
from io import BytesIO
from pathlib import Path
from typing import List, Tuple

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

from core import tender_tables as tt
from core.pipeline import MACHINIST, WORK_HEADER
from web import brand as brandfile
from django.utils.translation import gettext as _

from .models import Job


_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')  # Windows файл номида бўлмайдиган белгилар


class TenderTablesError(Exception):
    pass


def _col(letter, default: int) -> int:
    try:
        return column_index_from_string(str(letter).strip().upper()) if letter else default
    except ValueError:
        return default


def _number(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def tables_for(job: Job) -> tt.Tables:
    r = job.result or {}
    start, end = r.get("start_row"), r.get("end_row")
    path = job.abs(job.output_path) if job.output_path else None
    if job.status != Job.Status.DONE or not path or not path.is_file() or not start or not end:
        raise TenderTablesError(_("Смета ҳали нархланмаган"))
    cols = r.get("columns") or {}
    # read_only: қаторлар бир ўтишда ўқилади — папкада юзлаб смета бўлса ҳам тез
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[job.local_sheet] if job.local_sheet in wb.sheetnames else wb.worksheets[0]
        work_rows = [x["row"] for x in r.get("rows") or [] if x.get("status") == WORK_HEADER]
        machinists = [x["row"] for x in r.get("rows") or [] if x.get("status") == MACHINIST]
        title = tt.object_title(ws, start) or job.batch_label or Path(job.local_name).stem
        return tt.build(ws, start, end, percents={**(r.get("percents") or {}), **(job.percents or {})},
                        name_col=_col(cols.get("local_name"), 3), unit_col=_col(cols.get("local_unit"), 4),
                        work_rows=work_rows, title=title, skip_rows=machinists,
                        expect_pryamye=_number((r.get("totals") or {}).get("pryamye")))
    finally:
        wb.close()


def zip_name(job: Job) -> str:
    stem = re.sub(r"_narxlandi$", "", Path(job.download_name).stem)
    return f"{stem} — тендер жадваллари.zip"  # i18n: ok


def work_parts(work) -> Tuple[object, List[Tuple[dict, Job]]]:
    """Папка / объект: офёрта ҳужжати ва унга киритилган сметалар (тартиб ва сарлавҳа — офёртадагидек)."""
    from . import ofyorta
    doc = ofyorta.for_project(work, save=False)
    jobs = {str(j.pk): j for j in ofyorta.priced_jobs(work)}
    parts = [(p, jobs[p["job"]]) for p in doc.parts if p.get("include") and p["job"] in jobs]
    return doc, parts


def work_tables(work) -> Tuple[tt.Tables, List[Job]]:
    doc, parts = work_parts(work)
    if not parts:
        raise TenderTablesError(_("Нархланган смета йўқ (ёки офёртада биронтаси белгиланмаган)"))
    blocks = [((p.get("title") or "").strip() or Path(j.local_name).stem, tables_for(j)) for p, j in parts]
    names = {t.title for _n, t in blocks if t.title}
    title = names.pop() if len(names) == 1 else (doc.name or work.name)
    return tt.combine(blocks, title), [j for _p, j in parts]


def work_zip_name(work) -> str:
    stem = " ".join(_BAD_NAME.sub(" ", work.name or "").split())[:80] or "smeta"
    return f"{stem} — тендер жадваллари.zip"  # i18n: ok


def zip_bytes(tables: tt.Tables) -> bytes:
    """ZIP: учта .xlsx (номлари — тендер намуналаридагидек)."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in tt.workbooks_bytes(tables):
            z.writestr(name, brandfile.xlsx(data))
    return buf.getvalue()


def build_zip(job: Job) -> Tuple[bytes, tt.Tables]:
    tables = tables_for(job)
    return zip_bytes(tables), tables
