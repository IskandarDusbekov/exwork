"""Butun papkani (yoki ZIP/RAR arxivni) yuklash: ichki papkalar bo'yicha qismlarga ajratish, fonda
tahlil, smetachi «Ҳисоблашни бошлаш»ni bosgach narxlash, daraxt va ZIP.

Smetachi papkasida odatda har bir ichki papka bitta qism: ``…_lokal.xls`` + ``…_res.xls``
(va oldingi natija ``…_narxlandi.xlsx``). Har bir ichki papka alohida ``Batch`` bo'ladi:
listlar turi mazmunidan aniqlanadi, juftlanadi va tasdiqlashsiz narxlanadi. Juftlik topilmasa —
qism «Текширинг» bo'lib qoladi, smetachi obyekt sahifasida o'zi tanlaydi.
"""
import logging
import os
import re
import shutil
import threading
import time
from datetime import timedelta
import zipfile
from typing import Optional
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone

from core import convert
from core.batch import KIND_LABELS
from panel import conf

from .templatetags.narx import file_title, hsize, readable
from . import lo_queue
from .archives import ArchiveError, extract_excel, is_archive, safe_part
from .models import Batch, Job, Project
from .services import (
    ALLOWED_EXT, FileClock, UploadError, _save, analyze_batch, apply_decisions, batch_outputs, confirm_batch,
    pair_ready, save_timings, sheet_names, sync_source, unpriced_res,
)
from web.i18n import ui
from django.utils.translation import gettext as _, gettext_noop as _noop

log = logging.getLogger(__name__)

MAX_PROJECT_FILES = 400  # стандарт; амалдагиси — панелдан (conf "max_project_files")
WORKING = (Batch.Stage.QUEUED, Batch.Stage.CONVERTING, Batch.Stage.PRICING)
STALE_AFTER = timedelta(minutes=5)  # shuncha vaqt belgi bo'lmasa — ish to'xtab qolgan (server qayta yondi)


# ===================== yuklash =====================
def skip_reason(rel: str) -> str:
    """Nega fayl olinmaydi ("" — olinadi)."""
    name = PurePosixPath(rel).name
    if name.startswith("~$"):
        return _noop("вақтинча файл (Excel очиқ)")
    if PurePosixPath(name).suffix.lower() not in ALLOWED_EXT:
        return _noop("Excel файл эмас")
    if "_narxlandi" in PurePosixPath(name).stem.lower():
        return _noop("олдинги натижа")
    return ""


def is_shown(rel: str) -> bool:
    """Daraxtda faqat Excel fayllar (vaqtinchalik «~$» siz): PDF, rasm va boshqalar smetachini chalg'itadi."""
    name = PurePosixPath(rel).name
    return PurePosixPath(name).suffix.lower() in ALLOWED_EXT and not name.startswith("~$")


def clean_path(raw: str) -> PurePosixPath:
    """Brauzer bergan nisbiy yo'l: «..», bo'sh qismlar va diskni olib tashlaydi."""
    parts = [p.strip() for p in str(raw).replace("\\", "/").split("/")]
    parts = [safe_part(p) for p in parts if p and p not in (".", "..") and not p.endswith(":")]
    parts = [p for p in parts if p]
    if not parts:
        raise UploadError(_("Нотўғри файл йўли: {0!r}").format(raw))
    return PurePosixPath(*parts)


