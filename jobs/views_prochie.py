"""Сайтдаги «Прочие затраты» (/prochie/): ҳукумат қарори (ҳозир ВМҚ № 583) фоизлари, 2-илова моддалари ва ҳисоблагич.

Фоизлар тахмин қилинмайди: фақат панелда ҳужжатдан киритилгани (``prochie.Norm``). Ёзув йўқ бўлса — саҳифа очилади,
лекин «маълумот киритилмоқда» дейди. Ҳисоблагич — браузерда (JS), сервер ҳеч нарса сақламайди."""
from decimal import Decimal

from django.contrib.auth.decorators import login_not_required
from django.http import Http404
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from prochie.models import Norm, current
from prochie.templatetags.prochie_tags import is_open


def pct(d) -> str:
    """20.00 → «20», 2.50 → «2,5» (сайтда вергул)."""
    if d is None:
        return ""
    return f"{Decimal(str(d)).normalize():f}".replace(".", ",")


def js(d) -> str:
    """JS учун нуқта билан; йўқ бўлса бўш."""
    return "" if d is None else f"{Decimal(str(d)).normalize():f}"


@login_not_required
@require_safe
def prochie_page(request):
    staff = request.user.is_authenticated and request.user.is_staff
    if not is_open() and not staff:  # ёпиқ: фақат админ кўради (текшириш учун)
        raise Http404
    n = current()
    ctx = {"n": n, "preview": not is_open(), "description": _("Пудрат ташкилотларининг прочие харажатлари ва зарурий фойда: ҳукумат қарори "
                                     "бўйича фоизлар, 2-илова моддалари ва онлайн ҳисоблагич.")}
    if n:
        articles = [{**a, "pct_s": pct(a.get("pct"))} for a in n.articles]
        ctx.update({
            "articles": articles, "articles_sum": pct(n.articles_sum()),
            "p": {k: pct(getattr(n, k)) for k in ("prochie", "profit", "new_org", "prod", "prod_hard", "wage_mrzp")},
            "total": pct(n.total), "new_total": pct((n.new_org or 0) + n.profit) if n.new_org is not None else "",
            "j": {k: js(getattr(n, k)) for k in ("prochie", "profit", "new_org", "prod", "prod_hard", "wage_mrzp")},
            "history": list(Norm.objects.filter(published=True).exclude(pk=n.pk)[:5]),
        })
    return render(request, "jobs/prochie.html", ctx)
