# i18n: ok-file — панел ва ички текширув (доим кирилл)
"""Шаблонлар: файлни текшириш ва сақлаш, версия, кўриниш (preview), брендли юклаб олиш, кунлик статистика.

Хавфсизлик:
* фақат ``.docx .xlsx .pdf .doc .xls``; макросли файллар (``.xlsm .docm``, ичида ``vbaProject.bin`` ёки
  ``macroEnabled`` контент тури, эски форматда ``_VBA_PROJECT``) рад этилади;
* кенгайтма файлнинг ичи билан солиштирилади (PDF — ``%PDF``, OOXML — ZIP, эски формат — OLE сарлавҳаси);
* ҳажм чегараси — панел «Созламалар» (``shablon_max_mb``);
* файл номи диск учун — тасодифий (uuid), асл номи фақат юклаб олишда."""
import datetime as dt
import hashlib
import re
import uuid
import zipfile
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from django.conf import settings
from django.db.models import F
from django.utils import timezone
from django.utils.text import slugify

from .models import DayStat, Shablon, ShablonFile

ALLOWED = {"docx", "xlsx", "pdf", "doc", "xls"}
MACRO_EXT = {"xlsm", "docm", "xltm", "dotm", "xlsb", "xlam", "pptm"}
OOXML = {"docx", "xlsx"}
OLE = {"doc", "xls"}
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
    "doc": "application/msword",
    "xls": "application/vnd.ms-excel",
}
KIND_LABEL = {"docx": "Word", "doc": "Word", "xlsx": "Excel", "xls": "Excel", "pdf": "PDF"}
PREVIEW_PARAS = 80  # Word кўринишида нечта хат боши
PREVIEW_ROWS = 300  # Excel кўринишида нечта қатор


class FileError(ValueError):
    """Файл қабул қилинмайди (сабаби — матнда)."""


def media() -> Path:
    return Path(settings.MEDIA_ROOT) / "shablon"


def max_bytes() -> int:
    from panel import conf
    return int(conf.get("shablon_max_mb"))


# ----------------------------------------------------------------------------- текшириш
def ext_of(name: str) -> str:
    return Path(name or "").suffix.lower().lstrip(".")


def check(name: str, data: bytes) -> str:
    """Қайтади: кенгайтма. Қабул қилинмаса — ``FileError``."""
    ext = ext_of(name)
    if ext in MACRO_EXT:
        raise FileError(f"«{name}»: макросли файл (.{ext}) қабул қилинмайди — оддий .docx / .xlsx қилиб сақланг")
    if ext not in ALLOWED:
        raise FileError(f"«{name}»: фақат .docx, .xlsx, .pdf (ёки эски .doc, .xls)")
    if not data:
        raise FileError(f"«{name}»: файл бўш")
    if len(data) > max_bytes():
        raise FileError(f"«{name}»: {len(data) // (1024 * 1024) + 1} МБ — чегара {max_bytes() // (1024 * 1024)} МБ")
    if ext == "pdf":
        if not data[:1024].lstrip().startswith(b"%PDF"):
            raise FileError(f"«{name}»: PDF эмас (ичи бошқа файл)")
    elif ext in OOXML:
        _check_ooxml(name, data, ext)
    elif ext in OLE:
        if not data.startswith(OLE_MAGIC):
            raise FileError(f"«{name}»: .{ext} эмас (ичи бошқа файл)")
        if b"_VBA_PROJECT" in data or "_VBA_PROJECT".encode("utf-16-le") in data:
            raise FileError(f"«{name}»: ичида макрос бор — макроссиз сақланг")
    return ext


def _check_ooxml(name: str, data: bytes, ext: str) -> None:
    try:
        with zipfile.ZipFile(BytesIO(data)) as z:
            names = {n.lower() for n in z.namelist()}
            if "[content_types].xml" not in names:
                raise FileError(f"«{name}»: .{ext} эмас (ичи бошқа файл)")
            if any(n.endswith("vbaproject.bin") for n in names):
                raise FileError(f"«{name}»: ичида макрос бор — макроссиз .{ext} қилиб сақланг")
            ct = z.read(next(n for n in z.namelist() if n.lower() == "[content_types].xml")).decode("utf-8", "ignore")
            if "macroenabled" in ct.lower():
                raise FileError(f"«{name}»: макросли файл — оддий .{ext} қилиб сақланг")
            need = "word/document.xml" if ext == "docx" else "xl/workbook.xml"
            if need not in names:
                raise FileError(f"«{name}»: .{ext} эмас (ичи бошқа файл)")
    except zipfile.BadZipFile:
        raise FileError(f"«{name}»: .{ext} эмас ёки бузилган") from None