def create_project(owner, files, paths, skipped=()) -> Project:
    """``files`` — yuklangan fayllar, ``paths`` — ularning papka ichidagi yo'li (``webkitRelativePath``),
    ``skipped`` — brauzer yubormagan fayllar yo'li (daraxtda ko'rsatish uchun). ZIP/RAR/7z arxivlar
    ochiladi (ichma-ich): ichidagi Excel'lar arxiv turgan joyda, arxiv nomli papkada bo'ladi."""
    if not files:
        raise UploadError(_("Папкада Excel файл топилмади"))
    if len(files) != len(paths):
        raise UploadError(_("Файллар ва йўллар сони мос эмас"))
    project = Project(owner=owner)
    items = []  # (yo'l, manba: yuklangan fayl yoki arxivdan chiqqan fayl, hajmi)
    archives = []
    try:
        for f, raw in zip(files, paths):
            rel = clean_path(raw)
            if not is_archive(rel.name):
                items.append((rel, f, f.size))
                continue
            if f.size > conf.get("max_archive_mb"):
                raise UploadError(_("{0}: архив жуда катта ({1} МБ)").format(rel.name, f.size // (1024 * 1024)))
            saved = project.abs(f"unpack/{len(archives)}{rel.suffix.lower()}")
            _save(f, saved)
            archives.append(rel)
            try:
                found = extract_excel(saved, project.abs(f"unpack/{len(archives)}"), rel.parent, name=rel.name)
            except ArchiveError as e:
                raise UploadError(f"{rel.name}: {e}") from e
            items += [(r, p, p.stat().st_size) for r, p in found]
        limit = conf.get("max_project_files")
        if len(items) > limit:
            raise UploadError(_("Бир марта кўпи билан {0} та файл").format(limit))
        rels = [r for r, _src, _size in items]
        others = [clean_path(p) for p in skipped]
        if not any(is_shown(str(r)) for r in rels):
            raise UploadError(_("Папкада ва архивларда Excel файл топилмади (фақат .xls, .xlsx, .xlsm)"))
        # ildiz papka nomi — loyiha nomi; yo'llar undan boshlab saqlanadi
        roots = {r.parts[0] for r in rels + others if len(r.parts) > 1}
        root = roots.pop() if len(roots) == 1 and all(len(r.parts) > 1 for r in rels) else ""
        strip = (lambda r: PurePosixPath(*r.parts[1:])) if root else (lambda r: r)
        project.name = root or (archives[0].stem if len(archives) == 1 else "Папка")  # i18n: ok

        entries, seen = [], set()
        for rel, src, size in items:
            rel = strip(rel)
            if str(rel).lower() in seen:
                continue  # bir xil yo'l ikki marta (masalan, arxiv va papkada) — birinchisi
            seen.add(str(rel).lower())
            reason = skip_reason(str(rel))
            if not reason and size > conf.get("max_upload_mb"):
                reason = _noop("жуда катта ({0} МБ)").format(size // (1024 * 1024))
            if not reason:
                dest = project.abs(f"src/{rel}")
                try:
                    if isinstance(src, Path):
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(src), str(dest))
                    else:
                        _save(src, dest)
                except OSError as e:  # bitta fayl (nomi, yo'l uzunligi) butun yuklashni to'xtatmasin
                    reason = _noop("сақлаб бўлмади: {0}").format(e.strerror or e)
            if is_shown(str(rel)):
                entries.append({"path": str(rel), "size": size, "skip": reason})
        for rel in others:
            rel = strip(rel)
            if is_shown(str(rel)):
                entries.append({"path": str(rel), "size": None, "skip": skip_reason(str(rel)) or _noop("юкланмади")})
        entries.sort(key=lambda e: e["path"].lower())
        project.files = entries
        shutil.rmtree(project.abs("unpack"), ignore_errors=True)
        project.save()

        folders = {}
        for e in entries:
            if not e["skip"]:
                parent = str(PurePosixPath(e["path"]).parent)
                folders.setdefault("" if parent == "." else parent, []).append(e["path"])
        if not folders:
            raise UploadError(_("Папкада нархланадиган Excel файл топилмади (фақат .xls, .xlsx, .xlsm)"))
        from .services import nf_auto_of
        auto = nf_auto_of(project.owner_id)  # усул юклашда қотади
        for folder, srcs in sorted(folders.items()):
            Batch.objects.create(
                owner_id=project.owner_id, project=project, folder=folder, stage=Batch.Stage.QUEUED, auto=auto,
                name=PurePosixPath(folder).name or project.name,
                files=[{"name": PurePosixPath(s).name, "src": s, "path": "", "sheets": []} for s in srcs],
            )
    except Exception:
        shutil.rmtree(project.dir, ignore_errors=True)
        if project.pk and Project.objects.filter(pk=project.pk).exists():
            project.delete()
        raise
    start(project)
    return project


# ===================== fonda narxlash =====================
# Ikki rejim (settings.NARXLASH_TASKS):
#   "worker" — alohida jarayon (``manage.py run_worker``) navbatdan oladi. Navbat — bazaning o'zi:
#              status=PROCESSING bo'lgan loyiha. Worker uni ``worker`` maydoni bilan «egallaydi» (lease) va
#              ishlayotganda har 30 soniyada ``heartbeat`` yangilaydi. Worker o'lsa, 5 daqiqadan keyin
#              boshqa worker davom ettiradi. Sayt qayta yonsa ham ish to'xtamaydi; worker'lar ko'p bo'lishi mumkin.
#   "thread" — sayt jarayonining o'zida oqim (ishlab chiqish va testlar uchun, alohida worker shart emas).
_running = set()
_lock = threading.Lock()
KEEPALIVE_SECONDS = 30


def worker_mode() -> bool:
    return getattr(settings, "NARXLASH_TASKS", "thread") == "worker"


def start(project: Project):
    """Fonda ishlov berishni boshlaydi. Worker rejimida — hech narsa qilmaydi: loyiha navbatda
    (status=PROCESSING), bo'sh worker uni o'zi oladi."""
    if worker_mode():
        return
    with _lock:
        if project.id in _running:
            return
        _running.add(project.id)
    # oqim ham lease oladi: shu payt alohida worker ham ishlayotgan bo'lsa — ikkalasi bitta loyihani olmaydi
    me = f"thread:{os.getpid()}"
    if not Project.objects.filter(id=project.id).filter(_free()).update(worker=me, heartbeat=timezone.now()):
        with _lock:
            _running.discard(project.id)
        return
    threading.Thread(target=_thread_run, args=(project.id, me), daemon=True, name=f"project-{project.id}").start()


def _thread_run(project_id, me):
    try:
        _run(project_id, worker=me)
    finally:
        with _lock:
            _running.discard(project_id)
    # ish davomida yangi qismlar navbatga qo'yilgan bo'lsa (masalan «Ҳисоблашни бошлаш») — yana
    if Project.objects.filter(id=project_id, status=Project.Status.PROCESSING).exists():
        start(Project.objects.get(id=project_id))


def ensure_running(project: Project):
    """Server qayta ishga tushsa, to'xtab qolgan loyiha davom ettiriladi. Boshqa jarayon hali
    ishlayotgan bo'lsa (yaqinda belgi qo'ygan) — tegilmaydi, aks holda qism ikki marta narxlanadi.
    Worker rejimida bu worker'ning o'z ishi (eskirgan lease'ni o'zi qayta oladi).
    Qism «ishlanyapti» holatida qotib qolgan, loyiha esa navbatda emas (ish uzilgan) — yana navbatga."""
    if project.status != Project.Status.PROCESSING and not project.stop_requested and not _active(project.id):
        if project.parts.filter(stage__in=WORKING).exists():
            Project.objects.filter(id=project.id).update(status=Project.Status.PROCESSING)
            project.status = Project.Status.PROCESSING
            if worker_mode():
                return  # worker o'zi oladi
            start(project)
            return
    if worker_mode() or project.status != Project.Status.PROCESSING or project.id in _running:
        return
    if project.heartbeat and timezone.now() - project.heartbeat < STALE_AFTER:
        return
    start(project)


# ---------- worker: navbatdan olish ----------
def _free():
    """Hech kim egallamagan yoki egasi o'lgan (5 daqiqa belgi yo'q) loyiha."""
    return (Q(worker="") | Q(heartbeat__isnull=True)
            | Q(heartbeat__lt=timezone.now() - STALE_AFTER))


def claim_next(worker: str):
    """Navbatdagi loyihani shu worker uchun egallaydi (atomar UPDATE — ikki worker bitta loyihani ololmaydi).
    Egallangan loyiha id'si yoki None."""
    queue = (Project.objects.filter(status=Project.Status.PROCESSING).filter(_free())
             .order_by("created").values_list("id", flat=True)[:20])
    for pid in queue:
        if Project.objects.filter(id=pid, status=Project.Status.PROCESSING).filter(_free()).update(
                worker=worker, heartbeat=timezone.now()):
            return pid
    return None


class _KeepAlive:
    """Ish davomida har 30 soniyada «tirikman» belgisi — uzoq fayl o'girilsa ham boshqa worker olib qo'ymaydi."""

    def __init__(self, project_id, worker):
        self.project_id, self.worker = project_id, worker
        self.stop = threading.Event()

    def _loop(self):
        while not self.stop.wait(KEEPALIVE_SECONDS):
            try:
                Project.objects.filter(id=self.project_id, worker=self.worker).update(heartbeat=timezone.now())
            except Exception:  # noqa: BLE001 — belgi qo'yilmasa, keyingisida
                pass
            finally:
                close_old_connections()

    def __enter__(self):
        if self.worker:
            threading.Thread(target=self._loop, daemon=True, name=f"keepalive-{self.project_id}").start()
        return self

    def __exit__(self, *exc):
        self.stop.set()


class Stopped(Exception):
    """Smetachi «Тўхтатиш»ni bosdi."""


def _check_stop(project_id):
    if Project.objects.filter(id=project_id, stop_requested=True).exists():
        raise Stopped


class LeaseLost(Exception):
    """Ish boshqa worker'ga o'tdi (bu worker uzoq javob bermagan) — qolganini o'sha davom ettiradi."""


def _owns(project_id, worker: str) -> bool:
    return not worker or Project.objects.filter(id=project_id, worker=worker).exists()


def _run(project_id, worker: str = ""):
    """Fondagi ish: yangi qismlar ochiladi va juftlanadi (narxlanmaydi — smetachi avval tekshiradi);
    «Ҳисоблашни бошлаш» bosilgan (PRICING) qismlar narxlanadi. «Тўхтатиш» — har bir fayldan oldin tekshiriladi.
    Navbatdagi qismlar tugaguncha ishlaydi (ish davomida qo'shilganlari ham). ``worker`` — egallagan worker nomi."""
    close_old_connections()
    try:
        project = Project.objects.get(id=project_id)
        now = timezone.now()
        mine = Project.objects.filter(id=project_id)
        if worker:
            mine = mine.filter(worker=worker)  # lease boshqasida bo'lsa — uning vaqtlariga tegilmaydi
        if not mine.update(heartbeat=now, run_started=now, run_finished=None):
            return
        # bitta qism har bir bosqichda bir marta (holati o'zgarmay qolsa ham aylanib qolmaydi). Bosqich ham
        # hisobga olinadi: ochilgan qism ish davomida «Ҳисоблашни бошлаш» bilan narxlashga qo'yilsa — yana olinadi
        done = set()
        with _KeepAlive(project_id, worker):
            try:
                while True:
                    part = next((p for p in project.parts.filter(stage__in=WORKING).order_by("folder")
                                 if (p.id, p.stage) not in done), None)
                    if part is None:
                        break
                    if not _owns(project_id, worker):
                        raise LeaseLost
                    done.add((part.id, part.stage))
                    _check_stop(project_id)
                    if part.stage == Batch.Stage.PRICING:
                        price_part(part)
                    else:
                        analyze_part(part)
            except Stopped:
                pass
            except LeaseLost:
                return  # yakuniy holatni yangi egasi qo'yadi (aks holda uning ishi ustidan yoziladi)
        if not _owns(project_id, worker):
            return
        project.refresh_from_db()
        if not project.stop_requested:
            # ishlangan qism navbatda qolib ketmasin (aks holda keyingi aylanishda yana olinadi — cheksiz)
            stuck = [pid for pid, stage in done if project.parts.filter(id=pid, stage=stage).exists()]
            project.parts.filter(id__in=stuck, stage__in=WORKING).update(
                stage=Batch.Stage.FAILED, message=_noop("ишлов берилмади — қайта юклаб кўринг"))
        if project.stop_requested:
            _finish_stop(project)
        else:
            settle(project)
    finally:
        release = Project.objects.filter(id=project_id)
        if worker:
            release = release.filter(worker=worker)  # lease boshqasiga o'tgan bo'lsa — tegilmaydi
        release.update(run_finished=timezone.now(), worker="")
        close_old_connections()


def settle(project: Project):
    """Fondagi ish tugagach: hisoblashni kutayotgan qism bo'lsa yoki hali hech narsa narxlanmagan bo'lsa —
    «текширинг», aks holda «тайёр». Navbatda qism qolgan bo'lsa (ish tugayotganda qo'shilgan) — ishlanyapti."""
    parts = project.parts.all()
    if parts.filter(stage__in=WORKING).exists() and not project.stop_requested:
        status = Project.Status.PROCESSING
    else:
        waiting = parts.filter(stage=Batch.Stage.READY).exists()
        priced = Job.objects.filter(batch__project=project).exists()
        status = Project.Status.READY if waiting or not priced else Project.Status.DONE
    row = Project.objects.filter(id=project.id)
    if status != Project.Status.PROCESSING:
        # shu orada smetachi qismni navbatga qo'ygan bo'lsa («Ҳисоблашни бошлаш») — loyiha navbatda qoladi.
        # Tekshiruv va yozuv bitta UPDATE'da: alohida bo'lsa, oradagi bosish yo'qolib, qism osilib qolardi
        row = row.exclude(parts__stage__in=WORKING)
    was = Project.objects.filter(id=project.id).values_list("status", flat=True).first()
    if row.update(status=status):
        project.status = status
        if was == Project.Status.PROCESSING and status != Project.Status.PROCESSING and not project.stop_requested:
            from django.urls import reverse

            from tgbot.services import notify_safe
            text = (f"✅ «{project.name}» папкаси нархланди." if status == Project.Status.DONE  # i18n: ok — бот
                    else f"«{project.name}» папкаси: текширишингиз керак бўлган қисм бор.")  # i18n: ok
            notify_safe(project.owner_id, text, url=reverse("project", args=[project.id]), button="Папкани очиш")  # i18n: ok


def queue_part(part: Batch, decisions: dict):
    """Papka qismi sahifasida «Ҳисоблаш»: tanlov saqlanadi va qism fonda narxlanadi (so'rov ichida emas —
    16 ta smeta narxlanguncha brauzer qotib turmaydi, sahifada jonli jarayon ko'rinadi)."""
    apply_decisions(part, decisions)
    part.stage, part.message, part.step = Batch.Stage.PRICING, "", ""
    part.save(update_fields=["pairs", "stage", "message", "step"])
    project = part.project
    project.status, project.stop_requested = Project.Status.PROCESSING, False
    project.save(update_fields=["status", "stop_requested"])
    start(project)


def start_pricing(project: Project, exclude=()) -> int:
    """«Ҳисоблашни бошлаш»: tayyor qismlar navbatga qo'yiladi va fonda narxlanadi. Nechta qism.
    ``exclude`` — hali tayyor deb hisoblanmaydigan qismlar («Қўлда»: listlari belgilanmagan)."""
    n = project.parts.filter(stage=Batch.Stage.READY).exclude(id__in=list(exclude)).update(
        stage=Batch.Stage.PRICING, message="")
    if n:
        project.status = Project.Status.PROCESSING
        project.save(update_fields=["status"])
        start(project)
    return n


PAUSED = _noop("нархлаш тўхтатилди — «Давом эттириш» билан давом этади")


def _finish_stop(project: Project):
    """To'xtatilgandan keyin: ochilmagan qismlar «Тўхтатилди», narxlash navbatidagilari yana «тайёр»."""
    project.parts.filter(stage__in=(Batch.Stage.QUEUED, Batch.Stage.CONVERTING)).update(
        stage=Batch.Stage.STOPPED, message=_noop("тўхтатилди — «Давом эттириш» билан қайта бошланади"))
    project.parts.filter(stage=Batch.Stage.PRICING).update(stage=Batch.Stage.READY, message=PAUSED)
    project.stop_requested = False
    project.save(update_fields=["stop_requested"])
    settle(project)


def _active(project_id) -> bool:
    """Hozir kimdir (shu jarayondagi oqim yoki tirik worker) shu loyiha ustida ishlayaptimi."""
    if project_id in _running:
        return True
    return Project.objects.filter(id=project_id).exclude(worker="").filter(
        heartbeat__gte=timezone.now() - STALE_AFTER).exists()


def stop_project(project: Project):
    """«Тўхтатиш»: fondagi ish keyingi fayldan oldin to'xtaydi. Hech kim ishlamayotgan bo'lsa — darhol."""
    project.stop_requested = True
    project.save(update_fields=["stop_requested"])
    if not _active(project.id):
        _finish_stop(project)


def resume_project(project: Project) -> int:
    """«Давом эттириш»: to'xtatilgan qismlar qayta navbatga — ochilayotganlari ochiladi, narxlanayotganlari
    (to'xtatilganda yana «тайёр» bo'lgan) narxlanadi."""
    n = project.parts.filter(stage=Batch.Stage.STOPPED).update(stage=Batch.Stage.QUEUED, message="")
    n += project.parts.filter(stage=Batch.Stage.READY, message=PAUSED).update(stage=Batch.Stage.PRICING, message="")
    if n:
        project.status, project.stop_requested = Project.Status.PROCESSING, False
        project.save(update_fields=["status", "stop_requested"])
        start(project)
    return n


def wait_stopped(project: Project, seconds: float = 30) -> bool:
    """Fondagi ish to'xtaguncha kutadi (bitta fayl o'girilishi bir necha soniya)."""
    deadline = time.monotonic() + seconds
    while _active(project.id) and time.monotonic() < deadline:
        time.sleep(0.3)
    return not _active(project.id)


def is_working(project: Project) -> bool:
    """Fonda ishlanyaptimi (ochilyapti / narxlanyapti) — bunday paytda o'chirib bo'lmaydi."""
    if project.id in _running:
        return True
    if project.worker:
        return project.heartbeat is not None and timezone.now() - project.heartbeat < STALE_AFTER
    return (not worker_mode() and project.status == Project.Status.PROCESSING and project.heartbeat is not None
            and timezone.now() - project.heartbeat < STALE_AFTER)


def delete_project(project: Project, force: bool = False):
    """Papka butunlay: yuklangan fayllar, har bir qism va natijalar (bazadan ham, diskdan ham).
    ``force`` — ishlayotgan bo'lsa, avval to'xtatiladi."""
    if is_working(project):
        if not force:
            raise UploadError(_("Ҳозир ишланяпти — аввал тўхтатинг"))
        stop_project(project)
        if not wait_stopped(project):
            raise UploadError(_("Тўхтатиляпти — бир неча сониядан кейин қайта ўчиринг"))
    dirs = [project.dir]
    for part in project.parts.all():
        dirs.append(part.dir)
        dirs += [j.dir for j in part.jobs.all()]
    project.delete()  # qismlar va smetalar CASCADE bilan
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)


TIMED = (Batch.Stage.CONVERTING, Batch.Stage.PRICING)  # vaqti o'lchanadigan bosqichlar


def _set(part: Batch, stage, message=""):
    """Bosqich almashadi; ochish/narxlashga ketgan vaqt ``durations`` ga qo'shiladi (panel statistikasi)."""
    now = timezone.now()
    prev = part.stage
    if prev in TIMED and part.stage_since and prev != stage:
        spent = (part.durations or {}).get(prev, 0) + (now - part.stage_since).total_seconds()
        part.durations = {**(part.durations or {}), prev: round(spent, 1)}
    if stage in TIMED or stage != prev:
        part.stage_since = now
    part.stage, part.message, part.step = stage, message, ""
    part.save()
    Project.objects.filter(id=part.project_id).update(heartbeat=now)


def _step(part: Batch, text: str):
    """Jonli jarayon: hozir qaysi fayl (bazaga to'g'ridan-to'g'ri, qismning qolgan maydonlariga tegmaydi)."""
    now = timezone.now()
    Batch.objects.filter(pk=part.pk).update(step=text[:300], step_since=now)
    Project.objects.filter(id=part.project_id).update(heartbeat=now)


_LIVE_RE = re.compile(r"^(\d+)/(\d+) (файл очиляпти|файл таҳлил қилиняпти|смета нархланяпти): (.*)$", re.S)  # i18n: ok
# нархлаш босқичлари бир смета ичида қанча вазн олади (ўқиш тез, нархлаш ва ёзиш — асосий вақт)
_PHASE_SPAN = {"read": (0.0, 0.08), "price": (0.08, 0.72), "write": (0.8, 0.15), "save": (0.95, 0.03), "auto": (0.98, 0.02)}


def live_step(part: Batch) -> dict:
    """Ишланаётган қисм ичида қаерда: ``Batch.step`` матнидан (``_step`` / ``step_reporter`` ёзади).
    {"frac": 0..1 — қисмнинг қанчаси бўлди, "what": «Файллар очиляпти», "at"/"of": 9/19, "unit": «файл»,
    "name": жорий файл/смета, "rows_done"/"rows": қатор сони (нархлашда), "since": қадам бошланган пайт}.
    Битта файл юклагандаги каби — папкада ҳам нима иш кетаётгани ва қанчаси қолгани кўринсин."""
    from .services import parse_step_tail
    out = {"frac": 0.0, "what": "", "at": 0, "of": 0, "unit": "", "name": "", "rows_done": 0, "rows": 0,
           "phase": "", "since": part.step_since}
    m = _LIVE_RE.match(part.step or "")
    if not m:
        if (part.step or "").startswith("листлар таҳлил"):  # i18n: ok
            out.update(frac=0.6, what=_("Листлар таҳлил қилиняпти"))
        elif part.step:
            out["what"] = part.step
        return out
    at, of, kind, rest = int(m.group(1)), max(int(m.group(2)), 1), m.group(3), m.group(4)
    out.update(at=at, of=of)
    if kind == "файл очиляпти":  # очиш — қисм вақтининг ~60%, таҳлил — қолгани · i18n: ok
        name, _x, wait = rest.partition(" — Сервер банд")  # i18n: ok
        out.update(frac=0.6 * (at - 1) / of, what=_("Файллар очиляпти"), unit=_("файл"), name=name,
                   wait=ui("Сервер банд" + wait) if wait else "")  # LibreOffice навбати (``lo_queue``) · i18n: ok
    elif kind == "файл таҳлил қилиняпти":  # i18n: ok
        out.update(frac=0.6 + 0.4 * (at - 1) / of, what=_("Листлар таҳлил қилиняпти"), unit=_("файл"), name=rest)
    else:
        tail = parse_step_tail(rest)
        lo, span = _PHASE_SPAN.get(tail["phase"], (0.0, 0.0))
        inner = lo + (span * tail["done"] / tail["total"] if tail["total"] and tail["done"] else 0)
        out.update(frac=((at - 1) + inner) / of, what=_("Сметалар нархланяпти"), unit=_("смета"),
                   name=tail["text"].strip(), phase=tail["phase"], rows_done=tail["done"], rows=tail["total"])
        if tail["phase"]:
            from .services import PHASE_TEXT
            out["phase_text"] = _(PHASE_TEXT[tail["phase"]])
    out["frac"] = max(0.0, min(out["frac"], 0.99))
    return out


def ready_stage(part: Batch):
    """Juftliklar bo'yicha qism holati (narxlashdan oldin): tayyor / resurs tanlang / smeta emas."""
    ready = [p for p in part.pairs if pair_ready(p)]
    locals_ = [s for s in part.sheets if s["role"] == "local" and not s.get("duplicate_of")]
    zero = unpriced_res(part)
    if ready and all(p["res"] in zero for p in ready):
        return Batch.Stage.REVIEW, (_noop("RES листларида нарх йўқ («ЦЕНА» устуни ҳамма жойда 0) — нархланган RES "
                                    "файлни қўшинг ёки бошқа RES танланг"))
    if ready:
        # смета­чи атайлаб олиб ташлаган локал (белгини олган) — «топилмади» эмас
        missing = sum(1 for p in part.pairs if not pair_ready(p) and not (p.get("picked") and not p.get("include")))
        notes = []
        if missing:
            notes.append(_noop("{0} та локал учун ресурс топилмади — қўлда танланг").format(missing))
        if any(p["res"] in zero for p in ready):
            notes.append(_noop("{0} та локалнинг RES'ида нарх йўқ").format(sum(1 for p in ready if p['res'] in zero)))
        return Batch.Stage.READY, "; ".join(notes)
    if locals_:
        return Batch.Stage.REVIEW, _noop("локал бор, лекин унга мос ресурс топилмади — қўлда танланг")
    kinds = sorted({KIND_LABELS[s["kind"]] for s in part.sheets if s.get("kind") in KIND_LABELS})
    return Batch.Stage.EMPTY, _noop("смета эмас ({0}) — нархланмайди").format(', '.join(kinds) or _noop('умумий ҳисоб ёки бошқа файл'))


def convert_files(part: Batch, clock: Optional[FileClock] = None, only_missing: bool = False) -> int:
    """Қисм файлларини очади (.xls -> .xlsx). ``only_missing`` — фақат аввал очилмай қолганлари (масалан
    таҳлил ярмида узилган бўлса). Нечта файл очилганини қайтаради."""
    project, clock, done = part.project, clock or FileClock(), 0
    for i, f in enumerate(part.files):
        if only_missing and f.get("path") and part.abs(f["path"]).is_file():
            continue
        _check_stop(part.project_id)
        src = project.abs(f"src/{f['src']}")
        size = f" ({hsize(src.stat().st_size)})" if src.exists() else ""
        head = f"{i + 1}/{len(part.files)} файл очиляпти: {f['name']}{size}"  # i18n: ok
        _step(part, head)

        short = f"{i + 1}/{len(part.files)} файл очиляпти: {f['name'][:100]}"  # step — 300 белги, хабар сиғсин · i18n: ok

        def queued(busy_n, ahead, waited, head=head, short=short):  # LibreOffice банд — фойдаланувчи папка саҳифасида кўради
            text = head if busy_n is None else f"{short} — {lo_queue.wait_text(busy_n, ahead, waited)}"
            Batch.objects.filter(pk=part.pk).update(step=text[:300])  # step_since ўзгармайди — вақт тўғри юради
            Project.objects.filter(id=part.project_id).update(heartbeat=timezone.now())

        with lo_queue.notify(queued, max_wait=1800):
            xlsx = clock.open(src, part.abs(f"conv/{i}"), f["name"], i)
        if xlsx == src:  # .xlsx o'zgarishsiz qaytadi — qismning o'z nusxasi bo'lsin
            xlsx = part.abs(f"conv/{i}{src.suffix.lower()}")
            xlsx.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, xlsx)
        f["path"], f["sheets"] = str(xlsx.relative_to(part.dir)), clock.read(xlsx, i)
        done += 1
    return done


