"""Каталог: юклаш (архив, ичма-ич файллар, ҳар лист алоҳида), базага ёзиш, вилоятни қўлда танлаш, қидирув.

Юклаш оқими (нарх базасидаги каби, лекин ундан мустақил):
1. Панел файл(лар)ни сақлайди ва нашрни «ўқилмоқда» ҳолатида очади (``start_upload``).
2. Орқа фонда (``read_upload``; worker режимида — ``run_worker``): архивлар очилади (ZIP / RAR / 7z, ичма-ич),
   .xls → .xlsx, ҳар файлнинг ҳар листи ``reader.parse_sheet`` билан ўқилади ва базага ёзилади.
3. Лист номидан вилоят аниқланса — ўзи қўйилади; аниқланмаса — нашр «вилоят танланмаган лист бор» ҳолатида,
   фойдаланувчи ҳар листга қўлда танлайди (``set_region``). Шунгача у листнинг нархлари қидирувга кирмайди.
"""
import datetime as dt
import hashlib
import logging
import statistics
from pathlib import Path, PurePosixPath

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.normalize import name_unit_key
from resbase.regions import REGION_LABELS

from . import params as P
from . import reader as R
from .models import Edition, Firm, Offer, Product, Sheet

log = logging.getLogger(__name__)

UPLOAD_DIR = "katalog"
LEASE_STALE = dt.timedelta(minutes=5)
STUCK_MINUTES = 15
KEEPALIVE_SECONDS = 30
DUP_WARN = "шу завод шу маҳсулотга"
CHUNK = 500  # SQLite: битта сўровда «IN (…)» чегараси


class BadUpload(ValueError):
    """Юкланган файл каталог эмас ёки очилмади — фойдаланувчига айтилади, тизим хатоси эмас (логда traceback'сиз)."""


# Каталог эмас файллар: номи ёки листидан таниймиз — хабарда «бу нима» деб айтиш учун
NOT_CATALOG_HINTS = [  # i18n: ok — файл турини таниш
    (("иш хак", "иш ҳақ", "зарплат", "среднеч", "заработ", "ойлик"), "иш ҳақи жадвали"),
    (("биржа",), "биржа нархлари"),
    (("справочник",), "маълумотнома"),
]


def _not_catalog_hint(show: str, titles) -> str:
    text = " ".join([PurePosixPath(show).name, *titles]).lower().replace("ё", "е")
    for keys, label in NOT_CATALOG_HINTS:
        if any(k in text for k in keys):
            return label
    return "нарх сарлавҳаси йўқ"


def media() -> Path:
    from django.conf import settings
    return Path(settings.MEDIA_ROOT)


def upload_dir() -> Path:
    d = media() / UPLOAD_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def sha1_files(paths) -> str:
    h = hashlib.sha1()
    for p in sorted(paths, key=lambda x: Path(x).stat().st_size):
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def search_text(name: str) -> str:
    """Қидирув шакли: кичик ҳарф, ё = е, ўхшаш лотин/кирилл ҳарфлар бир хил («ВВГ» = «BBГ», «3х2,5» = «3x2.5»),
    рақамлар орасидаги вергул — нуқта, «3 х 2,5» = «3х2,5»."""
    import re
    from core.normalize import fold_name, norm_name
    t = fold_name(norm_name(name))
    t = re.sub(r"(?<=\d),(?=\d)", ".", t)
    t = re.sub(r"(?<=\d)\s*[x*]\s*(?=\d)", "x", t)
    t = re.sub(r"[()\[\]\-–—\"'«»“”,;:/\_]+", " ", t)  # «ВВГнг(А)-LS» = «ВВГнг(А)LS» = «ввгнг а ls»
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)  # нуқта фақат каср ичида қолади («2.5»), «ПК 63.12» ҳам
    return " ".join(t.split())[:600]


# ===================== юклаш ва орқа фонда ўқиш =====================
def start_upload(*, items, root, title, user, sha1="", inline=None) -> Edition:
    """``items``: ``[[кўринадиган номи, MEDIA_ROOT ичидаги нисбий йўли, архивми]]``."""
    y, q = R.period_of(title)
    ed = Edition.objects.create(title=title[:300], year=y, quarter=q, sha1=sha1, created_by=user,
                                status=Edition.Status.READING,
                                progress={"stage": "Навбатда", "done": 0, "total": len(items), "src": items,
                                          "root": root})
    run(ed.pk, inline)
    return ed


