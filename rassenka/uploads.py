"""Панелдан расценка йиғиш: файл(лар), ZIP / RAR / 7z архив ёки папка юкланади → орқа фонда очилади → ҳар Excel
файлдан локал смета (ЛРВ: норма шифри ва остидаги ресурслар, «на ед.» нормаси) ўқилади → админ рўйхатни кўриб,
олинадиганларини белгилайди → «Базага йиғиш» (``commit``).

Ажратиш: ишлари йўқ файл (RES, каталог, акт…) — «олинмайди», сабаби билан; базада ёки шу юклашда худди шу ишлар
бор — «такрор» (иккинчи марта саналмасин). Юкланган файлнинг эгаси йўқ — ҳар файл бир манба (``harvest.store_upload``).

Навбат — каталогдагидек (``katalog.services``): ишчи (``run_worker``) ёки оқим ``claim_next`` билан олади."""
import datetime as dt
import logging
import shutil
import threading
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.normalize import norm_name, unit_key
from resbase import resfile

from . import harvest as H
from .models import Rate, RateJob, Upload, UploadFile

log = logging.getLogger(__name__)

UPLOAD_DIR = "rassenka"
LEASE_STALE = dt.timedelta(minutes=5)
STUCK_MINUTES = 15
KEEPALIVE_SECONDS = 30
NO_WORKS = "норма шифрли иш йўқ (RES, каталог ёки бошқа жадвал)"


def media() -> Path:
    return Path(settings.MEDIA_ROOT)


def upload_dir() -> Path:
    d = media() / UPLOAD_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


# ===================== навбат =====================
def start_upload(*, items, root, title, user, sha1="", inline=None) -> Upload:
    """``items``: ``[[кўринадиган номи, MEDIA_ROOT ичидаги нисбий йўли, архивми]]``."""
    up = Upload.objects.create(title=title[:300], sha1=sha1, created_by=user, status=Upload.Status.READING,
                               progress={"stage": "Навбатда", "done": 0, "total": len(items), "src": items, "root": root})
    run(up.pk, inline)
    return up


def worker_mode() -> bool:
    return getattr(settings, "NARXLASH_TASKS", "thread") == "worker"


def _free():
    return Q(worker="") | Q(heartbeat__isnull=True) | Q(heartbeat__lt=timezone.now() - LEASE_STALE)


def _claim(pk, worker: str) -> bool:
    return bool(Upload.objects.filter(pk=pk, status=Upload.Status.READING).filter(_free())
                .update(worker=worker, heartbeat=timezone.now()))


def claim_next(worker: str):
    for pk in (Upload.objects.filter(status=Upload.Status.READING).filter(_free()).order_by("created")
               .values_list("id", flat=True)[:10]):
        if _claim(pk, worker):
            return pk
    return None


def run(pk, inline=None):
    if inline if inline is not None else getattr(settings, "RASSENKA_INLINE", False):
        run_now(pk)
        return
    if worker_mode():
        return
    transaction.on_commit(lambda: threading.Thread(target=run_now, args=(pk,), daemon=True,
                                                   name=f"rassenka-{pk}").start())


def run_now(pk):
    import os
    me = f"thread:{os.getpid()}:{threading.get_ident()}"
    if _claim(pk, me):
        read_upload(pk, me)


def stuck(up: Upload) -> bool:
    if up.status != Upload.Status.READING:
        return False
    now = timezone.now()
    if up.heartbeat and now - up.heartbeat < LEASE_STALE:
        return False
    return (now - up.updated).total_seconds() > STUCK_MINUTES * 60


def requeue(up: Upload):
    with transaction.atomic():
        up.files.all().delete()
        pr = {k: v for k, v in (up.progress or {}).items() if k in ("src", "root")}
        up.status, up.progress = Upload.Status.READING, {**pr, "stage": "Қайта бошланди", "done": 0}
        up.worker, up.heartbeat = "", None
        up.save(update_fields=["status", "progress", "worker", "heartbeat", "updated"])
    run(up.pk)


def read_upload(pk, worker: str = "") -> None:
    stop = threading.Event()
    if worker:
        def keepalive():
            from django.db import close_old_connections
            while not stop.wait(KEEPALIVE_SECONDS):
                try:
                    Upload.objects.filter(pk=pk, worker=worker).update(heartbeat=timezone.now())
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    close_old_connections()
        threading.Thread(target=keepalive, daemon=True, name=f"rassenka-keepalive-{pk}").start()
    try:
        _read_upload(pk)
    finally:
        stop.set()
        if worker:
            Upload.objects.filter(pk=pk, worker=worker).update(worker="", heartbeat=None)