def analyze_part(part: Batch):
    """Bitta ichki papka: .xls -> .xlsx, listlar tahlili va juftlash. Narxlash — smetachi bosganda."""
    project = part.project
    clock, seconds = FileClock(), {}
    try:
        _set(part, Batch.Stage.CONVERTING)
        convert_files(part, clock)
        _step(part, f"листлар таҳлил қилиняпти ({len(part.files)} та файл)")  # i18n: ok
        analyze_batch(part, timings=seconds,
                      on_file=lambda i, n, name: _step(part, f"{i + 1}/{n} файл таҳлил қилиняпти: {name}"))  # i18n: ok
        clock.analyzed(seconds)
        # Papkada bitta resurs bo'lsa — juftsiz qolgan lokallar shu bilan narxlanadi
        # (smetachi har bir smetani o'z papkasiga «…_lokal» + «…_res» qilib qo'yadi)
        resources = [s for s in part.sheets if s["role"] == "resource" and not s.get("duplicate_of")]
        if len(resources) == 1:
            for p in part.pairs:
                if not p.get("res") and not p.get("base"):  # «ресурс базасидан»: RES (ягона бўлса ҳам) олинмайди
                    p["res"], p["include"] = resources[0]["key"], True
                    p.setdefault("reasons", []).append(_noop("папкада ягона ресурс"))
        part.save()
        _set(part, *ready_stage(part))
    except Stopped:
        _set(part, Batch.Stage.STOPPED, _noop("тўхтатилди — «Давом эттириш» билан қайта бошланади"))
        raise
    except Exception as e:  # bitta papka xatosi butun loyihani to'xtatmasin
        log.exception("qism ochilmadi: %s (loyiha %s)", part.folder, part.project_id)
        _set(part, Batch.Stage.FAILED, f"{type(e).__name__}: {e}")
    finally:
        save_timings(clock, part.owner_id, project_id=part.project_id, batch=part)


