import json
import logging
import re
import time
import uuid
from datetime import timedelta
from pathlib import Path, PurePosixPath

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import redirect_to_login
from django.core.cache import cache
from django.db.models import Prefetch
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from openpyxl.utils import column_index_from_string, get_column_letter

from core.batch import KIND_LABELS
from web import brand as brandfile
from billing import gate, lock
from core.pipeline import UNPRICED_STATUSES, extra_columns_of
from core.normalize import norm_name, norm_unit
from core.svodka import DEFAULT_PERCENTS, PERCENT_LABELS, parse_text_number, percent_text, svodka_layout

from panel import conf
from panel.audit import log as audit
from panel.models import Event

from . import bulk_price, lo_queue, preview, recalc, sample, xlview
from .archives import is_archive
from .guide import FLOW, GUIDE_PAGES, help_groups
from .folders import (
    build_project_zip, build_tree, create_project, delete_project, ensure_running, is_shown, queue_part,
    PAUSED, live_step, ready_stage, resume_project, settle, start_pricing, stop_project,
)
from .models import Batch, Job, Project
from .services import (
    BASE_RES, UploadError, analyze_batch, forget_sheet, remember_sheets, apply_decisions, base_period_of, check_quota, pair_ready, build_combined, confirm_batch, create_batch, create_job, delete_batch, delete_job,
    has_pending, pick_undo_list, pop_pick_undo, push_pick_undo,
    nf_auto_of, batch_auto, job_auto, project_auto, price_memo_of, remember_prices, memo_price, parse_percents, remember_base_period, remember_nf_auto, remember_percents, remembered_percents, unpriced_res,
    price_source_of, remember_price_source, base_only, sync_source, batch_original, replace_batch_file, add_part_file, open_suggestions,
    can_undo_file, refresh_file_jobs, undo_batch_file,
)
from .templatetags.narx import file_title, pct as pct_text, pct_input, readable, som
from web.framing import self_frame
from web.i18n import ui
from django.utils.translation import gettext as _, gettext_lazy as _l

logger = logging.getLogger(__name__)

STAT_CARDS = {
    "compat": [
        ("EXACT", _l("Аниқ топилди"), "emerald"),
        ("FUZZY", _l("Ўхшаш (fuzzy)"), "amber"),
        ("AMBIGUOUS", _l("ШАБҲАЛИ"), "orange"),
        ("NOT_FOUND", _l("ТОПИЛМАДИ"), "rose"),
        ("ZERO_RULE", _l("Нол қоидаси"), "slate"),
        ("NON_NUMERIC", _l("G да рақам эмас"), "rose"),
    ],
    "smart": [
        ("EXACT", _l("Аниқ топилди"), "emerald"),
        ("NOT_PRICED", _l("Нархланмади — қўлда"), "rose"),
        ("FUZZY", _l("Ўхшаш (аниқ эмас)"), "rose"),
        ("AMBIGUOUS", _l("ШАБҲАЛИ"), "rose"),
        ("UNIT_MISMATCH", _l("Бирлик бошқа"), "rose"),
        ("NO_PRICE", _l("Нархсиз ресурс"), "rose"),
        ("NOT_FOUND", _l("ТОПИЛМАДИ"), "rose"),
        ("BASE", _l("Ресурс базасидан"), "violet"),
        ("MANUAL", _l("Қўлда нархланди"), "sky"),
        ("WORK_HEADER", _l("Иш сарлавҳаси → 0"), "slate"),
        ("MACHINIST", _l("Машинист → 0"), "slate"),
    ],
}
CATEGORY_LABELS = {"I": _l("Иш ҳақи"), "J": _l("Машина"), "K": _l("Материал"), "L": _l("Кабель"), "M": _l("Ускуна")}
LAST_EXTRA_COLUMN = "Z"


_KIND_OF = {Project: "folder", Batch: "object", Job: "smeta"}


def _get_work(request, model, **kw):
    """Ўз иши. Суперфойдаланувчи текширув учун бошқанинг ишини ҳам очади — фақат GET (кўриш ва юклаб олиш);
    ўзгартирадиган (POST) сўровлар фақат эгасига. Бошқанинг иши очилса — журналга ёзилади."""
    if request.method in ("GET", "HEAD") and request.user.is_superuser:
        obj = get_object_or_404(model, **kw)
        if obj.owner_id != request.user.pk:
            request.viewing_owner = obj.owner
            # саҳифа ўзи янгиланиб туради — журналга 10 дақиқада бир марта
            if cache.add(f"panel:viewed:{request.user.pk}:{obj.pk}", 1, 600):
                audit(request, Event.Kind.ADMIN_VIEW, target=obj.owner, work=obj, work_kind=_KIND_OF[model],
                      detail=str(getattr(obj, "name", "") or getattr(obj, "local_name", "")))
        return obj
    return get_object_or_404(model, owner=request.user, **kw)


def _audit_download(request, obj, kind, name, *, what="натижа", force=False):  # i18n: ok
    """Админ бошқа одамнинг файлини юклаб олса — журналга: текширув режимида (``viewing_owner``)
    ёки панелдан (``force``; ``what`` — нима: «натижа», «асл файл», «асл файллар (ZIP)»)."""
    if force or getattr(request, "viewing_owner", None):
        audit(request, Event.Kind.ADMIN_DOWNLOAD, target=obj.owner, work=obj, work_kind=kind, detail=f"{what}: {name}")


def column_labels(job) -> dict:
    """Жадвал устунлари ва номлари: I..M (смета­чи қайта номлаган бўлиши мумкин) + қўшилган N, O, …"""
    names = job.column_names or {}
    labels = {c: (names.get(c) or label) for c, label in CATEGORY_LABELS.items()}
    for col, name in extra_columns_of(names):
        labels[col] = name or _("Устун {0}").format(col)
    return labels


def _from_inside(request) -> bool:
    """Шу сайтнинг бошқа саҳифасидан келинганми (Referer — ўз хостимиз)."""
    from urllib.parse import urlsplit
    ref = request.headers.get("Referer") or ""
    return bool(ref) and urlsplit(ref).netloc == request.get_host()


@login_not_required
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    """Бош саҳифа: биринчи келган (кирмаган) одамга — «Тизим ҳақида» (landing), кирганга — юклаш."""
    if not request.user.is_authenticated:
        if request.method == "POST":
            return redirect_to_login(request.get_full_path())
        return landing(request)
    if request.method == "GET" and not request.GET and not _from_inside(request):
        # сайт янгидан очилди (манзил сатри, хатчўп, эслаб қолинган сессия) — аввал «Иш столи»;
        # сайт ичидаги «Смета юклаш» ҳаволалари (Referer — ўз сайтимиз) юклаш саҳифасини очади
        return redirect("dashboard")
    error = None
    xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest"  # юклаш саҳифаси файлларни XHR билан юборади
    if request.method == "POST":
        t0, kind = time.monotonic(), "object"
        try:
            check_quota(request.user)  # файллар ўқилишидан олдин
            blocked = lock.upload_block(request.user)  # пулли режим: очилмаган ишлар чегараси
            if blocked:
                raise UploadError(blocked)
            files = request.FILES.getlist("files")
            local = request.FILES.get("local")
            if files and any(is_archive(f.name) for f in files):
                # ZIP/RAR — ичида папкалар бўлади: папка каби очилади (ҳисоблаш смета­чи босгандагина)
                kind = "folder"
                project = create_project(request.user, files, [f.name for f in files])
                request.track_work = project.pk  # фойдаланувчи йўли (panel.track)
                audit(request, Event.Kind.UPLOAD, work=project, work_kind="folder", detail=project.name)
                return _went(xhr, reverse("project", args=[project.id]), _upload_timing(request, kind, t0, project))
            if files:
                # Universal yuklash: bitta obyekt fayli yoki bir nechta fayl — tizim o'zi ajratadi
                with lo_queue.notify(_upload_waiter(request), max_wait=180):  # gunicorn timeout 300 с
                    batch = create_batch(request.user, files)
                request.track_work = batch.pk
                audit(request, Event.Kind.UPLOAD, work=batch, work_kind="object", detail=batch.name)
                timing = _upload_timing(request, kind, t0, batch)
                if xhr:  # юклаш саҳифаси листлар ва жуфтликларни шу ернинг ўзида кўрсатади (_picker.html)
                    return JsonResponse({"ok": True, "url": reverse("batch", args=[batch.id]), "id": str(batch.id),
                                         "picker": reverse("batch", args=[batch.id]) + "?partial=picker",
                                         "delete": reverse("work_delete", args=["object", batch.id]),
                                         **({"timing": timing.pk} if timing else {})})
                return _went(xhr, reverse("batch", args=[batch.id]), timing)
            if local:
                job = create_job(request.user, local, request.FILES.get("res"))  # eski ikki maydonli usul
                request.track_work = job.pk
                audit(request, Event.Kind.UPLOAD, work=job, work_kind="smeta", detail=job.local_name)
                _upload_timing(request, "smeta", t0, job)
                return redirect("job", job_id=job.id)
            error = _("Файлни танланг.")
        except UploadError as e:
            error = str(e)
            request.track_detail = error[:200]
            if request.FILES:
                _upload_timing(request, kind, t0, error=error)
        if xhr:
            return JsonResponse({"ok": False, "error": error}, status=400)
    recent = work_items(request.user, limit=6)
    demo = sample.batch_id(request.user)
    return render(request, "jobs/index.html", {"error": error, "recent": recent, "resume": recent[0] if recent else None,
                                               "nav": "upload", "nf_auto": nf_auto_of(request.user),
                                               "newcomer": not any(it["id"] != demo for it in recent),
                                               "has_sample": any(it["id"] == demo for it in recent),
                                               "price_source": price_source_of(request.user),
                                               "pct_form": _pct_form(request.user.pk),
                                               **_base_ctx(base_period_of(request.user))})


@require_POST
def sample_open(request):
    """«Намуна билан синаб кўриш»: тайёр ўқув сметаси нархланади ва натижаси очилади; бор бўлса — ўшаниси."""
    from .pricing import result_url
    batch = sample.find(request.user)
    if batch is None:
        try:
            check_quota(request.user)
            batch = sample.create(request.user)
        except UploadError as e:
            messages.error(request, str(e))
            return redirect("dashboard")
        audit(request, Event.Kind.UPLOAD, work=batch, work_kind="object", detail=batch.name)
    request.track_work = batch.pk
    return redirect(result_url(batch))


def _went(xhr, url, timing=None):
    """Юклаш тугади: XHR'га — қаерга ўтиш (JSON), оддий формага — redirect. ``timing`` — юклаш вақти ёзуви:
    браузер юбориш вақтини (``upload_timing``) шунга қўшади."""
    if not xhr:
        return redirect(url)
    return JsonResponse({"ok": True, "url": url, **({"timing": timing.pk} if timing else {})})


def _upload_timing(request, kind, t0, work=None, error=""):
    """Юклашнинг сервердаги вақти (сақлаш, архив очиш, файлларни очиш) — панелдаги «Тезлик» учун.
    Ёзилмаса ҳам юклаш бузилмайди."""
    from .models import UploadTiming
    try:
        files = request.FILES.getlist("files") or [f for f in (request.FILES.get("local"), request.FILES.get("res")) if f]
        return UploadTiming.objects.create(
            owner=request.user, kind=kind, files=len(files), size=sum(f.size or 0 for f in files),
            name=(getattr(work, "name", "") or getattr(work, "local_name", "") or (files[0].name if files else ""))[:255],
            server_s=round(time.monotonic() - t0, 3), error=error[:300], work_id=str(work.pk) if work else "")
    except Exception:  # noqa: BLE001
        return None


def _wait_key(request, token: str) -> str:
    return f"upload:wait:{request.user.pk}:{token[:40]}"


def _upload_waiter(request):
    """Юклаш саҳифаси: .xls очишга LibreOffice навбати бўлса — ``upload_wait`` орқали фойдаланувчига кўрсатилади."""
    token = request.POST.get("lo_token", "")
    if not token:
        return None
    key = _wait_key(request, token)

    def cb(busy_n, ahead, waited):
        if busy_n is None:
            cache.delete(key)
        else:
            cache.set(key, {"text": lo_queue.wait_text(busy_n, ahead, waited), "busy": busy_n, "ahead": ahead}, 30)
    return cb


@require_GET
def upload_wait(request):
    """Юклаш давом этаётганда: файл LibreOffice навбатида турибдими (сервер банд)."""
    return JsonResponse(cache.get(_wait_key(request, request.GET.get("t", ""))) or {})


@require_POST
def upload_timing(request):
    """Браузер ўлчаган юбориш вақти (файллар серверга етиб боргунча): ``id``, ``upload_s``."""
    from .models import UploadTiming
    try:
        sec = float(request.POST.get("upload_s", ""))
        pk = int(request.POST.get("id", ""))
    except ValueError:
        return JsonResponse({"ok": False}, status=400)
    if not 0 <= sec < 86400:
        return JsonResponse({"ok": False}, status=400)
    n = UploadTiming.objects.filter(pk=pk, owner=request.user, upload_s__isnull=True).update(upload_s=round(sec, 3))
    return JsonResponse({"ok": bool(n)})


def _base_ctx(period) -> dict:
    """«Нарх манбаи» танлови учун (ресурс базаси ёқилган бўлса): жорий давр ва рўйхатлар."""
    from resbase.models import QUARTERS
    from resbase.regions import REGIONS
    from resbase.services import base_on, new_base_on, period_label
    if not base_on():
        return {"base_on": False}
    y = timezone.now().year
    out = {"base_on": True, "base_period": period, "base_label": period_label(period), "regions": REGIONS,
           "years": list(range(y + 1, 2017, -1)), "quarters": QUARTERS}
    if new_base_on():  # янги база: қайси нарх — паст / ўрта / юқори (смета­чи танлайди)
        from narxbaza.models import LEVELS
        from narxbaza.services import level_of
        out.update(levels=LEVELS, level=level_of(period))
        # қайси вилоят ва йилда нарх бор: бўш вилоят танланса, юклаш саҳифаси нархлашдан олдин айтади
        from narxbaza.models import Stat
        out["base_have"] = " ".join(f"{r}:{y}" for r, y in Stat.objects.filter(item__deleted_at=None)
                                    .order_by().values_list("region", "year").distinct())
    return out


@require_POST
def base_period(request):
    """Юклаш саҳифасида смета­чи танлаган вилоят ва давр — кейинги юклашлар шу билан нархланади."""
    from resbase.services import parse_period, period_label
    period = parse_period(request.POST)
    remember_base_period(request.user, period)
    return JsonResponse({"ok": True, "label": period_label(period)})


@require_POST
def nf_mode(request):
    """Юклаш саҳифасида танланган усул: «Автоматик» — бўлим номлари ўзи тозаланади, «Қўлда» — смета­чи ўзи."""
    auto = request.POST.get("nf_mode") != "manual"
    remember_nf_auto(request.user, auto)  # кейинги юклашлар учун
    # очиқ пакет / папка — фақат шуники ўзгаради; бошқа (олдин юкланган) сметаларга таъсир қилмайди
    if request.POST.get("batch"):
        Batch.objects.filter(pk=request.POST["batch"], owner=request.user).update(auto=auto)
    if request.POST.get("project"):
        Batch.objects.filter(project_id=request.POST["project"], owner=request.user).update(auto=auto)
    return JsonResponse({"ok": True})


@require_POST
def price_source(request):
    """Юклаш саҳифасидаги «Нарх манбаи»: ``res`` — локал + RES (олдинги усул), ``base`` — фақат ресурс базаси."""
    remember_price_source(request.user, request.POST.get("source", "res"))
    return JsonResponse({"ok": True, "source": price_source_of(request.user)})


@require_POST
def upload_percents(request):
    """Юклаш саҳифасида («Автоматик» усул) тасдиқланган сводка фоизлари — кейинги сметалар шу фоизлар билан."""
    saved = remembered_percents(request.user)
    data = {f"pct_{k}": (request.POST.get(f"pct_{k}", "").strip() or "0") for k in DEFAULT_PERCENTS
            if f"pct_{k}" in request.POST}  # бўш катак — 0 (смета саҳифасидагидек)
    if not data:
        return JsonResponse({"ok": False, "error": _("фоиз йўқ")}, status=400)
    remember_percents(request.user, {**saved, **parse_percents(data, saved)})
    return JsonResponse({"ok": True})


# Рўйхатлар учун сметанинг фақат жами суммаси ва ҳолати керак: тўлиқ ``result`` (минглаб қатор) юкланмайди —
# жамлама ``Job.sum_*`` майдонларида (SQLite JSON'дан қиймат олиш учун ҳар бир ``result``ни бутун ўқирди)
def light_jobs(qs):
    return qs.only("id", "created", "status", "owner_id", "batch_id", "batch_order", "local_name", "local_sheet",
                   "recalc_seq", "recalc_done", *Job.SUMMARY_FIELDS)


def _summary(j) -> dict:
    """``result``дан керакли қисм — ``Job.sum_*`` майдонларидан, тўлиқ натижани юкламасдан."""
    return {"totals": {"s_nds": j.sum_total}, "stats": {"NOT_PRICED": j.sum_not_priced}, "checks": j.sum_checks}


def _job_sums(jobs):
    total = sum(t for j in jobs for t in [_summary(j).get("totals", {}).get("s_nds")] if isinstance(t, (int, float)))
    return total, sum(_summary(j).get("stats", {}).get("NOT_PRICED", 0) or 0 for j in jobs if j.status == Job.Status.DONE)


# Ишнинг умумий ҳолати (тарих ва дашборд): номи, ранги, белгиси
WORK_STATES = {
    "working": (_l("Ишланяпти"), "sky", "loader"),
    "awaiting": (_l("Ҳисоблашга тайёр"), "violet", "clock"),
    "stopped": (_l("Тўхтатилди"), "slate", "stop"),
    "review": (_l("Текширинг"), "amber", "alert"),
    "failed": (_l("Хато"), "rose", "x-circle"),
    "warn": (_l("Нархланмаган бор"), "rose", "alert-circle"),
    "done": (_l("Тайёр"), "emerald", "check"),
    "empty": (_l("Смета топилмади"), "slate", "minus"),
}
# Нега смета топилмади — ўтказиб юборилган листлар тури (core.batch.KIND_*) бўйича
SKIP_REASONS = {
    "priced": _l("локал смета аллақачон нархланган"),
    "act": _l("дефект акти — ишлар рўйхати"),
    "summary": _l("сводка / умумий ҳисоб"),
    "catalog": _l("нарх каталоги (миқдор йўқ)"),
    "empty": _l("бўш лист"),
}


def _skip_reason(sheets) -> str:
    """Листлар орасида локал смета йўқлигининг сабаби: «локал смета аллақачон нархланган · сводка»."""
    kinds = {s.get("kind") for s in sheets if s.get("role") != "local"}
    reasons = [r for k, r in SKIP_REASONS.items() if k in kinds]
    return " · ".join(str(r) for r in reasons) or _("«Наименование» ва «Ед. изм.» жадвали топилмади")
# Смета (папка қисми) босқичлари — дашборддаги «қувур»
PIPELINE = [
    ("opening", _l("Очиляпти"), "sky", _l("Навбатда ёки файллари очиляпти")),
    ("pricing", _l("Ҳисобланяпти"), "indigo", _l("Ҳозир фонда нархланяпти")),
    ("pending", _l("Ҳисобланмаган"), "violet", _l("Тайёр ёки тўхтатилган — «Ҳисоблашни бошлаш»ни кутяпти")),
    ("review", _l("Текширинг"), "amber", _l("Ресурс танлаш ёки хатони кўриш керак")),
    ("warn", _l("Нархланмаган қатор бор"), "rose", _l("Ҳисобланди, лекин айрим қаторлар қўлда нархланиши керак")),
    ("done", _l("Ҳисобланди"), "emerald", _l("Тўлиқ нархланди")),
]
_STAGE_PIPE = {"queued": "opening", "converting": "opening", "pricing": "pricing", "ready": "pending",
               "stopped": "pending", "review": "review", "failed": "review"}