# ----------------------------------------------------------------------------- сақлаш
def safe_name(name: str) -> str:
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", Path(name or "").stem)
    stem = " ".join(stem.split())[:150] or "shablon"
    return f"{stem}.{ext_of(name)}"


def add_file(sh: Shablon, upload, user, *, replace: ShablonFile = None) -> ShablonFile:
    """Юкланган файл → диск ва база. ``replace`` берилса — шу файлнинг янги версияси (эскиси архивга)."""
    data = upload.read()
    ext = check(upload.name, data)
    if replace is not None and replace.shablon_id != sh.pk:
        raise FileError("Бу файл бошқа шаблонники")
    d = media() / str(sh.pk)
    d.mkdir(parents=True, exist_ok=True)
    disk = f"{uuid.uuid4().hex}.{ext}"
    (d / disk).write_bytes(data)
    kw = {"shablon": sh, "name": safe_name(upload.name), "ext": ext, "path": f"{sh.pk}/{disk}", "size": len(data),
          "sha1": hashlib.sha1(data).hexdigest(), "uploaded_by": user if user and user.is_authenticated else None}
    if replace is not None:
        last = sh.files.filter(slot=replace.slot).order_by("-version").first()
        sh.files.filter(slot=replace.slot, archived=False).update(archived=True)
        f = ShablonFile.objects.create(slot=replace.slot, version=(last.version if last else 0) + 1,
                                       order=replace.order, **kw)
    else:
        top = sh.files.order_by("-order").values_list("order", flat=True).first()
        f = ShablonFile.objects.create(order=(top or 0) + 1, **kw)
    Shablon.objects.filter(pk=sh.pk).update(updated=timezone.now())
    return f


def file_path(f: ShablonFile) -> Path:
    p = (media() / f.path).resolve()
    if media().resolve() not in p.parents:  # базадаги йўл ҳеч қачон media/shablon дан ташқарига чиқмайди
        raise FileNotFoundError(f.path)
    return p


def delete_files(sh: Shablon) -> None:
    import shutil
    shutil.rmtree(media() / str(sh.pk), ignore_errors=True)


def unique_slug(title: str, pk=None) -> str:
    from web.translit import to_latin
    base = slugify(to_latin(title or ""))[:100].strip("-") or "shablon"
    slug, i = base, 2
    while Shablon.objects.filter(slug=slug).exclude(pk=pk).exists():
        slug, i = f"{base}-{i}", i + 1
    return slug


# ----------------------------------------------------------------------------- юклаб олиш
def download_bytes(f: ShablonFile) -> bytes:
    """Файл байтлари; .docx / .xlsx га бренд метамаълумоти (Файл → Сведения). Ҳужжат матнига тегилмайди."""
    data = file_path(f).read_bytes()
    if f.ext in OOXML:
        from core import brand
        data = brand.stamp_bytes(data)
    return data


def download_name(f: ShablonFile) -> str:
    from web import brand
    return brand.name(f.name)


# ----------------------------------------------------------------------------- кўриниш
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_paragraphs(path: Path, limit: int = PREVIEW_PARAS) -> list:
    """Word ҳужжатнинг бошидаги хат бошлари (жадвал катаклари ҳам) — оддий матн, кўриниш учун."""
    out = []
    try:
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError):
        return out
    for p in root.iter(f"{_W}p"):
        text = "".join(t.text or "" for t in p.iter(f"{_W}t")).strip()
        if text:
            out.append(text)
            if len(out) >= limit:
                break
    return out


def preview(f: ShablonFile) -> dict:
    """``{"kind": "xlsx", "html": …}`` | ``{"kind": "docx", "paras": […]}`` | ``{"kind": "none"}``."""
    try:
        path = file_path(f)
    except FileNotFoundError:
        return {"kind": "none"}
    if not path.is_file():
        return {"kind": "none"}
    if f.ext == "xlsx":
        from jobs import xlview
        try:
            data = xlview.cached(media() / "preview", f"{f.pk}|{PREVIEW_ROWS}", path,
                                 lambda: xlview.render(path, max_rows=PREVIEW_ROWS))
        except Exception:  # noqa: BLE001 — кўриниш чиқмаса ҳам саҳифа очилади
            return {"kind": "none"}
        return {"kind": "xlsx", "html": data["html"], "truncated": data.get("truncated")}
    if f.ext == "docx":
        paras = docx_paragraphs(path)
        if not paras:
            return {"kind": "none"}
        return {"kind": "docx", "paras": paras, "html": docx_html(f, path)}
    return {"kind": "none"}