def price_part(part: Batch, decisions=None):
    """Qismning tanlangan juftliklarini narxlaydi (``decisions`` — obyekt sahifasidagi tanlov)."""
    try:
        _set(part, Batch.Stage.PRICING)
        jobs = confirm_batch(part, decisions or {})
        ready = [p for p in part.pairs if pair_ready(p)]
        failed = [j for j in jobs if j.status != j.Status.DONE]
        missing = sum(1 for p in part.pairs if not pair_ready(p) and not (p.get("picked") and not p.get("include")))
        if failed:
            _set(part, Batch.Stage.FAILED, failed[0].error)
        elif not jobs:
            _set(part, *ready_stage(part))
        elif missing:
            _set(part, Batch.Stage.REVIEW, _noop("{0} та локал учун ресурс танланмаган").format(missing))
        else:
            _set(part, Batch.Stage.DONE)
    except Exception as e:
        log.exception("qism narxlanmadi: %s (loyiha %s)", part.folder, part.project_id)
        _set(part, Batch.Stage.FAILED, f"{type(e).__name__}: {e}")


# ===================== daraxt (VS Code «Explorer» kabi) =====================
_STAGE_RANK = {"failed": 6, "converting": 5, "pricing": 5, "recalc": 4.5, "queued": 4, "stopped": 3.5, "review": 3, "ready": 2.5,
               "warn": 2, "done": 1, "empty": 0}


