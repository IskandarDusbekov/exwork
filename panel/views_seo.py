"""SEO: панелдаги созлаш саҳифаси ва очиқ манзиллар — /robots.txt, /sitemap.xml, /og-image (panel.seo)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.html import escape
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET, require_POST

from . import seo
from .audit import log as audit
from .models import Event
from .views import _ctx, staff_required, superuser_required

# Қидирувга керак бўлмаган (кирилгандан кейинги) бўлимлар. Панел манзили бу ерга ЁЗИЛМАЙДИ — у сир.
# кириш ва рўйхат саҳифалари қидирувга керак эмас: ботлар (Semrush ва б.) уларни кунига минглаб марта сўрарди
PRIVATE = ("/login/", "/register/", "/password/", "/api/", "/account/", "/dashboard/", "/object/", "/job/", "/folder/", "/texnazor/",
           "/calc/", "/help/", "/delete/", "/rename/")


def public_pages():
    """sitemap.xml даги саҳифалар: (манзил, муҳимлиги)."""
    pages = [(reverse("index"), "1.0")]
    # блог: видео дарслар (бўлимлари билан) ва мақолалар — қидирув тизими ҳар бирини алоҳида саҳифа сифатида кўради
    from jobs import site
    from .models import Category, Post
    from jobs.views_katalog import public_editions
    if public_editions():
        pages.append((reverse("katalog_public"), "0.9"))
    from rassenka.browse import public_qs
    pub = public_qs()
    if pub.exists():  # расценкалар: рўйхат ва сайтда очиқлари (панел «Сайтда кўриниш» бўйича)
        pages.append((reverse("rassenka_public"), "0.9"))
        pages += [(reverse("rassenka_rate", args=[s]), "0.5") for s in
                  pub.order_by("-n_smeta").values_list("shifr", flat=True)[:5000]]
    from shablon.models import Shablon
    sh = Shablon.objects.filter(status=Shablon.Status.PUBLISHED)
    if sh.exists():  # шаблонлар кутубхонаси: рўйхат ва фақат чоп этилганлари
        pages.append((reverse("shablon_list"), "0.8"))
        pages += [(reverse("shablon_detail", args=[slug]), "0.6", upd.date().isoformat())
                  for slug, upd in sh.values_list("slug", "updated")]
    from prochie.templatetags.prochie_tags import is_open as prochie_open
    if prochie_open():
        pages.append((reverse("prochie"), "0.8"))
    from bozor.models import live_qs
    from bozor.services import is_open as bozor_open
    if bozor_open():
        pages.append((reverse("bozor_list"), "0.8"))
        pages += [(reverse("bozor_detail", args=[pk]), "0.5", upd.date().isoformat())
                  for pk, upd in live_qs().values_list("pk", "updated")[:2000]]
    pages += [(reverse("guide"), "0.8"), (reverse("blog"), "0.8"), (reverse("about_us"), "0.6"), (reverse("terms"), "0.3"), (reverse("privacy"), "0.3")]
    for sec in site.video_sections():
        pages += [(reverse("blog_video", args=[v["id"]]), "0.6", v.get("added") or "") for v in sec["videos"]]
    pages += [(reverse("blog_post", args=[slug]), "0.7", upd.date().isoformat())
              for slug, upd in Post.objects.filter(published=True).values_list("slug", "updated")]
    pages += [(reverse("blog_category", args=[slug]), "0.6") for slug in
              Category.objects.filter(posts__published=True).distinct().values_list("slug", flat=True)]
    return pages


@staff_required
def seo_page(request):
    v = seo.values()
    groups = [{"key": g, "title": t, "desc": d, "fields": [{"f": f, "value": v[f.key]} for f in seo.FIELDS if f.group == g]}
              for g, t, d in seo.GROUPS]
    base = request.build_absolute_uri("/").rstrip("/")
    n = len(v["description"])
    checks = [  # (номи, жойидами, изоҳ — фақат керак бўлганда)
        ("Қидирувда кўринишга рухсат", v["index"], "" if v["index"] else "Ёпиқ — Google ва Yandex сайтни натижага қўшмайди"),
        ("Google тасдиқлаш коди", bool(v["google"]), "" if v["google"] else "Search Console'дан олинг"),
        ("Яндекс тасдиқлаш коди", bool(v["yandex"]), "" if v["yandex"] else "Вебмастер'дан олинг"),
        ("Ижтимоий тармоқ расми", bool(seo.image_path()), "" if seo.uploaded_image() or not seo.image_path() else "сайтнинг стандарт расми"),
        ("Ташриф статистикаси", bool(v["ga"] or v["metrika"]), "" if v["ga"] or v["metrika"] else "Ихтиёрий: Google Analytics ёки Метрика"),
        ("Тавсиф узунлиги", 70 <= n <= 160, f"{n} белги — яхшиси 70–160"),
    ]
    return render(request, "panel/seo.html", _ctx(
        request, "seo", groups=groups, v=v, checks=checks, base=base, host=request.get_host(),
        robots_url=base + reverse("robots_txt"), sitemap_url=base + reverse("sitemap_xml"),
        image_url=reverse("og_image") if seo.image_path() else "", image_custom=bool(seo.uploaded_image()), updated=parse_datetime(v["updated"] or "") if v["updated"] else None,
        pages=[base + p[0] for p in public_pages()]))


@require_POST
@superuser_required
def seo_save(request):
    new = {}
    try:
        for f in seo.FIELDS:
            new[f.key] = seo.clean(f, request.POST.get(f.key, ""))
        new["index"] = request.POST.get("index") == "1"
        if request.FILES.get("image"):
            new["image"] = seo.save_image(request.FILES["image"])
        elif request.POST.get("image_delete") == "1":
            path = seo.uploaded_image()
            if path:
                path.unlink(missing_ok=True)
            new["image"] = ""
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("panel:seo")
    changed = seo.save(new, request.user)
    if changed:
        audit(request, Event.Kind.ADMIN_SETTINGS, detail="SEO: " + ", ".join(changed))
        messages.success(request, "Сақланди: " + ", ".join(changed) + ". Қидирув тизимлари буни бир неча кундан кейин янгилайди.")
    else:
        messages.success(request, "Ўзгариш йўқ")
    return redirect("panel:seo")


# ===================== очиқ манзиллар =====================
@login_not_required
@require_GET
@cache_control(max_age=3600, public=True)
def robots_txt(request):
    v = seo.values()
    lines = ["User-agent: *"]
    if v["index"]:
        lines += ["Allow: /"] + [f"Disallow: {p}" for p in PRIVATE]
    else:
        lines.append("Disallow: /")
    lines += ["", f"Sitemap: {request.build_absolute_uri(reverse('sitemap_xml'))}", ""]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")


@login_not_required
@require_GET
@cache_control(max_age=3600, public=True)
def sitemap_xml(request):
    v = seo.values()
    lastmod = (v["updated"] or "")[:10]
    items = []
    for path, prio, *own in (public_pages() if v["index"] else []):
        mod = (own[0] if own and own[0] else lastmod)[:10]  # мақола — ўзи янгиланган кун
        items.append(f"  <url><loc>{escape(request.build_absolute_uri(path))}</loc>"
                     + (f"<lastmod>{mod}</lastmod>" if mod else "") + f"<priority>{prio}</priority></url>")
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(items) + "\n</urlset>\n")
    return HttpResponse(body, content_type="application/xml; charset=utf-8")


@login_not_required
@require_GET
def google_file(request, code):
    """Search Console «HTML-файл» усули: /google<код>.html — панелда шу ном қўйилган бўлса."""
    if code != seo.values()["google_file"]:
        raise Http404
    return HttpResponse(f"google-site-verification: {code}.html", content_type="text/html; charset=utf-8")


@login_not_required
@require_GET
def yandex_file(request, code):
    """Яндекс Вебмастер «HTML-файл» усули: /yandex_<код>.html."""
    if not code or code != seo.values()["yandex"].lower():
        raise Http404
    return HttpResponse('<html><head><meta http-equiv="Content-Type" content="text/html; charset=UTF-8"></head>'
                        f"<body>Verification: {code}</body></html>", content_type="text/html; charset=utf-8")


@login_not_required
@require_GET
@cache_control(max_age=86400, public=True)
def og_image(request):
    path = seo.image_path()
    if path is None:
        raise Http404
    return FileResponse(open(path, "rb"), content_type=seo.image_type(path))