def docx_html(f: ShablonFile, path: Path, limit: int = 0) -> str:
    """Word'дагидек HTML кўриниш (shablon/docx_html.py), файл ўзгармагунча кешда (sha1 бўйича)."""
    from django.core.cache import cache

    from .docx_html import render
    key = f"shablon:docx:{f.pk}:{f.sha1}:{limit}:v1"
    out = cache.get(key)
    if out is None:
        try:
            out = render(path, limit=limit)
        except Exception:  # noqa: BLE001 — кўриниш чиқмаса матнли кўринишга қайтилади
            out = ""
        cache.set(key, out, 7 * 86400)
    return out


# ----------------------------------------------------------------------------- статистика
def _bump(sh: Shablon, field: str) -> None:
    Shablon.objects.filter(pk=sh.pk).update(**{field: F(field) + 1})
    day = timezone.localdate()
    n = DayStat.objects.filter(shablon=sh, day=day).update(**{field: F(field) + 1})
    if not n:
        obj, created = DayStat.objects.get_or_create(shablon=sh, day=day, defaults={field: 1})
        if not created:
            DayStat.objects.filter(pk=obj.pk).update(**{field: F(field) + 1})


def count_view(sh: Shablon) -> None:
    _bump(sh, "views")


def count_download(sh: Shablon, f: ShablonFile) -> None:
    _bump(sh, "downloads")
    ShablonFile.objects.filter(pk=f.pk).update(downloads=F("downloads") + 1)


def period_stats(days: int = 30) -> dict:
    """Панел: охирги ``days`` кун — жами ва энг кўп кўрилган / юклаб олинганлар."""
    from django.db.models import Sum
    since = timezone.localdate() - dt.timedelta(days=days - 1)
    qs = DayStat.objects.filter(day__gte=since)
    tot = qs.aggregate(v=Sum("views"), d=Sum("downloads"))
    per = (qs.values("shablon_id", "shablon__title", "shablon__slug")
           .annotate(v=Sum("views"), d=Sum("downloads")))
    return {"views": tot["v"] or 0, "downloads": tot["d"] or 0, "since": since,
            "top_views": [r for r in sorted(per, key=lambda r: -r["v"]) if r["v"]][:10],
            "top_downloads": [r for r in sorted(per, key=lambda r: -r["d"]) if r["d"]][:10]}


# ----------------------------------------------------------------------------- карточка муқоваси
COVER_LINES = 9
COVER_BLOCKS = 16  # муқовадаги Word кўринишида нечта хат боши


def _xlsx_rows(path: Path, n_rows: int = 8, n_cols: int = 5) -> list:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        out = []
        for row in ws.iter_rows(max_row=40, max_col=n_cols, values_only=True):
            cells = ["" if v is None else str(v)[:40] for v in row]
            if any(cells):
                out.append(cells + [""] * (n_cols - len(cells)))
            if len(out) >= n_rows:
                break
        return out
    finally:
        wb.close()


def cover(f) -> dict:
    """Карточкадаги «қоғоз» муқова: ``{"kind": "doc", "lines": […]}`` | ``{"kind": "sheet", "rows": [[…]]}`` |
    ``{"kind": "none"}``. Файл ўзгармагунча кешда (sha1 бўйича)."""
    from django.core.cache import cache
    if f is None:
        return {"kind": "none"}
    key = f"shablon:cover:{f.pk}:{f.sha1}:v2"
    data = cache.get(key)
    if data is not None:
        return data
    data = {"kind": "none"}
    try:
        path = file_path(f)
        if f.ext == "docx":
            lines = docx_paragraphs(path, COVER_LINES)
            if lines:
                data = {"kind": "doc", "lines": [x[:90] for x in lines], "html": docx_html(f, path, COVER_BLOCKS)}
        elif f.ext == "xlsx":
            rows = _xlsx_rows(path)
            if rows:
                data = {"kind": "sheet", "rows": rows}
    except Exception:  # noqa: BLE001 — муқова чиқмаса ҳам карточка кўринади
        data = {"kind": "none"}
    cache.set(key, data, 7 * 86400)
    return data
