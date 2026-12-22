"""Панел → «Расценка базаси»: йиғилган расценкалар (ҳаммаси — текширилмаганлари ҳам), ҳар бирининг таркиби ва
қайси сметалардан / юкланган файллардан келгани; файл, архив ёки папка юклаб йиғиш (кўриб чиқиб тасдиқлаш);
статистика; сайтда кирмаганларга нечтаси кўриниши; тўплам номлари; ҳамма сметалардан қайта йиғиш.
Кўриш — ``is_staff``, ўзгартириш — фақат ``is_superuser`` (журналга ёзилади)."""
import datetime as dt
import re
import shutil
import threading
import uuid
from collections import Counter
from pathlib import PurePosixPath

from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import close_old_connections
from django.db.models import Count, Max, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from katalog.services import search_text, sha1_files
from rassenka import browse as B
from rassenka import harvest as H
from rassenka import sitestats as SS
from rassenka import uploads as U
from rassenka.models import SITE_MODES, Config, Rate, RateJob, RateUse, Upload, UploadFile
from resbase import normbook
from tnbaza import codes as tn_codes
from tnbaza import lookup as tn_lookup
from resbase.services import book_names, save_book_names

from .audit import log as audit
from .models import Event
from .views import _ctx, staff_required, superuser_required

HARVEST_KEY = "panel:rassenka:harvest"
TRUST_OPTS = [("", "Ҳаммаси"), ("open", "Сайтда очиқ"), ("hidden", "Текширилмаган (фақат кирганга)"),
              ("var", "Нормаси фарқли"), ("upload", "Юкланган файллардан")]
MAX_FILES = 1000  # папка бутунича
READ_STEPS = [(1, "Архив очилмоқда"), (2, "Локал сметалар ўқилмоқда"), (3, "Солиштирилмоқда")]
FILE_FILTERS = [("", "ҳаммаси"), ("ok", "олинади"), ("skip", "олинмайди"), ("new", "янги шифри бор"),
                ("dup", "такрор"), ("empty", "иши йўқ")]


def _rctx(request, rtab, **kw):
    n_review = Upload.objects.filter(status=Upload.Status.REVIEW).count()
    return _ctx(request, "rassenka", rtab=rtab, n_review=n_review, **kw)


def mode_label(cfg) -> str:
    if cfg.site_mode == "trust":
        return f"камида {cfg.trust} та ҳар хил манбада учраганлари"
    if cfg.site_mode == "top":
        return f"энг кўп ишлатиладиган {cfg.top_n} таси"
    return dict(SITE_MODES).get(cfg.site_mode, cfg.site_mode)


def _filters(get) -> dict:
    t = get.get("t", "")
    return {"q": " ".join(get.get("q", "").split())[:100], "book": get.get("book", "")[:6],
            "t": t if t in dict(TRUST_OPTS) else "", "tn": tn_codes.table_key(get.get("tn", "")[:40])}


def _url(f, **change) -> str:
    d = {**f, **change}
    return "?" + urlencode({k: v for k, v in d.items() if v})


def _upload_rates():
    return RateUse.objects.filter(job_id__in=RateJob.objects.filter(source="upload").values("job_id")).values("rate_id")