def _pipe_of_jobs(jobs, fallback):
    if any(j.recalc_pending for j in jobs):
        return "pricing"
    if any(_summary(j).get("checks") for j in jobs if j.status == Job.Status.DONE):
        return "review"
    if any(j.status == Job.Status.DONE for j in jobs):
        return "warn" if any(_summary(j).get("stats", {}).get("NOT_PRICED") for j in jobs) else "done"
    return fallback


def work_items(user, limit=None):
    """Ишлар (папка, объект, алоҳида смета) — энг янгиси биринчи; ҳолати ва суммаси билан.
    ``pipes`` — ҳар бир смета (папка қисми) қайси босқичда: дашборд статистикаси шундан йиғилади."""
    items = []
    for pr in Project.objects.filter(owner=user).prefetch_related(Prefetch("parts__jobs", light_jobs(Job.objects)))[:limit]:
        parts = [p for p in pr.parts.all() if p.stage != Batch.Stage.EMPTY]
        jobs = [j for p in parts for j in p.jobs.all()]
        total, not_priced = _job_sums(jobs)
        stages = [p.stage for p in parts]
        finished = sum(1 for s in stages if s not in ("queued", "converting", "pricing"))
        stopped, awaiting = stages.count(Batch.Stage.STOPPED), stages.count(Batch.Stage.READY)
        review = sum(1 for s in stages if s in ("review", "failed"))
        reason = ""
        if pr.status == Project.Status.PROCESSING or any(j.recalc_pending for j in jobs):
            state = "working"  # нарх қўйилгандан кейин қайта ҳисоб ҳам — эски сон кўрсатилмайди
        elif not parts:
            state, reason = "empty", _skip_reason([s for p in pr.parts.all() for s in p.sheets])
        else:
            state = ("stopped" if stopped else "awaiting" if awaiting else "review" if review
                     else "warn" if not_priced else "done")
        items.append({"kind": "folder", "id": str(pr.id), "name": pr.name, "url": reverse("project", args=[pr.id]), "created": pr.created,
                      "delete_url": reverse("work_delete", args=["folder", pr.id]),
                      "stop_url": reverse("project_stop", args=[pr.id]) if pr.status == Project.Status.PROCESSING else "",
                      "meta": _("{0} та смета").format(len(parts)), "reason": reason, "working": state == "working",
                      "progress": f"{finished}/{len(parts)}", "percent": round(100 * finished / len(parts)) if parts else 100,
                      "total": total, "not_priced": not_priced, "review": review, "stopped": stopped, "awaiting": awaiting,
                      "state": state, "pipes": [_STAGE_PIPE.get(p.stage) or _pipe_of_jobs(list(p.jobs.all()), "done")
                                                for p in parts], "_jobs": jobs})
    for b in Batch.objects.filter(owner=user, project__isnull=True).prefetch_related(
            Prefetch("jobs", light_jobs(Job.objects)))[:limit]:
        jobs = list(b.jobs.all())
        total, not_priced = _job_sums(jobs)
        state = _pipe_of_jobs(jobs, "review") if b.status == Batch.Status.DONE else "review" if b.pairs else "empty"
        items.append({"kind": "object", "id": str(b.id), "name": b.name, "url": reverse("batch", args=[b.id]), "created": b.created,
                      "delete_url": reverse("work_delete", args=["object", b.id]),
                      "meta": _("{0} та жуфтлик").format(len(b.pairs)), "working": False,
                      "reason": _skip_reason(b.sheets) if state == "empty" else "", "total": total, "not_priced": not_priced,
                      "review": 0 if b.status == Batch.Status.DONE else 1, "state": state, "pipes": [state], "_jobs": jobs})
    for j in light_jobs(Job.objects.filter(owner=user, batch__isnull=True))[:limit]:
        total, not_priced = _job_sums([j]) if j.status == Job.Status.DONE else (0, 0)
        state = ("failed" if j.status == Job.Status.FAILED else "review" if j.status != Job.Status.DONE
                 else "warn" if not_priced else "done")
        items.append({"kind": "smeta", "id": str(j.id), "name": j.local_name, "url": reverse("job", args=[j.id]), "created": j.created,
                      "delete_url": reverse("work_delete", args=["smeta", j.id]),
                      "meta": j.local_sheet, "reason": "", "working": False, "total": total, "not_priced": not_priced,
                      "review": 1 if j.status != Job.Status.DONE else 0, "state": state,
                      "pipes": [state if state in ("warn", "done") else "review"], "_jobs": [j]})
    items.sort(key=lambda x: x["created"], reverse=True)
    for it in items:
        it["state_label"], it["state_color"], it["state_icon"] = WORK_STATES[it["state"]]
    return items[:limit] if limit else items


def _rows_info(user, items):
    """Ҳар бир ишга: нечта қатор нархланди ва (пулли режимда) ҳаммаси юклаб олинганми — ``work_items`` нинг
    ``_jobs`` идан (қўшимча сўровсиз; тўланганлар — битта сўров)."""
    from billing import lock
    from billing import services as bs
    billing = bs.enabled() and not bs.exempt(user)
    paid = bs.paid_rows(user) if billing else {}
    for it in items:
        done = [j for j in it.pop("_jobs", []) if j.status == Job.Status.DONE]
        it["rows_done"] = sum(j.rows_done or 0 for j in done)
        it["paid"] = billing and bool(done) and all(lock.opened(paid, j) for j in done)
        # очилмаган (ёки очилгандан кейин катталашган) смета бор — жами сохта, хира (billing/lock.py)
        it["locked"] = billing and not all(lock.opened(paid, j) for j in done)
        if it["locked"]:
            it["fake_total"] = lock.fake_total(",".join(sorted(str(j.id) for j in done)))
            it["total"] = it["total"] and it["fake_total"]
    return items


def _tn_summary(cards) -> dict:
    """Техназор объектлари: умумий шартнома, бажарилган ва қолдиқ (пудратчи, ҚҚС билан), энг янгилари."""
    contract = sum(c["contract"] for c in cards)
    done = sum(c["done"] for c in cards)
    return {"cards": cards[:5], "count": len(cards), "contract": contract, "done": done, "left": contract - done,
            "pct": 100 * done / contract if contract else 0.0}


def _tn_recent(user, limit=8) -> list:
    """Офёрта ва далолатномалар: объектлар охирги иш бўйича (янги далолатнома ёки юклаш), энг янгиси биринчи.
    Суммалар ҳисобланмайди — китобни ўқиш оғир; фақат далолатномалар сони ва охиргиси."""
    from django.db.models import Count, Max, Prefetch as P, Q
    from texnazor.models import Act, SiteObject
    objs = (SiteObject.objects.filter(owner=user)
            .annotate(n_acts=Count("acts"), n_closed=Count("acts", filter=Q(acts__closed=True)), last_act=Max("acts__created"))
            .prefetch_related(P("acts", Act.objects.order_by("-number"), to_attr="acts_desc")))
    rows = []
    for o in objs:
        last = o.acts_desc[0] if o.acts_desc else None
        rows.append({"o": o, "when": o.last_act or o.created, "acts": o.n_acts, "closed": o.n_closed, "last": last,
                     "url": reverse("texnazor:object", args=[o.pk])})
    rows.sort(key=lambda r: r["when"], reverse=True)
    return rows[:limit]


# «Эътибор керак»: ҳолат -> смета­чи нима қилиши керак (иш маълумотидан)
def _todo(it) -> str:
    st = it["state"]
    if st == "warn":
        return _("{0} та қаторга нарх ёзинг").format(it['not_priced'])
    if st == "awaiting":
        return _("{0} та қисмни ҳисоблашни бошланг").format(it['awaiting']) if it["kind"] == "folder" else _("Ҳисоблашни бошланг")
    if st == "stopped":
        return _("Тўхтатилган — давом эттиринг")
    if st == "failed":
        return _("Очиб бўлмади — сабабини кўринг")
    if st == "empty":
        return _("Смета топилмади — листни белгиланг")
    if it["kind"] == "folder" and it.get("review"):
        return _("{0} та қисмни текширинг").format(it['review'])
    return _("Ресурсни танланг ёки хатони кўринг")


ATTENTION = ("warn", "awaiting", "stopped", "review", "failed", "empty")


def dashboard(request):
    """Дашборд: нима тайёр ва нима смета­чини кутяпти (нархлаш ҳамда техназор), сметалар босқичлари, барча ишлар."""
    from texnazor.services import object_cards
    items = _rows_info(request.user, work_items(request.user))
    demo = sample.batch_id(request.user)
    real = [it for it in items if it["id"] != demo]  # намуна рўйхатда туради, лекин ҳисобга ва «Эътибор керак»ка кирмайди
    attention = [dict(it, todo=_todo(it)) for it in real if it["state"] in ATTENTION]
    # нархланадиган лист топилмаган объект ҳам смета­чини кутяпти («Текширинг»)
    pipes = ["review" if p == "empty" else p for it in real for p in it["pipes"]]
    pipeline = [{"key": k, "label": label, "color": color, "hint": hint, "count": pipes.count(k),
                 "pct": round(100 * pipes.count(k) / len(pipes), 1) if pipes else 0}
                for k, label, color, hint in PIPELINE]
    states = [{"key": k, "label": label, "color": color, "icon": ic, "count": sum(1 for it in items if it["state"] == k)}
              for k, (label, color, ic) in WORK_STATES.items()]
    by_state = {s["key"]: s["count"] for s in states}
    from texnazor.models import Act
    tn_recent = _tn_recent(request.user)
    tn_acts = Act.objects.filter(obj__owner=request.user).count()
    return render(request, "jobs/dashboard.html", {
        "nav": "dashboard",
        "items": items,
        "latest": items[:2],
        "pipeline": pipeline,
        "by_state": by_state,
        "count_empty": sum(1 for it in real if it["state"] == "empty"),
        "not_priced_rows": sum(it["not_priced"] for it in real if it["state"] == "warn"),
        "count_notstarted": pipes.count("pending"),
        "count_check": pipes.count("review"),
        "warn_pct": round(100 * pipes.count("warn") / len(pipes)) if pipes else 0,
        "wait_pct": round(100 * (pipes.count("pending") + pipes.count("review")) / len(pipes)) if pipes else 0,
        "states": states,
        "kinds": {k: sum(1 for it in items if it["kind"] == k) for k in ("folder", "object", "smeta")},
        "count_smetas": len(pipes),
        "count_priced": pipes.count("done") + pipes.count("warn"),
        "count_active": pipes.count("opening") + pipes.count("pricing"),
        "count_pending": pipes.count("pending") + pipes.count("review"),
        "count_done": pipes.count("done"),
        "count_warn": pipes.count("warn"),
        "done_pct": round(100 * pipes.count("done") / len(pipes)) if pipes else 0,
        "attention": attention[:6],
        "attention_total": len(attention),
        "tn": _tn_summary(object_cards(request.user)),
        "tn_recent": tn_recent,
        "tn_acts": tn_acts,
        # qaysi bo'lim ochiq turadi (foydalanuvchi tanlamagan bo'lsa): oxirgi ish qayerda bo'lgan bo'lsa — o'sha
        "pane": "tn" if tn_recent and (not items or tn_recent[0]["when"] > items[0]["created"]) else "smeta",
        "priced_pct": round(100 * (pipes.count("done") + pipes.count("warn")) / len(pipes)) if pipes else 0,
        "any_working": any(it["working"] for it in items),
        "rows_priced": sum(it["rows_done"] for it in real),
        "starter": not real and not tn_recent,  # ҳали ўз иши йўқ: статистика ўрнига битта савол
        "has_sample": len(real) < len(items),
    })


@require_POST
def project_auto_split(request, project_id):
    """Папка бўйича «Автоматик ажратиш»: листлари белгиланмаган ҳамма қисмда тизим листларни ўзи ажратади
    (смета­чи танлаганига тегмайди; ҳар бир қисмда «Ортга қайтариш» ишлайди)."""
    project = _get_work(request, Project, id=project_id)
    done = 0
    for b in project.parts.filter(jobs__isnull=True).distinct():
        if not manual_left(b):
            continue
        push_pick_undo(b, _("автоматик ажратиш"))
        analyze_batch(b, lazy=False, adopt=True)
        b.stage, b.message = ready_stage(b)
        b.save()
        done += 1
    if done:
        settle(project)
        messages.success(request, _("✓ Тизим {0} та қисмда листларни ажратди — текшириб, «Ҳаммасини бошлаш»ни босинг.").format(done))
    else:
        messages.info(request, _("Белгиланмаган лист йўқ."))
    return redirect("project", project.id)


@require_POST
def project_stop(request, project_id):
    """«Тўхтатиш»: фондаги иш кейинги файлдан олдин тўхтайди (очилганлари сақланади)."""
    project = _get_work(request, Project, id=project_id)
    stop_project(project)
    audit(request, Event.Kind.STOP, work=project, work_kind="folder", detail=project.name)
    if request.headers.get("x-requested-with") == "fetch":
        return JsonResponse({"ok": True})
    return redirect("project", project_id=project.id)


@require_POST
def project_resume(request, project_id):
    """«Давом эттириш»: тўхтатилган қисмлар қайта очилади."""
    project = _get_work(request, Project, id=project_id)
    resume_project(project)
    return redirect("project", project_id=project.id)


@require_POST
def work_delete(request, kind, work_id):
    """Тарихдан ўчириш: папка, объект ёки алоҳида смета — базадан ҳам, дискдан ҳам (қайтариб бўлмайди)."""
    try:
        if kind == "folder":
            work = _get_work(request, Project, id=work_id)
            name = work.name
            delete_project(work, force=True)  # ишлаётган бўлса — аввал тўхтатилади
        elif kind == "object":
            work = _get_work(request, Batch, id=work_id, project__isnull=True)
            name = work.name
            delete_batch(work)
        elif kind == "smeta":
            work = _get_work(request, Job, id=work_id, batch__isnull=True)
            name = work.local_name
            delete_job(work)
        else:
            raise Http404(_("Нотўғри тур"))
    except UploadError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=409)
    audit(request, Event.Kind.DELETE, work_kind=kind, detail=f"{name} ({work_id})")
    if request.headers.get("x-requested-with") == "fetch":
        return JsonResponse({"ok": True})
    return redirect("index")


@require_POST
def work_rename(request, kind, work_id):
    """Папка ёки объектни қайта номлаш (фақат эгаси)."""
    model = {"folder": Project, "object": Batch}.get(kind)
    if model is None:
        raise Http404(_("Нотўғри тур"))
    work = _get_work(request, model, id=work_id)
    name = " ".join(request.POST.get("name", "").split())[:255]
    if name and name != work.name:
        old, work.name = work.name, name
        work.save(update_fields=["name"])
        audit(request, Event.Kind.RENAME, work=work, work_kind=kind, detail=f"{old} → {name}")
    return redirect("project" if kind == "folder" else "batch", work.id)


# ===================== sahifa yo'li (breadcrumb) =====================
def crumbs_for(project=None, batch=None, job=None):
    """Папка › ички папка › смета: ҳар бир саҳифадан орқага қайтиш учун."""
    batch = batch or (job.batch if job and job.batch_id else None)
    project = project or (batch.project if batch and batch.project_id else None)
    out = []
    if project:
        out.append({"label": project.name, "url": reverse("project", args=[project.id]), "icon": "folder", "color": "text-amber-500"})
    if batch:
        label = batch.folder or batch.name if project else batch.name
        out.append({"label": label, "url": reverse("batch", args=[batch.id]),
                    "icon": "folder-open" if project else "layers", "color": "text-amber-500" if project else "text-slate-400"})
    if job:
        name = job.local_name
        if batch and job.batch_file is not None and job.batch_file < len(batch.files):
            name = batch.files[job.batch_file]["name"]  # локал файл номи (лист номи «-2026_ЛРВ» тушунарсиз)
        out.append({"label": name, "url": "", "icon": "sheet", "color": "text-emerald-600"})
    return out


# ===================== butun papka =====================
PART_STATES = {
    "queued": (_l("Навбатда"), "slate"),
    "converting": (_l("Файллар очиляпти"), "sky"),
    "ready": (_l("Ҳисоблашга тайёр"), "violet"),
    "stopped": (_l("Тўхтатилди"), "slate"),
    "pricing": (_l("Нархланяпти"), "sky"),
    "recalc": (_l("Қайта ҳисобланяпти"), "sky"),
    "done": (_l("Тайёр"), "emerald"),
    "warn": (_l("Нархланмаган қатор бор"), "amber"),
    "review": (_l("Текширинг"), "amber"),
    "empty": (_l("Локал топилмади"), "slate"),
    "failed": (_l("Хато"), "rose"),
}


@require_POST
def project_create(request):
    """Папка юклаш (JS): ``files`` + ``paths`` (ҳар бирининг папка ичидаги йўли) + ``skipped``."""
    t0 = time.monotonic()
    try:
        check_quota(request.user)  # файллар ўқилишидан олдин
        project = create_project(request.user, request.FILES.getlist("files"), request.POST.getlist("paths"),
                                 request.POST.getlist("skipped"))
    except UploadError as e:
        if request.FILES:
            _upload_timing(request, "folder", t0, error=str(e))
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    audit(request, Event.Kind.UPLOAD, work=project, work_kind="folder", detail=project.name)
    return _went(True, reverse("project", args=[project.id]), _upload_timing(request, "folder", t0, project))


def _part_nodes(node, out):
    if node["part"]:
        out.append(node)
    for c in node["folders"]:
        _part_nodes(c, out)
    return out


def _common_parents(paths) -> int:
    """Ҳамма қисмга умумий ташқи папкалар сони: улар ҳар бир картада такрорланмайди («1-блок / Электр» қолади)."""
    parents = [PurePosixPath(p).parts[:-1] for p in paths if p]
    out = 0
    for level in zip(*parents):
        if len(set(level)) > 1:
            break
        out += 1
    return out


