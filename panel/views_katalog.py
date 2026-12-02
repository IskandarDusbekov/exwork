"""Панел → «Завод нархлари каталоги»: ишлаб чиқарувчилар каталоги (нарх базасидан алоҳида). Кўриш — ``is_staff``,
юклаш / вилоят танлаш / ўчириш — ``is_superuser`` (журналга ёзилади)."""
import shutil
import uuid
from pathlib import Path, PurePosixPath

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from katalog import services as K
from katalog.models import CURRENCIES, Edition, Offer, Sheet
from resbase.regions import REGION_LABELS, REGIONS

from .audit import log as audit
from .models import Event
from .views import _ctx, staff_required, superuser_required

MAX_FILES = 50
SHEET_ROWS = 1500  # Excel кўринишида биринчи шунча қатор (катта листда тез)


def _kctx(request, ktab, **kw):
    n_review = Edition.objects.filter(status=Edition.Status.REVIEW).count()
    return _ctx(request, "katalog", ktab=ktab, regions=REGIONS, region_labels=REGION_LABELS,
                currencies=CURRENCIES, n_review=n_review, **kw)


def _reply(request, *, error=None, url=None):
    """Юклаш формаси XHR билан юборади (фоиз кўринади) — JSON; JS'сиз — одатий redirect."""
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"error": error} if error else {"url": url}, status=400 if error else 200)
    if error:
        messages.error(request, error)
        return redirect("panel:katalog")
    return redirect(url)


@staff_required
def katalog_list(request):
    eds = (Edition.objects.annotate(n_offers=Count("offers", distinct=True))
           .select_related("created_by").order_by("-year", "-quarter", "-created"))
    for e in eds:
        e.n_sheets = e.sheets.count()
        e.n_need = e.sheets.filter(skip=False, n_offers__gt=0, region="").count()
        e.regions_set = sorted({REGION_LABELS.get(r, r) for r in e.sheets.exclude(region="").values_list("region", flat=True)})
    from katalog.models import Firm, Product
    live = K.live_offers()
    by_region = dict(live.values_list("region").annotate(n=Count("id")).values_list("region", "n"))
    top = max(by_region.values(), default=0)
    cover = [{"code": c, "label": l, "n": by_region.get(c, 0), "w": round(100 * by_region.get(c, 0) / top) if top else 0}
             for c, l in REGIONS]
    tiles = {"editions": len(eds), "offers": live.count(), "products": Product.objects.count(),
             "firms": Firm.objects.count(), "regions": sum(1 for x in cover if x["n"])}
    from katalog import stats as S
    se = S.editions()
    ov = S.overview(se[0], "offers") if se else None
    return render(request, "panel/katalog_list.html", _kctx(request, "list", editions=eds, tiles=tiles, cover=cover,
                                                            max_files=MAX_FILES, ov=ov, ov_ed=se[0] if se else None))


@require_POST
@superuser_required
def katalog_upload(request):
    """Файл(лар) ёки архив: сақланади, ўқиш орқа фонда. Бир хил файл қайта юкланса — эскисига йўналтирилади."""
    from jobs.archives import EXCEL_EXT, is_archive, safe_part
    from jobs.services import UploadError, _check_upload, _save
    from panel import conf
    files = request.FILES.getlist("file")
    if not files:
        return _reply(request, error="Файл танланг.")
    root = K.upload_dir() / f"up_{uuid.uuid4().hex}"
    rel = lambda p: p.relative_to(K.media()).as_posix()  # noqa: E731
    items, saved = [], []
    try:
        for n, f in enumerate(files[:MAX_FILES]):
            show = "/".join(safe_part(x) for x in f.name.replace("\\", "/").split("/") if x not in ("", ".", "..")) or f.name
            ext = PurePosixPath(f.name).suffix.lower()
            if is_archive(f.name):
                if f.size > conf.get("max_archive_mb"):
                    raise UploadError(f"{f.name}: архив жуда катта ({f.size // (1024 * 1024)} МБ)")
            elif ext in EXCEL_EXT:
                _check_upload(f, f.name)
            else:
                continue
            dest = root / "src" / f"{n}{ext}"
            _save(f, dest)
            saved.append(dest)
            items.append([show, rel(dest), is_archive(f.name)])
        if not items:
            raise UploadError("Excel файл топилмади (.xls, .xlsx, .xlsm ёки улар солинган ZIP / RAR / 7z архив).")
    except UploadError as e:
        shutil.rmtree(root, ignore_errors=True)
        return _reply(request, error=str(e))
    sha1 = K.sha1_files(saved)
    old = Edition.objects.filter(sha1=sha1).exclude(status=Edition.Status.FAILED).first()
    if old is not None:
        shutil.rmtree(root, ignore_errors=True)
        messages.warning(request, f"Бу файл аввал юкланган: «{old.title}». Қайта ёзилмади.")
        return _reply(request, url=reverse("panel:katalog_edition", args=[old.pk]))
    title = files[0].name if len(files) == 1 else f"{len(items)} та файл"
    ed = K.start_upload(items=items, root=rel(root), title=title, user=request.user, sha1=sha1)
    audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог: юкланди — «{ed.title}», {len(items)} та файл")
    return _reply(request, url=reverse("panel:katalog_edition", args=[ed.pk]))