@staff_required
def rassenka_page(request):
    f = _filters(request.GET)
    cfg = Config.get()
    pub = B.public_qs(cfg)
    qs = Rate.objects.all()
    for w in [w for w in search_text(f["q"]).split() if w][:8]:
        qs = qs.filter(search__contains=w)
    if f["t"] == "open":
        qs = qs.filter(id__in=pub.values("id"))
    elif f["t"] == "hidden":
        qs = qs.exclude(id__in=pub.values("id"))
    elif f["t"] == "var":
        qs = qs.filter(n_variants__gt=0)
    elif f["t"] == "upload":
        qs = qs.filter(id__in=_upload_rates())
    if f["tn"]:  # TN каталогидаги битта ШНК жадвалининг расценкалари (шифр турли ёзилади — калит бўйича)
        qs = qs.filter(shifr__in=[s for s in qs.values_list("shifr", flat=True) if tn_codes.rate_table_key(s) == f["tn"]])
    books = dict(qs.values_list("book").annotate(n=Count("id")).order_by())
    if f["book"]:
        qs = qs.filter(book=f["book"])
    page = Paginator(qs.order_by("-n_smeta", "shifr"), 50).get_page(request.GET.get("page"))
    open_ids = set(pub.filter(id__in=[r.id for r in page]).values_list("id", flat=True))
    for r in page:
        r.is_open = r.id in open_ids
    names = book_names()
    total = Rate.objects.count()
    kpi = {"total": total, "open": pub.count(),
           "var": Rate.objects.filter(n_variants__gt=0).count(),
           "jobs": RateJob.objects.filter(works__gt=0, source="smeta").count(),
           "files": RateJob.objects.filter(works__gt=0, source="upload").count(),
           "books": Rate.objects.values("book").distinct().count(),
           "updated": Rate.objects.aggregate(m=Max("updated"))["m"]}
    kpi["hidden"] = total - kpi["open"]
    return render(request, "panel/rassenka.html", _rctx(
        request, "list", f=f, page=page, kpi=kpi, trust=cfg.trust, mode_label=mode_label(cfg),
        harvest=cache.get(HARVEST_KEY) or {},
        trust_opts=[(k, label, _url(f, t=k, book="")) for k, label in TRUST_OPTS],
        book_opts=[(k, names.get(k, ""), books[k], _url(f, book="" if f["book"] == k else k))
                   for k in sorted(books, key=normbook.book_sort)],
        book_all=_url(f, book=""), clear_url="?", book_label=names.get(f["book"], "")))


@staff_required
def rassenka_rate(request, shifr):
    """Расценка: таркиби (сайтдагидек) ва қайси сметалардан / юкланган файллардан келгани."""
    from jobs.models import Job
    rate = get_object_or_404(Rate, shifr=shifr)
    uses = list(RateUse.objects.filter(rate=rate).values("job_id", "owner_id", "raw", "name", "res")[:300])
    ids = [u["job_id"] for u in uses]
    jobs = {j.id: j for j in Job.objects.filter(id__in=ids)
            .select_related("owner").only("id", "local_name", "created", "owner__email", "owner__first_name",
                                          "owner__last_name", "batch_id")}
    files = {rj.job_id: rj.upload_file for rj in RateJob.objects.filter(job_id__in=ids, source="upload")
             .select_related("upload_file__upload") if rj.upload_file}
    raws = Counter(u["raw"] for u in uses)
    for u in uses:
        u["job"] = jobs.get(u["job_id"])
        u["file"] = files.get(u["job_id"])
    dop = tn_lookup.dop_for(rate.shifr)  # TN Qurilish → ДОПОЛНЕНИЕ нормаси (бўлса) ва фарқи
    dop_cmp = tn_lookup.compare(rate, dop["norm"]) if dop and dop["norm"] else None
    dop_title = f"ДОПОЛНЕНИЕ {dop['norm'].dop} нормаси" if dop_cmp else ""
    # сметаларда кейинги дополнение ёзилган бўлса («… ДОП. 11») — бизда 1–6, фарқ шундан бўлиши мумкин
    shnk = tn_lookup.shnk_for(rate.shifr)  # TN Qurilish → қисман ШНК нормаси (бўлса)
    shnk_cmp = tn_lookup.compare(rate, shnk) if shnk else None
    dop_used = max((int(m) for raw, _ in raws.items() for m in re.findall(r"ДОП\.?\s*(\d+)", raw, re.I)), default=0)
    return render(request, "panel/rassenka_rate.html", _rctx(
        request, "list", rate=rate, uses=uses, raws=raws.most_common(8), trust=Config.get().trust,
        book_label=book_names().get(rate.book, ""), tn=tn_lookup.table_for(rate.shifr), dop=dop, dop_cmp=dop_cmp, dop_used=dop_used, dop_title=dop_title,
        shnk=shnk, shnk_cmp=shnk_cmp, tex=tn_lookup.tex_for(rate.shifr), **B.detail(rate)))