@self_frame  # Муҳандис AI'дан модалда очилади
def project_detail(request, project_id):
    project = _get_work(request, Project, id=project_id)
    ensure_running(project)
    recalc.resume(Job.objects.filter(batch__project=project))  # server qayta yonganda to'xtab qolgan qayta hisob
    parts = list(project.parts.prefetch_related("jobs").order_by("folder"))
    tree = build_tree(project, parts)
    # нархланадиган лист йўқ қисмлар (масалан «Умумий қиймати») — жадвал охирида
    nodes = _part_nodes(tree, [])
    common = _common_parents([n["path"] for n in nodes])
    auto = project_auto(project)
    for n in nodes:  # «Қўлда»: листлари белгиланмаган қисм нархланмайди — «тайёр» эмас
        part = n["part"]
        part["left"] = manual_left(part["batch"]) if not batch_auto(part["batch"]) and part["state"] == "ready" else 0
        plan = part["planned"]
        part["n_miss"] = sum(1 for x in plan if not x["rk"] and not x["base"])
        part["n_res"] = len({x["rk"] for x in plan if x["rk"]})
        part["n_low"] = sum(1 for x in plan if x["low"])
        part["n_ready"] = sum(1 for x in plan if x["rk"] or x["base"]) if part["state"] == "ready" and not part["left"] else 0
        # смета­чи иши керак (тўсиқ) ва шунчаки кўриб қўйиш керак (мослиги паст) — алоҳида
        part["need"] = bool(part["left"] or part["state"] in ("review", "failed") or part["state"] == "ready" and part["n_miss"])
        part["many"] = len(part["jobs"]) or len(plan)  # бир нечта смета — карта «тахланган» кўринишда
        n["parent"] = " › ".join(PurePosixPath(n["path"]).parts[common:-1])
    # диққат талаб қиладигани тепада; нархланадиган лист йўқ қисмлар (масалан «Умумий қиймати») — охирида
    checking = project.status == Project.Status.READY
    nodes.sort(key=lambda n: 3 if n["part"]["state"] == "empty" else 0 if checking and n["part"]["need"]
               else 1 if checking and n["part"]["n_low"] else 2)
    count_mark = sum(1 for n in nodes if n["part"]["left"])
    states = [n["part"]["state"] for n in nodes]
    finished = sum(1 for s in states if s not in ("queued", "converting", "pricing"))
    current = next((n for n in nodes if n["part"]["state"] in ("converting", "pricing")), None)
    # жорий қисм ичида қаерда (файл 9/19, қатор 12 400 / 20 855) — умумий фоиз ҳам шунга қараб силжийди
    live = live_step(current["part"]["batch"]) if current else None
    ctx = {
        "crumbs": crumbs_for(project=project),
        "project": project,
        "tree": tree,
        "nodes": nodes,
        "states": PART_STATES,
        "working": project.status == Project.Status.PROCESSING,
        "awaiting": project.status == Project.Status.READY,
        "stopping": project.stop_requested,
        "count_stopped": states.count("stopped"),
        # тўхтатилгандан кейин давом эттириладиган қисмлар (очилаётган ёки нархланаётган эди)
        "count_resume": states.count("stopped") + sum(1 for n in nodes if n["part"]["state"] == "ready"
                                                       and n["part"]["batch"].message == PAUSED),
        "count_ready": states.count("ready") - count_mark,
        "count_mark": count_mark,
        "count_need": sum(1 for n in nodes if n["part"]["need"]),
        "count_fix": sum(1 for n in nodes if n["part"]["need"] and not n["part"]["left"]),
        "count_low": sum(1 for n in nodes if n["part"]["n_low"] and n["part"]["n_ready"]),
        "smeta_ready": sum(n["part"]["n_ready"] for n in nodes),
        "count_check": states.count("review") + states.count("failed"),
        "count_opening": states.count("queued") + states.count("converting"),
        "count_pricing": states.count("pricing"),
        "count_pairs_ready": sum(len(n["part"]["planned"]) for n in nodes if n["part"]["state"] == "ready"),
        "current": current,
        "finished": finished,
        "live": live,
        "progress": min(99, int(100 * (finished + (live["frac"] if live else 0)) / len(nodes))) if nodes and finished < len(nodes)
                    else (100 if not nodes else round(100 * finished / len(nodes))),
        "count_done": states.count("done"),
        "count_warn": states.count("warn"),
        "count_recalc": states.count("recalc"),
        "count_review": states.count("review") + states.count("failed") + count_mark,
        "count_skipped": sum(1 for f in project.files if f["skip"] and is_shown(f["path"])),
        "grand_total": sum(n["part"]["total"] for n in nodes),
        "all_jobs": [j for n in nodes for j in n["part"]["jobs"]],  # пулли режим: очилмагани бўлса жами хира
        "rows_total": sum(n["part"]["rows"] for n in nodes), "rows_done": sum(n["part"]["rows_done"] for n in nodes),
        "not_priced_total": sum(n["part"]["not_priced"] for n in nodes if n["part"]["state"] == "warn"),
        "can_download": any(s in ("done", "warn", "review") and n["part"]["jobs"] for s, n in zip(states, nodes)),
        "pct_form": _pct_form(project.owner_id), "nf_auto": auto,
    }
    # нархлаш тугаган: натижалар саҳифаси каби — юқорида жами ва навбатдаги қадамлар, пастда сметалар
    ctx["done_view"] = bool(nodes) and not ctx["working"] and not ctx["awaiting"] and not ctx["count_resume"]
    ctx["count_smeta"] = sum(len(n["part"]["jobs"]) for n in nodes)
    # нархсиз қаторлар ҳамма қисмда (текширилаётганида ҳам) — «Нархсиз ресурслар жадвали» шулардан йиғилади
    ctx["unpriced_rows"] = sum(n["part"]["not_priced"] or 0 for n in nodes)
    ctx["unpriced_parts"] = sum(1 for n in nodes if n["part"]["not_priced"])
    if request.GET.get("partial") == "part":  # битта қисм картасининг боши — танловдан кейин қайта чизилади
        n = next((n for n in nodes if str(n["part"]["batch"].id) == request.GET.get("id")), None)
        if not n:
            raise Http404
        return render(request, "jobs/_project_part_live.html",
                      {**ctx, "n": n, "p": n["part"], "b": n["part"]["batch"], "st": PART_STATES.get(n["part"]["state"])})
    if request.GET.get("partial"):
        return render(request, "jobs/_project_body.html", ctx)
    return render(request, "jobs/project.html", ctx)


def project_viewer(request, project_id, batch_id):
    """Ko'rish oynasi (Excel kabi) uchun bitta qism: listlari va juftliklardagi nomzod resurslar.
    Sahifaga oldindan joylanmaydi — papkada 60 qism bo'lsa, sahifa har yangilanishda yuzlab KB bo'lib ketardi."""
    project = _get_work(request, Project, id=project_id)
    batch = get_object_or_404(Batch, id=batch_id, project=project)
    return JsonResponse({"url": reverse("batch_sheet", args=[batch.id]),
                         "sheets": _sheets_js(batch), "cands": _cands_js(batch)})


def _pct_form(owner_id) -> list:
    """Папкани ҳисоблашдан олдинги сводка фоизлари: охирги танлов (бўлмаса — стандарт)."""
    saved = {**DEFAULT_PERCENTS, **remembered_percents(owner_id)}
    return [{"key": k, "text": PERCENT_LABELS.get(k, k), "pct": saved[k], "default": d} for k, d in DEFAULT_PERCENTS.items()]


@require_POST
def project_price(request, project_id):
    """«Ҳисоблашни бошлаш»: смета­чи файлларни текширди — тайёр қисмлар фонда нархланади.
    Формадаги сводка фоизлари эслаб қолинади: папкадаги ҳамма смета шу фоизлар билан ҳисобланади."""
    project = _get_work(request, Project, id=project_id)
    if any(k.startswith("pct_") for k in request.POST):
        saved = remembered_percents(project.owner_id)
        # бўш катак — 0 (смета саҳифасидагидек)
        data = {f"pct_{k}": (request.POST.get(f"pct_{k}", "").strip() or "0") for k in DEFAULT_PERCENTS
                if f"pct_{k}" in request.POST}
        remember_percents(project.owner_id, {**saved, **parse_percents(data, saved)})
    skip = []
    # «Қўлда»: смета­чи листларини белгиламаган қисм нархланмайди
    skip = [b.id for b in project.parts.filter(stage=Batch.Stage.READY) if not batch_auto(b) and manual_left(b)]
    n = start_pricing(project, exclude=skip)
    if skip:
        messages.warning(request, _("{0} та қисмда листлар ҳали белгиланмаган — улар нархланмади. Қисмни очиб, ҳар бир листни белгиланг ва қайта «Бошлаш»ни босинг.").format(len(skip)))
    elif not n:
        messages.warning(request, _("Нархлашга тайёр қисм йўқ."))
    return redirect("project", project_id=project.id)


@require_http_methods(["GET", "HEAD", "POST"])
def project_unpriced(request, project_id):
    """Папка бўйича бир хил нархланмаганлар. GET — гуруҳлар (ёки ``?pending=1`` — нечта смета ҳисобланяпти);
    POST JSON ``{"items": [{"price": "4 600 000", "rows": {job_id: [қатор, …]}}], "undo": false}``
    ёки ``{"action": "clear" | "mark" | "restore", "rows": {job_id: [қатор, …]}}`` — қизил / сариқ белги."""
    project = _get_work(request, Project, id=project_id)
    if request.method == "GET":
        if request.GET.get("pending"):
            recalc.resume(Job.objects.filter(batch__project=project))
            return JsonResponse({"pending": bulk_price.pending(project)})
        return JsonResponse({"groups": bulk_price.groups(project, request.user), "pending": bulk_price.pending(project)})
    if project.status == Project.Status.PROCESSING:
        return JsonResponse({"ok": False, "error": _("Папка ҳали ишланяпти — тугагач нарх қўйинг")}, status=400)
    try:
        data = json.loads(request.body or b"{}")
        if data.get("action") in bulk_price.MARKS:  # нарх ўрнига белги: қизил қолдириш ёки сариқ
            rows = {str(uuid.UUID(str(j))): [int(r) for r in rs] for j, rs in dict(data["rows"]).items()}
            if not any(rows.values()):
                return JsonResponse({"ok": False, "error": _("қатор танланмаган")}, status=400)
            return JsonResponse({"ok": True, **bulk_price.mark(project, rows, data["action"])})
        items = []
        for it in data["items"]:
            price = _as_price(it["price"])
            if price is None or price < 0:
                return JsonResponse({"ok": False, "error": _("нарх рақам бўлиши керак: «{0}»").format(it['price'])}, status=400)
            rows = {str(uuid.UUID(str(j))): [int(r) for r in rs] for j, rs in dict(it["rows"]).items()}
            items.append({"price": price, "rows": rows})
    except (ValueError, TypeError, KeyError, AttributeError):
        return JsonResponse({"ok": False, "error": _("нотўғри сўров")}, status=400)
    if not items:
        return JsonResponse({"ok": False, "error": _("нарх ёзилмаган")}, status=400)
    return JsonResponse({"ok": True, **bulk_price.apply(project, items, undo=bool(data.get("undo")))})


def project_download(request, project_id):
    project = _get_work(request, Project, id=project_id)
    stop = gate.check(request, gate.items_for(project), reverse("project", args=[project.id]))  # пулли режим
    if stop:
        return stop
    try:
        path = build_project_zip(project)
    except UploadError as e:
        raise Http404(str(e))
    _audit_download(request, project, "folder", path.name)
    return FileResponse(open(path, "rb"), as_attachment=True, filename=brandfile.name(path.name))


# ===================== tizim haqida (landing) =====================
def _katalog_teaser():
    """Бош саҳифадаги «Нархлар каталоги» блоки: энг янги очиқ нашр ва Тошкент шаҳридан бир нечта нарх (ёки None)."""
    from .views_katalog import teaser
    return teaser()


@login_not_required
def landing(request):
    """Тизим ҳақида: нима қилади, ким учун, қандай ишлайди, хавфсизлик. Матнлар — ``jobs.site`` (панелдан ўзгаради)."""
    from panel import seo
    from . import site
    content = site.content()
    v = seo.values()
    sections = site.video_sections()
    videos = [dict(x, section=sec["label"]) for sec in sections for x in sec["videos"]][:3]
    faq_ld = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in content["faq"]["rows"]]}
    return render(request, "jobs/landing.html", {
        "L": content, "videos": videos, "ld": [faq_ld], "katalog": _katalog_teaser(),
        "contact": {"email": v["org_email"], "phone": v["org_phone"], "telegram": v["telegram"]}})


# ===================== obyekt (bir/ko'p fayl) =====================
ROLE_LABELS = {"local": _l("Локал"), "resource": _l("Ресурс"), "unknown": _l("Ўтказиш")}
# Устунлар вазифаси (smetachi qo'lda ko'rsatishi mumkin): калит, номи, қайси лист турига тегишли, нима эканлиги
COLUMN_ROLES = [
    ("name", _l("Ном"), ("local", "resource"),
     _l("Иш ёки ресурс номи (матн). Масалан: «Щебень фракции 20-40 мм». Шу ном бўйича RES'дан нарх қидирилади.")),
    ("unit", _l("Бирлик"), ("local", "resource"),
     _l("Ўлчов бирлиги: м3, т, км, чел.-ч, маш.-ч. Ном билан бирга солиштирилади — бирлиги бошқа бўлса, нарх олинмайди.")),
    ("qty_unit", _l("Миқдор (бирликка)"), ("local",),
     _l("1 бирлик иш учун сарф — норма. Масалан: 1000 м3 грунт қазишга 21,4 маш.-ч экскаватор. Бу устун бўлмаса — «йўқ».")),
    ("qty_total", _l("Миқдор (жами)"), ("local",),
     _l("Бутун иш ҳажмига сарф = норма × иш ҳажми (21,4 × 0,84 = 17,98 маш.-ч). Сумма шундан ҳисобланади: жами × нарх.")),
    ("price", _l("Нарх"), ("resource",),
     _l("RES'даги 1 бирлик ресурснинг нархи (сўм). Мос келган ресурснинг шу нархи локалга ёзилади.")),
]
ROW_HINTS = {
    "start": _l("Биринчи иш ёки ресурс ёзилган қатор — сарлавҳа ва «1 2 3 4…» рақамлаш қаторидан кейингиси."),
    "end": _l("Охирги ресурс қатори. Ундан пасти («Итого», имзолар) нархланмайди."),
}


def _column_view(s, manual=None):
    """«Листлар тури» жадвали учун: тизим (ёки смета­чи) қайси устунни нима деб олди ва таҳрир майдонлари."""
    found = s.get("columns") or {}
    letter = lambda c: get_column_letter(int(c)) if c else ""
    parts = []
    for key, label, roles, hint in COLUMN_ROLES:
        if s["role"] not in roles or (key == "qty_unit" and not found.get(key)):
            continue
        parts.append({"key": key, "label": label, "hint": hint, "value": letter(found.get(key))})
    options = [(letter(c), t) for c, t in sorted((s.get("headers") or {}).items(), key=lambda x: int(x[0]))]
    fields = [{"key": key, "label": label, "roles": " ".join(roles), "hint": hint, "value": letter(found.get(key))}
              for key, label, roles, hint in COLUMN_ROLES]
    # қаторлар катагида — фақат смета­чи ёзгани (тизим топгани placeholder: акс ҳолда юборилганда «қўлда» бўлиб қотиб қолади)
    manual = manual or {}
    return {"parts": parts, "start": found.get("start"), "end": found.get("end"), "options": options, "fields": fields,
            "manual_start": manual.get("start"), "manual_end": manual.get("end"), "row_hints": ROW_HINTS,
            "missing": any(not p["value"] for p in parts)}


def _sheet_verdict(s, cv, by_key, chosen=False) -> dict:
    """Лист бир қарашда: ранг (tone), қисқа хулоса ва — керак бўлса — нима қилиш кераклиги.
    ``chosen`` — турини смета­чи ўзи танлаган (тизим тушунмади деб сўралмайди)."""
    if s.get("duplicate_of"):
        twin = by_key.get(s["duplicate_of"], {})
        return {"tone": "off", "text": _("Нусха"), "hint": _("«{0}» билан бир хил — ўтказилди").format(twin.get("sheet", ""))}
    if s.get("pending") and not chosen:  # «Қўлда»: файл ҳали ўқилмаган — тизим ҳеч нарса демайди
        return {"tone": "wait", "text": _("Белгиланг"), "hint": ""}
    if s["role"] == "unknown" and not s.get("kind") and not chosen:
        # свод / акт / бўш эмас — тизим жадвални умуман тополмади: йиғиқ рўйхатга эмас, кўринадиган жойга
        return {"tone": "ask", "text": _("Тизим тушунмади"), "hint": _("Жадвал топилмади — «Белгилаш»ни босиб кўрсатинг")}
    if s["role"] == "unknown":
        kind = ui(KIND_LABELS.get(s.get("kind", ""), ""))
        hint = _("Қайта нархлаш керак бўлса — турини «Локал» қилинг") if s.get("kind") == "priced" else (
            "" if kind else _("Локал ёки ресурс бўлса — турини ўзгартиринг"))
        return {"tone": "off", "text": _("Ўтказилди — {0}").format(kind) if kind else _("Ўтказилди"), "hint": hint}
    if cv["missing"]:
        return {"tone": "warn", "text": _("Устун топилмади"), "hint": _("«тузатиш»ни босиб, қизил устунни кўрсатинг")}
    if not s.get("rows"):
        return {"tone": "warn", "text": _("Маълумот топилмади") if s["role"] == "local" else _("Нарх топилмади"),
                "hint": _("«тузатиш»да қаторлар оралиғи ва устунларни текширинг")}
    if s["role"] == "local":
        return {"tone": "ok", "text": _("Нархланади"), "hint": _("{0} та қатор").format(s.get("rows") or 0)}
    return {"tone": "res", "text": _("Нарх манбаи"), "hint": _("{0} та нарх").format(s.get("rows") or 0)}


def _by_kind(sheets) -> list:
    """Ўтказилган листлар тури бўйича: [(«сводка / умумий ҳисоб», [листлар]), …] — ҳар бирига ёрлиқ қайта ёзилмайди."""
    groups: dict = {}
    for s in sheets:
        groups.setdefault(ui(KIND_LABELS.get(s.get("kind"))) or _("бошқа"), []).append(s)
    return list(groups.items())


def _sheet_groups(batch) -> list:
    """«Листлар тури»: файл бўйича гуруҳ, ҳар бир лист — (форма рақами, лист, устунлар, хулоса)."""
    by_key = {s["key"]: s for s in batch.sheets}
    groups = []
    for fi, f in enumerate(batch.files):
        rows = []
        for i, s in enumerate(batch.sheets):
            if s["file"] == fi:
                cv = _column_view(s, (batch.columns or {}).get(s["key"]))
                rows.append((i, s, cv, _sheet_verdict(s, cv, by_key, s["key"] in (batch.roles or {}))))
        if rows:
            groups.append({"name": f["name"], "rows": rows})
    return groups


def _parse_columns(post, i) -> dict:
    """POST'дан битта листнинг қўлда устунлари: {"name": 3, …, "start": 22, "end": 850}; бўш — автомат."""
    if post.get(f"cols_{i}_on") != "1":
        return {}
    out = {}
    for key, *_rest in COLUMN_ROLES:
        v = (post.get(f"cols_{i}_{key}") or "").strip().upper()
        if v:
            try:
                out[key] = column_index_from_string(v)
            except ValueError:
                pass
    for key in ("start", "end"):
        v = (post.get(f"cols_{i}_{key}") or "").strip()
        if v.isdigit() and int(v) > 0:
            out[key] = int(v)
    if out.get("start") and out.get("end") and out["end"] < out["start"]:
        out.pop("end")
    return out


def _batch_tags(batch):
    """Боғланишни кўрсатиш учун белгилар: ҳар бир локал «Л1, Л2…» (жуфтлик тартибида), ресурс «Р1, Р2…»."""
    loc_tag = {p["local"]: _("Л{0}").format(n + 1) for n, p in enumerate(batch.pairs)}
    resources = [s for s in batch.sheets if s["role"] == "resource" and not s.get("duplicate_of")]
    res_tag = {s["key"]: _("Р{0}").format(i + 1) for i, s in enumerate(resources)}
    return loc_tag, res_tag, resources


def _pair_options(p, resources, res_tag, sheets):
    """Танлаш рўйхати: ҳар бир ресурс листи мослиги билан, энг мос биринчи (эски объектларда — рўйхат тартибида)."""
    loc = sheets[p["local"]]
    by_key = {o["res"]: o for o in p.get("options") or []}
    out = []
    for s in resources:
        o = by_key.get(s["key"], {})
        out.append({"key": s["key"], "tag": res_tag[s["key"]], "sheet": s["sheet"], "file_name": s["file_name"],
                    "title": sheet_title(s), "rows": s.get("rows", 0), "rows": s.get("rows", 0), "number": s.get("number", ""), "hidden": s.get("hidden"),
                    "overlap": o.get("overlap"), "score": o.get("score", 0), "same_file": s["file"] == loc["file"],
                    "struct": bool(o.get("struct"))})
    # локалнинг ўз файлидаги ресурс листлари — мослиги паст бўлса ҳам биринчи (одатда тўғриси шу), кейин мослик бўйича
    out.sort(key=lambda o: (not o["same_file"], -(o["score"] or 0)))
    best = max(out, key=lambda o: o["overlap"] or 0, default=None)
    if best and best["overlap"]:
        best["best"] = True
    return out


def sheet_title(s) -> str:
    """Листнинг ўқиладиган номи: «LRV», «Лист5» ўрнига қисм номи ёки файл номи."""
    return readable(s.get("part")) or file_title(s["file_name"])


def _cands_js(batch):
    """Модал учун: ҳар бир жуфтликнинг номзод ресурслари (ўз файлидагилари биринчи, кейин мослик бўйича)."""
    sheets = {s["key"]: s for s in batch.sheets}
    _loc_tag, res_tag, resources = _batch_tags(batch)
    return [[{"k": o["key"], "ov": o["overlap"], "same": o["same_file"]} for o in _pair_options(p, resources, res_tag, sheets)]
            for p in batch.pairs]


