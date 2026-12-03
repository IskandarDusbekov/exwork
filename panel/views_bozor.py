"""Панел → «Хизматлар бозори»: эълонларни текшириш (тасдиқлаш / рад этиш сабаби билан / ёпиш / ўчириш) ва админ
номидан эълон қўшиш (бозор очилишидан олдин 20 та карточка йиғиш учун). Кўриш — ``is_staff``, ўзгартириш — фақат
``is_superuser`` (журналга ёзилади). Сайт қисми — ``jobs/views_bozor.py``."""
from datetime import timedelta

from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q
from django.db.models.functions import TruncDate
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from bozor import services as S
from bozor.models import ADMIN_DAYS, CATEGORIES, KINDS, Hit, Listing, live_qs
from panel import conf
from resbase.regions import REGION_LABELS, REGIONS

from .audit import log as audit
from .models import Event
from .views import _ctx, staff_required, superuser_required

DELETE_WORD = "ЎЧИРИЛСИН"
GOAL = 20  # режа: шунча карточка тайёр бўлмагунча бозор очилмайди
ERR = {"kind": "Тури танланмаган", "category": "Хизмат тури танланмаган", "title": "Сарлавҳа камида 8 ҳарф",
       "description": "Тавсиф камида 30 ҳарф", "region": "Вилоят нотўғри", "contact": "Телефон ёки Telegram керак",
       "phone": "Телефон +998XXXXXXXXX", "category_other": "«Бошқа» — хизмат номини ёзинг", "telegram": "Telegram номи нотўғри", "link": "Матнда ҳавола бўлмасин"}


def _log(request, text):
    audit(request, Event.Kind.ADMIN_BASE, detail=f"бозор: {text}"[:500])


def _changed():
    cache.delete("hub:counts")


