"""Панел → «TN Qurilish базаси»: бўлимлар (нима олинади, қаерда ишлатилади, охирги юклаш), файл юклаш, журнал;
1-бўлим «Иш каталоги»ни кўриш (дарахт ва қидирув), 2-бўлим ДОПОЛНЕНИЕ, 3-бўлим ШНК нормалари, 4-бўлим техник қисмлар. Кўриш — ``is_staff``, юклаш — фақат ``is_superuser``."""
import os
import shutil
import tempfile

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from katalog.services import search_text
from tnbaza import codes, lookup
from tnbaza.models import CHANGES, ROOTS, DopNorm, Import, Node, ShnkNorm, TexDoc, TexPoint
from tnbaza.parts import PARTS, ready
from tnbaza.services import last_imports, run_import

from .audit import log as audit
from .models import Event
from .views import _ctx, staff_required, superuser_required

ALLOWED = (".sqlite", ".sqlite3", ".db", ".zip")


def _tctx(request, ttab, **kw):
    return _ctx(request, "tnbaza", ttab=ttab, **kw)


@staff_required
def tnbaza_page(request):
    last = last_imports()
    parts = [{"p": p, "last": last.get(p.key)} for p in PARTS]
    history = Import.objects.select_related("created_by")[:30]
    return render(request, "panel/tnbaza.html", _tctx(request, "parts", parts=parts, history=history,
                                                      ready=ready(), allowed=", ".join(ALLOWED)))