def part_state(part: Batch, jobs) -> str:
    if part.stage == Batch.Stage.DONE and any(j.recalc_pending for j in jobs):
        return "recalc"  # нарх қўйилди, смета қайта ҳисобланяпти — эски «N та нархланмади» кўрсатилмайди
    if part.stage == Batch.Stage.DONE and any(j.result.get("checks") for j in jobs):
        return "review"  # tekshiruvdan o'tmagan — «тайёр» deb ko'rsatilmaydi
    if part.stage == Batch.Stage.DONE and any(j.result.get("stats", {}).get("NOT_PRICED") for j in jobs):
        return "warn"
    return part.stage or "done"


def build_tree(project: Project, parts):
    """Papkalar daraxti: har bir tugunda holat, fayllar (roli, ochish havolasi) va natija fayllari."""
    root = {"name": project.name, "path": "", "folders": {}, "files": [], "part": None, "depth": 0}

    def folder_node(path: str):
        node = root
        if not path:
            return node
        acc = []
        for name in PurePosixPath(path).parts:
            acc.append(name)
            node = node["folders"].setdefault(name, {"name": name, "path": "/".join(acc), "folders": {},
                                                     "files": [], "part": None, "depth": len(acc)})
        return node

    by_folder = {p.folder: p for p in parts}
    for e in project.files:
        if not is_shown(e["path"]):
            continue  # eski loyihalarda saqlangan PDF va boshqalar
        parent = str(PurePosixPath(e["path"]).parent)
        folder_node("" if parent == "." else parent)["files"].append(dict(e, name=PurePosixPath(e["path"]).name))
    for p in parts:
        node = folder_node(p.folder)
        if p.stage == Batch.Stage.EMPTY:
            # papkada faqat umumiy hisob («Умумий қиймати») — smeta emas, asl smetalar ichki papkalarda
            for f in node["files"]:
                if not f["skip"]:
                    f["role"] = "summary"
            continue
        jobs = list(p.jobs.all())
        if not jobs and p.pairs and sync_source(p):  # нарх манбаи юклангандан кейин алмашган
            if p.stage in (Batch.Stage.READY, Batch.Stage.REVIEW):
                _set(p, *ready_stage(p))  # «ресурс топилмади» ҳолати ҳам янгиланади
            else:
                p.save(update_fields=["pairs"])
        node["part"] = {"batch": p, "jobs": jobs, "state": part_state(p, jobs),
                        "not_priced": sum(j.result.get("stats", {}).get("NOT_PRICED", 0) for j in jobs),
                        "rows": sum(j.rows or 0 for j in jobs), "rows_done": sum(j.rows_done or 0 for j in jobs),
                        "total": sum(t for j in jobs for t in [j.result.get("totals", {}).get("s_nds")]
                                     if isinstance(t, (int, float))),
                        # jadval uchun: qaysi lokal fayl qaysi resurs bilan narxlandi
                        "pairs": [dict(_job_keys(p, j), local=p.files[j.batch_file]["name"] if j.batch_file is not None else j.local_name,
                                       res=j.res_name.split(" · ")[0], job=j, title=readable(j.batch_label or j.local_sheet))
                                  for j in jobs],
                        "planned": _planned(p), "unused": _unused(p)}
        roles = {}
        for s in p.sheets:
            if not s.get("duplicate_of") and s["role"] != "unknown":
                roles.setdefault(s["file"], set()).add(s["role"])
        src_index = {f["src"]: i for i, f in enumerate(p.files)}
        for f in node["files"]:
            i = src_index.get(f["path"])
            if i is None:
                continue
            r = roles.get(i, set())
            f["i"] = i  # дарахтдан шу файлни юклаб олиш / алмаштириш / ортга қайтариш учун
            f["undo"] = bool(p.files[i].get("history"))
            mine = [s for s in p.sheets if s["file"] == i]
            best = [s for s in mine if s["role"] in ("local", "resource")] or mine
            f["k"] = best[0]["key"] if best else ""  # «Кўриш» — шу файлнинг асосий листидан очилади
            f["role"] = "local" if "local" in r else "resource" if "resource" in r else ("unknown" if p.sheets else "")
            f["jobs"] = [j for j in jobs if j.batch_file == i]
        node["results"] = [{"name": n, "job": j} for n, j in _result_names(p, jobs)]

    def finish(node):
        node["folders"] = [finish(c) for c in sorted(node["folders"].values(), key=lambda c: _natural(c["name"]))]
        node["files"].sort(key=lambda f: _natural(f["name"]))
        states = [c["state"] for c in node["folders"] if c["state"]]
        if node["part"]:
            states.append(node["part"]["state"])
        node["state"] = max(states, key=lambda s: _STAGE_RANK.get(s, 0)) if states else ""
        node["not_priced"] = sum(c["not_priced"] for c in node["folders"]) + (node["part"]["not_priced"] if node["part"] else 0)
        node.setdefault("results", [])
        return node

    return finish(root)