@staff_required
def katalog_status(request, pk):
    ed = get_object_or_404(Edition, pk=pk)
    pr = {k: v for k, v in (ed.progress or {}).items() if k in ("stage", "step", "done", "total", "file", "error")}
    return JsonResponse({"status": ed.status, "stuck": K.stuck(ed), **pr})


READ_STEPS = [(1, "Архив очилмоқда"), (2, "Excel'га ўгириш"), (3, "Листлар ўқилмоқда"), (4, "Базага ёзиш")]
OFFER_FILTERS = [("", "ҳаммаси"), ("warn", "огоҳлантириши бор"), ("calc", "нархи ҳисобланган"), ("dup", "такрор")]


@staff_required
def katalog_edition(request, pk):
    ed = get_object_or_404(Edition, pk=pk)
    sheets = list(ed.sheets.all())
    sid = request.GET.get("s", "")
    cur = next((s for s in sheets if str(s.pk) == sid), None) or next((s for s in sheets if s.n_offers), None)
    view = request.GET.get("v", "xl") if request.GET.get("v", "xl") in ("xl", "rows") else "xl"
    page = None
    f = request.GET.get("f", "") if request.GET.get("f", "") in dict(OFFER_FILTERS) else ""
    q = request.GET.get("q", "").strip()[:100]
    if cur is not None and view == "rows":
        qs = cur.offers.select_related("firm", "product").order_by("row")
        if f == "warn":
            qs = qs.exclude(warn="")
        elif f == "calc":
            qs = qs.filter(calc=True)
        elif f == "dup":
            qs = qs.filter(dup=True)
        for w in K.search_text(q).split()[:8]:
            qs = qs.filter(product__search__contains=w)
        page = Paginator(qs, 100).get_page(request.GET.get("page"))
    pr = ed.progress or {}
    return render(request, "panel/katalog_edition.html", _kctx(
        request, "list", ed=ed, sheets=sheets, cur=cur, view=view, page=page, f=f, q=q, filters=OFFER_FILTERS,
        bad=pr.get("bad") or [], error=pr.get("error", ""), stuck=K.stuck(ed),
        quarters=[1, 2, 3, 4], need=[s for s in sheets if s.needs_region], steps=READ_STEPS))


@staff_required
def katalog_sheet_xl(request, pk):
    """Листнинг асл кўриниши (Excel каби) — кешдан."""
    from jobs import xlview
    sh = get_object_or_404(Sheet, pk=pk)
    path = K.media() / sh.view_path if sh.view_path else None
    if path is None or not path.is_file():
        return JsonResponse({"error": "Бу листнинг Excel нусхаси серверда йўқ."}, status=404)
    full = request.GET.get("all") == "1"
    n = xlview.MAX_ROWS if full else SHEET_ROWS
    data = xlview.cached(K.upload_dir() / "preview", f"{sh.pk}|{sh.sheet}|{n}|c", path,
                         lambda: xlview.render(path, sh.sheet, max_rows=n, col_attr=True))
    return JsonResponse({"html": data["html"], "truncated": data.get("truncated"), "rows": data.get("rows"),
                         "total_rows": data.get("total_rows"), "marks": _sheet_marks(sh)})


def _sheet_marks(sh) -> dict:
    """Excel кўринишидаги ранглар учун: ўқиш тартиби + ҳар нарх қаторининг ҳолати ва жорий нарх санаси."""
    lay = K.sheet_layout(sh)
    if not lay:
        return {}
    rows = {}
    for row, date, off, dup, warn in sh.offers.values_list("row", "date", "off", "dup", "warn"):
        state = "off" if off else "dup" if dup else "warn" if warn else "ok"
        rows[row] = [date.isoformat() if date else "", state]
    return {**lay, "offers": rows, "currency": sh.currency, "skip": sh.skip}