@superuser_required
@require_POST
def tnbaza_upload(request):
    f = request.FILES.get("file")
    keys = [k for k in request.POST.getlist("part") if k in {p.key for p in ready()}]
    if not f or not f.name.lower().endswith(ALLOWED):
        messages.error(request, "Файл танланмади ёки тури тўғри эмас: керак — tnqurilish_baza.sqlite ёки ZIP.")
        return redirect("panel:tnbaza")
    if not keys:
        messages.error(request, "Қайси бўлимни олишни белгиланг.")
        return redirect("panel:tnbaza")
    tmp = tempfile.mkdtemp(prefix="tnbaza-up-")
    try:
        path = os.path.join(tmp, "upload" + os.path.splitext(f.name)[1].lower())
        with open(path, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        done = run_import(path, keys, user=request.user, file_name=f.name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for imp in done:
        title = next((p.title for p in PARTS if p.key == imp.part), imp.part)
        if imp.status == Import.Status.OK:
            messages.success(request, f"«{title}»: {imp.rows} та ёзув олинди ({imp.seconds} с).")
        else:
            messages.error(request, f"«{title}»: олинмади — {imp.error}")
    audit(request, Event.Kind.ADMIN_BASE, detail=f"TN базаси: {f.name} → {', '.join(keys)}")
    return redirect("panel:tnbaza")


@staff_required
def tnbaza_katalog(request):
    """Каталог: ``?n=<id>`` — шу тугуннинг ичи (йўли билан), ``?q=`` — код ёки ном бўйича қидирув,
    ``?root=shnk|kmk`` — қидирувни гуруҳ билан чеклаш."""
    q = " ".join(request.GET.get("q", "").split())[:100]
    root = request.GET.get("root", "shnk")
    root = root if root in dict(ROOTS) or root == "all" else "shnk"
    node, path, rows, page = None, [], [], None
    counts = lookup.rate_counts()
    if q:
        qs = Node.objects.filter(kind=Node.Kind.TABLE).exclude(root="res")
        if root != "all":
            qs = qs.filter(root=root)
        # «Е08-02-001-07» (сметадаги шифр) ёки «E8-2» (жадвал/бўлим боши) — код бўйича; бўлмаса — сўзлар бўйича
        key = codes.table_key(q)
        if key:
            qs = qs.filter(Q(key=key) | Q(key__startswith=key + "-") | Q(key=codes.rate_table_key(q)))
        else:
            for w in search_text(q).split()[:6]:
                qs = qs.filter(search__contains=w)
        page = Paginator(qs.order_by("root", "pos"), 50).get_page(request.GET.get("page"))
        rows = list(page)
    else:
        nid = request.GET.get("n")
        if nid:
            try:
                node = Node.objects.get(pk=int(nid))
            except (ValueError, Node.DoesNotExist) as e:
                raise Http404 from e
            path = lookup.path_of(node)
            page = Paginator(node.children.order_by("pos"), 100).get_page(request.GET.get("page"))
            rows = list(page)
        else:
            rows = list(Node.objects.filter(parent=None).order_by("pos"))
    for r in rows:
        r.n_rates = counts.get(r.key, 0) if r.key else 0
    return render(request, "panel/tnbaza_katalog.html", _tctx(
        request, "katalog", node=node, path=path, rows=rows, page=page, q=q, root=root, roots=ROOTS,
        empty=not Node.objects.exists(), cover=lookup.coverage()))


# ===================== 2-бўлим: ДОПОЛНЕНИЕ нормалари =====================
IN_RATE = [("", "Расценкада: ҳаммаси"), ("no", "Расценкада йўқ (янги)"), ("yes", "Расценкада бор")]
CH_OPTS = [("cur", "Амалдаги (ҳар шифр бир марта)"), ("all", "Ҳамма ёзувлар"), ("new", "Фақат янги нормалар"),
           ("fix", "Тузатилганлар"), ("add", "Ресурс қўшиладиганлар"), ("excl", "Ресурс олинадиганлар")]


@staff_required
def tnbaza_dop(request):
    """Нормалар рўйхати: шифр ёки сўз, тўплам, дополнение рақами, тури, «расценкада бор/йўқ»."""
    g = request.GET
    f = {"q": " ".join(g.get("q", "").split())[:100], "book": g.get("book", "")[:6], "dop": g.get("dop", "")[:2],
         "ch": g.get("ch", "cur") if g.get("ch", "cur") in dict(CH_OPTS) else "cur", "rate": g.get("rate", "")}
    qs = DopNorm.objects.all()
    if f["ch"] == "cur":  # стандарт: ҳар шифрнинг амалдаги варианти
        qs = qs.filter(current=True)
    elif f["ch"] != "all":
        qs = qs.filter(change="" if f["ch"] == "new" else f["ch"])
    if f["dop"].isdigit():
        qs = qs.filter(dop=int(f["dop"]))
    key = codes.key(codes.numbers(f["q"])) if f["q"] else ""
    if key:
        qs = qs.filter(Q(key=key) | Q(key__startswith=key + "-"))
    else:
        for w in search_text(f["q"]).split()[:6]:
            qs = qs.filter(search__contains=w)
    rate_keys = lookup.rate_full_keys()
    if f["rate"] in ("yes", "no"):
        ids = [pk for pk, k in qs.values_list("pk", "key") if (k in rate_keys) == (f["rate"] == "yes")]
        qs = qs.filter(pk__in=ids)
    books = dict(qs.values_list("book").annotate(n=Count("id")).order_by())
    if f["book"]:
        qs = qs.filter(book=f["book"])
    page = Paginator(qs.order_by("pos", "dop"), 50).get_page(g.get("page"))
    for n in page:
        n.in_rate = n.key in rate_keys
    titles = lookup.book_titles()
    kpi = {"total": DopNorm.objects.filter(current=True).count(),
           "in_rate": sum(1 for k in DopNorm.objects.filter(current=True).values_list("key", flat=True) if k in rate_keys),
           "fix": DopNorm.objects.filter(change="fix").count(),
           "partial": DopNorm.objects.filter(change__in=("add", "excl")).count()}
    kpi["new"] = kpi["total"] - kpi["in_rate"]
    params = urlencode({k: v for k, v in f.items() if v and k != "book"})
    return render(request, "panel/tnbaza_dop.html", _tctx(
        request, "dop", f=f, page=page, kpi=kpi, empty=not DopNorm.objects.exists(), params=params,
        books=[(b, titles.get(b, ""), books[b]) for b in sorted(books)],
        dops=sorted(set(DopNorm.objects.values_list("dop", flat=True))), ch_opts=CH_OPTS, in_rate=IN_RATE))


@staff_required
def tnbaza_dop_norm(request, pk):
    """Битта норма: ресурслари, бошқа дополнениелардаги варианти, каталогдаги жадвали, расценка билан солиштириш."""
    from rassenka.models import Rate
    norm = get_object_or_404(DopNorm, pk=pk)
    res = list(norm.res.all())
    from rassenka.browse import _num
    for r in res:
        r.norma_s = _num(r.norma)
    groups = [(label, [r for r in res if r.category in cats]) for label, cats in
              (("Меҳнат", ("I",)), ("Машина ва механизмлар", ("J",)), ("Материаллар", ("K", "M", "")))]
    others = DopNorm.objects.filter(key=norm.key).exclude(pk=norm.pk).order_by("-dop")
    rate = next((r for r in Rate.objects.filter(book=norm.book).only("id", "shifr") if lookup.full_key(r.shifr) == norm.key),
                None)
    cmp = lookup.compare(Rate.objects.get(pk=rate.pk), norm) if rate else None
    table = lookup.tables_by_key(norm.table_key)
    return render(request, "panel/tnbaza_dop_norm.html", _tctx(
        request, "dop", norm=norm, groups=[g for g in groups if g[1]], others=others, rate=rate, cmp=cmp,
        table=table[0] if table else None, change_label=dict(CHANGES).get(norm.change, "")))


def _rate_for(norm):
    """Норманинг Расценка базасидаги жуфти (тўлиқ шифр бўйича) ёки None."""
    from rassenka.models import Rate
    return next((r for r in Rate.objects.filter(book=norm.book) if lookup.full_key(r.shifr) == norm.key), None)


def _res_groups(norm):
    from rassenka.browse import _num
    res = list(norm.res.all())
    for r in res:
        r.norma_s = _num(r.norma)
    groups = [(label, [r for r in res if r.category in cats]) for label, cats in
              (("Меҳнат", ("I",)), ("Машина ва механизмлар", ("J",)), ("Материаллар", ("K", "M", "")))]
    return [g for g in groups if g[1]]


# ===================== 3-бўлим: қисман ШНК нормалари =====================
KINDS = {"H": "Асосий (Е)", "K": "К", "N": "N", "M": "M"}


@staff_required
def tnbaza_shnk(request):
    """Нормалар рўйхати: шифр ёки сўз, тўплам, «расценкада бор/йўқ»."""
    g = request.GET
    f = {"q": " ".join(g.get("q", "").split())[:100], "book": g.get("book", "")[:6], "rate": g.get("rate", "")}
    qs = ShnkNorm.objects.all()
    key = codes.key(codes.numbers(f["q"])) if f["q"] else ""
    if key:
        qs = qs.filter(Q(key=key) | Q(key__startswith=key + "-"))
    else:
        for w in search_text(f["q"]).split()[:6]:
            qs = qs.filter(search__contains=w)
    rate_keys = lookup.rate_full_keys()
    if f["rate"] in ("yes", "no"):
        qs = qs.filter(pk__in=[pk for pk, k in qs.values_list("pk", "key") if (k in rate_keys) == (f["rate"] == "yes")])
    books = dict(qs.values_list("book").annotate(n=Count("id")).order_by())
    if f["book"]:
        qs = qs.filter(book=f["book"])
    page = Paginator(qs.order_by("pos"), 50).get_page(g.get("page"))
    for n in page:
        n.in_rate = n.key in rate_keys
    keys = list(ShnkNorm.objects.values_list("key", flat=True))
    kpi = {"total": len(keys), "in_rate": sum(1 for k in keys if k in rate_keys),
           "in_dop": ShnkNorm.objects.filter(key__in=DopNorm.objects.values("key")).count(),
           "guess": ShnkNorm.objects.filter(unit_guess=True).count()}
    titles = lookup.book_titles()
    return render(request, "panel/tnbaza_shnk.html", _tctx(
        request, "shnk", f=f, page=page, kpi=kpi, empty=not keys, in_rate=IN_RATE,
        params=urlencode({k: v for k, v in f.items() if v and k != "book"}),
        books=[(b, titles.get(b, ""), books[b]) for b in sorted(books)]))


@staff_required
def tnbaza_shnk_norm(request, pk):
    """Битта норма: ресурслари, каталогдаги жадвали, ДОПОЛНЕНИЕдаги жуфти ва расценка билан солиштириш."""
    norm = get_object_or_404(ShnkNorm, pk=pk)
    rate = _rate_for(norm)
    table = lookup.tables_by_key(norm.table_key) if norm.table_key else []
    return render(request, "panel/tnbaza_shnk_norm.html", _tctx(
        request, "shnk", norm=norm, groups=_res_groups(norm), rate=rate,
        cmp=lookup.compare(rate, norm) if rate else None, table=table[0] if table else None,
        dop=DopNorm.objects.filter(key=norm.key, current=True).first(), kind=KINDS.get(norm.kind, norm.kind)))


# ===================== 4-бўлим: техник қисмлар =====================
@staff_required
def tnbaza_tex(request):
    """Чапда ҳужжатлар (умумий ШНК, кейин Е/Ц/У тўпламлари); ўнгда — танланган ҳужжат бандлари ёки қидирув.
    ``?d=`` ҳужжат, ``?q=`` сўз ёки жадвал коди («Е11-01-011»), ``?coef=1`` — фақат коэффициентли бандлар."""
    g = request.GET
    f = {"q": " ".join(g.get("q", "").split())[:100], "coef": g.get("coef") == "1", "d": g.get("d", "")}
    docs = list(TexDoc.objects.all())
    doc = next((d for d in docs if str(d.pk) == f["d"]), None)
    groups = [("Умумий ШНК", [d for d in docs if d.kind == TexDoc.Kind.GENERAL])] + [
        (label, [d for d in docs if d.book.startswith(letter)])
        for letter, label in (("Е", "Е — қурилиш"), ("Ц", "Ц — монтаж"), ("У", "У — ускуна"))]
    points, sections, page = [], [], None
    if f["q"] or (f["coef"] and not doc):
        qs = TexPoint.objects.select_related("doc")
        if doc:
            qs = qs.filter(doc=doc)
        nums = codes.numbers(f["q"]) if f["q"] else None
        if nums and len(nums) >= 3:  # жадвал коди: шу жадвални тилга олган бандлар
            tkey = codes.key(nums[:4] if len(nums) > 4 else nums)
            qs = qs.filter(Q(refs__table_key=tkey) | Q(refs__table_key__startswith=tkey + "-")).distinct()
        else:
            for w in search_text(f["q"]).split()[:6]:
                qs = qs.filter(search__contains=w)
        if f["coef"]:
            qs = qs.filter(coef=True)
        page = Paginator(qs.order_by("doc__pos", "order"), 40).get_page(g.get("page"))
    elif doc:
        qs = doc.points.prefetch_related("refs")
        if f["coef"]:
            qs = qs.filter(coef=True)
        for p in qs:
            if not sections or sections[-1][0] != p.section:
                sections.append((p.section, []))
            sections[-1][1].append(p)
    totals = {"docs": len(docs), "points": TexPoint.objects.filter(kind="point").count(),
              "coef": TexPoint.objects.filter(coef=True).count()}
    return render(request, "panel/tnbaza_tex.html", _tctx(
        request, "tex", f=f, doc=doc, groups=[x for x in groups if x[1]], sections=sections, page=page,
        totals=totals, empty=not docs, titles=lookup.book_titles(),
        params=urlencode({k: ("1" if v is True else v) for k, v in f.items() if v and k != "page"})))