@staff_required
def rassenka_books(request):
    """Тўплам номлари (Е11 → «Полы»): сайтдаги фильтрда ва сарлавҳада кўринади. Ёзилмаса — фақат коди."""
    names = book_names()
    if request.method == "POST":
        if not request.user.is_superuser:
            return redirect("panel:rassenka_books")
        known = set(Rate.objects.values_list("book", flat=True).distinct())  # фақат базадаги тўпламлар
        if request.POST.get("fill_tn"):  # TN каталогидан — фақат бўш турганлари (админ ёзгани ўзгармайди)
            new = {k: v for k, v in tn_lookup.book_titles().items() if k in known and not names.get(k)}
        else:
            new = {k[5:]: v for k, v in request.POST.items() if k.startswith("name_") and k[5:] in known}
        n = save_book_names(new, user=request.user)
        if n:
            audit(request, Event.Kind.ADMIN_BASE, detail=f"расценка: тўплам номлари ўзгарди ({n} та)")
        messages.success(request, f"Сақланди: {n} та ном ўзгарди." if n else "Ўзгариш йўқ.")
        return redirect("panel:rassenka_books")
    rows = []
    tn_titles = tn_lookup.book_titles()
    counts = dict(Rate.objects.values_list("book").annotate(n=Count("id")).order_by())
    for key in sorted(counts, key=normbook.book_sort):
        ex = list(Rate.objects.filter(book=key).order_by("-n_smeta").values_list("name", flat=True)[:3])
        rows.append({"key": key, "n": counts[key], "name": names.get(key, ""), "examples": ex, "tn": tn_titles.get(key, "")})
    n_fill = sum(1 for r in rows if r["tn"] and not r["name"])
    return render(request, "panel/rassenka_books.html", _rctx(request, "books", rows=rows, n_fill=n_fill))


def _harvest_thread(force):
    close_old_connections()
    try:
        def progress(n, total):
            if n % 20 == 0 or n == total:
                cache.set(HARVEST_KEY, {"running": True, "n": n, "total": total}, 3600)
        out = H.harvest_all(progress, force=force)
        cache.set(HARVEST_KEY, {"running": False, **out}, 3600)
    except Exception as e:  # noqa: BLE001
        H.log.exception("расценка: қайта йиғиш")  # i18n: ok — лог
        cache.set(HARVEST_KEY, {"running": False, "error": str(e)}, 3600)
    finally:
        close_old_connections()


@require_POST
@superuser_required
def rassenka_harvest(request):
    st = cache.get(HARVEST_KEY) or {}
    if not st.get("running"):
        force = request.POST.get("force") == "1"
        cache.set(HARVEST_KEY, {"running": True, "n": 0, "total": 0}, 3600)
        threading.Thread(target=_harvest_thread, args=(force,), daemon=True, name="rassenka-harvest").start()
        audit(request, Event.Kind.ADMIN_BASE, detail="расценка базаси: ҳамма сметалардан қайта йиғиш"
                                                     + (" (тўлиқ)" if force else ""))
    messages.success(request, "Ҳамма нархланган сметалардан йиғиляпти — бир оздан кейин саҳифани янгиланг.")
    return redirect("panel:rassenka")


# ===================== юклаш =====================
def _reply(request, *, error=None, url=None):
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"error": error} if error else {"url": url}, status=400 if error else 200)
    if error:
        messages.error(request, error)
        return redirect("panel:rassenka_uploads")
    return redirect(url)


@staff_required
def rassenka_uploads(request):
    ups = list(Upload.objects.select_related("created_by").annotate(
        n_files=Count("files"), n_ok=Count("files", filter=_q_ok()), works=Sum("files__n_works")))
    tiles = {"uploads": len(ups), "files": RateJob.objects.filter(source="upload", works__gt=0).count(),
             "rates": Rate.objects.filter(id__in=_upload_rates()).count(),
             "review": sum(1 for u in ups if u.status == Upload.Status.REVIEW)}
    return render(request, "panel/rassenka_uploads.html", _rctx(request, "uploads", uploads=ups, tiles=tiles,
                                                                max_files=MAX_FILES))