@require_POST
@superuser_required
def katalog_region(request, pk):
    """Листлар учун вилоят (бир ёки бир нечта): ``region_<sheet id>`` = код ёки ""."""
    ed = get_object_or_404(Edition, pk=pk)
    changed = []
    for sh in ed.sheets.all():
        key = f"region_{sh.pk}"
        if key not in request.POST:
            continue
        code = request.POST[key]
        if code and code not in REGION_LABELS:
            continue
        if code != sh.region:
            K.set_region(sh, code, request.user)
            changed.append(f"«{sh.sheet}» → {REGION_LABELS.get(code, 'танланмаган')}")
        skip = request.POST.get(f"skip_{sh.pk}") == "1"
        if f"skipf_{sh.pk}" in request.POST and skip != sh.skip:
            K.set_skip(sh, skip)
            changed.append(f"«{sh.sheet}» {'четлатилди' if skip else 'қайтарилди'}")
    if changed:
        audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог «{ed.title}»: " + "; ".join(changed)[:900])
        messages.success(request, f"Сақланди: {len(changed)} та ўзгариш.")
    nxt = request.POST.get("next", "")
    return redirect(nxt if nxt.startswith(reverse("panel:katalog")) else reverse("panel:katalog_edition", args=[ed.pk]))


@require_POST
@superuser_required
def katalog_period(request, pk):
    ed = get_object_or_404(Edition, pk=pk)
    y, q = request.POST.get("year", ""), request.POST.get("quarter", "")
    ed.year = int(y) if y.isdigit() and 2000 <= int(y) <= 2100 else None
    ed.quarter = int(q) if q in ("1", "2", "3", "4") else None
    ed.note = request.POST.get("note", "").strip()[:300]
    ed.save(update_fields=["year", "quarter", "note", "updated"])
    audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог «{ed.title}»: давр {ed.period or '—'}")
    messages.success(request, "Давр сақланди.")
    return redirect("panel:katalog_edition", ed.pk)


@require_POST
@superuser_required
def katalog_public(request, pk):
    """Нашрни сайтдаги очиқ «Каталог» қидирувига очиш / ёпиш (фақат ўқилган нашр)."""
    ed = get_object_or_404(Edition, pk=pk)
    on = request.POST.get("on") == "1"
    if on and ed.status not in (Edition.Status.READY, Edition.Status.REVIEW):
        messages.error(request, "Ўқиб бўлинмаган нашрни сайтда очиб бўлмайди.")
        return redirect("panel:katalog_edition", ed.pk)
    if on and not (ed.year and ed.quarter):
        messages.error(request, "Аввал нашрнинг йили ва чорагини белгиланг — сайтда шу кўринади.")
        return redirect("panel:katalog_edition", ed.pk)
    ed.public = on
    ed.save(update_fields=["public", "updated"])
    audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог «{ed.title}»: сайтда {'очилди' if on else 'ёпилди'}")
    messages.success(request, "Сайтда очилди — /katalog/ саҳифасида қидириш мумкин." if on else "Сайтдан олинди.")
    return redirect("panel:katalog_edition", ed.pk)


@require_POST
@superuser_required
def katalog_retry(request, pk):
    ed = get_object_or_404(Edition, pk=pk)
    if ed.status == Edition.Status.FAILED or K.stuck(ed):
        K.requeue(ed)
        audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог «{ed.title}»: қайта ўқиш")
    return redirect("panel:katalog_edition", ed.pk)


@require_POST
@superuser_required
def katalog_delete(request, pk):
    ed = get_object_or_404(Edition, pk=pk)
    title = ed.title
    K.delete_edition(ed)
    audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог: ўчирилди — «{title}»")
    messages.success(request, f"«{title}» ўчирилди.")
    return redirect("panel:katalog")