def worker_mode() -> bool:
    from django.conf import settings
    return getattr(settings, "NARXLASH_TASKS", "thread") == "worker"


def _free():
    return Q(worker="") | Q(heartbeat__isnull=True) | Q(heartbeat__lt=timezone.now() - LEASE_STALE)


def _claim(pk, worker: str) -> bool:
    return bool(Edition.objects.filter(pk=pk, status=Edition.Status.READING).filter(_free())
                .update(worker=worker, heartbeat=timezone.now()))


def claim_next(worker: str):
    for pk in (Edition.objects.filter(status=Edition.Status.READING).filter(_free()).order_by("created")
               .values_list("id", flat=True)[:10]):
        if _claim(pk, worker):
            return pk
    return None


def run(pk, inline=None):
    from django.conf import settings
    if inline if inline is not None else getattr(settings, "KATALOG_INLINE", False):
        run_now(pk)
        return
    if worker_mode():
        return
    import threading
    transaction.on_commit(lambda: threading.Thread(target=run_now, args=(pk,), daemon=True,
                                                   name=f"katalog-{pk}").start())


def run_now(pk):
    import os
    import threading
    me = f"thread:{os.getpid()}:{threading.get_ident()}"
    if _claim(pk, me):
        read_upload(pk, me)


def stuck(ed: Edition) -> bool:
    if ed.status != Edition.Status.READING:
        return False
    now = timezone.now()
    if ed.heartbeat and now - ed.heartbeat < LEASE_STALE:
        return False
    return (now - ed.updated).total_seconds() > STUCK_MINUTES * 60


def requeue(ed: Edition):
    """Хато берган / тўхтаб қолган ўқишни сақланган файллардан қайта бошлаш (аввалги натижа ўчади)."""
    with transaction.atomic():
        ed.offers.all().delete()
        ed.sheets.all().delete()
        pr = {k: v for k, v in (ed.progress or {}).items() if k in ("src", "root")}
        ed.status, ed.progress = Edition.Status.READING, {**pr, "stage": "Қайта бошланди", "done": 0}
        ed.worker, ed.heartbeat = "", None
        ed.save(update_fields=["status", "progress", "worker", "heartbeat", "updated"])
    run(ed.pk)


def read_upload(pk, worker: str = "") -> None:
    import threading
    stop = threading.Event()
    if worker:
        def keepalive():
            from django.db import close_old_connections
            while not stop.wait(KEEPALIVE_SECONDS):
                try:
                    Edition.objects.filter(pk=pk, worker=worker).update(heartbeat=timezone.now())
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    close_old_connections()
        threading.Thread(target=keepalive, daemon=True, name=f"katalog-keepalive-{pk}").start()
    try:
        _read_upload(pk)
    finally:
        stop.set()
        if worker:
            Edition.objects.filter(pk=pk, worker=worker).update(worker="", heartbeat=None)


def _workbook_sheets(xlsx: Path):
    """[(лист номи, қаторлар)] — фақат кўринадиган листлар."""
    from openpyxl import load_workbook
    wb = load_workbook(xlsx, read_only=True, data_only=True, keep_links=False)
    try:
        return [(ws.title, list(ws.iter_rows(values_only=True))) for ws in wb.worksheets
                if getattr(ws, "sheet_state", "visible") == "visible"]
    finally:
        wb.close()