def _batch_tree(batch):
    """Стройка → Объект → жуфтликлар (кўрсатиш учун)."""
    sheets = {s["key"]: s for s in batch.sheets}
    loc_tag, res_tag, resources = _batch_tags(batch)
    tree = {}
    for n, p in enumerate(batch.pairs):
        loc = sheets[p["local"]]
        res = sheets.get(p["res"])
        st = tree.setdefault(loc.get("stroyka") or "—", {})
        st.setdefault(loc.get("obj") or "—", []).append(dict(
            p, n=n, loc=loc, res_sheet=res, tag=loc_tag[p["local"]], res_tag=res_tag.get(p["res"], ""),
            title=readable(p.get("label")) or sheet_title(loc),
            same_file=bool(res) and res["file"] == loc["file"],
            choices=_pair_options(p, resources, res_tag, sheets)))
    return [{"stroyka": s, "objects": [{"obj": o, "pairs": ps} for o, ps in objs.items()]} for s, objs in tree.items()]


PREVIEW_ROWS = 80


def batch_sheet(request, batch_id):
    """Объект листи Excel кўринишида (бошидан ``n`` қатор): ``k`` — лист калити «файл:лист»."""
    batch = _get_work(request, Batch, id=batch_id)
    key = request.GET.get("k", "")
    info = batch.sheet(key)
    if info is None:
        raise Http404(_("Лист топилмади"))
    f = batch.files[info["file"]]
    path = batch.abs(f["path"])
    if not f.get("path") or not path.is_file():
        raise Http404(_("Файл ҳали очилмаган"))
    try:
        n = max(20, min(int(request.GET.get("n") or PREVIEW_ROWS), xlview.MAX_ROWS))
    except ValueError:
        n = PREVIEW_ROWS
    try:
        data = xlview.cached(batch.dir / "preview", f"{key}|{n}", path,
                             lambda: xlview.render(path, info["sheet"], max_rows=n))
    except Exception as e:
        return JsonResponse({"error": f"{type(e).__name__}: {e}"}, status=500)
    return JsonResponse({**data, "file": f["name"], "role": info["role"], "limit": n})


def batch_pair_preview(request, batch_id):
    """Жуфтлик картаси учун қисқа намуна: ``k`` — локал листи, ``r`` — RES листи ёки ``BASE_RES`` (ресурс базаси)."""
    from resbase.services import period_label, price_map

    from . import pair_preview
    batch = _get_work(request, Batch, id=batch_id)
    k, r = request.GET.get("k", ""), request.GET.get("r", "")
    loc = batch.sheet(k)
    if loc is None or loc["role"] != "local":
        raise Http404(_("Лист топилмади"))
    base = None
    if r == BASE_RES:
        period = base_period_of(batch.owner_id)
        base, r = price_map(period), ""
        tag = f"{period_label(period)}|{len(base)}"
    else:
        res = batch.sheet(r) if r else None
        if r and (res is None or res["role"] != "resource"):
            raise Http404(_("Лист топилмади"))
        tag = ""
    try:
        return JsonResponse(pair_preview.cached(batch, k, r, base, tag))
    except Exception as e:
        return JsonResponse({"error": f"{type(e).__name__}: {e}"}, status=500)


def _sheets_js(batch):
    """Модал учун: ҳар бир лист (файл тартибида) — тури ва белгиси (Л1/Р2), файл ичида листдан листга ўтиш учун."""
    loc_tag, res_tag, _resources = _batch_tags(batch)
    return [{"k": s["key"], "file": s["file"], "file_name": s["file_name"], "sheet": s["sheet"], "role": s["role"],
             "title": sheet_title(s),
             "tag": loc_tag.get(s["key"]) or res_tag.get(s["key"], ""), "dup": bool(s.get("duplicate_of")),
             "kind": ui(KIND_LABELS.get(s.get("kind", ""), "")), "hidden": bool(s.get("hidden"))} for s in batch.sheets]


def manual_left(batch) -> int:
    """«Қўлда» усули: смета­чи ҳали ўзи белгиламаган листлар сони (нусхалар ҳисобланмайди)."""
    roles = batch.roles or {}
    return sum(1 for s in batch.sheets if not s.get("duplicate_of") and s["key"] not in roles)


def _skipped_files(batch) -> list:
    """Папка қисми: шу папкадаги олинмаган (керак эмас деб топилган) файллар — номи ва сабаби."""
    if not batch.project_id:
        return []
    from pathlib import PurePosixPath
    folder = batch.folder or ""
    out = []
    for e in batch.project.files or []:
        if not e.get("skip") or not is_shown(e["path"]):
            continue
        parent = str(PurePosixPath(e["path"]).parent)
        if ("" if parent == "." else parent) == folder:
            out.append({"name": PurePosixPath(e["path"]).name, "reason": ui(e["skip"])})
    return out


def _picker_ctx(batch, embed=False) -> dict:
    """«Файллар → жуфтлаш → усул → Бошлаш» блоки (юклаш саҳифаси ва объект саҳифаси учун бир хил):
    ҳар бир файлнинг ҳамма листлари тури билан, ҳар бир локал учун ресурс танлови."""
    auto = batch_auto(batch)
    if auto and has_pending(batch):  # «Қўлда»да юкланган, кейин «Автоматик»га ўтилди — энди таҳлил қилинади
        analyze_batch(batch, lazy=False)
        batch.save()
    sheets = batch.sheets
    by_key = {s["key"]: s for s in sheets}
    loc_tag, res_tag, resources = _batch_tags(batch)
    files = []
    for fi, f in enumerate(batch.files):
        rows = []
        for s in sheets:
            if s["file"] != fi:
                continue
            cv = _column_view(s, (batch.columns or {}).get(s["key"]))
            picked = s["key"] in (batch.roles or {})
            v = _sheet_verdict(s, cv, by_key, picked)
            sub = " · ".join(x for x in ((f'№ {s["number"]}' if s.get("number") else ""),
                                         readable(s.get("part") or s.get("obj") or "")) if x)
            rows.append({"key": s["key"], "sheet": s["sheet"], "role": s["role"], "dup": bool(s.get("duplicate_of")),
                         # «Қўлда»: тизим тахмини фақат маслаҳат — тугма смета­чи ўзи босгунча ёнмайди
                         "show": s["role"] if (auto or picked or s.get("duplicate_of")) else "none", "picked": picked,
                         "pending": bool(s.get("pending")),
                         "hidden": bool(s.get("hidden")), "tag": loc_tag.get(s["key"]) or res_tag.get(s["key"], ""),
                         "sub": sub, "verdict": v, "reason": ui(s.get("reason", "")),
                         "kind": ui(KIND_LABELS.get(s.get("kind", ""), ""))})
        files.append({"i": fi, "name": f["name"], "sheets": rows,
                      "locals": sum(1 for r in rows if r["role"] == "local" and not r["dup"]),
                      "resources": sum(1 for r in rows if r["role"] == "resource" and not r["dup"])})
    allow_base = base_only(batch.owner_id)
    pairs = []
    for n, p in enumerate(batch.pairs):
        loc = by_key.get(p["local"])
        if not loc:
            continue
        pairs.append({"n": n, "local": p["local"], "tag": loc_tag.get(p["local"], ""),
                      "title": readable(p.get("label")) or sheet_title(loc), "label": p.get("label", ""),
                      "sheet": loc["sheet"], "file_name": loc["file_name"], "rows": loc.get("rows", 0),
                      "res": p.get("res") or (BASE_RES if p.get("base") and allow_base else ""),
                      "include": bool(p.get("include")),
                      "options": _pair_options(p, resources, res_tag, by_key)})
    ready = sum(1 for p in batch.pairs if pair_ready(p))
    # битта жадвал: ҳар бир лист — бир қатор (тури + локал бўлса қайси ресурс билан). Ўтказилганлар — охирида йиғиқ
    pair_by = {p["local"]: p for p in pairs}
    rows, skipped, unclear, dropped = [], [], [], []
    for f in files:
        for r in f["sheets"]:
            pr = pair_by.get(r["key"]) if r["show"] == "local" else None
            r = {**r, "file_name": f["name"], "pair": pr, "title": pr["title"] if pr else r["sheet"],
                 "fi": f["i"], "undo": can_undo_file(batch, f["i"])}
            r["q"] = f'{r["title"]} {r["sheet"]} {f["name"]} {r["sub"]}'.lower()
            if r["show"] == "unknown" and r["picked"] and not r["dup"]:
                dropped.append(r)  # смета­чи ўзи «керак эмас» деган — йиғиқ рўйхатга яширмаймиз: адашса, шу ердан қайтаради
            elif r["show"] == "unknown" and not r["dup"] and r["verdict"]["tone"] == "ask":
                unclear.append(r)  # тизим тушунмаган — йиғиқ «керак эмас» ичига эмас, алоҳида кўринадиган гуруҳ
            else:
                (skipped if r["dup"] or r["show"] == "unknown" else rows).append(r)
    rank = {"none": 0, "local": 1, "resource": 2}
    rows.sort(key=lambda r: (rank.get(r["show"], 3), r["pair"]["n"] if r["pair"] else 0))
    count = {k: sum(1 for r in rows if r["show"] == k) for k in ("local", "resource", "none")}
    # ёнма-ён кўриниш: чапда локал, ўнгда унинг ресурси (ўз номи ва файли билан)
    by_row = {r["key"]: r for r in rows}
    used = {r["pair"]["res"] for r in rows if r["pair"] and r["pair"]["include"]}
    for r in rows:
        if r["pair"]:
            rs = by_key.get(r["pair"]["res"]) if r["pair"]["res"] != BASE_RES else None
            rr = by_row.get(rs["key"]) if rs else None
            r["res"] = {"key": rs["key"], "title": sheet_title(rs), "sheet": rs["sheet"], "file_name": rs["file_name"],
                        "tag": res_tag.get(rs["key"], ""), "show": rr["show"] if rr else rs["role"],
                        "fi": rs["file"], "undo": can_undo_file(batch, rs["file"]),
                        "same_file": rs["file"] == by_key[r["key"]]["file"]} if rs else None
    pair_rows = [r for r in rows if r["pair"]]
    # белгиланмаганлар («Қўлда»), жуфтсиз локал ва ҳеч қайси локалга танланмаган ресурслар — алоҳида
    loose = [r for r in rows if not r["pair"] and not (r["show"] == "resource" and r["key"] in used)]
    # юклаш саҳифаси учун: нима топилди (тизим тахмини — «Қўлда»да ҳам), RES йўқ бўлса «базадан олинг» маслаҳати
    found = {"files": len(files), "local": sum(f["locals"] for f in files), "res": sum(f["resources"] for f in files)}
    return {"batch": batch, "pk_files": files, "pk_pairs": pairs, "pk_ready": ready, "pk_found": found,
            "pk_rows": rows, "pk_skipped": skipped, "pk_unclear": unclear, "pk_dropped": dropped,
            "pk_pending": sum(1 for s in sheets if s.get("pending")),
            "pk_undo": (pick_undo_list(batch)[-1:] or [{}])[0].get("label", ""),
            "pk_back": reverse("project", args=[batch.project_id]) if embed and batch.project_id else "", "pk_count": count, "pk_skipped_files": _skipped_files(batch),
            "pk_pair_rows": pair_rows, "pk_loose": loose,
            "pk_unmarked": [r for r in loose if r["show"] == "none"],
            "pk_idle": [r for r in loose if r["show"] != "none"],
            # ҳаммаси ишлатилмаган ресурс бўлса — йиғиқ (ҳеч нима қилиш шарт эмас), жуфтсиз локал бўлса — очиқ
            "pk_idle_res": all(r["show"] == "resource" for r in loose if r["show"] != "none"),
            "pk_resources": len(resources), "pk_base": allow_base, "base_res": BASE_RES,
            "pk_unpriced": unpriced_res(batch), "sheets_js": _sheets_js(batch),
            "nf_auto": auto, "pct_form": _pct_form(batch.owner_id), "pk_left": 0 if auto else manual_left(batch),
            "pk_again": batch.jobs.exists(), "pk_embed": embed, "pk_roles": list(ROLE_LABELS.items()),
            "sheets_id": f"pk-sheets-{batch.id}"}


@self_frame  # Муҳандис AI'дан модалда очилади
def batch_detail(request, batch_id):
    batch = _get_work(request, Batch, id=batch_id)
    if not batch.jobs.exists() and sync_source(batch):  # нарх манбаи юклангандан кейин алмашган
        batch.save(update_fields=["pairs"])
    if request.GET.get("partial") == "picker":
        return render(request, "jobs/_picker.html", _picker_ctx(batch, embed=request.GET.get("embed") == "1"))
    sheets = batch.sheets
    used_res = {p["res"] for p in batch.pairs if p.get("res")}
    jobs = list(batch.jobs.order_by("batch_order"))
    by_key = {s["key"]: s for s in sheets}
    # ишлатилмаган ресурсни бириктириш учун: ҳар бир локал (белгиси, номи, файли)
    loc_titles = [{"n": n, "tag": _("Л{0}").format(n + 1), "file": by_key[p["local"]]["file"], "has_res": bool(p.get("res")),
                   "title": readable(p.get("label")) or sheet_title(by_key[p["local"]])} for n, p in enumerate(batch.pairs)]
    ctx = {
        "batch": batch,
        "crumbs": crumbs_for(batch=batch),
        "tree": _batch_tree(batch),
        "resources": [s for s in sheets if s["role"] == "resource" and not s.get("duplicate_of")],
        # «ресурс базасидан» режимида RES листлари атайлаб ишлатилмайди — «ишлатилмаган» деб кўрсатилмайди
        "unused": [] if base_only(batch.owner_id) else
                  [dict(s, title=sheet_title(s), same_files=[t for t in loc_titles if t["file"] == s["file"]])
                   for s in sheets if s["role"] == "resource" and not s.get("duplicate_of") and s["key"] not in used_res],
        "base_ignored": [s for s in sheets if s["role"] == "resource" and not s.get("duplicate_of")]
                        if base_only(batch.owner_id) else [],
        "locals": loc_titles,
        "duplicates": [s for s in sheets if s.get("duplicate_of")],
        "unknown": [s for s in sheets if s["role"] == "unknown"],
        "unknown_groups": _by_kind(s for s in sheets if s["role"] == "unknown"),
        "sheets_by_file": [(i, f, [s for s in sheets if s["file"] == i]) for i, f in enumerate(batch.files)],
        "sheet_groups": _sheet_groups(batch),
        "row_hints": ROW_HINTS,
        "role_counts": {r: sum(1 for s in sheets if s["role"] == r and not s.get("duplicate_of")) for r in ROLE_LABELS},
        "kind_labels": {k: _(v) for k, v in KIND_LABELS.items()},
        "sheets_js": _sheets_js(batch),
        "role_labels": ROLE_LABELS.items(),
        "ready": sum(1 for p in batch.pairs if pair_ready(p)),
        **_base_ctx(base_period_of(batch.owner_id)), "base_res": BASE_RES,
        **({} if base_only(batch.owner_id) else {"base_label": ""}),  # «Ресурс базаси» варианти — фақат «фақат база» режимида
        "jobs": jobs,
        **_picker_ctx(batch),
        "grand_total": sum(j.result.get("totals", {}).get("s_nds") or 0 for j in jobs
                           if isinstance(j.result.get("totals", {}).get("s_nds"), (int, float))),
        "not_priced_total": sum(j.result.get("stats", {}).get("NOT_PRICED", 0) for j in jobs),
        # қатор ҳисоби: жами ва ишлов берилгани (тўлов шунга қараб — jobs/usage.py)
        "rows_total": sum(j.rows or 0 for j in jobs), "rows_done": sum(j.rows_done or 0 for j in jobs),
        # натижалар: аввал тўғирлаш кераклари (нархланмаган қатор ёки хато), кейин тайёрлари
        "jobs_fix": [j for j in jobs if j.status != "done" or j.result.get("stats", {}).get("NOT_PRICED")],
        "jobs_ok": [j for j in jobs if j.status == "done" and not j.result.get("stats", {}).get("NOT_PRICED")],
        # танланган RES'да нарх йўқ — нархлашдан олдин огоҳлантириш
        "unpriced": [readable(p.get("label")) or p["local"] for p in batch.pairs
                     if p.get("include") and p.get("res") in unpriced_res(batch)],
        # нархсиз RES файллари — шу ердан юклаб олиб, тузатилганини қайта юклаш учун
        "unpriced_files": [{"i": i, "name": batch.files[i]["name"]} for i in sorted(
            {by_key[p["res"]]["file"] for p in batch.pairs
             if p.get("include") and p.get("res") in unpriced_res(batch) and p["res"] in by_key})],
    }
    return render(request, "jobs/batch.html", ctx)


@require_POST
def batch_pick(request, batch_id):
    """Танлов дарҳол сақланади (тугма йўқ): ``role`` — листнинг тури (Локал / Ресурс / Ўтказиш), кейин қайта
    жуфтланади; ``pair`` — локал учун қайси ресурс ва нархлансинми. Смета­чи танлови кейин ҳам эслаб қолинади."""
    batch = _get_work(request, Batch, id=batch_id)
    if batch.owner_id != request.user.pk:
        return JsonResponse({"ok": False, "error": _("Бу иш сизники эмас — ўзгартириб бўлмайди")}, status=403)
    if batch.project_id and batch.stage in (Batch.Stage.QUEUED, Batch.Stage.CONVERTING, Batch.Stage.PRICING):
        return JsonResponse({"ok": False, "error": _("Бу қисм ҳозир ишланяпти — тугагач ўзгартиринг")}, status=409)
    what = request.POST.get("what")
    remembered = 0
    if what in ("role", "auto", "undo"):
        if what == "role":
            # битта ёки бир нечта лист бирданига; ``role`` бўш — белгини олиб ташлаш (тизим таклифига қайтади)
            keys = [k for k in dict.fromkeys(request.POST.getlist("key")) if k]
            role = request.POST.get("role", "")
            if not keys or (role and role not in ROLE_LABELS) or any(batch.sheet(k) is None for k in keys):
                return JsonResponse({"ok": False, "error": _("нотўғри лист")}, status=400)
            roles = dict(batch.roles or {})
            if all((roles.get(k) or "") == role for k in keys):
                return JsonResponse({"ok": False, "error": _("Ўзгариш йўқ")}, status=400)
            push_pick_undo(batch, _("{0} та лист — {1}").format(len(keys), ROLE_LABELS.get(role, _("белги олинди"))) if len(keys) > 1
                           else f'«{batch.sheet(keys[0])["sheet"]}» — {ROLE_LABELS.get(role, _("белги олинди"))}')
            for k in keys:
                if role:
                    roles[k] = role
                else:
                    roles.pop(k, None)
            analyze_batch(batch, roles)
            if role and len(keys) == 1:  # оммавий белгилаш эслаб қолинмайди — бошқа сметаларга таъсир қилмасин
                remembered = remember_sheets(batch, keys)
        elif what == "auto":
            # «Автоматик ажратиш»: тизим белгиланмаган листларни ўзи ажратади (смета­чи танлаганига тегмайди)
            push_pick_undo(batch, _("автоматик ажратиш"))
            analyze_batch(batch, lazy=False, adopt=True)
        else:
            last = pop_pick_undo(batch)
            if last is None:
                return JsonResponse({"ok": False, "error": _("Қайтариладиган ўзгариш йўқ")}, status=400)
            analyze_batch(batch, dict(last.get("roles") or {}), dict(last["columns"] if "columns" in last else batch.columns or {}))
        if not batch.jobs.exists():
            batch.status = Batch.Status.REVIEW
        batch.save()
        if batch.project_id and not batch.jobs.exists():
            batch.stage, batch.message = ready_stage(batch)
            batch.save(update_fields=["stage", "message"])
            settle(batch.project)
    elif what == "pair":
        try:
            n = int(request.POST.get("n", ""))
        except ValueError:
            n = -1
        if not 0 <= n < len(batch.pairs):
            return JsonResponse({"ok": False, "error": _("нотўғри жуфтлик")}, status=400)
        d = {"include": request.POST.get("include") == "1", "picked": True}
        if "res" in request.POST:
            d["res"] = request.POST["res"]
        if request.POST.get("label", "").strip():
            d["label"] = request.POST["label"]
        apply_decisions(batch, {n: d})
        batch.save(update_fields=["pairs"])
        if batch.project_id and not batch.jobs.exists():  # папка қисми: ҳолати (тайёр / текширинг) янгиланади
            batch.stage, batch.message = ready_stage(batch)
            batch.save(update_fields=["stage", "message"])
            settle(batch.project)
    else:
        return JsonResponse({"ok": False, "error": _("номаълум амал")}, status=400)
    state = PART_STATES.get(batch.stage) if batch.project_id else None
    return JsonResponse({"ok": True, "ready": sum(1 for p in batch.pairs if pair_ready(p)),
                         "remembered": MEMO_SAVED if what == "role" and remembered else "",
                         "stage": batch.stage, "state": state[0] if state else "", "tone": state[1] if state else "",
                         "left": 0 if batch_auto(batch) else manual_left(batch),
                         "undo": (pick_undo_list(batch)[-1:] or [{}])[0].get("label", "")})


