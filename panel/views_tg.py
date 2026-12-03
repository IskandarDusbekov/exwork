"""Панел → «Telegram фойдаланувчилари»: Telegram орқали кирган/боғлаганлар — расми, исми, @username, телефони
(ботда ўзи улашган бўлса), сайтдаги ҳисоби, ботда ва сайтда охирги фаоллиги. Маълумот — tgbot/profile.py."""
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from tgbot import api
from tgbot import profile as P
from tgbot.models import TgAccount
from tgbot.services import is_placeholder

from . import sessions
from .views import _ctx, _last_sessions, staff_required

SHOWS = (("", "Ҳаммаси"), ("phone", "Рақам улашганлар"), ("nophone", "Рақамсиз"), ("week", "Шу ҳафта фаол"),
         ("quiet", "30 кундан бери жим"), ("blocked", "Ботни блоклаганлар"))
SORTS = (("seen", "Ботда охирги фаоллик"), ("site", "Сайтга охирги кириш"), ("new", "Янги қўшилганлар"),
         ("hits", "Кўп мурожаат қилганлар"))


def ago(dt, now=None) -> str:
    """«5 дақиқа олдин» — панел доим кирилл (Django'нинг timesince тилни аралаштириб юборади)."""
    if not dt:
        return ""
    sec = max(0, int(((now or timezone.now()) - dt).total_seconds()))
    for n, unit in ((31536000, "йил"), (2592000, "ой"), (86400, "кун"), (3600, "соат"), (60, "дақиқа")):
        if sec >= n:
            return f"{sec // n} {unit} олдин"
    return "ҳозиргина"


@staff_required
def tg_users(request):
    now = timezone.now()
    day, week, month = now - timedelta(days=1), now - timedelta(days=7), now - timedelta(days=30)
    q = request.GET.get("q", "").strip()
    show = request.GET.get("show", "")
    sort = request.GET.get("sort", "seen")
    base = TgAccount.objects.select_related("user")
    qs = base
    if q:
        digits = "".join(c for c in q if c.isdigit())
        cond = (Q(username__icontains=q.lstrip("@")) | Q(first_name__icontains=q) | Q(last_name__icontains=q)
                | Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q) | Q(user__email__icontains=q))
        if len(digits) >= 3:
            cond |= Q(phone__contains=digits) | Q(tg_id__startswith=digits)
        qs = qs.filter(cond)
    if show == "phone":
        qs = qs.exclude(phone="")
    elif show == "nophone":
        qs = qs.filter(phone="")
    elif show == "week":
        qs = qs.filter(Q(last_seen__gte=week) | Q(user__last_login__gte=week))
    elif show == "quiet":
        qs = qs.filter(Q(last_seen__lt=month) | Q(last_seen__isnull=True)).exclude(user__last_login__gte=month)
    elif show == "blocked":
        qs = qs.filter(blocked=True)
    order = {"site": ["-user__last_login", "-pk"], "new": ["-linked"], "hits": ["-hits", "-pk"]}.get(
        sort, ["-last_seen", "-user__last_login", "-pk"])
    from django.db.models import F
    if sort in ("seen", "site"):
        key = "last_seen" if sort == "seen" else "user__last_login"
        order = [F(key).desc(nulls_last=True), "-pk"]
    page = Paginator(qs.order_by(*order), 40).get_page(request.GET.get("page"))
    last = _last_sessions([a.user_id for a in page])
    online = sessions.online_since()
    rows = []
    for a in page:
        s = last.get(a.user_id)
        seen = max((t for t in (a.last_seen, a.user.last_login) if t), default=None)
        rows.append({"a": a, "u": a.user, "s": s, "seen": seen, "bot_ago": ago(a.last_seen, now),
                     "site_ago": ago(a.user.last_login, now),
                     "online": bool(s and not s.ended and s.last_seen >= online),
                     "tg_only": is_placeholder(a.user.email), "photo": bool(a.photo)})
    kpi = {"all": base.count(), "phone": base.exclude(phone="").count(),
           "day": base.filter(Q(last_seen__gte=day) | Q(user__last_login__gte=day)).count(),
           "week": base.filter(Q(last_seen__gte=week) | Q(user__last_login__gte=week)).count(),
           "new_week": base.filter(linked__gte=week).count(), "blocked": base.filter(blocked=True).count(),
           "tg_only": base.filter(user__email__iendswith="@telegram.invalid").count(),
           "notify_off": base.filter(notify=False).count()}
    return render(request, "panel/tg_users.html", _ctx(
        request, "tg_users", page=page, rows=rows, kpi=kpi, q=q, show=show, sort=sort, shows=SHOWS, sorts=SORTS,
        bot_on=api.enabled(), no_photo=base.filter(photo="").count()))


@staff_required
def tg_photo(request, pk):
    """Профил расми — фақат панелда (ходим); сайтда очиқ манзили йўқ."""
    acc = get_object_or_404(TgAccount, pk=pk)
    path = P.photo_path(acc)
    if path is None:
        raise Http404
    r = FileResponse(open(path, "rb"), content_type="image/jpeg")
    r["Cache-Control"] = "private, max-age=86400"
    return r


@staff_required
@require_POST
def tg_photos_refresh(request):
    if not api.enabled():
        messages.error(request, "Бот созланмаган (.env) — расмларни олиб бўлмайди.")
    else:
        P.refresh_all(stale_only=request.POST.get("all") != "1")
        messages.success(request, "Расмлар орқа фонда янгиланмоқда — бир-икки дақиқадан кейин саҳифани янгиланг.")
    return redirect("panel:tg_users")