def _read_upload(pk) -> None:
    from django.db import close_old_connections

    from core import xlsfast
    from jobs.archives import ArchiveError, extract_excel
    close_old_connections()
    ed = Edition.objects.get(pk=pk)
    pr = dict(ed.progress or {})
    m = media()
    root = m / pr["root"]

    def setp(**kw):
        pr.update(kw)
        Edition.objects.filter(pk=pk).update(progress=pr, updated=timezone.now())

    try:
        found = []
        for n, (show, rel, arch) in enumerate(pr.get("src") or []):
            if arch:
                setp(stage=f"Архив очилмоқда: {PurePosixPath(show).name}", step=1, done=n, file=show)
                try:
                    got = extract_excel(m / rel, root / "unpack" / str(n), PurePosixPath(show).parent,
                                        name=PurePosixPath(show).name)
                except ArchiveError as e:
                    raise BadUpload(f"{PurePosixPath(show).name}: {e}") from e
                found += [(str(r), p) for r, p in got]
            else:
                found.append((show, m / rel))
        if not found:
            raise BadUpload("Excel файл топилмади (.xls, .xlsx, .xlsm ёки улар солинган ZIP / RAR / 7z архив).")
        bad, sheets = [], []
        for n, (show, path) in enumerate(found):
            setp(stage="Файл Excel'га тайёрланмоқда", step=2, done=n, total=len(found), file=show)
            try:
                x = xlsfast.to_xlsx_values(path, root / "view" / str(n))
                got = _workbook_sheets(x)
            except Exception as e:  # noqa: BLE001 — бузуқ файл бошқаларини тўхтатмайди
                bad.append([show, str(e)[:160] or "очиб бўлмади"])
                continue
            view = x.relative_to(m).as_posix()
            for k, (title, rows) in enumerate(got):
                setp(stage="Листлар ўқилмоқда", step=3, done=k, total=len(got), file=f"{show} · {title}")
                try:
                    parsed = R.parse_sheet(rows, title, show)
                except R.NotCatalog as e:
                    parsed = {"error": str(e)}
                sheets.append((show, title, view, parsed))
        if not any("offers" in p and p["offers"] for *_x, p in sheets):
            # ҳар файл учун: нима экани (иш ҳақи, биржа…) ёки нега очилмагани
            seen = {}
            for show, title, _v, _p in sheets:
                seen.setdefault(show, []).append(title)
            why = [f"«{PurePosixPath(a).name}» — {_not_catalog_hint(a, t)}" for a, t in seen.items()]
            why += [f"«{PurePosixPath(a).name}» — очилмади: {b}" for a, b in bad]
            more = f" ва яна {len(why) - 6} та" if len(why) > 6 else ""
            raise BadUpload("Бу файлларда «Каталог цен РУз» нархлари йўқ: " + "; ".join(why[:6]) + more
                            + ". Каталог листида «Наименование / Ед. изм / с НДС, без НДС» сарлавҳаси бўлади.")
        n_offers = sum(len(p.get("offers", [])) for *_x, p in sheets)
        setp(stage=f"Базага ёзилмоқда: {n_offers} та нарх", step=4, done=0, total=0, file="")
        with transaction.atomic():
            ed = Edition.objects.select_for_update().get(pk=pk)
            if ed.status != Edition.Status.READING:
                return
            _store(ed, sheets)
            dates = sorted({d for *_x, p in sheets for d in p.get("dates", [])})
            if not (ed.year and ed.quarter):
                y, q = R.period_of(ed.title, dates)
                ed.year, ed.quarter = ed.year or y, ed.quarter or q
            ed.progress = {"bad": bad, "root": pr.get("root"), "src": pr.get("src") or []}
            ed.status = status_of(ed)
            ed.save(update_fields=["year", "quarter", "progress", "status", "updated"])
        log.info("katalog: «%s» ўқилди — %s лист, %s таклиф", ed.title, len(sheets), ed.offers.count())
    except Exception as e:  # noqa: BLE001
        if isinstance(e, BadUpload):  # нотўғри файл — фойдаланувчи хатоси, тизимники эмас
            log.warning("katalog: юкланган файл каталог эмас (%s): %s", pk, e)  # i18n: ok — лог
        else:
            log.exception("katalog: юклашни ўқиб бўлмади (%s)", pk)
        msg = str(e) if isinstance(e, ValueError) else f"Файлни ўқиб бўлмади: {e}"
        Edition.objects.filter(pk=pk, status=Edition.Status.READING).update(
            status=Edition.Status.FAILED, progress={**pr, "error": msg[:500]}, updated=timezone.now())
    finally:
        close_old_connections()