def _q_ok():
    from django.db.models import Q
    return Q(files__state=UploadFile.State.OK, files__n_works__gt=0)


@require_POST
@superuser_required
def rassenka_upload(request):
    """Файл(лар), архив ёки папка: сақланади, ўқиш орқа фонда. Бир хил тўплам қайта юкланса — эскисига."""
    from jobs.archives import EXCEL_EXT, is_archive, safe_part
    from jobs.services import UploadError, _check_upload, _save
    from panel import conf
    files = request.FILES.getlist("file")
    if not files:
        return _reply(request, error="Файл танланг.")
    root = U.upload_dir() / f"up_{uuid.uuid4().hex}"
    rel = lambda p: p.relative_to(U.media()).as_posix()  # noqa: E731
    items, saved = [], []
    try:
        for n, f in enumerate(files[:MAX_FILES]):
            show = "/".join(safe_part(x) for x in f.name.replace("\\", "/").split("/") if x not in ("", ".", "..")) or f.name
            ext = PurePosixPath(f.name).suffix.lower()
            if is_archive(f.name):
                if f.size > conf.get("max_archive_mb"):
                    raise UploadError(f"{f.name}: архив жуда катта ({f.size // (1024 * 1024)} МБ)")
            elif ext in EXCEL_EXT:
                try:
                    _check_upload(f, f.name)
                except UploadError:
                    if len(files) == 1:
                        raise
                    continue  # папкада битта бузуқ файл — бошқалари юкланади
            else:
                continue  # папкадаги PDF, расм ва ҳ.к.
            dest = root / "src" / f"{n}{ext}"
            _save(f, dest)
            saved.append(dest)
            items.append([show, rel(dest), is_archive(f.name)])
        if not items:
            raise UploadError("Excel файл топилмади (.xls, .xlsx, .xlsm ёки улар солинган ZIP / RAR / 7z архив, ёки папка).")
    except UploadError as e:
        shutil.rmtree(root, ignore_errors=True)
        return _reply(request, error=str(e))
    sha1 = sha1_files(saved)
    old = Upload.objects.filter(sha1=sha1).exclude(status=Upload.Status.FAILED).first()
    if old is not None:
        shutil.rmtree(root, ignore_errors=True)
        messages.warning(request, f"Бу файллар аввал юкланган: «{old.title}». Қайта ёзилмади.")
        return _reply(request, url=reverse("panel:rassenka_upload_view", args=[old.pk]))
    folder = request.POST.get("folder", "").strip()[:200]
    title = folder or (files[0].name if len(items) == 1 else f"{len(items)} та файл")
    up = U.start_upload(items=items, root=rel(root), title=PurePosixPath(title.replace("\\", "/")).name or title,
                        user=request.user, sha1=sha1)
    audit(request, Event.Kind.ADMIN_BASE, detail=f"расценка: юкланди — «{up.title}», {len(items)} та файл")
    return _reply(request, url=reverse("panel:rassenka_upload_view", args=[up.pk]))


@staff_required
def rassenka_upload_status(request, pk):
    up = get_object_or_404(Upload, pk=pk)
    pr = {k: v for k, v in (up.progress or {}).items() if k in ("stage", "step", "done", "total", "file", "error")}
    return JsonResponse({"status": up.status, "stuck": U.stuck(up), **pr})


def _file_filter(qs, key):
    if key == "ok":
        return qs.filter(state=UploadFile.State.OK, n_works__gt=0)
    if key == "skip":
        return qs.filter(state=UploadFile.State.SKIP, n_works__gt=0)
    if key == "new":
        return qs.filter(n_new__gt=0)
    if key == "dup":
        return qs.exclude(dup="")
    if key == "empty":
        return qs.filter(n_works=0)
    return qs