# ===================== файлдан ишлар =====================
def category(code: str, name: str, unit: str) -> str:
    """Юкланган ЛРВ'да тури ёзилмайди: бирлигидан — киши-соат (машинистлар — машина қисми), маш-час, қолгани материал."""
    u = unit_key(unit)
    if "чел" in u:
        return "J" if "машинист" in norm_name(name) else "I"
    if "маш" in u:
        return "J"
    return "K"


def file_works(path) -> tuple:
    """(ишлар — ``harvest.job_works`` кўринишида, ЛРВ листлари). Бир шифр файлда бир неча марта — биринчиси."""
    parsed = resfile.parse(path, dedupe=False)
    out, seen = [], set()
    for w in parsed.works:
        if w.shifr in seen:
            continue
        seen.add(w.shifr)
        res, keys = [], set()
        for x in w.resources:
            key = x.code or resfile.name_key(x.name, x.unit)
            if (key, x.extra) in keys:
                continue
            keys.add((key, x.extra))
            res.append([key, x.code, " ".join(x.name.split())[:500], x.unit[:40], category(x.code, x.name, x.unit),
                        None if x.extra else H._norma(x.norma), bool(x.extra)])
        if any(not r[6] for r in res):
            out.append({"shifr": w.shifr[:40], "book": w.book, "raw": w.raw[:120], "name": " ".join(w.name.split())[:500],
                        "unit": w.unit[:60], "res": res})
    return out, list(parsed.lrv_sheets)


def _read_upload(pk) -> None:
    from django.db import close_old_connections

    from jobs.archives import ArchiveError, extract_excel
    close_old_connections()
    up = Upload.objects.get(pk=pk)
    pr = dict(up.progress or {})
    m = media()
    root = m / pr["root"]

    def setp(**kw):
        pr.update(kw)
        Upload.objects.filter(pk=pk).update(progress=pr, updated=timezone.now())

    try:
        found, bad = [], []
        for n, (show, rel, arch) in enumerate(pr.get("src") or []):
            if arch:
                setp(stage=f"Архив очилмоқда: {PurePosixPath(show).name}", step=1, done=n, file=show)
                try:
                    got = extract_excel(m / rel, root / "unpack" / str(n), PurePosixPath(show).parent,
                                        name=PurePosixPath(show).name)
                except ArchiveError as e:
                    bad.append([show, str(e)[:200]])
                    continue
                found += [(str(r), p) for r, p in got]
            else:
                found.append((show, m / rel))
        if not found:
            raise ValueError("Excel файл топилмади (.xls, .xlsx, .xlsm ёки улар солинган ZIP / RAR / 7z архив)."
                             + (" " + "; ".join(f"{a}: {b}" for a, b in bad[:3]) if bad else ""))
        files = []
        for n, (show, path) in enumerate(found):
            setp(stage="Локал сметалар ўқилмоқда", step=2, done=n, total=len(found), file=show)
            try:
                works, sheets = file_works(path)
            except Exception as e:  # noqa: BLE001 — бузуқ файл бошқаларини тўхтатмайди
                files.append(UploadFile(upload_id=pk, name=show[:500], error=(str(e)[:200] or "очиб бўлмади"),
                                        state=UploadFile.State.SKIP))
                continue
            files.append(UploadFile(upload_id=pk, name=show[:500], sheets=sheets, works=works, n_works=len(works),
                                    n_res=sum(len(w["res"]) for w in works), fp=H._fp(works) if works else "",
                                    error="" if works else NO_WORKS,
                                    state=UploadFile.State.OK if works else UploadFile.State.SKIP))
        setp(stage="Солиштирилмоқда", step=3, done=0, total=0, file="")
        _mark(files)
        with transaction.atomic():
            up = Upload.objects.select_for_update().get(pk=pk)
            if up.status != Upload.Status.READING:
                return
            UploadFile.objects.bulk_create(files, batch_size=200)
            up.progress = {"bad": bad, "root": pr.get("root"), "src": pr.get("src") or []}
            up.status = Upload.Status.REVIEW
            up.save(update_fields=["progress", "status", "updated"])
        log.info("rassenka: «%s» ўқилди — %s файл, %s таси ишли", up.title, len(files),  # i18n: ok — лог
                 sum(1 for f in files if f.n_works))
    except Exception as e:  # noqa: BLE001
        if isinstance(e, ValueError):
            log.warning("rassenka: юклаш ўқилмади (%s): %s", pk, e)  # i18n: ok — лог
        else:
            log.exception("rassenka: юклашни ўқиб бўлмади (%s)", pk)  # i18n: ok — лог
        msg = str(e) if isinstance(e, ValueError) else f"Файлни ўқиб бўлмади: {e}"
        Upload.objects.filter(pk=pk, status=Upload.Status.READING).update(
            status=Upload.Status.FAILED, progress={**pr, "error": msg[:500]}, updated=timezone.now())
    finally:
        close_old_connections()


