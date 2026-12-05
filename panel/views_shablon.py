"""Панел → «Шаблонлар»: кутубхона (фақат админ тўлдиради) — рўйхат, яратиш/тахрирлаш, файл юклаш ва янги версия
(эскиси архивда), чоп этиш/қоралама, ўчириш (икки босқичли тасдиқ), статистика, тоифалар.
Кўриш — ``is_staff``, ўзгартириш — фақат ``is_superuser`` (журналга ёзилади). Сайт қисми — ``jobs/views_shablon.py``."""
from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST

from shablon import services as S
from shablon.models import AUDIENCES, BRIDGES, Category, Shablon, ShablonFile
from shablon.templatetags.shablon_tags import CACHE_KEY as OPEN_KEY

from .audit import log as audit
from .models import Event
from .views import _ctx, staff_required, superuser_required

DELETE_WORD = "ЎЧИРИЛСИН"


def _sctx(request, stab, **kw):
    return _ctx(request, "shablon", stab=stab, n_draft=Shablon.objects.filter(status=Shablon.Status.DRAFT).count(), **kw)


def _log(request, text):
    audit(request, Event.Kind.ADMIN_BASE, detail=f"шаблон: {text}"[:500])


def _changed():
    cache.delete(OPEN_KEY)


def _filters(get) -> dict:
    st = get.get("status", "")
    ac = get.get("access", "")
    return {"q": " ".join(get.get("q", "").split())[:100], "cat": get.get("cat", "")[:80],
            "status": st if st in Shablon.Status.values else "", "access": ac if ac in Shablon.Access.values else ""}


@staff_required
def shablon_list(request):
    f = _filters(request.GET)
    qs = Shablon.objects.select_related("category").annotate(n_files=Count("files", filter=Q(files__archived=False)))
    for w in f["q"].split()[:6]:
        qs = qs.filter(Q(title__icontains=w) | Q(description__icontains=w) | Q(slug__icontains=w))
    if f["cat"]:
        qs = qs.filter(category__isnull=True) if f["cat"] == "-" else qs.filter(category__slug=f["cat"])
    if f["status"]:
        qs = qs.filter(status=f["status"])
    if f["access"]:
        qs = qs.filter(access=f["access"])
    page = Paginator(qs.order_by("-updated"), 50).get_page(request.GET.get("page"))
    qd = urlencode({k: v for k, v in f.items() if v})
    return render(request, "panel/shablon_list.html", _sctx(
        request, "list", page=page, f=f, qd=qd, cats=Category.objects.all(),
        statuses=Shablon.Status.choices, accesses=Shablon.Access.choices,
        kpi={"all": Shablon.objects.count(), "pub": Shablon.objects.filter(status=Shablon.Status.PUBLISHED).count(),
             "files": ShablonFile.objects.filter(archived=False).count()}))