@staff_required
def rassenka_upload_view(request, pk):
    up = get_object_or_404(Upload.objects.select_related("created_by"), pk=pk)
    fk = request.GET.get("f", "")
    fk = fk if fk in dict(FILE_FILTERS) else ""
    base = up.files.defer("works")
    counts = {k: _file_filter(base, k).count() for k, _ in FILE_FILTERS}
    page = Paginator(_file_filter(base, fk).order_by("-n_works", "name"), 100).get_page(request.GET.get("page"))
    return render(request, "panel/rassenka_upload.html", _rctx(
        request, "uploads", up=up, page=page, fk=fk, stuck=U.stuck(up), steps=READ_STEPS,
        filters=[(k, label, counts[k]) for k, label in FILE_FILTERS],
        sm=U.summary(up) if up.status in (Upload.Status.REVIEW, Upload.Status.DONE) else None,
        bad=(up.progress or {}).get("bad") or []))


@staff_required
def rassenka_upload_file(request, pk, fid):
    """Юкланган битта файлдаги ишлар: шифр, номи, бирлиги, ресурслар ва нормалари; базада йўқ шифр — «янги»."""
    up = get_object_or_404(Upload, pk=pk)
    f = get_object_or_404(UploadFile, pk=fid, upload=up)
    have = U.known_shifrs([w["shifr"] for w in f.works])
    q = search_text(request.GET.get("q", ""))
    works = []
    for w in f.works:
        if q and q not in search_text(w["shifr"] + " " + w["name"]):
            continue
        works.append({**w, "new": w["shifr"] not in have,
                      "main": [r for r in w["res"] if not r[6]], "extra": [r for r in w["res"] if r[6]]})
    page = Paginator(works, 40).get_page(request.GET.get("page"))
    return render(request, "panel/rassenka_upload_file.html", _rctx(
        request, "uploads", up=up, f=f, page=page, q=request.GET.get("q", "")[:100],
        cats={"I": "меҳнат", "J": "машина", "K": "материал", "L": "материал", "M": "материал"}))


@require_POST
@superuser_required
def rassenka_upload_act(request, pk):
    up = get_object_or_404(Upload, pk=pk)
    act = request.POST.get("act", "")
    back = reverse("panel:rassenka_upload_view", args=[up.pk])
    if request.POST.get("f"):
        back += "?" + urlencode({"f": request.POST["f"]})
    if act in ("ok", "skip"):
        if up.status != Upload.Status.REVIEW:
            messages.error(request, "Базага йиғилган юклашни ўзгартириш учун аввал «Базадан олиш»ни босинг.")
            return redirect(back)
        ids = [int(x) for x in request.POST.getlist("ids") if x.isdigit()]
        if request.POST.get("all") == "1":
            ids = list(_file_filter(up.files, request.POST.get("f", "")).values_list("id", flat=True))
        n = U.set_state(up, ids, act == "ok")
        messages.success(request, f"{n} та файл: «{'олинади' if act == 'ok' else 'олинмайди'}».")
    elif act == "commit":
        if up.status != Upload.Status.REVIEW:
            raise Http404
        out = U.commit(up)
        audit(request, Event.Kind.ADMIN_BASE,
              detail=f"расценка: «{up.title}» базага йиғилди — {out['files']} файл, {out['works']} иш, {out['rates']} расценка")
        messages.success(request, f"Базага йиғилди: {out['files']} та файлдан {out['works']} та иш, "
                                  f"{out['rates']} та расценка янгиланди.")
    elif act == "withdraw":
        if up.status != Upload.Status.DONE:
            raise Http404
        n = U.withdraw(up)
        audit(request, Event.Kind.ADMIN_BASE, detail=f"расценка: «{up.title}» базадан олинди ({n} файл)")
        messages.success(request, f"Базадан олинди: {n} та файлнинг ишлари. Юклаш яна «текширилмоқда».")
    elif act == "requeue":
        if up.status == Upload.Status.FAILED or U.stuck(up):
            U.requeue(up)
            messages.success(request, "Қайта ўқиш бошланди.")
    elif act == "delete":
        title = up.title
        U.delete_upload(up)
        audit(request, Event.Kind.ADMIN_BASE, detail=f"расценка: юклаш ўчирилди — «{title}»")
        messages.success(request, f"«{title}» ўчирилди.")
        return redirect("panel:rassenka_uploads")
    return redirect(back)