@staff_required
def bozor_list(request):
    g = request.GET
    st = g.get("status", "pending")
    q = " ".join(g.get("q", "").split())[:100]
    qs = Listing.objects.select_related("owner")
    now = timezone.now()
    if st == "live":
        qs = live_qs().select_related("owner")
    elif st == "expired":
        qs = qs.filter(status=Listing.Status.APPROVED, expires__lte=now)
    elif st in Listing.Status.values:
        qs = qs.filter(status=st)
    for w in q.split()[:6]:
        qs = qs.filter(Q(title__icontains=w) | Q(description__icontains=w) | Q(owner__email__icontains=w)
                       | Q(author_name__icontains=w) | Q(phone__icontains=w) | Q(telegram__icontains=w))
    page = Paginator(qs.order_by("-updated"), 50).get_page(g.get("page"))
    for l in page.object_list:
        l.cat_label = S.cat_name(l)
        l.region_label = REGION_LABELS.get(l.region, "")
    live = live_qs().count()
    kpi = {"pending": Listing.objects.filter(status=Listing.Status.PENDING).count(), "live": live,
           "offer": live_qs().filter(kind="offer").count(), "need": live_qs().filter(kind="need").count(),
           "goal": GOAL, "goal_pct": min(100, live * 100 // GOAL), "open": S.is_open()}
    tabs = [("pending", "Текширишда"), ("live", "Сайтда"), ("expired", "Муддати тугаган"), ("rejected", "Рад этилган"),
            ("closed", "Ёпилган"), ("all", "Ҳаммаси")]
    return render(request, "panel/bozor_list.html", _ctx(
        request, "bozor", page=page, st=st, q=q, tabs=tabs, kpi=kpi, qd=urlencode({"status": st, "q": q}), btab="list"))


@superuser_required
@require_POST
def bozor_toggle(request):
    """Бозорни сайтда очиш / ёпиш — шу саҳифанинг ўзидан (Функциялардаги калит билан бир хил)."""
    on = request.POST.get("open") == "1"
    conf.put("bozor_open", on, request.user)
    _changed()
    _log(request, "сайтда очилди" if on else "сайтда ёпилди")
    messages.success(request, "Бозор сайтда очилди — менюда кўринади." if on else "Бозор сайтда ёпилди — фақат админ кўради.")
    nxt = request.POST.get("next") or ""
    return redirect(nxt if nxt.startswith("/panel/") else "panel:bozor_list")


PERIODS = (7, 30, 90)


@staff_required
def bozor_stats(request):
    """Ким кирди, нима кўрди, нима қидирди (топилмагани алоҳида), ким эълон берди — танланган даврда."""
    try:
        p = int(request.GET.get("p", 30))
    except ValueError:
        p = 30
    p = p if p in PERIODS else 30
    now = timezone.now()
    Hit.objects.filter(created__lt=now - timedelta(days=400)).delete()  # бир йилдан эскиси керак эмас
    since = now - timedelta(days=p)
    hits = Hit.objects.filter(created__gte=since)
    by = dict(hits.values_list("kind").annotate(n=Count("id")).values_list("kind", "n"))
    lst = hits.filter(kind=Hit.Kind.LIST)
    kpi = {"visits": by.get("list", 0), "visits_user": lst.filter(user__isnull=False).count(),
           "people": lst.filter(user__isnull=False).values("user").distinct().count(),
           "views": by.get("view", 0), "contacts": by.get("contact", 0), "searches": by.get("search", 0),
           "notfound": hits.filter(kind=Hit.Kind.SEARCH, results=0).count(), "new": by.get("new", 0)}
    days = {}
    for d, k, n in hits.annotate(d=TruncDate("created")).values_list("d", "kind").annotate(n=Count("id")).values_list("d", "kind", "n"):
        days.setdefault(d, {})[k] = n
    top = max([sum(x.values()) for x in days.values()] or [1])
    daily = []
    for i in range(p):
        d = (timezone.localdate() - timedelta(days=i))
        x = days.get(d, {})
        tot = sum(x.values())
        daily.append({"d": d, "list": x.get("list", 0), "view": x.get("view", 0), "contact": x.get("contact", 0),
                      "search": x.get("search", 0), "new": x.get("new", 0), "pct": tot * 100 // top if tot else 0})
    srch = hits.filter(kind=Hit.Kind.SEARCH)
    queries = list(srch.values("q").annotate(n=Count("id"), found=Max("results"), last=Max("created")).order_by("-n", "-last")[:40])
    notfound = list(srch.filter(results=0).values("q").annotate(n=Count("id"), last=Max("created")).order_by("-n", "-last")[:40])
    top_listings = list(hits.filter(kind__in=[Hit.Kind.VIEW, Hit.Kind.CONTACT], listing__isnull=False)
                        .values("listing", "listing__title", "listing__kind")
                        .annotate(v=Count("id", filter=Q(kind=Hit.Kind.VIEW)), c=Count("id", filter=Q(kind=Hit.Kind.CONTACT)))
                        .order_by("-v", "-c")[:15])
    people = list(hits.filter(user__isnull=False).exclude(kind=Hit.Kind.LIST).select_related("user", "listing")[:60])
    visitors = list(lst.filter(user__isnull=False).values("user", "user__email", "user__first_name", "user__last_name")
                    .annotate(n=Count("id"), last=Max("created")).order_by("-last")[:40])
    return render(request, "panel/bozor_stats.html", _ctx(
        request, "bozor", btab="stats", p=p, periods=PERIODS, kpi=kpi, daily=daily, queries=queries,
        notfound=notfound, top_listings=top_listings, people=people, visitors=visitors, is_open=S.is_open()))


def _form(l):
    return {f: getattr(l, f) for f in ("kind", "category", "category_other", "title", "description", "region", "remote", "price", "term",
                                        "phone", "telegram", "author_name", "days")} if l else {"kind": "offer", "remote": False, "days": 30}


@staff_required
def bozor_item(request, pk=None):
    l = get_object_or_404(Listing.objects.select_related("owner"), pk=pk) if pk else None
    v, errors = _form(l), []
    if request.method == "POST":
        if not request.user.is_superuser:
            raise Http404
        v, keys = S.validate(request.POST)
        v["author_name"] = " ".join(request.POST.get("author_name", "").split())[:120]
        try:  # админ узоқроқ муддат ҳам бера олади
            d = int(request.POST.get("days", ""))
        except ValueError:
            d = 0
        v["days"] = d if d in ADMIN_DAYS else (l.days if l else 30)
        errors = [ERR.get(k, k) for k in keys]
        if not l and not v["author_name"]:
            errors.append("Админ қўшган эълонга исм керак (сайтда «Ким» бўлиб кўринади)")
        if not errors:
            obj = l or Listing()
            for k, val in v.items():
                setattr(obj, k, val)
            new = obj.pk is None
            if new or request.POST.get("approve") == "1":
                obj.approve()  # админ ёзгани текширилган ҳисобланади
            obj.save()
            _changed()
            _log(request, f"{'қўшилди' if new else 'ўзгартирилди'} #{obj.pk} «{obj.title[:60]}»")
            messages.success(request, "Сақланди.")
            return redirect("panel:bozor_item", obj.pk)
    works = S.work_count(l.owner_id) if l else 0
    viewers = list(l.hits.filter(user__isnull=False).select_related("user").order_by("-id")[:30]) if l else []
    return render(request, "panel/bozor_item.html", _ctx(
        request, "bozor", l=l, v=v, errors=errors, works=works, kinds=KINDS, cats=CATEGORIES, regions=REGIONS,
        admin_days=ADMIN_DAYS, delete_word=DELETE_WORD, viewers=viewers))


@superuser_required
@require_POST
def bozor_act(request, pk):
    l = get_object_or_404(Listing, pk=pk)
    act = request.POST.get("act")
    nxt = request.POST.get("next") or ""
    if act == "approve":
        l.approve()
        l.save()
        _log(request, f"тасдиқланди #{l.pk} «{l.title[:60]}»")
        messages.success(request, f"Тасдиқланди — {l.expires:%d.%m.%Y} гача сайтда.")
    elif act == "reject":
        reason = " ".join(request.POST.get("reason", "").split())[:300]
        if not reason:
            messages.error(request, "Рад этиш сабабини ёзинг — эгаси шуни кўради ва тузатади.")
            return redirect("panel:bozor_item", l.pk)
        l.status, l.reject_reason = Listing.Status.REJECTED, reason
        l.save()
        _log(request, f"рад этилди #{l.pk}: {reason}")
        messages.success(request, "Рад этилди.")
    elif act == "expires" and l.status == Listing.Status.APPROVED:
        try:
            d = int(request.POST.get("days", ""))
        except ValueError:
            d = 0
        if d == 0 and request.POST.get("days") == "0":
            l.expires = timezone.now()  # дарҳол тугатиш
            msg = "Муддати тугатилди — сайтдан олинди."
        elif d in ADMIN_DAYS:
            l.expires = timezone.now() + timedelta(days=d)
            msg = f"Муддат: {timezone.localtime(l.expires):%d.%m.%Y %H:%M} гача."
        else:
            messages.error(request, "Муддатни танланг.")
            return redirect("panel:bozor_item", l.pk)
        l.save(update_fields=["expires", "updated"])
        _log(request, f"муддат #{l.pk}: {request.POST.get('days')} кун")
        messages.success(request, msg)
    elif act == "bump" and l.live:
        l.bump()  # админ — исталган пайт
        l.save()
        _log(request, f"кўтарилди #{l.pk}")
        messages.success(request, "Рўйхат бошига кўтарилди.")
    elif act == "close":
        l.status = Listing.Status.CLOSED
        l.save()
        _log(request, f"ёпилди #{l.pk}")
        messages.success(request, "Ёпилди.")
    elif act == "delete":
        word = " ".join(request.POST.get("confirm", "").upper().replace("Ё", "Е").split())  # i18n: ok — Ё = Е
        if word != DELETE_WORD.replace("Ё", "Е"):  # i18n: ok
            messages.error(request, f"Ўчириш учун «{DELETE_WORD}» деб ёзинг")
            return redirect("panel:bozor_item", l.pk)
        _log(request, f"ўчирилди #{l.pk} «{l.title[:60]}»")
        l.delete()
        _changed()
        messages.success(request, "Ўчирилди.")
        return redirect("panel:bozor_list")
    _changed()
    if nxt.startswith("/panel/"):
        return redirect(nxt)
    return redirect("panel:bozor_item", l.pk)