def _form_ctx(request, sh, **kw):
    return _sctx(request, "edit" if sh is None or not sh.pk else "item", sh=sh, cats=Category.objects.all(),
                 audiences=AUDIENCES, bridges=BRIDGES, accesses=Shablon.Access.choices, statuses=Shablon.Status.choices,
                 max_mb=S.max_bytes() // (1024 * 1024), allowed=".docx,.xlsx,.pdf,.doc,.xls", delete_word=DELETE_WORD, **kw)


def _apply(request, sh: Shablon) -> list:
    """Формадаги майдонлар → ``sh`` (сақламайди). Қайтади: хатолар."""
    p = request.POST
    errors = []
    sh.title = " ".join(p.get("title", "").split())[:200]
    if not sh.title:
        errors.append("Номи бўш бўлмасин")
    sh.description = (p.get("description", "") or "").strip()[:5000]
    cat = p.get("category", "")
    sh.category = Category.objects.filter(pk=cat).first() if cat.isdigit() else None
    sh.audience = [a for a, _l in AUDIENCES if a in p.getlist("audience")]
    sh.access = p.get("access") if p.get("access") in Shablon.Access.values else Shablon.Access.USER
    sh.status = p.get("status") if p.get("status") in Shablon.Status.values else Shablon.Status.DRAFT
    sh.bridge = p.get("bridge") if p.get("bridge") in dict(BRIDGES) else ""
    slug = p.get("slug", "").strip()
    if slug:
        from django.utils.text import slugify
        clean = slugify(slug)[:120]
        if not clean:
            errors.append("URL номи фақат лотин ҳарф, рақам ва «-» дан иборат бўлсин")
        elif Shablon.objects.filter(slug=clean).exclude(pk=sh.pk).exists():
            errors.append(f"«{clean}» URL номи банд")
        sh.slug = clean
    elif not sh.slug:
        sh.slug = S.unique_slug(sh.title, sh.pk)
    return errors


def _save_files(request, sh) -> list:
    errors = []
    for up in request.FILES.getlist("files"):
        try:
            f = S.add_file(sh, up, request.user)
            _log(request, f"«{sh.title}» — файл юкланди: {f.name}")
        except S.FileError as e:
            errors.append(str(e))
    return errors


@staff_required
def shablon_new(request):
    sh = Shablon(access=Shablon.Access.USER, status=Shablon.Status.DRAFT)
    if request.method == "POST":
        if not request.user.is_superuser:
            raise Http404
        errors = _apply(request, sh)
        if errors:
            return render(request, "panel/shablon_edit.html", _form_ctx(request, sh, errors=errors), status=400)
        sh.created_by = request.user
        sh.save()
        errs = _save_files(request, sh)
        _log(request, f"яратилди «{sh.title}»")
        _changed()
        for e in errs:
            messages.error(request, e)
        messages.success(request, "Шаблон сақланди" + (" (қоралама — сайтда кўринмайди)" if not sh.published else ""))
        return redirect("panel:shablon_item", pk=sh.pk)
    return render(request, "panel/shablon_edit.html", _form_ctx(request, sh))


@staff_required
def shablon_item(request, pk):
    sh = get_object_or_404(Shablon.objects.select_related("category", "created_by"), pk=pk)
    if request.method == "POST":
        if not request.user.is_superuser:
            raise Http404
        old_status = sh.status
        errors = _apply(request, sh)
        if errors:
            return render(request, "panel/shablon_edit.html", _form_ctx(request, sh, errors=errors, **_files_ctx(sh)),
                          status=400)
        sh.save()
        errs = _save_files(request, sh)
        _log(request, f"ўзгартирилди «{sh.title}»" + (f" ({old_status} → {sh.status})" if old_status != sh.status else ""))
        _changed()
        for e in errs:
            messages.error(request, e)
        messages.success(request, "Сақланди")
        return redirect("panel:shablon_item", pk=sh.pk)
    return render(request, "panel/shablon_edit.html", _form_ctx(request, sh, **_files_ctx(sh)))


def _files_ctx(sh) -> dict:
    cur = list(sh.current_files())
    arch = {}
    for f in sh.files.filter(archived=True).order_by("-version"):
        arch.setdefault(f.slot, []).append(f)
    for f in cur:
        f.old = arch.pop(f.slot, [])
    orphans = [x for lst in arch.values() for x in lst]  # охирги версияси ўчирилган файлларнинг архиви
    days = list(sh.days.all()[:30])
    return {"files": cur, "orphans": orphans, "days": days}


@require_POST
@superuser_required
def shablon_status(request, pk):
    sh = get_object_or_404(Shablon, pk=pk)
    new = request.POST.get("status")
    if new in Shablon.Status.values and new != sh.status:
        sh.status = new
        sh.save(update_fields=["status", "updated"])
        _log(request, f"«{sh.title}» → {sh.get_status_display()}")
        _changed()
        messages.success(request, f"«{sh.title}»: {sh.get_status_display().lower()}")
    back = request.POST.get("back", "")
    if back.startswith("/") and not back.startswith("//") and url_has_allowed_host_and_scheme(back, None):
        return redirect(back)
    return redirect("panel:shablon_list")


@require_POST
@superuser_required
def shablon_file_version(request, pk, fid):
    sh = get_object_or_404(Shablon, pk=pk)
    f = get_object_or_404(ShablonFile, pk=fid, shablon=sh, archived=False)
    up = request.FILES.get("file")
    if not up:
        messages.error(request, "Файл танланмади")
    else:
        try:
            new = S.add_file(sh, up, request.user, replace=f)
            _log(request, f"«{sh.title}» — {new.name}: {new.version}-версия")
            messages.success(request, f"{new.name}: {new.version}-версия юкланди, олдингиси архивда")
        except S.FileError as e:
            messages.error(request, str(e))
    return redirect("panel:shablon_item", pk=sh.pk)


@require_POST
@superuser_required
def shablon_file_archive(request, pk, fid):
    """Файлни сайтдан олиш (архивга) ёки архивдагини қайта тиклаш (ўша ўриннинг жорий версияси бўлади)."""
    sh = get_object_or_404(Shablon, pk=pk)
    f = get_object_or_404(ShablonFile, pk=fid, shablon=sh)
    if f.archived:
        sh.files.filter(slot=f.slot, archived=False).update(archived=True)
        f.archived = False
        f.save(update_fields=["archived"])
        _log(request, f"«{sh.title}» — архивдан қайтарилди: {f.name} v{f.version}")
        messages.success(request, f"{f.name} ({f.version}-версия) сайтга қайтди")
    else:
        f.archived = True
        f.save(update_fields=["archived"])
        _log(request, f"«{sh.title}» — архивга олинди: {f.name}")
        messages.success(request, f"{f.name} сайтдан олинди (архивда сақланади)")
    return redirect("panel:shablon_item", pk=sh.pk)


@staff_required
def shablon_file_get(request, pk, fid):
    """Панелдан файлни (архивдагисини ҳам) юклаб олиш — брендсиз, асл ҳолича."""
    f = get_object_or_404(ShablonFile, pk=fid, shablon_id=pk)
    try:
        path = S.file_path(f)
    except FileNotFoundError:
        raise Http404 from None
    if not path.is_file():
        raise Http404
    return FileResponse(open(path, "rb"), as_attachment=True, filename=f.name,
                        content_type=S.MIME.get(f.ext, "application/octet-stream"))


@require_POST
@superuser_required
def shablon_delete(request, pk):
    sh = get_object_or_404(Shablon, pk=pk)
    word = " ".join(request.POST.get("confirm", "").upper().replace("Ё", "Е").split())  # i18n: ok — Ё = Е
    if word != DELETE_WORD.replace("Ё", "Е"):  # i18n: ok
        messages.error(request, f"Ўчириш учун «{DELETE_WORD}» деб ёзинг")
        return redirect("panel:shablon_item", pk=sh.pk)
    title, n = sh.title, sh.files.count()
    S.delete_files(sh)
    sh.delete()
    _log(request, f"ўчирилди «{title}» ({n} та файл, архив билан)")
    _changed()
    messages.success(request, f"«{title}» ўчирилди")
    return redirect("panel:shablon_list")


@staff_required
def shablon_stats(request):
    days = 30 if request.GET.get("d") != "7" else 7
    st = S.period_stats(days)
    all_time = Shablon.objects.order_by("-downloads", "-views")[:15]
    return render(request, "panel/shablon_stats.html", _sctx(request, "stats", st=st, days=days, all_time=all_time))


@staff_required
def shablon_cats(request):
    if request.method == "POST":
        if not request.user.is_superuser:
            raise Http404
        p = request.POST
        act = p.get("act")
        if act == "add":
            name = " ".join(p.get("name", "").split())[:120]
            if name:
                from web.translit import to_latin
                from django.utils.text import slugify
                base = slugify(to_latin(name))[:70] or "toifa"
                slug, i = base, 2
                while Category.objects.filter(slug=slug).exists():
                    slug, i = f"{base}-{i}", i + 1
                top = Category.objects.order_by("-order").values_list("order", flat=True).first() or 0
                Category.objects.create(name=name, slug=slug, order=top + 10)
                _log(request, f"тоифа қўшилди «{name}»")
        elif act == "save":
            for c in Category.objects.all():
                name = " ".join(p.get(f"name_{c.pk}", c.name).split())[:120]
                order = p.get(f"order_{c.pk}", "")
                c.name = name or c.name
                c.order = int(order) if order.isdigit() else c.order
                c.save()
            _log(request, "тоифалар ўзгартирилди")
        elif act == "delete":
            c = Category.objects.filter(pk=p.get("pk")).first()
            if c:
                n = c.items.count()
                c.delete()
                _log(request, f"тоифа ўчирилди «{c.name}» ({n} та шаблон тоифасиз қолди)")
                messages.success(request, f"«{c.name}» ўчирилди" + (f" — {n} та шаблон тоифасиз қолди" if n else ""))
        _changed()
        return redirect("panel:shablon_cats")
    cats = Category.objects.annotate(n=Count("items"))
    return render(request, "panel/shablon_cats.html", _sctx(request, "cats", cats=cats))