# ===================== статистика =====================
@staff_required
def rassenka_stats(request):
    """База: тўпламлар бўйича — расценка, очиқ, фарқли, сметалар; манбалар; энг кўп ишлатилганлари."""
    cfg = Config.get()
    pub_ids = set(B.public_qs(cfg).values_list("id", flat=True))
    names = book_names()
    rows = {}
    for rid, book, n_smeta, n_var in Rate.objects.values_list("id", "book", "n_smeta", "n_variants"):
        r = rows.setdefault(book, {"book": book, "name": names.get(book, ""), "n": 0, "open": 0, "var": 0, "uses": 0})
        r["n"] += 1
        r["open"] += rid in pub_ids
        r["var"] += bool(n_var)
        r["uses"] += n_smeta
    up_by_book = Counter(Rate.objects.filter(id__in=_upload_rates()).values_list("book", flat=True))
    books = sorted(rows.values(), key=lambda r: -r["n"])
    mx = max((r["n"] for r in books), default=0) or 1
    for r in books:
        r["w"] = round(r["n"] / mx * 100)
        r["wo"] = round(r["open"] / mx * 100)
        r["up"] = up_by_book.get(r["book"], 0)
    total = sum(r["n"] for r in books)
    src = {"smeta": RateJob.objects.filter(source="smeta", works__gt=0).count(),
           "upload": RateJob.objects.filter(source="upload", works__gt=0).count(),
           "owners": RateUse.objects.exclude(owner_id=None).values("owner_id").distinct().count()}
    dist = Counter()
    for n in Rate.objects.values_list("n_owners", flat=True):
        dist[min(n, 5)] += 1
    owners = [{"k": k, "label": f"{k}+" if k == 5 else str(k), "n": dist.get(k, 0),
               "w": round(dist.get(k, 0) / (max(dist.values(), default=0) or 1) * 100)} for k in range(1, 6)]
    top = list(Rate.objects.order_by("-n_smeta", "shifr").values("shifr", "name", "n_smeta", "n_owners")[:20])
    return render(request, "panel/rassenka_stats.html", _rctx(
        request, "stats", books=books, total=total, open=len(pub_ids), src=src, owners=owners, top=top,
        mode_label=mode_label(cfg), month=Rate.objects.filter(updated__gte=timezone.now() - dt.timedelta(days=30)).count()))


@staff_required
def rassenka_site(request):
    try:
        days = int(request.GET.get("d", 30))
    except ValueError:
        days = 30
    days = days if days in (7, 30, 90) else 30
    return render(request, "panel/rassenka_site.html", _rctx(request, "site", r=SS.report(days), days=days,
                                                            day_opts=[(7, "7 кун"), (30, "30 кун"), (90, "90 кун")]))


# ===================== сайтда кўриниш =====================
@staff_required
def rassenka_config(request):
    cfg = Config.get()
    if request.method == "POST":
        if not request.user.is_superuser:
            return redirect("panel:rassenka_config")
        mode = request.POST.get("site_mode", cfg.site_mode)
        if mode not in dict(SITE_MODES):
            mode = cfg.site_mode
        old = (cfg.site_mode, cfg.trust, cfg.top_n, cfg.note)
        cfg.site_mode = mode
        cfg.trust = _int(request.POST.get("trust"), cfg.trust, 1, 50)
        cfg.top_n = _int(request.POST.get("top_n"), cfg.top_n, 1, 1_000_000)
        cfg.note = request.POST.get("note") == "1"
        cfg.updated_by = request.user
        cfg.save()
        new = (cfg.site_mode, cfg.trust, cfg.top_n, cfg.note)
        if new != old:
            audit(request, Event.Kind.ADMIN_BASE,
                  detail=f"расценка: сайтда кўриниш — {mode_label(cfg)}; ёзув: {'бор' if cfg.note else 'йўқ'}")
        messages.success(request, f"Сақланди. Сайтда кирмаганларга: {B.public_qs(cfg).count()} та расценка.")
        return redirect("panel:rassenka_config")
    total = Rate.objects.count()
    preview = []
    for key, label in SITE_MODES:
        c = Config(site_mode=key, trust=cfg.trust, top_n=cfg.top_n)
        preview.append({"key": key, "label": label, "n": B.public_qs(c).count()})
    by_trust = [{"k": k, "n": Rate.objects.filter(n_owners__gte=k).count()} for k in (1, 2, 3, 5, 10)]
    return render(request, "panel/rassenka_config.html", _rctx(
        request, "config", cfg=cfg, total=total, preview=preview, by_trust=by_trust,
        n_open=B.public_qs(cfg).count(), mode_label=mode_label(cfg)))