_STEP_RE = re.compile(r"^(\d+)/(\d+)\s*(.*)$")


def batch_progress(request, batch_id):
    """Нархлаш жараёни (Бошлаш босилгандан кейинги аниқ прогресс): «2/5 смета нархланяпти: …»."""
    batch = _get_work(request, Batch, id=batch_id)
    from .services import parse_step_tail
    m = _STEP_RE.match(batch.step or "")
    tail = parse_step_tail(m.group(3) if m else "")
    # «phase» / «rows_done» / «rows» — шу смета ичида қаерда (нечта қатор ўтди, нечтаси қолди)
    return JsonResponse({"status": batch.status, "at": int(m.group(1)) if m else 0, "total": int(m.group(2)) if m else 0,
                         "text": tail["text"], "phase": tail["phase"], "rows_done": tail["done"], "rows": tail["total"],
                         "done": batch.jobs.filter(status=Job.Status.DONE).count(), **_pricing_state(batch)})


def _pricing_state(batch) -> dict:
    """Фондаги нархлаш (``jobs.pricing``): навбатдами, олдида нечта, тугадими, хатоси, натижа манзили."""
    from . import pricing
    if batch.project_id:
        return {}
    if batch.pricing is not None:
        return {"queued": True, "finished": False, "ahead": pricing.ahead(batch) if not batch.worker else 0}
    if batch.price_error:
        return {"queued": False, "finished": True, "error": batch.price_error}
    return {"queued": False, "finished": batch.status == Batch.Status.DONE,
            "url": pricing.fresh_url(batch) if batch.status == Batch.Status.DONE else ""}


@require_POST
def batch_replan(request, batch_id):
    batch = _get_work(request, Batch, id=batch_id)
    roles, columns = {}, {}
    for i, s in enumerate(batch.sheets):
        role = request.POST.get(f"role_{i}")
        if role in ROLE_LABELS and role != s["role"]:
            roles[s["key"]] = role
        elif s["key"] in (batch.roles or {}) and role == s["role"]:
            roles[s["key"]] = role  # аввал қўлда белгиланган — сақланади
        cols = _parse_columns(request.POST, i)
        if cols:
            columns[s["key"]] = cols
    if batch.project_id and any(not f.get("path") for f in batch.files):
        from .folders import convert_files
        try:
            convert_files(batch, only_missing=True)  # аввал очилмай қолган файллар (таҳлил узилган бўлса)
        except Exception as e:  # noqa: BLE001 — файл барибир очилмаса: қолганлари билан давом, сабаби саҳифада
            messages.error(request, _("Баъзи файллар очилмади: {0}").format(e))
    before = (dict(batch.roles or {}), dict(batch.columns or {}))
    analyze_batch(batch, roles, columns)
    # шу сафар ўзгартирилган листлар — эслаб қолинади (шундай тузилмали лист кейин келса, ўзи қўлланади)
    changed = [k for k in set(roles) | set(columns)
               if roles.get(k) != before[0].get(k) or columns.get(k) != before[1].get(k)]
    if remember_sheets(batch, changed):
        messages.success(request, MEMO_SAVED)
    batch.status = Batch.Status.REVIEW
    batch.save()
    if batch.project_id and not batch.jobs.exists():
        batch.stage, batch.message = ready_stage(batch)
        batch.save(update_fields=["stage", "message"])
        settle(batch.project)
    return redirect("batch", batch_id=batch.id)


# Белгилаш саҳифаси (офёртадагидек): қайси лист тури учун қайси устунлар сўралади — тартиби шу
MARK_COLS = {
    "local": [("name", True), ("unit", True), ("qty_unit", False), ("qty_total", True)],
    "resource": [("name", True), ("unit", True), ("price", True)],
}
MARK_ROWS = 300  # саҳифа аввал шунча қатор кўрсатади; «Яна» — кўпроқ


def _mark_state(s, manual) -> dict:
    """Белгилаш саҳифаси бошланғич ҳолати: смета­чи аввал кўрсатгани, бўлмаса тизим топгани (ҳарф билан)."""
    found = dict(s.get("columns") or {})
    found.update(manual or {})
    letter = lambda c: get_column_letter(int(c)) if c else ""
    return {"role": s["role"] if s["role"] in ("local", "resource") else "",
            "cols": {k: letter(found.get(k)) for k, *_r in COLUMN_ROLES},
            "start": found.get("start") or None, "end": (manual or {}).get("end") or None,
            "auto_end": found.get("end") or None}


@require_http_methods(["GET", "HEAD", "POST"])
def batch_mark(request, batch_id):
    """Лист тизимга тушунарсиз (ёки нотўғри ўқилган): смета­чи файлнинг ўзида босиб кўрсатади — лист тури,
    биринчи қатор, устунлар, керак бўлса охирги қатор. Сақлангач қайта жуфтланади ва тузилмаси эслаб қолинади."""
    batch = _get_work(request, Batch, id=batch_id)
    key = request.POST.get("key") or request.GET.get("k", "")
    s = batch.sheet(key)
    if s is None:
        raise Http404(_("Лист топилмади"))
    if request.method == "POST":
        if batch.owner_id != request.user.pk:
            messages.error(request, _("Бу иш сизники эмас — ўзгартириб бўлмайди"))
            return redirect("batch", batch_id=batch.id)
        if batch.project_id and batch.stage in (Batch.Stage.QUEUED, Batch.Stage.CONVERTING, Batch.Stage.PRICING):
            messages.error(request, _("Бу қисм ҳозир ишланяпти — тугагач ўзгартиринг"))
            return redirect("batch", batch_id=batch.id)
        role = request.POST.get("role", "")
        if role not in ROLE_LABELS:
            messages.error(request, _("Лист турини танланг"))
            return redirect(_mark_url(batch, key, _safe_next(request)))
        cols = {}
        for k, need in MARK_COLS.get(role, []):
            v = (request.POST.get(k) or "").strip().upper()
            try:
                if v:
                    cols[k] = column_index_from_string(v)
            except ValueError:
                pass
        for k in ("start", "end"):
            v = (request.POST.get(k) or "").strip()
            if v.isdigit() and int(v) > 0:
                cols[k] = int(v)
        if cols.get("end") and cols.get("start") and cols["end"] < cols["start"]:
            cols.pop("end")
        missing = [dict(COLUMN_ROLES_BY_KEY)[k] for k, need in MARK_COLS.get(role, []) if need and not cols.get(k)]
        if role != "unknown" and (missing or not cols.get("start")):
            messages.error(request, _("Кўрсатилмади: ") + ", ".join(str(m) for m in missing + ([] if cols.get("start") else [_("биринчи қатор")])))
            return redirect(_mark_url(batch, key, _safe_next(request)))
        roles, columns = dict(batch.roles or {}), dict(batch.columns or {})
        push_pick_undo(batch, f'«{s["sheet"]}» — {ROLE_LABELS.get(role, role)}')
        roles[key] = role
        if role == "unknown":
            columns.pop(key, None)
        else:
            columns[key] = cols
        analyze_batch(batch, roles, columns)
        remembered = remember_sheets(batch, [key])
        batch.status = Batch.Status.REVIEW
        batch.save()
        if batch.project_id and not batch.jobs.exists():
            batch.stage, batch.message = ready_stage(batch)
            batch.save(update_fields=["stage", "message"])
            settle(batch.project)
        done = batch.sheet(key) or s
        text = _("«{0}» листи сиз кўрсатгандек ўқилди").format(s["sheet"]) + (
            _(" — {0} та қатор.").format(done.get("rows") or 0) if role != "unknown" else _(" — ўтказилади."))
        messages.success(request, text + (" " + MEMO_SAVED if remembered else ""))
        return redirect(_safe_next(request) or reverse("batch", args=[batch.id]))
    manual = (batch.columns or {}).get(key)
    f = batch.files[s["file"]]
    return render(request, "jobs/mark.html", {
        "batch": batch, "s": s, "key": key, "file_name": f["name"], "crumbs": crumbs_for(batch=batch),
        "state": _mark_state(s, manual), "manual": bool(manual) or key in (batch.roles or {}),
        "roles_js": [{"key": k, "label": label, "hint": hint} for k, label, _r, hint in COLUMN_ROLES],
        "mark_cols": MARK_COLS, "row_hints": ROW_HINTS, "limit": MARK_ROWS,
        "verdict": _sheet_verdict(s, _column_view(s, manual), {x["key"]: x for x in batch.sheets}, key in (batch.roles or {})),
        "next": _safe_next(request),
        "batch_url": reverse("batch", args=[batch.id]),
    })


def _mark_url(batch, key, nxt="") -> str:
    from urllib.parse import urlencode
    return f'{reverse("batch_mark", args=[batch.id])}?' + urlencode({"k": key, **({"next": nxt} if nxt else {})})


def _safe_next(request) -> str:
    """Белгилашдан кейин қайтиш манзили (папка саҳифаси ва ҳ.к.) — фақат шу сайт ичида."""
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    return nxt if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()) else ""


COLUMN_ROLES_BY_KEY = [(k, label) for k, label, *_r in COLUMN_ROLES]


MEMO_SAVED = (_l("Созлашингиз эслаб қолинди: шундай тузилишдаги лист кейин келса, тизим уни ўзи шундай ўқийди — "
              "қайта кўрсатишингиз шарт эмас."))


@require_POST
def batch_forget(request, batch_id):
    """Листга қўлланган «аввалги созлама» нотўғри — унутилади, лист қайта автомат таҳлил қилинади."""
    batch = _get_work(request, Batch, id=batch_id)
    if batch.owner_id != request.user.pk:
        return redirect("batch", batch_id=batch.id)
    if batch.project_id and batch.stage in (Batch.Stage.QUEUED, Batch.Stage.CONVERTING, Batch.Stage.PRICING):
        messages.error(request, _("Бу қисм ҳозир ишланяпти — тугагач ўзгартиринг"))
        return redirect("batch", batch_id=batch.id)
    if forget_sheet(batch, request.POST.get("key", "")):
        analyze_batch(batch, fresh=True)  # эслатма ўчди — кешдаги (эслатма қўлланган) таҳлил ҳам эскирди
        batch.save()
        if batch.project_id and not batch.jobs.exists():
            batch.stage, batch.message = ready_stage(batch)
            batch.save(update_fields=["stage", "message"])
            settle(batch.project)
        messages.success(request, _("Аввалги созлама унутилди — лист автомат ўқилди. Керак бўлса, қайта кўрсатинг."))
    return redirect("batch", batch_id=batch.id)


def batch_file(request, batch_id, i):
    """Объектдаги ``i``-файлнинг асл нусхасини юклаб олиш (тузатиб, қайта юклаш учун)."""
    batch = _get_work(request, Batch, id=batch_id)
    if not 0 <= i < len(batch.files):
        raise Http404(_("Файл топилмади"))
    path = batch_original(batch, i)
    if path is None:
        raise Http404(_("Файл ҳали очилмаган"))
    name = batch.files[i].get("name") or path.name
    if Path(name).suffix.lower() != path.suffix.lower():
        name = Path(name).stem + path.suffix
    _audit_download(request, batch, "object", name, what="асл файл")  # i18n: ok
    return FileResponse(open(path, "rb"), as_attachment=True, filename=name)


@require_POST
def batch_file_replace(request, batch_id, i):
    """Битта файлни (локал ёки RES) тузатилганига алмаштириш — объектнинг қолгани ўзгармайди."""
    batch = _get_work(request, Batch, id=batch_id)
    f = request.FILES.get("file")
    try:
        if not f:
            raise UploadError(_("Файлни танланг"))
        if batch.project_id and batch.stage in (Batch.Stage.QUEUED, Batch.Stage.CONVERTING, Batch.Stage.PRICING):
            raise UploadError(_("Бу қисм ҳозир ишланяпти — тугагач алмаштиринг"))
        old = batch.files[i]["name"] if 0 <= i < len(batch.files) else ""
        replace_batch_file(batch, i, f)
        audit(request, Event.Kind.UPLOAD, work=batch, work_kind="object", detail=f"файл алмаштирилди: {old} → {f.name}")  # i18n: ok
        msg = _("«{0}» юкланди ва листлари қайта ўқилди.").format(f.name) + _after_swap(batch, i)
        messages.success(request, msg)
    except UploadError as e:
        messages.error(request, str(e))
        return _swap_reply(request, batch, error=str(e))
    return _swap_reply(request, batch, msg=msg)


@require_POST
def batch_file_add(request, batch_id):
    """Папка қисмига етишмаган файлни (RES) қўшиш — бутун папкани қайта юкламасдан."""
    batch = _get_work(request, Batch, id=batch_id, project__isnull=False)
    f = request.FILES.get("file")
    try:
        if not f:
            raise UploadError(_("Файлни танланг"))
        if batch.stage in (Batch.Stage.QUEUED, Batch.Stage.CONVERTING, Batch.Stage.PRICING):
            raise UploadError(_("Бу қисм ҳозир ишланяпти — тугагач алмаштиринг"))
        if batch.jobs.exists():
            raise UploadError(_("Бу смета нархланган — файлни алмаштириш учун «Папка тузилиши»дан фойдаланинг"))
        check_quota(request.user)
        found = add_part_file(batch, f)
        _after_swap(batch, len(batch.files) - 1)
        audit(request, Event.Kind.UPLOAD, work=batch, work_kind="object", detail=f"файл қўшилди: {f.name}")  # i18n: ok
        msg = (_("«{0}» қўшилди.") if found else
               _("«{0}» қўшилди, лекин ичида нархлар листи топилмади — сметани очиб, листларни белгиланг.")).format(f.name)
        (messages.success if found else messages.warning)(request, msg)
    except UploadError as e:
        messages.error(request, str(e))
        return _swap_reply(request, batch, error=str(e))
    return _swap_reply(request, batch, msg=msg)


@require_POST
def batch_file_undo(request, batch_id, i):
    """Битта файлнинг охирги алмаштиришини бекор қилиш — олдинги нусха қайтади, боғлиқ сметалар қайта ҳисобланади."""
    batch = _get_work(request, Batch, id=batch_id)
    try:
        if batch.project_id and batch.stage in (Batch.Stage.QUEUED, Batch.Stage.CONVERTING, Batch.Stage.PRICING):
            raise UploadError(_("Бу қисм ҳозир ишланяпти — тугагач қайтаринг"))
        cur = batch.files[i]["name"] if 0 <= i < len(batch.files) else ""
        name = undo_batch_file(batch, i)
        audit(request, Event.Kind.UPLOAD, work=batch, work_kind="object", detail=f"файл қайтарилди: {cur} → {name}")  # i18n: ok
        msg = _("«{0}» — олдинги нусха қайтарилди.").format(name) + _after_swap(batch, i)
        messages.success(request, msg)
    except UploadError as e:
        messages.error(request, str(e))
        return _swap_reply(request, batch, error=str(e))
    return _swap_reply(request, batch, msg=msg)


def _swap_reply(request, batch, msg="", error=""):
    """Файл алмаштириш / қайтариш жавоби. Саҳифа ичидан (fileops.js, фонда) — JSON: саҳифа ўзи янгиланади,
    хабар (messages) янгиланган қисмда чиқади. Оддий форма — олдингидек йўналтириш."""
    if request.headers.get("X-Requested-With") == "fetch":
        return JsonResponse({"ok": not error, "message": msg, "error": error}, status=400 if error else 200)
    return _back(request, reverse("batch", args=[batch.id]) + "#structure")


def _after_swap(batch, i) -> str:
    """Файл алмашгач/қайтгач: нархланмаган қисм — «тайёр» ҳолатига; нархланган — фақат шу файлга боғлиқ
    сметалар қайта ҳисобланади (бутун папка эмас). Хабарга қўшимча матн."""
    if not batch.jobs.exists():
        if batch.project_id:
            batch.stage, batch.message = ready_stage(batch)
            batch.save(update_fields=["stage", "message"])
            settle(batch.project)
        return ""
    done, missing = refresh_file_jobs(batch, i)
    out = _(" {0} та смета шу файл билан қайта ҳисобланяпти (қўлда ўзгаришлар сақланди).").format(len(done)) if done else ""
    if missing:
        out += (_(" {0} та сметанинг листи янги файлда йўқ — уларни қисмни очиб, жуфтликни тўғирлаб қайта нархланг.").format(len(missing)))
    return out


def _back(request, fallback: str):
    """``next`` — шу сайт ичидаги манзил бўлса ўша ерга (папка саҳифасидан босилган амаллар), акс ҳолда ``fallback``."""
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(nxt)
    return redirect(fallback)


@require_POST
def batch_confirm(request, batch_id):
    batch = _get_work(request, Batch, id=batch_id)
    if any(k.startswith("pct_") for k in request.POST):  # «Бошлаш» ойнасида тўғриланган фоизлар — шу нархлашдан
        saved = remembered_percents(batch.owner_id)
        data = {f"pct_{k}": (request.POST.get(f"pct_{k}", "").strip() or "0") for k in DEFAULT_PERCENTS
                if f"pct_{k}" in request.POST}
        remember_percents(batch.owner_id, {**saved, **parse_percents(data, saved)})
    decisions = {}
    for n in range(len(batch.pairs)):
        decisions[n] = {
            "include": request.POST.get(f"include_{n}") == "1",
            "res": request.POST.get(f"res_{n}", ""),
            "label": request.POST.get(f"label_{n}", ""),
        }
    xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    left = 0 if batch_auto(batch) else manual_left(batch)
    if left:  # «Қўлда»: ҳамма листни смета­чи ўзи белгилаши керак
        msg = _("«Қўлда» усули: яна {0} та листнинг турини белгиланг (Локал / Ресурс / Ўтказиш).").format(left)
        if xhr:
            return JsonResponse({"ok": False, "error": msg}, status=400)
        messages.error(request, msg)
        return redirect("batch", batch_id=batch.id)
    if batch.project_id:
        queue_part(batch, decisions)  # папка қисми: фонда нархланади, жараён папка саҳифасида жонли
        url = reverse("project", args=[batch.project_id])
    else:
        # нархлаш — фонда (``jobs.pricing``): сўров дарҳол қайтади, сайт қотмайди; саҳифа ``batch_progress`` ни
        # сўраб туради ва тугагач натижага ўтади
        from . import pricing
        if pricing.queue(batch, decisions):
            pricing.start(batch.id)
        batch.refresh_from_db()
        if batch.pricing is None and not batch.price_error:  # синовда/тез тугади — тўғри натижага
            url = pricing.fresh_url(batch)
            if xhr:
                return JsonResponse({"ok": True, "url": url})
            return redirect(url)
        if batch.price_error:
            if xhr:
                return JsonResponse({"ok": False, "error": batch.price_error}, status=500)
            messages.error(request, batch.price_error)
            return redirect("batch", batch_id=batch.id)
        if xhr:
            return JsonResponse({"ok": True, "queued": True, "url": reverse("batch", args=[batch.id])})
        return redirect("batch", batch_id=batch.id)
    if xhr:
        return JsonResponse({"ok": True, "url": url})
    return redirect(url)