@staff_required
def katalog_search(request):
    g = request.GET
    q = g.get("q", "").strip()[:120]
    region = g.get("region", "") if g.get("region", "") in REGION_LABELS else ""
    currency = g.get("cur", "") if g.get("cur", "") in dict(CURRENCIES) else ""
    eds = list(Edition.objects.filter(status__in=(Edition.Status.READY, Edition.Status.REVIEW)))
    ed = next((e for e in eds if str(e.pk) == g.get("ed", "")), None)
    groups = K.search(q, region=region, currency=currency, edition=ed) if (q or region or ed) else []
    total = K.live_offers().count()
    return render(request, "panel/katalog_search.html", _kctx(
        request, "search", q=q, region=region, cur=currency, ed=ed, editions=eds, groups=groups, total=total))


# ===================== нархлар: нарх базасидаги каби маҳсулотлар рўйхати ва паспорт =====================
NARX_PER = (25, 50, 100)


def _nfilters(g, eds) -> dict:
    from katalog import browse as B
    ed = next((e for e in eds if str(e.pk) == g.get("ed", "")), None)
    per = int(g["per"]) if g.get("per", "").isdigit() and int(g["per"]) in NARX_PER else 50
    return {"ed": ed.pk if ed else "", "q": g.get("q", "").strip()[:100],
            "region": g.get("region", "") if g.get("region", "") in REGION_LABELS else "",
            "cur": g.get("cur", "") if g.get("cur", "") in dict(CURRENCIES) else "",
            "kind": g.get("kind", "") if g.get("kind", "") in B.KIND_LABELS else "",
            "flag": g.get("flag", "") if g.get("flag", "") in dict(B.FLAGS) else "",
            "sort": g.get("sort", "") if g.get("sort", "") in dict(B.SORTS) else "", "per": per}


def _nurl(f, **change) -> str:
    from django.utils.http import urlencode
    d = {**f, **change}
    return "?" + urlencode({k: v for k, v in d.items() if v and not (k == "per" and v == 50)})


@staff_required
def katalog_narx(request):
    """Маҳсулотлар: нашр (энг янгиси), вилоят, валюта, тур — паст / медиана / юқори, ой, завод сони, ўзгариш."""
    from katalog import browse as B
    eds = B.editions()
    f = _nfilters(request.GET, eds)
    ed = next((e for e in eds if e.pk == f["ed"]), None) or (eds[0] if eds else None)
    res = B.browse(ed, q=f["q"], region=f["region"], currency=f["cur"], kind=f["kind"], flag=f["flag"],
                   sort=f["sort"], eds=eds)
    page = Paginator(res["items"], f["per"]).get_page(request.GET.get("page"))
    pages = []
    if page.has_other_pages():
        last = 0
        for n in page.paginator.page_range:
            if n in (1, page.paginator.num_pages) or abs(n - page.number) <= 2:
                if last and n - last > 1:
                    pages.append({"n": None})
                pages.append({"n": n, "url": _nurl(f) + f"&page={n}"})
                last = n
    all_n = sum(res["kind_n"].values())
    live = K.live_offers().filter(edition=ed) if ed else Offer.objects.none()
    kpi = {"products": all_n if not (f["q"] or f["region"] or f["cur"]) else None,
           "offers": live.count(), "firms": live.values("firm_id").distinct().count(),
           "dates": sorted({d for s in (ed.sheets.all() if ed else []) for d in (s.dates or [])})}
    return render(request, "panel/katalog_narx.html", _kctx(
        request, "narx", f=f, ed=ed, eds=eds, prev=res["prev"], page=page, pages=pages, kpi=kpi, all_n=all_n,
        sorts=B.SORTS, per_page=NARX_PER, clear_url=reverse("panel:katalog_narx") + (_nurl({"ed": f["ed"]}) if f["ed"] else ""),
        ed_opts=[(e, _nurl(f, ed=e.pk if e != eds[0] else "", page="")) for e in eds],
        kind_cards=[{"k": k, "label": label, "n": res["kind_n"].get(k, 0), "url": _nurl(f, kind="" if f["kind"] == k else k)}
                    for k, label, _ in B.KINDS],
        url_all=_nurl(f, kind=""),
        region_any=_nurl(f, region=""),
        region_opts=[(k, label, res["region_n"][k], _nurl(f, region="" if f["region"] == k else k))
                     for k, label in REGIONS if res["region_n"].get(k)],
        cur_opts=[(k, label, res["cur_n"][k], _nurl(f, cur="" if f["cur"] == k else k))
                  for k, label in CURRENCIES if res["cur_n"].get(k)],
        flag_opts=[(k, label, res["flag_n"].get(k, 0), _nurl(f, flag="" if f["flag"] == k else k)) for k, label in B.FLAGS
                   if k not in ("changed", "new") or res["prev"]]))