def _int(v, default, lo, hi) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


# ===================== AI ёрдамчи: журнал, жавоблар, баҳолар, синонимлар =====================
@staff_required
def rassenka_ai(request):
    """AI ҳолати ва харажати; жавоблар ва баҳолар (тасдиқланган «тўғри» — кейинги сўровларда мисол); синонимлар.
    Ўзгартириш — фақат бош админ."""
    from ai import provider
    from ai import service as AI
    from ai.models import Answer, Call, Vote
    from rassenka.models import Synonym
    if request.method == "POST":
        if not request.user.is_superuser:
            return redirect("panel:rassenka_ai")
        act = request.POST.get("act", "")
        if act == "syn_add":
            term = " ".join(request.POST.get("term", "").lower().split())[:40]
            means = " ".join(request.POST.get("means", "").lower().split())[:120]
            if term and means:
                Synonym.objects.update_or_create(term=term, defaults={"means": means, "created_by": request.user})
                cache.delete("rassenka:syn")
                audit(request, Event.Kind.ADMIN_BASE, detail=f"расценка: синоним «{term}» → «{means}»")
                messages.success(request, f"Синоним сақланди: {term} → {means}")
        elif act == "syn_del":
            Synonym.objects.filter(pk=request.POST.get("id")).delete()
            cache.delete("rassenka:syn")
            messages.success(request, "Синоним ўчирилди.")
        elif act in ("confirm", "unconfirm"):
            Vote.objects.filter(pk=request.POST.get("id")).update(confirmed=act == "confirm")
            messages.success(request, "Мисол тасдиқланди." if act == "confirm" else "Тасдиқ олиб ташланди.")
        elif act == "forget":
            Answer.objects.filter(key=request.POST.get("key", "")).delete()
            messages.success(request, "Жавоб кешдан ўчирилди — кейинги сафар AI қайта ўйлайди.")
        return redirect("panel:rassenka_ai")
    now = timezone.localtime()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def stats(since):
        qs = Call.objects.filter(created__gte=since)
        agg = qs.filter(status=Call.Status.OK).aggregate(t_in=Sum("tokens_in"), t_out=Sum("tokens_out"), cost=Sum("cost"))
        by = dict(qs.values_list("status").annotate(n=Count("id")).order_by())
        return {"ok": by.get("ok", 0), "cache": by.get("cache", 0), "err": by.get("err", 0), "limit": by.get("limit", 0),
                "t_in": agg["t_in"] or 0, "t_out": agg["t_out"] or 0, "cost": agg["cost"] or 0}
    votes = Vote.objects.filter(task="rassenka").select_related("user")
    return render(request, "panel/rassenka_ai.html", _rctx(
        request, "ai", on=AI.is_on(), key_ok=provider.ready(), model=provider.model_name(),
        conf_on=bool(AI.conf("ai_on")), user_daily=AI.conf("ai_user_daily"), daily_calls=AI.conf("ai_daily_calls"),
        today=stats(day0), week=stats(day0 - dt.timedelta(days=6)),
        calls=Call.objects.select_related("user")[:30],
        answers=Answer.objects.filter(task="rassenka")[:30],
        bad=votes.filter(good=False)[:30], good=votes.filter(good=True)[:30],
        n_confirmed=votes.filter(good=True, confirmed=True).count(),
        synonyms=Synonym.objects.all()[:300]))