def batch_download(request, batch_id):
    batch = _get_work(request, Batch, id=batch_id)
    stop = gate.check(request, gate.items_for(batch), reverse("batch", args=[batch.id]))  # пулли режим
    if stop:
        return stop
    try:
        path = build_combined(batch)
    except UploadError as e:
        raise Http404(str(e))
    _audit_download(request, batch, "object", path.name)
    return FileResponse(open(path, "rb"), as_attachment=True, filename=brandfile.name(path.name))


def _job_running(job) -> bool:
    """Биринчи нархлаш (объект / папка навбатида) шу дақиқаларда кетяптими; ишчи ўчиб қолган бўлса — йўқ."""
    from .pricing import STALE_AFTER
    beat = job.batch.heartbeat if job.batch_id else None
    return job.status == Job.Status.UPLOADED and bool(beat) and timezone.now() - beat < STALE_AFTER


@self_frame  # Муҳандис AI'дан модалда очилади
def job_detail(request, job_id):
    job = _get_work(request, Job, id=job_id)
    if job.recalc_pending:
        recalc.resume(Job.objects.filter(pk=job.pk))
    ctx = {"job": job, "job_running": _job_running(job), "crumbs": crumbs_for(job=job),
           "is_sample": bool(job.batch_id) and str(job.batch_id) == sample.batch_id(job.owner_id),
           "siblings": list(job.batch.jobs.order_by("batch_order")) if job.batch_id else [],
           # база танлови фақат RES'сиз (базадан нархланган) сметада — RES'лисида база ишлатилмайди
           **(_base_ctx(job.base_period) if not job.res_path else {"base_on": False})}
    if (job.status == Job.Status.DONE and job.mode == "smart" and not job.auto_cleared
            and job.recalc_seq <= job.recalc_done and job.owner_id == request.user.pk and job_auto(job)):
        # олдин нархланган смета: бўлим номлари (бирлиги ҳам, таклифи ҳам йўқ) бир марта ўзи тозаланади
        a = [r["row"] for r in _not_found_stage(job.result.get("rows", []))["group_a"]]
        job.auto_cleared = True
        if a:
            _apply(job, cleared=sorted(set(job.cleared or []) | set(a)))
        else:
            job.save(update_fields=["auto_cleared"])
    elif (job.status == Job.Status.DONE and job.mode == "smart" and job.recalc_seq <= job.recalc_done
          and job.owner_id == request.user.pk and job_auto(job)):
        # «Автоматик» усул: олдин қолиб кетган нарх таклифлари (масалан, бирлиги бошқа) — бир йўла қабул қилинади
        extra = open_suggestions(job)
        if extra:
            _apply(job, prices={**(job.prices or {}), **extra})
    if job.status == Job.Status.DONE:
        # пулли режимда очилмаган смета: нусхада қолган нарх ва жамилар сохта (асл ``job.result`` га тегилмайди)
        locked = lock.locked(request.user, job)
        res = lock.mask_result(job) if locked else job.result
        totals = res["totals"]
        mode = res.get("mode", "compat")
        labels = column_labels(job) if mode == "smart" else dict(CATEGORY_LABELS)
        res_groups = _res_groups(res, labels) if mode == "smart" else []
        # L/M таклифи белгиси (``lm_target``) жадвал чизилишидан олдин — «Танлаб» шу белги бўйича сузади
        lm_early = _lm_stage(res["rows"], res_groups, labels, _accepted_lm(job)) if mode == "smart" else None
        # жадвал нархланган сметанинг ўзидан (Excel кўриниши) очилади
        view, grid_view = _grid_view_of(job, request, res_groups)
        ctx.update(
            view=view,
            grid_view=grid_view,
            grid=_grid_part(_grid_items(res, mode, labels, grid_view, res_groups), 0, GRID_FIRST, mode, labels,
                            len(labels) + 6),
            # Excel кўриниши жадвал ҳали юкланмаган бўлса ҳам белгилай олсин
            grid_selectable=[r["row"] for r in res["rows"] if r.get("name")] if mode == "smart" else [],
            xl_file=XL_FILES.get(view),
            xl_files=[(v, label) for v, (_f, label) in XL_FILES.items() if v != "xl_res" or job.res_path],
            res_groups=res_groups,
            result_mode=mode,
            # «N та қатор нархланмади» — ён панелда ва сводкада бор, бу ерда такрорламаймиз
            warnings=[w for w in res.get("warnings", []) if "нархланмади" not in w and not w.startswith("Текширувдан")],  # i18n: ok
            checks=res.get("checks", []),
            check_groups=check_groups(res.get("checks", []), res["rows"]),
            columns=res.get("columns", {}),
            # smart: фақат бор нарсалар (0 бўлган карталар чалғитмасин); compat — эски дастур каби ҳаммаси
            stats=[(key, label, res["stats"].get(key, 0), color) for key, label, color in STAT_CARDS[mode]
                   if mode != "smart" or res["stats"].get(key, 0) or key in ("EXACT", "NOT_PRICED")],
            svodka=_svodka_rows(res, mode),
            grid_columns=list(labels.items()),
            grid_span=len(labels) + 6,
            extra_letters=[c for c in labels if c not in CATEGORY_LABELS],
            renamed=[c for c in CATEGORY_LABELS if (job.column_names or {}).get(c)],
            can_add_column=mode == "smart" and _next_column(labels) is not None,
            percents_changed=mode == "smart" and {**DEFAULT_PERCENTS, **(job.percents or {})} != DEFAULT_PERCENTS,
            pct_memory=_pct_memory(job) if mode == "smart" else None,
            s_nds=totals.get("s_nds"),
            has_errors=any(isinstance(v, str) for v in totals.values()),
            rows=res["rows"],
            problems=res["problems"],
            category_counts=[(c, label, sum(1 for r in res["rows"] if _is_resource(r) and r.get("category", "K") == c))
                             for c, label in labels.items()],
            category_choices=labels.items(),
            # L/M таклифлари 2-босқич карталарида; бу ерда қолганлари (масалан I/J/K)
            category_suggestions=[s for s in _category_suggestions(res["rows"]) if mode != "smart" or s["cat"] not in LM_COLUMNS],
            override_count=sum(1 for r in res["rows"] if r.get("override")),
            bez_nds=totals.get("bez_nds"),
            not_priced=res["stats"].get("NOT_PRICED", res["stats"].get("NON_NUMERIC", 0)),
            sugg_price_count=sum(1 for r in res["rows"] if r.get("suggested_price") is not None and not r.get("manual")),
            manual_count=sum(1 for r in res["rows"] if r.get("manual")),
            sugg_cat_count=sum(1 for r in res["rows"] if r.get("suggested_category")),
            nf=(_add_catalog_suggestions(res["rows"], job, request.user), _add_memo_suggestions(res["rows"], job.owner_id),
                _not_found_stage(res["rows"]))[2] if mode == "smart" else None,
            lm=lm_early,
        )
        ctx["lock"] = {**res["_lock"], "url": reverse("job_open", args=[job.id])} if locked else None
        ctx["job_auto"] = job_auto(job)  # L/M карталарида: ким ўтказгани аниқ ёзилади
        ctx["sugg_marks"] = _sugg_marks(res["rows"]) if mode == "smart" else []
        ctx["price_marks"] = _price_marks(res["rows"]) if mode == "smart" else []
        ctx["stages"] = _stages(job, ctx["nf"], ctx["lm"]) if mode == "smart" else []
        # саҳифа қайси босқичда очилади: биринчи тугамагани (compat — жадвал)
        # юклашдан кейин — содда натижа (``_job_natija.html``); батафсил саҳифа шунинг ўзида, бир босишда
        ctx["natija"] = mode == "smart" and request.GET.get("natija") == "1" and request.GET.get("embed") != "1"
        ctx["natija_zero"] = _zero_rows(job.result["rows"]) if ctx["natija"] else []
        ctx["natija_sugg"] = _accepted_rows(res["rows"]) if ctx["natija"] else []
        ctx["default_tab"] = next((st["n"] for st in ctx["stages"] if st["state"] == "current"), 3 if ctx["stages"] else 2)
        ctx["tender_tables_url"] = _tender_tables_url(job) if conf.get("tender_tables") else ""
        ctx["tender_tables_all"] = ctx["tender_tables_url"] != reverse("job_tender_tables", args=[job.id])
    return render(request, "jobs/job.html", ctx)


_SUGG_FROM = re.compile(r"«(.+?)»(?= *[(\d])")


def _accepted_rows(rows) -> list:
    """«Автоматик»да ўзи қабул қилинган нарх таклифлари: сметадаги ном ва нархи олинган ресурс номи (нархсиз —
    очилмаган сметада ҳам кўринади)."""
    out = []
    for r in rows:
        note = str(r.get("note") or "")
        if r.get("manual") and note.startswith("таклиф тасдиқланди"):  # i18n: ok
            m = _SUGG_FROM.search(note)
            out.append({"row": r["row"], "name": r.get("name") or "", "unit": r.get("unit") or "", "src": m.group(1) if m else ""})
    return out


def _zero_rows(rows) -> list:
    """RES'да топилган, лекин нархи 0 сўм ресурслар (машинист меҳнатидан ташқари): ресурс бўйича, қатори ва сони."""
    out = {}
    for r in rows:
        if r.get("status") == "EXACT" and r.get("kind") != "workers" and _as_price(r.get("g")) == 0:
            item = out.setdefault((norm_name(r.get("name")), norm_unit(r.get("unit"))),
                                  {"row": r["row"], "name": r.get("name") or "", "unit": r.get("unit") or "", "count": 0})
            item["count"] += 1
    return list(out.values())


def _tender_tables_url(job) -> str:
    """Тендер жадваллари тугмаси: смета ёлғиз бўлса — ўзиники; папка ёки объектда бошқа нархланган сметалар
    ҳам бўлса — умумийси (офёрта тартибида), чунки тендерга битта объект киритилади."""
    b = job.batch
    if b is None:
        return reverse("job_tender_tables", args=[job.id])
    if b.project_id:
        many = Job.objects.filter(batch__project_id=b.project_id, status=Job.Status.DONE).exclude(output_path="")[:2].count() > 1
        return reverse("project_tender_tables", args=[b.project_id]) if many else reverse("job_tender_tables", args=[job.id])
    many = b.jobs.filter(status=Job.Status.DONE).exclude(output_path="")[:2].count() > 1
    return reverse("batch_tender_tables", args=[b.id]) if many else reverse("job_tender_tables", args=[job.id])


GRID_FIRST = 300  # саҳифа билан бирга келадиган қаторлар (тез очилсин)
GRID_CHUNK = 2000  # кейинги бўлаклар (``job_grid``)


def _grid_items(res, mode, labels, grid_view, res_groups):
    """Жадвал қаторлари тартибда: ``("h", бўлим)`` — бўлим сарлавҳаси, ``("r", қатор, бўлим)``."""
    if grid_view == "res" and res_groups:
        out = []
        for g in res_groups:
            out.append(("h", g, None))
            out.extend(("r", r, g) for r in g["rows"])
        return out
    return [("r", r, None) for r in res["rows"]]


def _grid_part(items, start, size, mode, labels, grid_span) -> dict:
    """``items[start:start+size]`` нинг HTML'и; ``next`` — кейинги бўлак боши (охири бўлса None)."""
    from django.template.loader import get_template
    from django.utils.safestring import mark_safe
    from .templatetags.narx import _xl_row
    head, smart, cols = get_template("jobs/_grid_head.html"), mode == "smart", list(labels.items())
    html = []
    for kind, obj, group in items[start:start + size]:
        html.append(head.render({"group": obj, "grid_span": grid_span}) if kind == "h"
                    else _xl_row(obj, group, smart, cols))
    end = start + size
    return {"html": mark_safe("".join(html)), "next": end if end < len(items) else None,
            "total": sum(1 for x in items if x[0] == "r")}


def _grid_view_of(job, request, res_groups) -> tuple:
    view = request.GET.get("view") or ("xl_out" if job.output_path else "res" if res_groups else "local")
    if view not in XL_FILES and not res_groups:
        view = "local"
    return view, "local" if view == "local" or not res_groups else ("res" if view in XL_FILES else view)


def job_grid(request, job_id):
    """Жадвалнинг кейинги бўлаги (JSON ``{html, next, total}``): ``?view=…&from=N``."""
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE:
        return JsonResponse({"error": _("смета тайёр эмас")}, status=400)
    try:
        start = max(0, int(request.GET.get("from") or 0))
    except ValueError:
        return JsonResponse({"error": _("нотўғри сўров")}, status=400)
    res = lock.mask_result(job) if lock.locked(request.user, job) else job.result  # очилмаган — сохта нархлар
    mode = res.get("mode", "compat")
    labels = column_labels(job) if mode == "smart" else dict(CATEGORY_LABELS)
    res_groups = _res_groups(res, labels) if mode == "smart" else []
    if mode == "smart":  # «Танлаб»: кейинги бўлак қаторларида ҳам L/M таклифи белгиси бўлсин (``lm_target``)
        _lm_stage(res["rows"], res_groups, labels)
    _view, grid_view = _grid_view_of(job, request, res_groups)
    part = _grid_part(_grid_items(res, mode, labels, grid_view, res_groups), start, GRID_CHUNK, mode, labels,
                      len(labels) + 6)
    return JsonResponse({"html": str(part["html"]), "next": part["next"], "total": part["total"]})


def _sugg_marks(rows):
    """Устун таклифлари — Excel кўринишида белгилаш ва бирма-бир ўтиш учун: қатор, қаерга (L, M, …),
    ҳозир қаерда, сабаби. ``_lm_stage`` дан кейин чақирилади (``lm_target`` шу ерда қўйилади)."""
    out = []
    for r in rows:
        to = r.get("lm_target") or r.get("suggested_category")
        if to and to != r.get("category") and _is_resource(r):
            out.append({"row": r["row"], "to": to, "from": r.get("category") or "", "name": r.get("name") or "",
                        "why": ui(r.get("suggest_reason")) or (_("ресурс файлида шу бўлимда") if r.get("lm_target") else ""),
                        "h": r["h"] if isinstance(r.get("h"), (int, float)) and not isinstance(r["h"], bool) else None})
    return out


def _price_marks(rows):
    """Excel кўринишида G катагидан нарх ёзиш учун: нархланмаган (қизил) ва қўлда нархланган қаторлар —
    номи, бирлиги, миқдори, ресурсдаги энг яқин таклиф. ``_not_found_stage`` дан кейин (``near`` шу ерда тўлади)."""
    out = []
    for r in rows:
        unpriced = r.get("status") in UNPRICED_STATUSES and not r.get("cleared") and _has_unit(r)
        if not (unpriced or r.get("manual")):
            continue
        near = r.get("near") or {}
        out.append({"row": r["row"], "name": r.get("name") or "", "unit": r.get("unit") or "",
                    "qty": r.get("qty") if isinstance(r.get("qty"), (int, float, str)) else None,
                    "g": r.get("g") if isinstance(r.get("g"), (int, float, str)) else None,
                    "manual": bool(r.get("manual")), "sugg": r.get("suggested_price"),
                    "near": {"name": near.get("name"), "unit": near.get("unit"), "price": near.get("price"),
                             "score": near.get("score"), "same_unit": near.get("same_unit", True),
                             "catalog": bool(near.get("catalog")), "src": near.get("src") or ""} if near else None})
    return out


def _is_resource(row) -> bool:
    """Жадвалда танлаш/ўтказиш мумкин бўлган қатор: номи бор."""
    return bool(row.get("name"))


ZERO_STATUSES = ("WORK_HEADER", "MACHINIST")


def _next_column(labels):
    last = max(column_index_from_string(c) for c in labels)
    nxt = get_column_letter(last + 1)
    return nxt if column_index_from_string(nxt) <= column_index_from_string(LAST_EXTRA_COLUMN) else None


def _res_groups(res, labels=None):
    """Smart: қаторлар ресурс файлидаги бўлимлар тартибида («ТРУДОВЫЕ РЕСУРСЫ», «…МАШИНЫ…»,
    «МАТЕРИАЛЬНЫЕ…», «ОБОРУДОВАНИЕ»); бўлим ичида — ресурслар RES даги тартибда."""
    sections = res.get("res_sections") or []
    if not sections:
        return []
    labels = labels or CATEGORY_LABELS
    groups = [{"title": s["title"], "column": s["column"], "label": labels[s["column"]], "rows": []}
              for s in sections]
    missing = {"title": _("Ресурс файлида топилмаганлар"), "column": None, "label": "", "rows": [],
               "hint": _("аниқ мос ресурс йўқ — нархни қўлда киритинг")}
    other = {"title": _("RES бўлимидан ташқари"), "column": None, "label": "", "rows": [], "hint": ""}
    zero = {"title": _("Иш сарлавҳалари ва машинистлар"), "column": None, "label": "", "rows": [],
            "hint": _("суммага кирмайди (0)")}
    for r in res["rows"]:
        if not _is_resource(r):
            continue
        idx = r.get("res_section")
        if r.get("status") in ZERO_STATUSES:
            zero["rows"].append(r)
        elif idx is None:
            missing["rows"].append(r)
        elif idx < 0:
            other["rows"].append(r)
        else:
            groups[idx]["rows"].append(r)
    for g in groups:
        g["rows"].sort(key=lambda r: (r.get("res_row") or 0, r["row"]))
    out = []
    for i, g in enumerate(groups + [other, missing, zero]):
        if not g["rows"] and g["column"] is None:
            continue
        g["id"] = i
        g["count"] = len(g["rows"])
        g["sum"] = sum(r["h"] for r in g["rows"] if isinstance(r.get("h"), (int, float)) and not isinstance(r["h"], bool))
        # ресурс бўлими бошқа устунни кўрсатяпти: «M га ўтказамизми?»
        g["to_move"] = [r["row"] for r in g["rows"] if g["column"] and r.get("category") != g["column"]
                        and not r.get("override")]
        out.append(g)
    return out


def _category_suggestions(rows):
    groups = {}
    for r in rows:
        cat = r.get("suggested_category")
        if cat:
            g = groups.setdefault(cat, {"cat": cat, "label": CATEGORY_LABELS[cat], "count": 0, "reasons": []})
            g["count"] += 1
            if r["suggest_reason"] not in g["reasons"] and len(g["reasons"]) < 3:
                g["reasons"].append(ui(r["suggest_reason"]))
    return [groups[c] for c in CATEGORY_LABELS if c in groups]


@require_POST
def job_categories(request, job_id):
    """JSON: ``{"rows": [183, 281], "category": "M"}``; ``category: ""`` — asl holiga qaytarish."""
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE or job.mode != "smart":
        return JsonResponse({"ok": False, "error": _("Устунни фақат Smart режимдаги натижада ўзгартириш мумкин")}, status=400)
    try:
        data = json.loads(request.body or b"{}")
        rows = [int(r) for r in data["rows"]]
        category = data.get("category") or ""
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"ok": False, "error": _("нотўғри сўров")}, status=400)
    if category and category not in column_labels(job):
        return JsonResponse({"ok": False, "error": _("нотўғри устун: {0}").format(category)}, status=400)
    known = {r["row"]: r for r in job.result.get("rows", []) if _is_resource(r)}
    unknown = [r for r in rows if r not in known]
    if not rows or unknown:
        return JsonResponse({"ok": False, "error": _("бундай қатор йўқ: {0}").format(unknown[:5])}, status=400)

    from resbase.lm import accepted_rows
    categories, accepted = dict(job.categories or {}), accepted_rows(job)
    for r in rows:
        accepted.discard(r)
        if not category or category == known[r]["default_category"]:
            categories.pop(str(r), None)  # дастур аниқлагани билан бир хил — қўлда белги шарт эмас
        else:
            categories[str(r)] = category
            if category in ("L", "M") and known[r].get("suggested_category") == category:
                accepted.add(r)  # таклифни қабул қилди — ускуна базасига овоз эмас
    job.lm_accepted = sorted(accepted)
    patched = _apply(job, categories=categories)
    return JsonResponse({"ok": True, "queued": not patched, "patched": patched, "changed": len(rows),
                         "overrides": len(job.categories)})


