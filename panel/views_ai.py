"""Панел → «Муҳандис AI»: харажат (кирувчи/чиқувчи токен, USD), кунлар бўйича; суҳбатлар — ҳар бир савол ва жавоб.

Манба — ``ai.Call``: ҳар савол-жавоб битта ёзув (AI, кеш, алгоритм, чеклов, хато). Суҳбат — браузердаги белги
(``chat``) + фойдаланувчи ёки меҳмон (IP хеши). Фақат кўриш — ўзгартириш йўқ."""
import datetime as dt

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Count, Max, Min, Q, Sum
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from .views import _ctx, staff_required

PERIODS = [("1", "Бугун"), ("7", "7 кун"), ("30", "30 кун"), ("90", "90 кун")]
STATUS_CSS = {"ok": "bg-violet-100 text-violet-800", "cache": "bg-sky-100 text-sky-800", "algo": "bg-emerald-100 text-emerald-800",
              "limit": "bg-amber-100 text-amber-800", "err": "bg-rose-100 text-rose-800"}


def _since(days: str):
    n = int(days) if days in dict(PERIODS) else 7
    day0 = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return n, day0 - dt.timedelta(days=n - 1)


def _actx(request, atab, **kw):
    return _ctx(request, "ai", atab=atab, status_css=STATUS_CSS, **kw)


def _sum(qs) -> dict:
    by = dict(qs.values_list("status").annotate(n=Count("id")).order_by())
    agg = qs.aggregate(t_in=Sum("tokens_in"), t_out=Sum("tokens_out"), cost=Sum("cost"))
    ok = by.get("ok", 0)
    cost = agg["cost"] or 0
    return {"all": sum(by.values()), "ok": ok, "cache": by.get("cache", 0), "algo": by.get("algo", 0),
            "limit": by.get("limit", 0), "err": by.get("err", 0), "t_in": agg["t_in"] or 0, "t_out": agg["t_out"] or 0,
            "cost": cost, "per": (cost / ok) if ok else 0,
            "free": by.get("cache", 0) + by.get("algo", 0)}


@staff_required
def ai_home(request):
    """Харажат ва ҳолат: давр бўйича жами, кунлар жадвали, энг кўп сарфлаганлар."""
    from ai import provider
    from ai import service as AI
    from ai.models import Call
    days, since = _since(request.GET.get("d", "7"))
    qs = Call.objects.filter(created__gte=since)
    rows = []
    for i in range(days):
        d0 = since + dt.timedelta(days=i)
        rows.append({"day": d0, **_sum(qs.filter(created__gte=d0, created__lt=d0 + dt.timedelta(days=1)))})
    rows.reverse()
    top = (qs.filter(status=Call.Status.OK).values("user", "user__email", "guest")
           .annotate(n=Count("id"), cost=Sum("cost"), t_in=Sum("tokens_in"), t_out=Sum("tokens_out"))
           .order_by("-cost")[:15])
    return render(request, "panel/ai_home.html", _actx(
        request, "home", periods=PERIODS, d=str(days), total=_sum(qs), rows=rows, top=top,
        on=AI.is_on(), key_ok=provider.ready(), model=provider.model_name(),
        limits={"user": AI.conf("ai_user_daily"), "all": AI.conf("ai_daily_calls"), "anon": AI.conf("ai_anon_daily"),
                "anon_all": AI.conf("ai_anon_calls")},
        price_in=settings.OPENAI_PRICE_IN, price_out=settings.OPENAI_PRICE_OUT))


def _who_filter(who: str) -> Q:
    """«u12» — фойдаланувчи, «g<хеш>» — меҳмон."""
    if who.startswith("u") and who[1:].isdigit():
        return Q(user_id=int(who[1:]))
    if who.startswith("g") and len(who) > 1:
        return Q(user__isnull=True, guest=who[1:])
    raise Http404


@staff_required
def ai_chats(request):
    """Суҳбатлар рўйхати: ким, нечта савол, нечтаси AI, токен, харажат, биринчи савол. Қидирув — савол матнидан."""
    from ai.models import Call
    days, since = _since(request.GET.get("d", "7"))
    q = " ".join(request.GET.get("q", "").split())[:80]
    kind = request.GET.get("k", "")
    qs = Call.objects.filter(created__gte=since).exclude(chat="")
    if q:
        qs = qs.filter(chat__in=qs.filter(query__icontains=q).values("chat"))
    if kind == "user":
        qs = qs.filter(user__isnull=False)
    elif kind == "guest":
        qs = qs.filter(user__isnull=True)
    groups = (qs.values("chat", "user", "user__email", "guest")
              .annotate(n=Count("id"), n_ai=Count("id", filter=Q(status="ok")), first=Min("created"), last=Max("created"),
                        cost=Sum("cost"), t_in=Sum("tokens_in"), t_out=Sum("tokens_out"))
              .order_by("-last"))
    page = Paginator(groups, 50).get_page(request.GET.get("p"))
    chats = list(page.object_list)
    firsts = {}
    for c in Call.objects.filter(chat__in=[g["chat"] for g in chats]).order_by("created").values("chat", "user", "guest", "query"):
        firsts.setdefault((c["chat"], c["user"], c["guest"]), c["query"])
    for g in chats:
        g["title"] = firsts.get((g["chat"], g["user"], g["guest"]), "")
        g["who"] = f"u{g['user']}" if g["user"] else f"g{g['guest']}"
    return render(request, "panel/ai_chats.html", _actx(
        request, "chats", periods=PERIODS, d=str(days), q=q, k=kind, page=page, chats=chats, total=_sum(qs)))


@staff_required
def ai_chat(request, who: str, chat: str):
    """Битта суҳбат: ҳар савол, жавоб (қайси расценка, сабаби, аниқлаштирувчи савол), ҳолат, токен, нарх, вақт."""
    from ai.models import Call
    turns = list(Call.objects.filter(_who_filter(who), chat=chat).select_related("user").order_by("created"))
    if not turns:
        raise Http404
    return render(request, "panel/ai_chat.html", _actx(
        request, "chats", turns=turns, chat=chat, who=who, user_obj=turns[0].user, guest=turns[0].guest,
        total=_sum(Call.objects.filter(pk__in=[t.pk for t in turns]))))