@staff_required
def katalog_product(request, pk):
    """Маҳсулот паспорти: ҳар нашр, ҳар вилоят, ҳар завод — ойлар бўйича нархи ва файлдаги жойи."""
    from katalog import browse as B
    from katalog.models import Product
    p = get_object_or_404(Product, pk=pk)
    region = request.GET.get("region", "") if request.GET.get("region", "") in REGION_LABELS else ""
    data = B.passport(p, region=region)
    return render(request, "panel/katalog_product.html", _kctx(
        request, "narx", p=p, data=data, region=region, kind_label=B.KIND_LABELS.get(B.KIND_OF.get((p.sig or {}).get("kind", ""), "other")),
        back=request.GET.get("back", "") if request.GET.get("back", "").startswith(reverse("panel:katalog_narx")) else ""))


SMETA_FILTERS = [("found", "Топилганлар"), ("dear", "Сметада қиммат"), ("cheap", "Сметада арзон"),
                 ("partial", "Қисман мос"), ("elsewhere", "Бошқа вилоятда бор"), ("nomatch", "Каталогда йўқ"),
                 ("nosig", "Параметри ўқилмади"), ("all", "Ҳаммаси")]


@staff_required
def katalog_smeta(request):
    """Смета ↔ завод нархлари: ҳар материал қатори каталогдаги заводлар нархи билан (фақат далил)."""
    from jobs.models import Job
    from katalog import match as M
    g = request.GET
    job = None
    if g.get("job"):
        try:
            job = Job.objects.select_related("owner").get(pk=g["job"], status="done")
        except (Job.DoesNotExist, ValueError, Exception):  # noqa: BLE001 — нотўғри uuid
            raise Http404
    if job is None:
        q = g.get("q", "").strip()[:100]
        qs = Job.objects.filter(status="done").select_related("owner").order_by("-created")
        if q:
            qs = qs.filter(Q(local_name__icontains=q) | Q(owner__email__icontains=q) | Q(batch_label__icontains=q))
        page = Paginator(qs.only("id", "local_name", "created", "owner__email", "owner__first_name", "owner__last_name",
                                 "base_period", "sum_total", "batch_label"), 30).get_page(g.get("page"))
        return render(request, "panel/katalog_smeta.html", _kctx(request, "smeta", job=None, page=page, q=q))
    region = g.get("region", "") if g.get("region", "") in REGION_LABELS else ""
    eds = list(Edition.objects.filter(status__in=(Edition.Status.READY, Edition.Status.REVIEW))
               .order_by("-year", "-quarter", "-created"))
    ed = next((e for e in eds if str(e.pk) == g.get("ed", "")), None)
    rep = M.compare_job(job, region=region, edition=ed)
    for it in rep["rows"]:
        for k in ("gap", "pos", "diff", "stat"):
            it.setdefault(k, None)
        m = it["match"]
        it["cls"] = ("nosig" if not it["sig"] and not m else "nomatch" if not m else
                     "elsewhere" if not m.get("used") else "partial" if m["quality"] == "partial" else
                     "dear" if it["pos"] == "high" else "cheap" if it["pos"] == "low" else "found")
    counts = {}
    for it in rep["rows"]:
        counts[it["cls"]] = counts.get(it["cls"], 0) + 1
    counts["found"] = sum(counts.get(k, 0) for k in ("found", "dear", "cheap"))
    counts["all"] = len(rep["rows"])
    audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог: смета солиштирилди — «{job.local_name}»")
    return render(request, "panel/katalog_smeta.html", _kctx(
        request, "smeta", job=job, rep=rep, s=rep["summary"], editions=eds, ed=rep["edition"], region=rep["region"],
        filters=SMETA_FILTERS, counts=counts, quality=M.QUALITY))


