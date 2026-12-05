"""Сайтдаги «Шаблонлар» (/shablonlar/): AKT, Ф-2/Ф-3, М-29, ижро ҳужжатлари намуналари (``shablon`` app).

Қоида: жавоб бепул, иш пуллик. Номи, тавсифи ва кўриниши — ҳаммага очиқ (Google ҳам ўқийди); юклаб олиш —
шаблоннинг ``access`` бўйича: ҳаммага ёки рўйхатдан ўтганларга. Қоралама (``draft``) — 404.
Файл очиқ URL'да эмас: фақат шу ердаги view орқали, рухсат текширилиб."""
from urllib.parse import quote

from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from accounts.throttle import client_ip
from shablon import services as S
from shablon.models import AUDIENCES, Category, Shablon, ShablonFile

RATE_WINDOW = 600
RATE_ANON, RATE_USER = 120, 400  # шу ойнада нечта саҳифа / юклаб олиш


def _limited(request) -> bool:
    key = f"shablon:rate:{client_ip(request) or '?'}"
    n = cache.get(key, 0) + 1
    cache.set(key, n, RATE_WINDOW)
    return n > (RATE_USER if request.user.is_authenticated else RATE_ANON)


def published():
    return Shablon.objects.filter(status=Shablon.Status.PUBLISHED)


def _url(**kw) -> str:
    return "?" + urlencode({k: v for k, v in kw.items() if v}) if any(kw.values()) else "?"


def audience_label(key: str) -> str:
    return {"smetachi": _("Смета­чи"), "pto": _("ПТО"), "texnazor": _("Техназор"), "quruvchi": _("Қурувчи / фирма"),
            "buxgalter": _("Бухгалтер")}.get(key, key)


@login_not_required
@require_safe
def shablon_list(request):
    g = request.GET
    q = " ".join(g.get("q", "").split())[:100]
    cat = g.get("cat", "")[:80]
    aud = g.get("aud", "") if g.get("aud", "") in dict(AUDIENCES) else ""
    # кутубхона кичик (юзлаб шаблон): қидирув ва аудитория фильтри Python'да — кирилл ҳарфлар ҳар қандай базада
    # катта-кичикдан қатъи назар топилади, JSON рўйхат ҳам
    rows = list(published().select_related("category").order_by("-downloads", "title"))
    words = [w.casefold() for w in q.split()[:6]]
    if words:
        rows = [s for s in rows if all(w in f"{s.title} {s.description}".casefold() for w in words)]
    if aud:
        rows = [s for s in rows if aud in s.audience]
    counts = {}
    for s in rows:
        if s.category_id:
            counts[s.category.slug] = counts.get(s.category.slug, 0) + 1
    items = [s for s in rows if s.category and s.category.slug == cat] if cat else rows
    cats = [{"slug": c.slug, "name": c.name, "n": counts.get(c.slug, 0), "on": c.slug == cat,
             "url": _url(q=q, cat="" if c.slug == cat else c.slug, aud=aud)}
            for c in Category.objects.all() if counts.get(c.slug)]
    auds = [{"key": k, "label": audience_label(k), "on": k == aud, "url": _url(q=q, cat=cat, aud="" if k == aud else k)}
            for k, _l in AUDIENCES]
    decorate(items)
    ctx = {"items": items, "q": q, "cat": cat, "aud": aud, "cats": cats, "auds": auds,
           "all_url": _url(q=q, aud=aud), "clear_url": reverse("shablon_list"), "total": len(items),
           "description": _("Қурилиш ҳужжатлари шаблонлари: яширин ишлар далолатномаси (АКТ), Ф-2, Ф-3, М-29, ижро "
                            "ҳужжатлари — Word ва Excel намуналари, тавсифи ва кўриниши билан.")}
    return render(request, "jobs/shablon_list.html", ctx)


def decorate(items) -> None:
    """Карточка учун: муқова (биринчи Word/Excel файлдан), файл турлари, аудитория номлари."""
    by_sh = {}
    for f in ShablonFile.objects.filter(shablon__in=items, archived=False).order_by("order", "id"):
        by_sh.setdefault(f.shablon_id, []).append(f)
    for s in items:
        files = by_sh.get(s.pk, [])
        s.n_files = len(files)
        s.kinds = sorted({S.KIND_LABEL.get(f.ext, f.ext.upper()) for f in files})
        main = next((f for f in files if f.ext in ("docx", "xlsx")), files[0] if files else None)
        s.main_ext = main.ext if main else ""
        s.cover = S.cover(main) if main and main.ext in ("docx", "xlsx") else {"kind": "none"}
        s.aud_labels = [audience_label(a) for a in s.audience]


def _get(slug) -> Shablon:
    sh = get_object_or_404(Shablon.objects.select_related("category"), slug=slug)
    if not sh.published:
        raise Http404
    return sh


def can_download(sh: Shablon, user) -> bool:
    return sh.access == Shablon.Access.ALL or user.is_authenticated


@login_not_required
@require_safe
def shablon_detail(request, slug):
    sh = _get(slug)
    if _limited(request):
        return render(request, "jobs/shablon_detail.html", {"sh": sh, "blocked": True}, status=429)
    try:
        S.count_view(sh)
    except Exception:  # noqa: BLE001 — статистика саҳифани бузмайди
        pass
    files = list(sh.current_files())
    for f in files:
        f.kind_label = S.KIND_LABEL.get(f.ext, f.ext.upper())
    shown = next((f for f in files if f.ext in ("xlsx", "docx")), None)
    ctx = {"sh": sh, "files": files, "can": can_download(sh, request.user),
           "aud_labels": [audience_label(a) for a in sh.audience],
           "preview": S.preview(shown) if shown else {"kind": "none"}, "preview_file": shown,
           "login_url": reverse("login") + "?" + urlencode({"next": request.get_full_path()}),
           "register_url": reverse("register") + "?" + urlencode({"next": request.get_full_path()}),
           "description": (" ".join(sh.description.split())[:155] if sh.description else sh.title),
           "related": _related(sh)}
    return render(request, "jobs/shablon_detail.html", ctx)


def _related(sh) -> list:
    """Ўнг устундаги «Ўхшаш шаблонлар»: аввал шу тоифадагилари, кейин бошқа машҳурлари (жами 8 та)."""
    rel = list(published().filter(category=sh.category).exclude(pk=sh.pk).order_by("-downloads")[:8]) if sh.category_id else []
    if len(rel) < 8:
        rel += list(published().exclude(pk__in=[sh.pk, *[r.pk for r in rel]]).order_by("-downloads")[:8 - len(rel)])
    decorate(rel)
    return rel


@login_not_required
@require_safe
def shablon_file(request, slug, fid):
    sh = _get(slug)
    f = get_object_or_404(ShablonFile, pk=fid, shablon=sh, archived=False)
    if not can_download(sh, request.user):
        return redirect(reverse("login") + "?" + urlencode({"next": reverse("shablon_detail", args=[sh.slug])}))
    if _limited(request):
        return HttpResponse(status=429)
    try:
        data = S.download_bytes(f)
    except (FileNotFoundError, OSError):
        raise Http404 from None
    try:
        S.count_download(sh, f)
    except Exception:  # noqa: BLE001
        pass
    resp = HttpResponse(data, content_type=S.MIME.get(f.ext, "application/octet-stream"))
    resp["Content-Disposition"] = f"attachment; filename*=utf-8''{quote(S.download_name(f))}"
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "private, no-store"
    return resp