def _mark(files) -> None:
    """Янги шифрлар сони ва такрорлар: базада шу из бор (аввал йиғилган) ёки шу юклашда олдинги файл билан бир хил."""
    shifrs = {w["shifr"] for f in files for w in f.works}
    known = set()
    sl = sorted(shifrs)
    for i in range(0, len(sl), H.CHUNK):
        known |= set(Rate.objects.filter(shifr__in=sl[i:i + H.CHUNK]).values_list("shifr", flat=True))
    fps = [f.fp for f in files if f.fp]
    in_base = {}
    for i in range(0, len(fps), H.CHUNK):
        for fp, src, name in (RateJob.objects.filter(fp__in=fps[i:i + H.CHUNK])
                              .values_list("fp", "source", "upload_file__name")):
            in_base[fp] = f"базада бор: юкланган «{PurePosixPath(name).name}»" if src == "upload" and name else \
                "базада бор: нархланган сметадан"
    first = {}
    for f in files:
        f.n_new = sum(1 for w in f.works if w["shifr"] not in known)
        if not f.fp:
            continue
        if f.fp in in_base:
            f.dup, f.state = in_base[f.fp][:300], UploadFile.State.SKIP
        elif f.fp in first:
            f.dup, f.state = f"шу юклашда бор: «{PurePosixPath(first[f.fp]).name}»"[:300], UploadFile.State.SKIP
        else:
            first[f.fp] = f.name


# ===================== текшириш ва йиғиш =====================
def summary(up: Upload) -> dict:
    fs = list(up.files.only("n_works", "n_new", "dup", "error", "state", "fp"))
    return {"files": len(fs), "with_works": sum(1 for f in fs if f.n_works),
            "ok": sum(1 for f in fs if f.state == UploadFile.State.OK and f.n_works),
            "dup": sum(1 for f in fs if f.dup), "empty": sum(1 for f in fs if not f.n_works),
            "works": sum(f.n_works for f in fs if f.state == UploadFile.State.OK),
            "new": len({w for f in up.files.filter(state=UploadFile.State.OK) for w in _new_shifrs(f)})}


def _new_shifrs(f: UploadFile) -> set:
    shifrs = [w["shifr"] for w in f.works]
    have = known_shifrs(shifrs)
    return {s for s in shifrs if s not in have}


def known_shifrs(shifrs) -> set:
    sl, have = sorted(set(shifrs)), set()
    for i in range(0, len(sl), H.CHUNK):
        have |= set(Rate.objects.filter(shifr__in=sl[i:i + H.CHUNK]).values_list("shifr", flat=True))
    return have


def set_state(up: Upload, ids, ok: bool) -> int:
    qs = up.files.filter(pk__in=ids).exclude(n_works=0)
    return qs.update(state=UploadFile.State.OK if ok else UploadFile.State.SKIP)


@transaction.atomic
def commit(up: Upload) -> dict:
    """Белгиланган («олинади») файлларнинг ишлари базага. Бошқалари тегилмайди. Такрор бўлса — ўрнини алмаштиради."""
    up = Upload.objects.select_for_update().get(pk=up.pk)
    touched, n_files, n_works = set(), 0, 0
    for f in up.files.filter(state=UploadFile.State.OK).exclude(n_works=0):
        touched |= H.store_upload(f)
        n_files += 1
        n_works += f.n_works
    H.recount(touched)
    up.status, up.committed = Upload.Status.DONE, timezone.now()
    up.save(update_fields=["status", "committed", "updated"])
    return {"files": n_files, "works": n_works, "rates": len(touched)}


@transaction.atomic
def withdraw(up: Upload) -> int:
    """Бу юклашдан базага кирганлари олиб ташланади (юклаш «текширилмоқда»га қайтади)."""
    ids = list(RateJob.objects.filter(source="upload", upload_file__upload=up).values_list("job_id", flat=True))
    H.drop_jobs(ids)
    up.status, up.committed = Upload.Status.REVIEW, None
    up.save(update_fields=["status", "committed", "updated"])
    return len(ids)


def delete_upload(up: Upload) -> None:
    """Юклаш ва сақланган файллари ўчади; базага кирган бўлса — аввал олиб ташланади."""
    if up.status == Upload.Status.DONE:
        withdraw(up)
    root = (up.progress or {}).get("root")
    up.delete()
    if root:
        shutil.rmtree(media() / root, ignore_errors=True)