def _planned(part: Batch):
    """Narxlashdan oldin: tanlangan juftliklar — «файл · лист → файл · лист» (jadvalda ko'rsatish uchun)."""
    sheets = {s["key"]: s for s in part.sheets}
    out = []
    for i, p in enumerate(part.pairs):
        loc, res = sheets.get(p["local"]), sheets.get(p.get("res"))
        if not loc or (res and not p.get("include")) or (p.get("picked") and not p.get("include")):
            continue
        out.append({"local": loc["file_name"], "local_sheet": loc["sheet"],
                    "title": readable(p.get("label") or loc.get("part") or file_title(loc["file_name"])),
                    "res": res["file_name"] if res else "", "res_sheet": res["sheet"] if res else "",
                    "same_file": bool(res) and loc["file"] == res["file"], "overlap": p.get("overlap", 0),
                    "lk": p["local"], "rk": p.get("res") or "", "i": i, "base": bool(p.get("base")) and not res})
    return out


def _unused(part: Batch) -> int:
    """Hech bir lokalga biriktirilmagan resurs listlari soni — smetachi qismni ochib biriktirishi mumkin."""
    if part.pairs and all(p.get("base") and not p.get("res") for p in part.pairs):
        return 0  # «ресурс базасидан»: RES атайлаб ишлатилмайди
    used = {p.get("res") for p in part.pairs}
    return sum(1 for s in part.sheets if s["role"] == "resource" and not s.get("duplicate_of") and s["key"] not in used)