def _apply(job, **settings) -> bool:
    """Смета­чи ўзгариши: натижа Excel'нинг ўзида ёзилади (бир-икки сония, ``fastpatch``); бўлмаса — тўлиқ қайта
    ҳисоб навбатга (фонда). True — ёзилди (навбатсиз)."""
    from .fastpatch import try_apply
    if try_apply(job, **settings):
        return True
    recalc.request(job, **settings)
    return False


def _as_price(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return parse_text_number(str(v)) if v is not None else None


@require_POST
def job_prices(request, job_id):
    """JSON: ``{"rows": [...], "action": "accept" | "set" | "clear", "price": "4 600 000"}``.
    ``prices: {"17": "26 800"}`` — ҳар қаторга ўз нархи (1-босқичда катакнинг ўзида ёзилади); ``live`` — жавобда янги
    жами ва қолган қаторлар сони (саҳифа қайта юкланмайди).
    accept — taklif narxini qabul qilish; set — bitta narxni hammasiga; clear — qo'lda narxni bekor qilish."""
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE or job.mode != "smart":
        return JsonResponse({"ok": False, "error": _("Нархни фақат Smart режимдаги натижада ўзгартириш мумкин")}, status=400)
    try:
        data = json.loads(request.body or b"{}")
        rows = [int(r) for r in data["rows"]]
        action = data["action"]
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"ok": False, "error": _("нотўғри сўров")}, status=400)
    known = {r["row"]: r for r in job.result.get("rows", []) if _is_resource(r)}
    unknown = [r for r in rows if r not in known]
    if not rows or unknown or action not in ("accept", "set", "clear"):
        return JsonResponse({"ok": False, "error": _("нотўғри сўров: {0}").format(unknown[:5] or action)}, status=400)

    prices = dict(job.prices or {})
    skipped = []
    if action == "set":
        own = data["prices"] if isinstance(data.get("prices"), dict) else {}
        new = {r: _as_price(own.get(str(r)) if own else data.get("price")) for r in rows}
        if any(p is None or p < 0 for p in new.values()):
            return JsonResponse({"ok": False, "error": _("нарх рақам бўлиши керак (масалан 4 600 000)")}, status=400)
        for r, price in new.items():
            prices[str(r)] = price
    elif action == "accept":
        memo = price_memo_of(job.owner_id)
        from katalog import suggest as KS
        catalog = {}
        if KS.allowed(request.user):  # админ: базада йўқлари — шу йилги завод каталогидан (саҳифадаги таклиф)
            targets = _catalog_targets(list(known.values()), only=set(rows))
            catalog = KS.suggest(targets, _catalog_period(job)) if targets else {}
        for r in rows:
            price = _as_price(known[r].get("suggested_price"))
            if price is None and r in catalog:
                price = _as_price(catalog[r]["price"])
            if price is None:  # RES'да таклиф йўқ — аввал ўзи ёзган нарх (эслаб қолинган)
                price = _as_price(memo_price(memo, known[r]))
            if price is None:
                skipped.append(r)
            else:
                prices[str(r)] = price
    else:
        for r in rows:
            prices.pop(str(r), None)
    changed = len(rows) - len(skipped)
    patched = _apply(job, prices=prices) if changed else False
    remembered = 0
    if data.get("remember") and action != "clear" and changed:
        # «нарх сиз учун эслаб қолинсин» — кейинги сметаларида шу ресурсга таклиф бўлади (фақат ўзига)
        remembered = remember_prices(job.owner_id, [(known[r], prices[str(r)]) for r in rows
                                                     if r not in skipped and _has_unit(known[r])])
    to_base = 0
    if data.get("to_base") and action != "clear" and changed:
        # «нархни базага ҳам сақлаш» — админ текширув навбатига (тасдиқлангач кейинги сметалар ўзи нархланади)
        from narxbaza.intake import queue_prices
        picks = [(known[r], prices[str(r)]) for r in rows if r not in skipped and _has_unit(known[r])]
        try:
            it = queue_prices(job, picks, request.user)
            to_base = len(picks) if it else 0
        except Exception:  # noqa: BLE001 — нарх Excel'га ёзилди; навбат хатоси уни бузмасин
            logger.exception("queue_prices: %s", job.pk)
    out = {"ok": True, "queued": bool(changed) and not patched, "patched": patched,
           "changed": changed, "skipped": len(skipped), "to_base": to_base, "remembered": remembered}
    if data.get("live"):
        if action == "set":
            out["applied"] = {str(r): prices[str(r)] for r in rows}  # фойдаланувчи ўзи ёзган рақам
        if patched:
            sv = _svodka_payload(job, request.user)  # очилмаган сметада жами — сохта
            out["summary"] = {"s_nds": sv["s_nds"], "bez_nds": sv["bez_nds"],
                              "not_priced": job.result.get("stats", {}).get("NOT_PRICED", 0),
                              "nf_pending": sum(1 for r in job.result.get("rows", []) if r.get("name")
                                                and r.get("status") in UNPRICED_STATUSES and not r.get("cleared"))}
    return JsonResponse(out)


def _has_unit(row) -> bool:
    """Бирлик бор. Номи билан бир хил «бирлик» — C:D бирлаштирилган катак (бирлик эмас)."""
    unit = str(row.get("unit") or "").strip()
    return unit not in ("", "None") and unit != str(row.get("name") or "").strip()


def _movable(row) -> bool:
    """L/M га ўтказса бўладиган ресурс: бирлиги бор — ёки бирлиги ёзилмаган, лекин тартиб рақами ва рақамли
    нархи бор (масалан «309 | ЦЕНА | ВРУ1-21-10УХЛ4 | — | 1», RES'дан аниқ нархланган). Бўлим номи — йўқ."""
    if _has_unit(row):
        return True
    g = row.get("g")
    return (bool(str(row.get("num") or "").strip()) and isinstance(g, (int, float)) and not isinstance(g, bool)
            and g > 0)


def _nf_groups(rows) -> list:
    """Нархланмаган ресурслар **номи + бирлиги** бўйича (``name_unit_key``: катта-кичик ҳарф, бўшлиқ ва
    кирилл/лотин фарқисиз) — 492 қатор ўрнига «КОЛЕНО… — 490 та қатор». Нарх бир марта ёзилади ва гуруҳдаги
    ҳамма қаторга тушади. Таклиф — гуруҳнинг ҳамма қаторида бир хил бўлсагина (бир нархли)."""
    from core.normalize import name_unit_key
    by = {}
    for r in rows:
        by.setdefault(name_unit_key(r.get("name"), r.get("unit")), []).append(r)
    out = []
    for key, rs in by.items():
        codes = list(dict.fromkeys(str(x.get("code")).strip() for x in rs if str(x.get("code") or "").strip()))
        qtys = [_as_price(x.get("qty")) for x in rs]
        nears = [x.get("near") for x in rs]
        same = all(nears) and len({(n.get("name"), _as_price(n.get("price"))) for n in nears}) == 1
        near = nears[0] if same else None
        q = sum(v for v in qtys if v is not None) if any(v is not None for v in qtys) else None
        out.append({
            "key": key, "name": rs[0].get("name"), "unit": rs[0].get("unit"), "codes": codes,
            "rows": [x["row"] for x in rs], "count": len(rs), "qty": q, "near": near,
            "near_sum": q * _as_price(near.get("price")) if near and q is not None and _as_price(near.get("price")) is not None else None,
            "some_near": sum(1 for n in nears if n), "first": rs[0]["row"],
            "kind": "bnear" if any(nears) else "bnone",
        })
    out.sort(key=lambda g: (-g["count"], g["first"]))
    return out


def _catalog_targets(rows, only=None) -> list:
    """Каталогдан таклиф оладиган қаторлар: нархланмаган, бирлиги бор, RES'да таклифи йўқ."""
    return [r for r in rows if (only is None or r.get("row") in only) and r.get("status") in UNPRICED_STATUSES
            and not r.get("cleared") and not r.get("near") and r.get("suggested_price") is None and _has_unit(r)]


def _catalog_period(job) -> dict:
    from resbase.services import period_complete
    return job.base_period if period_complete(job.base_period) else base_period_of(job.owner_id)


def _add_catalog_suggestions(rows, job, user):
    """Админ учун: базада (танланган вилоят ва йил) нархи йўқ қолган қаторларга — шу йилги завод каталогидан
    таклиф (``katalog.suggest``). Нархни админ ўзи қўяди; бошқа фойдаланувчиларга ҳозирча кўринмайди."""
    from katalog import suggest as KS
    if not KS.allowed(user):
        return
    targets = _catalog_targets(rows)
    if not targets:
        return
    try:
        found = KS.suggest(targets, _catalog_period(job))
    except Exception:  # noqa: BLE001 — таклиф бўлмаса ҳам саҳифа очилсин
        logger.exception("catalog suggest: %s", job.pk)
        return
    for r in targets:
        if r["row"] in found:
            r["near"] = found[r["row"]]


def _add_memo_suggestions(rows, owner_id):
    """Нархланмаган, RES'да таклифи йўқ қаторларга — смета­чи аввал «эслаб қолинсин» деб ёзган нарх (фақат таклиф)."""
    memo = price_memo_of(owner_id)
    if not memo:
        return
    for r in rows:
        if r.get("status") in UNPRICED_STATUSES and not r.get("cleared") and not r.get("near") and r.get("suggested_price") is None:
            p = memo_price(memo, r)
            if p is not None:
                r["near"] = {"name": _("аввал ўзингиз ёзган нарх"), "unit": r.get("unit") or "", "price": p,
                             "score": 100, "same_unit": True, "memo": True}


def _not_found_stage(rows):
    """1-босқич: «ТОПИЛМАДИ» ёзилган қаторлар — бирлиги бор (ресурс, нархи йўқ) ва бирлиги йўқ
    (бўлим номи ва ш.к.) га ажратилган; аввал тозаланганлари алоҳида (қайтариш учун).
    Ҳар бир қаторга смета ичидаги ўрни қўшилади: қайси бўлим остида (``ctx_section``) ва қайси иш
    таркибида (``ctx_work`` — «12 Е0601-26-4 УСТРОЙСТВО…»), смета­чи Excel билан осон солиштирсин."""
    section, work = "", ""
    pending = []
    for r in rows:  # смета тартибида
        if not r.get("name"):
            continue
        r["is_heading"] = not _has_unit(r) and not str(r.get("num") or "").strip()
        if r["is_heading"]:
            r["ctx_section"], r["ctx_work"] = section, ""
            section, work = str(r["name"]).strip(), ""
        else:
            if r.get("status") == "WORK_HEADER":
                work = " ".join(str(x).strip() for x in (r.get("num"), r.get("code"), r.get("name")) if x)
            elif "." not in str(r.get("num") or "") and r.get("num"):
                work = ""  # мустақил ресурс («70 СЦЕНА …») — аввалги ишга тегишли эмас
            r["ctx_section"], r["ctx_work"] = section, work
        r["nf_kind"] = "unit" if _has_unit(r) else "nounit"
        r["locked"] = bool(r.get("_lk"))  # очилмаган қисм (billing/lock.py): таклиф нархи сохта — кўрсатилмайди
        if r.get("status") in UNPRICED_STATUSES and not r.get("cleared"):
            if not r.get("near") and r.get("suggested_price") is not None and r.get("picked_name"):
                # эски натижа (яқин ресурс сақланмаган): LOG'даги таклиф
                score = r.get("score")
                r["near"] = {"name": r["picked_name"], "unit": "", "price": r["suggested_price"],
                             "score": score if isinstance(score, (int, float)) else 0, "same_unit": True}
            if r.get("near"):
                # H формуласи каби: миқдор ЛОКАЛДАН (F, бўш бўлса E), нарх RES дан
                r["qty_col"] = "E" if r.get("qty_total") in (None, "") else "F"
                q, p = _as_price(r.get("qty")), _as_price(r["near"].get("price"))
                r["near_sum"] = q * p if q is not None and p is not None else None
            pending.append(r)
    # бўлим номи учун — остида нима бор: кейинги бўлимгача қаторлар сони ва биринчи иш
    named = [r for r in rows if r.get("name")]
    for i, r in enumerate(named):
        if not r.get("is_heading"):
            continue
        below = []
        for x in named[i + 1:]:
            if x.get("is_heading"):
                break
            below.append(x)
        first = next((x for x in below if x.get("status") == "WORK_HEADER"), below[0] if below else None)
        r["ctx_count"] = len(below)
        r["ctx_first"] = " ".join(str(x).strip() for x in (first.get("num"), first.get("name")) if x) if first else ""
    groups = _nf_groups([r for r in pending if _has_unit(r)])
    by_row = {r["row"]: r for r in pending}
    for g in groups:  # бир хил ресурс (ном + бирлик): битта босишда ҳамма қаторига
        for x in g["rows"]:
            if x in by_row:
                by_row[x]["same_rows"] = g["rows"]
    return {
        "pending": len(pending),
        "rows": pending,
        "groups": groups,
        # такрорланган ресурс бор — сукут бўйича «ресурслар бўйича» кўриниш
        "grouped": len(groups) < sum(g["count"] for g in groups),
        "with_unit": [r for r in pending if _has_unit(r)],
        "no_unit": [r for r in pending if not _has_unit(r)],
        # гуруҳлар (смета­чи тилида): A — бирлиги ҳам, таклифи ҳам йўқ; B — бирлиги бор, нарх йўқ (таклифли/таклифсиз)
        "group_a": [r for r in pending if not _has_unit(r) and not r.get("near")],
        "group_b_near": [r for r in pending if _has_unit(r) and r.get("near")],
        "group_b_none": [r for r in pending if _has_unit(r) and not r.get("near")],
        "cleared": [r for r in rows if r.get("cleared")],
        "cleared_a": sum(1 for r in rows if r.get("cleared") and not _has_unit(r)),
    }


@require_POST
def job_not_found(request, job_id):
    """JSON: ``{"rows": [...], "action": "clear" | "mark" | "restore"}``. clear — «ТОПИЛМАДИ» сўзини олиб ташлаш:
    бирлиги бор қаторда G бўш, қизил қолади; бирлиги йўқда G ва H бўш. mark — сўз олинади, G сариқ
    («кўриб чиқилди», нарх кейин). restore — қайтариш."""
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE or job.mode != "smart":
        return JsonResponse({"ok": False, "error": _("Фақат Smart режимдаги натижада")}, status=400)
    try:
        data = json.loads(request.body or b"{}")
        rows = {int(r) for r in data["rows"]}
        action = data["action"]
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"ok": False, "error": _("нотўғри сўров")}, status=400)
    by_row = {r["row"]: r for r in job.result.get("rows", [])}
    allowed = {r for r, x in by_row.items() if x.get("status") in UNPRICED_STATUSES or x.get("cleared")}
    if not rows or action not in ("clear", "mark", "restore") or not rows <= allowed:
        return JsonResponse({"ok": False, "error": _("нотўғри сўров: {0}").format(sorted(rows - allowed)[:5] or action)}, status=400)
    cleared, marked = set(job.cleared or []), set(job.marked or [])
    if action == "clear":  # сўз олинади: бирлиги борида G қизил, йўғида G ва H бўш
        cleared, marked = cleared | rows, marked - rows
    elif action == "mark":  # сўз олинади, G сариқ — «кўриб чиқилди, нарх кейин»
        cleared, marked = cleared - rows, marked | rows
    else:
        cleared, marked = cleared - rows, marked - rows
    patched = _apply(job, cleared=sorted(cleared), marked=sorted(marked))
    return JsonResponse({"ok": True, "queued": not patched, "patched": patched, "changed": len(rows)})


LM_COLUMNS = ("L", "M")


def _accepted_lm(job) -> set:
    from resbase.lm import accepted_rows
    try:
        return accepted_rows(job)
    except Exception:  # noqa: BLE001 — эски смета: маълумот йўқ
        return set()


def _lm_stage(rows, res_groups, labels, accepted=None):
    """2-босқич: L (кабель) ва M (ускуна) га ўтказиш керак бўлиши мумкин қаторлар — таклиф қилинганлар
    ва RES'да шу бўлимда турганлари. Ҳар бир қаторга ``lm_target`` белгиси қўйилади (жадвалда танлаш учун)."""
    by_row = {r["row"]: r for r in rows}
    targets = {}
    for r in rows:
        if r.get("suggested_category") in LM_COLUMNS:
            targets[r["row"]] = r["suggested_category"]
    for g in res_groups:
        if g["column"] in LM_COLUMNS:
            for n in g["to_move"]:
                targets.setdefault(n, g["column"])
    cards = []
    for c in LM_COLUMNS:
        # бўлим номлари (бирлиги йўқ), иш сарлавҳалари ва машинистлар ўтказилмайди
        pending = [by_row[n] for n in sorted(targets) if targets[n] == c and by_row[n].get("category") != c
                   and _movable(by_row[n]) and by_row[n].get("status") not in ZERO_STATUSES + ("CLEARED",)]
        for r in pending:
            r["lm_target"] = c
        in_col = [r for r in rows if _is_resource(r) and r.get("category") == c]
        num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
        cards.append({"col": c, "label": labels.get(c, c), "rows": pending,
                      "done": len(in_col), "done_sum": sum(num(r.get("h")) for r in in_col),
                      # ўтказилганлар: тизим таклифи қабул қилингани ва смета­чи ўзи ўтказгани
                      "accepted": sum(1 for r in in_col if r["row"] in (accepted or ())),
                      "moved": sum(1 for r in in_col if r.get("override") and r["row"] not in (accepted or ())),
                      "by_base": sum(1 for r in in_col if r.get("lm_base") and not r.get("override")),
                      "sum": sum(r["h"] for r in pending if isinstance(r.get("h"), (int, float)) and not isinstance(r["h"], bool))})
    return {"cards": cards, "pending": sum(len(c["rows"]) for c in cards)}


@require_POST
def job_table_checked(request, job_id):
    """2-босқични якунлаш (``done=1``) ёки қайта очиш (``done=0``)."""
    job = _get_work(request, Job, id=job_id)
    job.table_checked = request.POST.get("done") == "1"
    job.save(update_fields=["table_checked"])
    return redirect(reverse("job", args=[job.id]) + ("#t-3" if job.table_checked else "#t-2"))


def _stages(job, nf, lm):
    """Смета­чи йўли: 1 — топилмаганлар, 2 — жадвал (кабель/ускунани ажратиш), 3 — сводка ва фоизлар (кейин юклаб олиш)."""
    s1 = not nf["pending"]
    s2 = s1 and job.table_checked
    return [
        {"n": 1, "anchor": "stage-nf", "title": _("Топилмаганлар"), "state": "done" if s1 else "current",
         "note": _("тайёр") if s1 else _("{0} та нархланмаган").format(nf['pending'])},
        {"n": 2, "anchor": "stage-table", "title": _("Жадвал"),
         "state": "done" if s2 else ("current" if s1 else "locked"),
         "note": _("текширилди") if s2 else (_("{0} та кабель/ускуна таклифи").format(lm['pending']) if lm["pending"]
                                          else _("жадвални кўриш"))},
        {"n": 3, "anchor": "svodka", "title": _("Сводка ва фоизлар"), "state": "current" if s2 else "locked",
         "note": _("фоизлар, юклаб олиш")},
    ]