# ===================== статистика: вилоятлар харитаси =====================
@staff_required
def katalog_stats(request):
    """Танланган нашр (одатда энг янгиси) бўйича: харита, рейтинг, танланган вилоят тафсилоти."""
    from django.utils.http import urlencode

    from katalog import stats as S
    g = request.GET
    eds = S.editions()
    ed = next((e for e in eds if str(e.pk) == g.get("ed", "")), None) or (eds[0] if eds else None)
    m = g.get("m", "") if g.get("m", "") in {k for k, *_ in S.METRICS} else "offers"
    r = g.get("r", "") if g.get("r", "") in REGION_LABELS else ""
    ov = S.overview(ed, m, r)

    def url(**ch):
        d = {"ed": ed.pk if ed and eds and ed != eds[0] else "", "m": m if m != "offers" else "", "r": r, **ch}
        return "?" + urlencode({k: v for k, v in d.items() if v})
    for x in ov["regions"]:
        x["url"] = url(r="" if x["code"] == r else x["code"])
    sel = next((x for x in ov["regions"] if x["code"] == r), None)
    return render(request, "panel/katalog_stats.html", _kctx(
        request, "stats", ov=ov, ed=ed, m=m, sel=sel, metric={k: (t, d) for k, t, d in S.METRICS}[m],
        detail=S.region_detail(ed, r, ov["ratios"]) if sel and ed else None,
        ed_opts=[(e, url(ed=e.pk if e != eds[0] else "", r=r)) for e in eds],
        metric_opts=[(k, t, d, url(m=k if k != "offers" else "")) for k, t, d in S.METRICS], clear_region=url(r="")))


# ===================== сайтдаги очиқ каталог: ким келди, нимани қидирди =====================
@staff_required
def katalog_site(request):
    """/katalog/ статистикаси (кунлик жамланма, katalog/sitestats.py): ташрифлар, манбалар, энг кўп қидирилган ва
    топилмаган 10 та, саҳифада қанча вақт қолди."""
    from katalog import sitestats as S
    d = request.GET.get("d", "")
    days = int(d) if d in ("7", "30", "90") else 30
    return render(request, "panel/katalog_site.html", _kctx(
        request, "site", r=S.report(days), day_opts=[(7, "7 кун"), (30, "30 кун"), (90, "90 кун")]))


# ===================== тозалаш ва кўриб чиқиш =====================
@staff_required
def katalog_clean(request):
    from katalog import stats as S
    from katalog import storage
    g = request.GET
    eds = S.editions()
    ed = next((e for e in eds if str(e.pk) == g.get("ed", "")), None)
    kind = g.get("k", "") if g.get("k", "") in S.REVIEW_KINDS else "out"
    region = g.get("region", "") if g.get("region", "") in REGION_LABELS else ""
    q = g.get("q", "").strip()[:100]
    qs, extra = S.review_qs(kind, edition=ed, region=region, q=q)
    page = Paginator(qs, 100).get_page(g.get("page"))
    for o in page:
        o.med, o.ratio = extra.get(o.pk, (None, None))
    keep = g.copy()
    keep.pop("page", None)
    return render(request, "panel/katalog_clean.html", _kctx(
        request, "clean", files=storage.plan(), page=page, total=qs.count(), kind=kind, kinds=S.REVIEW_KINDS,
        counts=S.review_counts(ed), editions=eds, ed=ed, region=region, q=q, qkeep=keep.urlencode()))


@require_POST
@superuser_required
def katalog_clean_files(request):
    from katalog import storage
    keys = request.POST.getlist("key")
    if not keys:
        messages.error(request, "Нимани тозалашни белгиланг.")
        return redirect("panel:katalog_clean")
    freed = storage.cleanup(keys)
    audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог: файллар тозаланди — {storage.human(freed)}")
    messages.success(request, f"Тозаланди: {storage.human(freed)} бўшади.")
    return redirect("panel:katalog_clean")


@require_POST
@superuser_required
def katalog_clean_offers(request):
    """Белгиланган нархларни ҳисобдан чиқариш (``off``) ёки қайтариш — ўчирилмайди."""
    P = request.POST
    back = reverse("panel:katalog_clean") + (("?" + P["qs"]) if P.get("qs") else "") + "#review"
    ids = [int(x) for x in P.getlist("id") if x.isdigit()][:1000]
    off = P.get("do") == "off"
    if not ids:
        messages.error(request, "Нарх танланмаган.")
        return redirect(back)
    n = Offer.objects.filter(pk__in=ids, off=not off).update(off=off)
    audit(request, Event.Kind.ADMIN_BASE, detail=f"каталог: {n} та нарх {'ҳисобдан чиқарилди' if off else 'қайтарилди'}")
    messages.success(request, f"{n} та нарх {'ҳисобдан чиқарилди — қидирув, статистика ва смета солиштиришга кирмайди' if off else 'ҳисобга қайтарилди'}.")
    return redirect(back)