def _job_keys(part: Batch, job) -> dict:
    """Narxlangan smetaning lokal va resurs listi kalitlari («fayl:list») — ko'rish oynasi uchun."""
    lk = f"{job.batch_file}:{job.local_sheet}" if job.batch_file is not None else ""
    i = next((n for n, p in enumerate(part.pairs) if p["local"] == lk), None)
    return {"lk": lk, "rk": part.pairs[i].get("res") if i is not None else "", "i": i}


def _natural(name: str):
    """«2. Блок-А» < «10. Благоустройство» (raqam bo'yicha)."""
    import re
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def _result_names(part: Batch, jobs):
    """Natija fayllari nomi: «<lokal fayl>_narxlandi.xlsx» (smetachi kabi)."""
    out = []
    for j in jobs:
        if j.status != j.Status.DONE:
            continue
        stem = Path(part.files[j.batch_file]["name"]).stem if j.batch_file is not None else j.batch_label
        same = [x for x in jobs if x.batch_file == j.batch_file]
        name = f"{stem}_narxlandi.xlsx" if len(same) == 1 else f"{stem} · {j.local_sheet}_narxlandi.xlsx"
        out.append((name, j))
    return out


# ===================== hammasi bitta ZIP da =====================
def build_project_zip(project: Project) -> Path:
    """Har bir ichki papkaning natijasi o'z papkasida: «2. Блок-А/1. Подземный часть/…_narxlandi.xlsx».
    Smetachining qo'lda o'zgarishlari (narx, ustun, foiz) ham kiradi."""
    out_dir = project.abs("out")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    zpath = out_dir / f"{project.name}_narxlandi.zip"
    n = 0
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for part in project.parts.order_by("folder"):
            if not part.jobs.filter(status="done").exists():
                continue
            for path in batch_outputs(part):
                z.write(path, str(PurePosixPath(part.folder) / path.name) if part.folder else path.name)
                n += 1
    if not n:
        raise UploadError(_("Ҳали нархланган қисм йўқ"))
    return zpath