def _chunks(seq, n=CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _products(pairs) -> dict:
    """{калит: Product.id} — йўқлари яратилади (биринчи учраган ёзилиши билан)."""
    want = {}
    for name, unit in pairs:
        want.setdefault(name_unit_key(name, unit), (name, unit))
    have = {}
    for part in _chunks(want):
        have.update(Product.objects.filter(key__in=part).values_list("key", "id"))
    new = []
    for k, (n, u) in want.items():
        if k in have:
            continue
        sg = P.signature(n) or {}
        new.append(Product(key=k, name=n[:500], unit=u[:40], search=search_text(n), sig=sg, sig_key=sg.get("key", "")[:200]))
    Product.objects.bulk_create(new, batch_size=1000, ignore_conflicts=True)
    for part in _chunks([p.key for p in new]):
        have.update(Product.objects.filter(key__in=part).values_list("key", "id"))
    return have


def _firm(f: dict) -> Firm:
    key = R.firm_key(f["name"]) or f["name"][:300]
    obj, made = Firm.objects.get_or_create(key=key, defaults={"name": f["name"], "head": f["head"]})
    if not made and f["head"] and obj.head != f["head"]:
        obj.head = f["head"]  # раҳбари — охирги нашрдагиси
        obj.save(update_fields=["head"])
    return obj


def _store(ed: Edition, sheets) -> None:
    pairs = [(o["name"], o["unit"]) for *_x, p in sheets for o in p.get("offers", [])]
    pmap = _products(pairs)
    for order, (show, title, view, p) in enumerate(sheets):
        offers = p.get("offers", [])
        code, why = R.region_of(title, show) if offers else ("", "")
        sh = Sheet.objects.create(
            edition=ed, order=order, file=show[:400], sheet=title[:120], view_path=view[:400],
            region=code, region_src=Sheet.Source.AUTO if code else Sheet.Source.NONE, region_why=why[:80],
            currency=p.get("currency", "UZS") if offers else "UZS", dates=p.get("dates", []),
            n_offers=len(offers), n_firms=len(p.get("firms", [])), n_empty=p.get("empty", 0),
            n_warn=p.get("warn", 0), layout=p.get("layout") or {}, note=(p.get("error") or ("нархли маҳсулот йўқ" if not offers else ""))[:300])
        firms = [_firm(f) for f in p.get("firms", [])]
        seen, rows = {}, []
        for o in offers:
            pid = pmap[name_unit_key(o["name"], o["unit"])]
            fid = firms[o["firm"]].pk if o["firm"] is not None else None
            k = (pid, fid)
            dup = k in seen
            seen.setdefault(k, o)
            warn = o["warn"]
            if dup and seen[k]["net"] != o["net"]:
                warn = (f"{DUP_WARN} {seen[k]['row']}-қаторда бошқа нарх берган; " + warn)[:200]
            rows.append(Offer(edition=ed, sheet=sh, product_id=pid, firm_id=fid, region=code, currency=sh.currency,
                              row=o["row"], name=o["name"], group=o["group"], nds=o["nds"], prices=o["prices"],
                              date=dt.date.fromisoformat(o["date"]) if o["date"] else None, net=o["net"],
                              gross=o["gross"], calc=o["calc"], warn=warn, dup=dup))
        Offer.objects.bulk_create(rows, batch_size=2000)


def sheet_layout(sh: Sheet) -> dict:
    """Листнинг ўқиш тартиби; эски нашрларда (layout сақланмаган) — Excel нусхасидан бир марта қайта ўқилади."""
    if sh.layout or not sh.view_path or not sh.n_offers:
        return sh.layout or {}
    path = media() / sh.view_path
    if not path.is_file():
        return {}
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        if sh.sheet not in wb.sheetnames:
            return {}
        rows = list(wb[sh.sheet].iter_rows(values_only=True))
    finally:
        wb.close()
    try:
        lay = R.parse_sheet(rows, sh.sheet, sh.file).get("layout") or {}
    except R.NotCatalog:
        return {}
    Sheet.objects.filter(pk=sh.pk).update(layout=lay)
    sh.layout = lay
    return lay


def status_of(ed: Edition) -> str:
    if ed.status == Edition.Status.FAILED:
        return ed.status
    need = ed.sheets.filter(skip=False, n_offers__gt=0, region="").exists()
    return Edition.Status.REVIEW if need else Edition.Status.READY


@transaction.atomic
def set_region(sheet: Sheet, region: str, user=None) -> int:
    """Листга вилоят (қўлда): лист ва унинг ҳамма нархлари. Ўзгарган нархлар сони."""
    if region and region not in REGION_LABELS:
        raise ValueError("unknown region")
    sheet.region, sheet.region_src = region, (Sheet.Source.USER if region else Sheet.Source.NONE)
    sheet.region_why = ""
    sheet.save(update_fields=["region", "region_src", "region_why"])
    n = sheet.offers.update(region=region)
    _refresh(sheet.edition)
    return n


@transaction.atomic
def set_skip(sheet: Sheet, skip: bool) -> None:
    sheet.skip = skip
    sheet.save(update_fields=["skip"])
    _refresh(sheet.edition)


def _refresh(ed: Edition):
    ed.status = status_of(ed)
    ed.save(update_fields=["status", "updated"])


def delete_edition(ed: Edition) -> None:
    import shutil
    root = (ed.progress or {}).get("root")
    with transaction.atomic():
        ed.offers.all().delete()
        ed.delete()
        Product.objects.filter(offers__isnull=True).delete()
        Firm.objects.filter(offers__isnull=True).delete()
    if root and (media() / root).resolve().is_relative_to(upload_dir().resolve()):
        shutil.rmtree(media() / root, ignore_errors=True)


# ===================== қидирув: бир неча нарх ва омиллар =====================
def live_offers():
    """Қидирувга кирадиганлар: ўқилган нашр, четлатилмаган ва вилояти маълум лист."""
    return Offer.objects.filter(edition__status__in=(Edition.Status.READY, Edition.Status.REVIEW),
                                sheet__skip=False, off=False).exclude(region="")


def _median(xs):
    return statistics.median(xs) if xs else None


def summarize(offers) -> dict:
    """Бир маҳсулот + вилоят + валюта + нашр бўйича таклифлар → паст / медиана / юқори (жорий НДС'сиз нарх).
    Такрор қатор (шу завод, шу нарх) ҳисобга кирмайди; нархи фарқ қилган такрор — кирад ва «зиддият»."""
    use = [o for o in offers if o.net is not None and not (o.dup and not o.warn.startswith(DUP_WARN))]
    nets = [o.net for o in use]
    return {"n": len(use), "firms": len({o.firm_id for o in use}), "low": min(nets) if nets else None,
            "mid": _median(nets), "high": max(nets) if nets else None,
            "spread": (max(nets) / min(nets) - 1) if len(nets) > 1 and min(nets) else None,
            "calc": any(o.calc for o in use), "warn": any(o.warn for o in use),
            "date": max((o.date for o in use if o.date), default=None)}


def search(q="", *, region="", currency="", edition=None, unit="", limit=60) -> list:
    """Гуруҳлар рўйхати: ``{product, region, currency, edition, offers, stat, prev}`` — ``prev``: шу маҳсулот, шу
    вилоят ва валютада олдинги нашрдаги медиана (чорак ўсиши)."""
    qs = live_offers()
    words = [w for w in search_text(q).split() if w]
    for w in words[:8]:
        qs = qs.filter(product__search__contains=w)
    if region:
        qs = qs.filter(region=region)
    if currency:
        qs = qs.filter(currency=currency)
    if edition:
        qs = qs.filter(edition=edition)
    if unit:
        qs = qs.filter(product__unit__iexact=unit)
    pids = list(qs.order_by("product__name").values_list("product_id", flat=True).distinct()[:limit])
    rows = (qs.filter(product_id__in=pids).select_related("product", "firm", "edition", "sheet")
            .order_by("product__name", "region", "currency", "-edition__year", "-edition__quarter", "net"))
    groups = {}
    for o in rows:
        k = (o.product_id, o.region, o.currency, o.edition_id)
        groups.setdefault(k, []).append(o)
    out = []
    for (pid, reg, cur, eid), offers in groups.items():
        p = offers[0].product
        st = summarize(offers)
        base = R.per_base(st["mid"], p.unit)
        out.append({"product": p, "region": reg, "region_label": REGION_LABELS.get(reg, reg), "currency": cur,
                    "edition": offers[0].edition, "offers": offers, "stat": st, "base": base})
    _attach_prev(out)
    return out


def _attach_prev(groups):
    """Олдинги чорак медианаси (шу маҳсулот, вилоят, валюта) — ўсиш фоизи учун."""
    for g in groups:
        ed = g["edition"]
        g["prev"] = g["growth"] = None
        if not (ed.year and ed.quarter):
            continue
        older = (live_offers().filter(product=g["product"], region=g["region"], currency=g["currency"])
                 .filter(Q(edition__year__lt=ed.year) | Q(edition__year=ed.year, edition__quarter__lt=ed.quarter))
                 .order_by("-edition__year", "-edition__quarter"))
        first = older.first()
        if first is None:
            continue
        prev = summarize(list(older.filter(edition=first.edition_id)))
        if prev["mid"] and g["stat"]["mid"]:
            g["prev"] = {"edition": first.edition, "mid": prev["mid"]}
            g["growth"] = g["stat"]["mid"] / prev["mid"] - 1