def _pct_memory(job):
    """Эслаб қолинган фоизлар: стандартдан фарқлилари ва шу смета улардан фарқ қиладими."""
    saved = remembered_percents(job.owner_id)
    labels = dict((k, t) for k, t, p in svodka_layout([]) if p is not None)
    diff = [{"text": labels.get(k, k), "pct": pct_text(v), "default": pct_text(DEFAULT_PERCENTS[k])}
            for k, v in saved.items() if k in DEFAULT_PERCENTS and v != DEFAULT_PERCENTS[k]]
    own = {**DEFAULT_PERCENTS, **(job.percents or {})}
    mine = {**DEFAULT_PERCENTS, **saved}
    return {"diff": diff, "differs": own != mine}


def _svodka_rows(res, mode):
    used = res.get("percents") or DEFAULT_PERCENTS
    rows = []
    extra = [tuple(c) for c in res.get("extra_columns", [])]
    for i, (key, text, pct) in enumerate(svodka_layout(extra)):
        p = used.get(key, pct) if pct is not None else None
        if key == "s_nds" and mode == "smart":
            text = f"Всего с НДС      {percent_text(p)} %"  # i18n: ok
        rows.append({"row": res["svodka_start"] + i, "key": key, "text": text, "pct": p,
                     "default": pct, "value": res["totals"].get(key)})
    return rows


@require_POST
def job_columns(request, job_id):
    """JSON: ``{"action": "add", "name": "Монтаж"}`` — кейинги бўш устун (N, O, …);
    ``{"action": "rename", "col": "K", "name": "…"}`` (бўш ном — асл номига қайтади);
    ``{"action": "remove", "col": "N"}`` — қўшилган устун, ундаги қаторлар асл устунига қайтади."""
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE or job.mode != "smart":
        return JsonResponse({"ok": False, "error": _("Устунлар фақат Smart режимда")}, status=400)
    try:
        data = json.loads(request.body or b"{}")
        action = data["action"]
        col = str(data.get("col") or "").strip().upper()
        name = " ".join(str(data.get("name") or "").split())[:60]
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"ok": False, "error": _("нотўғри сўров")}, status=400)
    labels = column_labels(job)
    names = dict(job.column_names or {})
    categories = None
    if action == "add":
        col = _next_column(labels)
        if not col:
            return JsonResponse({"ok": False, "error": _("{0} устунидан кейин қўшиб бўлмайди").format(LAST_EXTRA_COLUMN)}, status=400)
        names[col] = name or f"Устун {col}"  # i18n: ok
    elif action == "rename" and col in labels:
        if col in CATEGORY_LABELS and not name:
            names.pop(col, None)
        else:
            names[col] = name or f"Устун {col}"  # i18n: ok
    elif action == "remove" and col in labels and col not in CATEGORY_LABELS:
        names.pop(col)
        categories = {r: c for r, c in (job.categories or {}).items() if c != col}
    else:
        return JsonResponse({"ok": False, "error": _("нотўғри амал ёки устун: {0} {1}").format(action, col)}, status=400)
    job.column_names = names
    recalc.request(job, categories=categories)
    return JsonResponse({"ok": True, "queued": True, "col": col})


@require_POST
def job_base(request, job_id):
    """Сметанинг ресурс базаси даври ўзгарди — қайта нархланади (смета­чи танлови ҳам эслаб қолинади)."""
    from resbase.services import parse_period
    job = _get_work(request, Job, id=job_id)
    job.base_period = parse_period(request.POST)
    remember_base_period(job.owner_id, job.base_period)
    recalc.request(job)
    return redirect("job", job_id=job.id)


@require_POST
def job_run(request, job_id):
    job = _get_work(request, Job, id=job_id)
    if "reset_percents" in request.POST:
        percents = dict(DEFAULT_PERCENTS)  # аниқ «стандарт» (бўш = эслаб қолинган фоизлар)
    elif any(k.startswith("pct_") for k in request.POST):
        percents = parse_percents(request.POST, job.percents)
    else:
        percents = None  # yuqoridagi forma: foizlar o'zgarmaydi
    recalc.request(job, request.POST.get("local_sheet"), request.POST.get("res_sheet"),
                   request.POST.get("fuzzy") or job.fuzzy, request.POST.get("mode"), percents)
    if percents is not None:
        remember_percents(job.owner_id, job.percents)
    return redirect("job", job_id=job.id)


@require_POST
def job_reprice(request, job_id):
    """«Қайта нархлаш» — бошидан: смета­чи қилган ишлар (қўлда нарх, қабул қилинган таклифлар, L/M ўтказишлар,
    тозалаш/белгилашлар, босқич белгилари) бекор, смета биринчи марта юкланганидек нархланади — «Автоматик»
    усулда таклифлар ва L/M яна ўзи қўйилади. Фоизлар, листлар ва устунлар сақланади. Саҳифада икки марта сўралади."""
    job = _get_work(request, Job, id=job_id)
    if request.POST.get("confirm") != "1":
        messages.error(request, _("Қайта нархлаш тасдиқланмади"))
        return redirect("job", job_id=job.id)
    job.auto_cleared, job.table_checked, job.lm_accepted = False, False, []
    job.save(update_fields=["auto_cleared", "table_checked", "lm_accepted"])
    recalc.request(job, categories={}, prices={}, cleared=[], marked=[])
    messages.success(request, _("«{0}» — қўлда ўзгаришлар бекор қилинди, смета бошидан нархланяпти").format(job.batch_label or job.local_name))
    return _back(request, reverse("job", args=[job.id]))


@require_POST
def job_percents(request, job_id):
    """JSON: ``{"pct": {"transport_mat": "5", ...}}`` | ``{"reset": true}`` | ``{"remembered": true}``.
    Фоиз ўзгариши билан қайта ҳисоблайди (тугма шарт эмас) ва уни эслаб қолади — кейинги сметалар
    шу фоизлар билан бошланади. Жавобда янги сводка (саҳифа қайта юкланмайди)."""
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE or job.mode != "smart":
        return JsonResponse({"ok": False, "error": _("Фоизлар фақат Smart режимда")}, status=400)
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"ok": False, "error": _("нотўғри сўров")}, status=400)
    if data.get("reset"):
        percents = dict(DEFAULT_PERCENTS)
    elif data.get("remembered"):
        percents = remembered_percents(job.owner_id)
    elif isinstance(data.get("pct"), dict):
        # бўш катак — 0 (смета­чи ўчириб қўйди): «стандарт» эмас, акс ҳолда саҳифада бўш, Excel'да 2% бўлиб қолади
        percents = parse_percents({f"pct_{k}": str(v).strip() or "0" for k, v in data["pct"].items()}, job.percents)
    else:
        return JsonResponse({"ok": False, "error": _("нотўғри сўров")}, status=400)
    patched = _apply(job, percents=percents)
    remember_percents(job.owner_id, job.percents)
    return JsonResponse({"ok": True, "queued": not patched, "patched": patched})


def _svodka_payload(job, user=None):
    """Сводка (фоизлар ва суммалар) — фоиз ўзгаргач саҳифа қайта юкланмай янгиланади. Очилмаган сметада — сохта."""
    res = lock.mask_result(job) if lock.locked(user, job) else job.result
    totals = res["totals"]
    return {
        "rows": [{"key": s["key"], "value": som(s["value"]), "pct": pct_input(s["pct"]) if s["pct"] is not None else None,
                  "changed": s["pct"] is not None and s["pct"] != s["default"]} for s in _svodka_rows(res, "smart")],
        "s_nds": som(totals.get("s_nds")), "bez_nds": som(totals.get("bez_nds")),
        "changed": {**DEFAULT_PERCENTS, **(job.percents or {})} != DEFAULT_PERCENTS,
    }


def job_state(request, job_id):
    """Қайта ҳисоб ҳолати (саҳифа шуни сўраб туради): ``pending`` — навбатда ёки ҳисобланяпти; тугагач —
    натижа ҳолати ва smart режимда янги сводка."""
    job = _get_work(request, Job, id=job_id)
    if job.recalc_pending:
        recalc.resume(Job.objects.filter(pk=job.pk))
    data = {"pending": job.recalc_pending, "status": job.status, "error": ui(job.error) if job.status == Job.Status.FAILED else "",
            "running": bool(job.recalc_worker), "duration": job.duration,
            "elapsed": round((timezone.now() - job.recalc_requested).total_seconds()) if job.recalc_requested else None}
    if not job.recalc_pending and job.status == Job.Status.DONE and job.result.get("mode") == "smart":
        data["svodka"] = _svodka_payload(job, request.user)
    return JsonResponse(data)


# Нархлашдан кейинги текширув: тури -> (сарлавҳа, нима бўлди, нима қилиш керак) — смета­чига оддий тилда
CHECK_KINDS = {
    "no_qty": (_l("Миқдори йўқ — сумма 0 бўлиб қолди"),
               _l("Бу қаторларда нарх топилди, лекин миқдор («Кол-во») катаги бўш ёки унда сон эмас, матн турибди. "
               "Сумма = миқдор × нарх бўлгани учун 0 чиқди ва смета жамига кирмади."),
               _l("Локал файлда шу қаторнинг миқдорини текширинг (одатда F — «по проектным данным»). Миқдор бошқа устунда "
               "бўлса — объект саҳифасида «Листлар тури» → «тузатиш» орқали устунларни кўрсатинг ва қайта нархланг. "
               "Қатор изоҳ ёки ортиқча бўлса — эътибор бермасангиз ҳам бўлади.")),
    "amount": (_l("Сумма нотўғри ҳисобланди"),
               _l("Сумма (H) миқдор × нархга тенг чиқмади."),
               _l("Одатда миқдор устуни нотўғри аниқланганда бўлади: объект саҳифасида устунларни текширинг ва қайта нархланг.")),
    "column": (_l("Сумма I–M устунига тушмади"),
               _l("Сумма иш ҳақи, машина, материал… устунларидан бирига ўтмади — жамида кўринмайди."),
               _l("Қаторни белгиланг ва пастки панелдан тўғри устунни танланг.")),
    "overwrite": (_l("Смета маълумоти устидан ёзилди"),
                  _l("Нарх ёки сумма локалнинг номи, бирлиги ёки миқдори турган устунга ёзилиб қолди."),
                  _l("Локал устунлари нотўғри аниқланган: объект саҳифасида устунларни кўрсатинг ва қайта нархланг.")),
    "zero_prices": (_l("RES'даги нархлар 0"),
                    _l("Ресурс файлида топилган нархларнинг деярли ҳаммаси 0 — RES нархланмаган бўлса керак."),
                    _l("Нархланган RES файлини юкланг ёки RES'нинг нарх устунини текширинг.")),
    "zero_total": (_l("Жами сумма 0"),
                   _l("Нархлар топилди, лекин смета жами 0 чиқди."),
                   _l("Миқдор ёки сумма устуни нотўғри аниқланган — объект саҳифасида устунларни текширинг.")),
    "other": (_l("Бошқа муаммолар"), _l("Натижа текширувидан ўтмади."), _l("Қаторни очиб текширинг.")),
}
_CHECK_TEXT = [("миқдори йўқ", "no_qty"), ("кутилгани", "amount"), ("устунига тушмади", "column"),  # i18n: ok
               ("манба устуни", "overwrite"), ("нархи 0", "zero_prices"), ("жами сумма 0", "zero_total")]  # i18n: ok


def check_groups(checks, rows) -> list:
    """Текширув муаммолари турлари бўйича: сарлавҳа, сабаб, ечим ва қаторлар (номи, нархи) — техник матн ўрнига."""
    by_row = {r["row"]: r for r in rows}
    groups = {}
    for c in checks:
        kind = c.get("kind") or next((k for t, k in _CHECK_TEXT if t in c.get("problem", "")), "other")
        title, why, fix = CHECK_KINDS.get(kind, CHECK_KINDS["other"])
        g = groups.setdefault(kind, {"kind": kind, "title": title, "why": why, "fix": fix, "rows": [], "general": []})
        row = by_row.get(c.get("row"))
        if row:
            g["rows"].append({"row": row["row"], "name": row.get("name") or "", "unit": row.get("unit") or "",
                              "g": row.get("g"), "qty": row.get("qty")})
        else:
            g["general"].append(c.get("problem", ""))
    order = list(CHECK_KINDS)
    return sorted(groups.values(), key=lambda g: order.index(g["kind"]))


# Жадвалнинг «файл кўриниши»: ?view=… -> (файл, тугма номи)
XL_FILES = {
    "xl_out": ("out", _l("Нархланган смета")),
    "xl_local": ("local", _l("Юкланган локал")),
    "xl_res": ("res", _l("Ресурс файли")),
}


def job_sheet(request, job_id):
    """Excel листи HTML жадвал бўлиб (``f`` — out | local | res, ``s`` — лист номи)."""
    job = _get_work(request, Job, id=job_id)
    try:
        data = preview.sheet_data(job, request.GET.get("f"), request.GET.get("s") or None,
                                  masked=lock.locked(request.user, job))
    except preview.NotAvailable as e:
        raise Http404(str(e))
    except Exception as e:  # кўриниш бузилса ҳам саҳифа ишласин
        return JsonResponse({"error": f"{type(e).__name__}: {e}"}, status=500)
    if request.GET.get("head"):
        data = preview.head(data)  # аввал боши — дарҳол кўринади, кейин бутун жадвал
    return JsonResponse(data)


def job_open(request, job_id):
    """Очилмаган сметани очиш (пулли режим): юклаб олиш билан бир хил тўлов — кейин Excel ҳам бепул."""
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE:
        raise Http404(_("Натижа ҳали тайёр эмас"))
    stop = gate.check(request, gate.items_for(job), reverse("job", args=[job.id]), action="open")
    if stop:
        return stop
    return redirect("job", job_id=job.id)


def job_download(request, job_id):
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE or not job.output_path:
        raise Http404(_("Натижа ҳали тайёр эмас"))
    path = job.abs(job.output_path)
    if not path.is_file():
        raise Http404(_("Файл топилмади"))
    stop = gate.check(request, gate.items_for(job), reverse("job", args=[job.id]))  # пулли режим
    if stop:
        return stop
    _audit_download(request, job, "smeta", job.download_name)
    return FileResponse(open(path, "rb"), as_attachment=True, filename=brandfile.name(job.download_name))


def job_tender_tables(request, job_id):
    """Тендерга киритиладиган 3 жадвал (ZIP) — нархланган сметадан, бир тугма билан. Нархлар тўлиқ кўринади,
    шунинг учун тўлов шарти — сметани юклаб олиш билан бир хил."""
    from io import BytesIO
    from . import tender_tables
    if not conf.get("tender_tables"):
        raise Http404(_("Тендер жадваллари ўчирилган"))
    job = _get_work(request, Job, id=job_id)
    if job.status != Job.Status.DONE or not job.output_path:
        raise Http404(_("Натижа ҳали тайёр эмас"))
    stop = gate.check(request, gate.items_for(job), reverse("job", args=[job.id]))
    if stop:
        return stop
    try:
        data, _tables = tender_tables.build_zip(job)
    except tender_tables.TenderTablesError as e:
        if request.headers.get("X-Download") == "1":  # тугмадаги прогресс (fetch) — хато ойнада кўрсатилади
            return JsonResponse({"error": str(e)}, status=400)
        raise Http404(str(e))
    name = tender_tables.zip_name(job)
    _audit_download(request, job, "smeta", name, what="тендер жадваллари")  # i18n: ok
    return FileResponse(BytesIO(data), as_attachment=True, filename=brandfile.name(name),
                        content_type="application/zip")


# ===================== калькулятор =====================
def calc_page(request):
    """Муҳандис калькулятори: ҳажм, масса, арматура, металл, девор, пардоз, бирликлар, нарх (ҳисоб — браузерда)."""
    return render(request, "jobs/calc.html", {"nav": "calc"})


# ===================== йўриқнома =====================
def help_page(request):
    """Йўриқнома: иш тартиби қадамма-қадам ва ҳар бир ҳолат / огоҳлантириш нимани билдиради."""
    from .guide import VIDEO_PAGES, videos
    labels = dict(VIDEO_PAGES)
    vids = [{**v, "label": ui(labels.get(v["page"], "")) if v["page"] else ""} for v in videos()]
    return render(request, "jobs/help.html", {"nav": "help", "groups": help_groups(), "flow": FLOW, "videos": vids})


@require_POST
def guide_seen(request):
    """Саҳифа қўлланмаси кўрилди (ёки ёпилди) — кейин ўзи очилмайди. ``all`` — «Мен олдин фойдаланганман»:
    бирорта саҳифада ўзи очилмасин. ``reset`` — ҳаммасини қайта кўрсатиш."""
    user = request.user
    if request.POST.get("reset"):
        user.guides_seen = []
    elif request.POST.get("all"):
        user.guides_seen = list(GUIDE_PAGES)
    else:
        page = request.POST.get("page", "")
        if page not in GUIDE_PAGES:
            raise Http404
        if page not in user.guides_seen:
            user.guides_seen = [*user.guides_seen, page]
    user.save(update_fields=["guides_seen"])
    if request.POST.get("reset"):
        return redirect("index")
    return JsonResponse({"ok": True})


# ===================== смета­чи созламалари (5-босқич) =====================
def user_settings(request):
    """Бир жойда: иш усули, нарх манбаи ва давр, йўриқнома ўзи очилиши, изоҳ белгилари, жадвал зичлиги.
    Юклаш саҳифасидаги танловлар ҳам шу сақланганлар — иккаласи бир хил қийматни кўрсатади."""
    from resbase.services import base_on, parse_period
    from .services import lm_auto_of, remember_lm_auto, remember_ui_prefs, ui_prefs_of
    user = request.user
    guide_auto = not set(GUIDE_PAGES) <= set(user.guides_seen or [])
    if request.method == "POST":
        before = {"nf_mode": nf_auto_of(user), "lm_mode": lm_auto_of(user), **ui_prefs_of(user), "guide": guide_auto}
        after = {"nf_mode": request.POST.get("nf_mode") != "manual", "lm_mode": request.POST.get("lm_mode") != "show",
                 "tips": request.POST.get("tips") == "1", "dense": request.POST.get("dense") == "1",
                 "guide": request.POST.get("guide") == "1"}
        remember_nf_auto(user, after["nf_mode"])
        remember_lm_auto(user, after["lm_mode"])
        remember_ui_prefs(user, after)
        if after["guide"] != guide_auto:  # ўзгармаган бўлса — кўрилганлар рўйхатига тегмаймиз
            user.guides_seen = [] if after["guide"] else list(GUIDE_PAGES)
            user.save(update_fields=["guides_seen"])
        changed = [k for k in after if after[k] != before[k]]
        if base_on():
            source = "base" if request.POST.get("source") == "base" else "res"
            if source != price_source_of(user):
                changed.append("source")
            remember_price_source(user, source)
            if "region" in request.POST or "year" in request.POST:
                remember_base_period(user, parse_period(request.POST))
        request.track_detail = ",".join(changed) or "—"  # панел «Фойдаланувчи йўли»: нима кўп ўзгартирилади
        messages.success(request, _("Созламалар сақланди."))
        return redirect("user_settings")
    return render(request, "jobs/settings.html", {
        "nav": "settings", "nf_auto": nf_auto_of(user), "lm_auto": lm_auto_of(user), "price_source": price_source_of(user),
        "ui_prefs": ui_prefs_of(user), "guide_auto": guide_auto, **_base_ctx(base_period_of(user)), **_tg_ctx(user),
        "api_on": _api_on(user)})


def _api_on(user) -> bool:
    """Созламаларда «API токенлар» ҳаволаси: API ёқилган ва ҳисоб токенга лойиқ (ходим эмас)."""
    from api.auth import enabled
    from api.tokens import can_have
    return enabled() and can_have(user)[0]


def _tg_ctx(user) -> dict:
    """Созламалардаги «Telegram» бўлими: боғланганми, хабарлар, узиш мумкинми."""
    from django.conf import settings

    from tgbot import api, services as tgs
    from tgbot.models import TgAccount
    if not api.enabled():
        return {}
    return {"tg_acc": TgAccount.objects.filter(user=user).first(), "tg_can_unlink": tgs.can_unlink(user),
            "tg_bot": settings.TELEGRAM_BOT_NAME}
