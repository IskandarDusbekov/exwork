"""Панел → «Прочие затраты»: ҳукумат қарори таҳрирлари (``prochie.Norm``). Кўриш — ``is_staff``, ўзгартириш — фақат
``is_superuser`` (журналга ёзилади). Янги қарор чиқса — «Янги таҳрир» (эскиси ўчмайди, тарих бўлиб қолади).
Сайт қисми — ``jobs/views_prochie.py``."""
import datetime as dt
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.cache import cache
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from prochie.models import Norm, current

from .audit import log as audit
from .models import Event
from .views import _ctx, staff_required

PCT_FIELDS = ("prochie", "profit", "new_org", "prod", "prod_hard", "wage_mrzp")
REQUIRED = ("prochie", "profit")


def _dec(s):
    s = (s or "").strip().replace(" ", "").replace(",", ".")
    if not s:
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError(s) from None
    if not (Decimal(0) <= d <= Decimal(100)):
        raise ValueError(s)
    return d


def _date(s):
    s = (s or "").strip()
    return dt.date.fromisoformat(s) if s else None


def parse_articles(text: str) -> list:
    """«Номи | 9,9» қаторлари → [{"n", "name", "pct"}]. Фоизсиз ёки нотўғри қатор — ValueError."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        name, sep, val = line.rpartition("|")
        if not sep or not name.strip():
            raise ValueError(line)
        out.append({"n": len(out) + 1, "name": " ".join(name.split())[:400], "pct": float(_dec(val) or 0)})
    return out


def articles_text(articles) -> str:
    return "\n".join(f"{a.get('name', '')} | {str(a.get('pct', '')).replace('.', ',')}" for a in articles)


@staff_required
def prochie_list(request):
    cur = current()
    return render(request, "panel/prochie_list.html", _ctx(request, "prochie", norms=Norm.objects.all(), cur=cur))


@staff_required
def prochie_edit(request, pk=None):
    n = get_object_or_404(Norm, pk=pk) if pk else None
    src = n
    if not n and request.GET.get("from"):  # янги таҳрир — олдингисидан нусха
        src = Norm.objects.filter(pk=request.GET["from"]).first()
    errors = []
    if request.method == "POST":
        if not request.user.is_superuser:
            raise Http404
        p = request.POST
        obj = n or Norm(created_by=request.user)
        obj.title = " ".join(p.get("title", "").split())[:300]
        obj.number = p.get("number", "").strip()[:40]
        obj.source = " ".join(p.get("source", "").split())[:300]
        obj.scope = p.get("scope", "").strip()
        obj.note = p.get("note", "").strip()
        obj.published = p.get("published") == "1"
        try:
            obj.doc_date = _date(p.get("doc_date"))
            obj.effective = _date(p.get("effective"))
        except ValueError:
            errors.append("Сана нотўғри (ЙЙЙЙ-ОО-КК).")
        for f in PCT_FIELDS:
            try:
                setattr(obj, f, _dec(p.get(f)))
            except ValueError:
                errors.append(f"«{f}»: 0 дан 100 гача рақам бўлсин.")
        try:
            obj.articles = parse_articles(p.get("articles", ""))
        except ValueError as e:
            errors.append(f"Моддалар қатори «Номи | фоиз» бўлсин: {e}"[:200])
        if not obj.title:
            errors.append("Ҳужжат номи керак.")
        if not obj.effective:
            errors.append("Кучга кириш санаси керак.")
        if any(getattr(obj, f) is None for f in REQUIRED):
            errors.append("Прочие ва фойда фоизи керак.")
        if not errors:
            new = obj.pk is None
            obj.save()
            cache.delete("hub:counts")
            audit(request, Event.Kind.ADMIN_BASE,
                  detail=f"прочие: {'янги таҳрир' if new else 'ўзгартирилди'} «{obj.title[:80]}» "
                         f"{obj.prochie}+{obj.profit}% {obj.effective:%d.%m.%Y}"[:500])
            if obj.articles and abs(obj.articles_sum() - float(obj.prochie)) > 0.01:
                messages.warning(request, f"Моддалар йиғиндиси {obj.articles_sum()}% — прочие {obj.prochie}% га тенг эмас.")
            messages.success(request, "Сақланди.")
            return redirect("panel:prochie_list")
        src = obj
    form = {"title": getattr(src, "title", ""), "number": getattr(src, "number", ""), "source": getattr(src, "source", ""),
            "scope": getattr(src, "scope", ""), "note": getattr(src, "note", ""),
            "published": getattr(src, "published", True),
            "doc_date": src.doc_date.isoformat() if src and src.doc_date else "",
            "effective": src.effective.isoformat() if src and src.effective else "",
            "articles": articles_text(src.articles) if src else ""}
    for f in PCT_FIELDS:
        v = getattr(src, f, None)
        form[f] = f"{v.normalize():f}".replace(".", ",") if v is not None else ""
    return render(request, "panel/prochie_edit.html", _ctx(request, "prochie", n=n, form=form, errors=errors))
