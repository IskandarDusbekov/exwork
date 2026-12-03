"""Сайтдаги «Хизматлар» (/xizmatlar/): «Қилиб бераман» ва «Керак» эълонлари (``bozor`` app).

Ёпиқ бўлса (панел → Функциялар) — оддий фойдаланувчига 404, админ кўриб туради. Рўйхат ва эълон — ҳаммага очиқ,
алоқа (телефон, Telegram) — фақат кирганларга. Эълон бериш — кирган фойдаланувчи; ҳар эълон админ тасдиғидан ўтади."""
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from accounts.throttle import client_ip
from panel import conf
from bozor import services as S
from bozor.models import CATEGORIES, KINDS, Hit, Listing, live_qs
from resbase.regions import REGIONS

NEW_PER_DAY = 10


def kind_label(k):
    """Карточкадаги белги: оддий одамга тушунарли — ким ёзгани."""
    return {"offer": _("Мутахассис"), "need": _("Буюртма")}.get(k, k)


def kind_form_label(k):
    return {"offer": _("Мен хизмат кўрсатаман"), "need": _("Менга мутахассис керак")}.get(k, k)


def ago(dt) -> str:
    """«бугун», «кеча», «3 кун олдин», эски бўлса — сана."""
    if not dt:
        return ""
    days = (timezone.localdate() - timezone.localtime(dt).date()).days
    if days <= 0:
        return _("бугун")
    if days == 1:
        return _("кеча")
    if days < 30:
        return _("{0} кун олдин").format(days)
    return timezone.localtime(dt).strftime("%d.%m.%Y")


def cat_label(k):
    return {"smeta": _("Смета ва нархлаш"), "hujjat": _("Ижро ҳужжатлари (Ф-2, Ф-3, АКТ)"),
            "hajm": _("Ҳажм ҳисоби ва чизма"), "nazorat": _("Техназор ва экспертиза"),
            "buxgalter": _("Бухгалтерия ва ҳисобот"), "boshqa": _("Бошқа")}.get(k, k)


def region_label(k):
    return {"toshkent_sh": _("Тошкент шаҳри"), "toshkent_v": _("Тошкент вилояти"), "andijon": _("Андижон вилояти"),
            "buxoro": _("Бухоро вилояти"), "jizzax": _("Жиззах вилояти"), "qashqadaryo": _("Қашқадарё вилояти"),
            "navoiy": _("Навоий вилояти"), "namangan": _("Наманган вилояти"), "samarqand": _("Самарқанд вилояти"),
            "surxondaryo": _("Сурхондарё вилояти"), "sirdaryo": _("Сирдарё вилояти"), "fargona": _("Фарғона вилояти"),
            "xorazm": _("Хоразм вилояти"), "qoraqalpogiston": _("Қорақалпоғистон Республикаси")}.get(k, k)


def error_text(k):
    return {"kind": _("Эълон турини танланг."), "category": _("Хизмат турини танланг."),
            "title": _("Сарлавҳа камида 8 ҳарф бўлсин."),
            "description": _("Тавсифни батафсилроқ ёзинг (камида 30 ҳарф): нима қиласиз, тажрибангиз, шартлар."),
            "region": _("Вилоят нотўғри."), "contact": _("Телефон ёки Telegram'дан бирини ёзинг."),
            "phone": _("Телефон +998 XX XXX XX XX кўринишида бўлсин."),
            "telegram": _("Telegram номи нотўғри (масалан: @smetachi_uz)."),
            "link": _("Матнда ҳавола бўлмасин — алоқа учун телефон ва Telegram майдонлари бор."),
            "category_other": _("«Бошқа» танланган — қандай хизмат эканини ёзинг (масалан: геодезия)."),
            "limit_offer": _("Сизда «Хизмат кўрсатаман» эълони бор. Битта одам — {0} та: ҳамма хизматларингизни ўша эълонга ёзинг."),
            "limit_need": _("Бир вақтда кўпи билан {0} та «Керак» эълони. Эскисини ёпинг ёки ўзгартиринг."),
            "limit": _("Бугун жуда кўп эълон юбордингиз — эртага уриниб кўринг.")}.get(k, k)


def _gate(request):
    if not S.is_open() and not (request.user.is_authenticated and request.user.is_staff):
        raise Http404


def decorate(items):
    owners = {}
    for l in items:
        l.kind_label = kind_label(l.kind)
        l.cat_label = l.category_other if l.category == "boshqa" and l.category_other else cat_label(l.category)
        l.region_label = region_label(l.region) if l.region else ""
        l.ago = ago(l.raised or l.approved_at or l.created)
        if l.owner_id not in owners:
            owners[l.owner_id] = S.work_count(l.owner_id)
        l.works = owners[l.owner_id]


def _url(**kw):
    kw = {k: v for k, v in kw.items() if v}
    return "?" + urlencode(kw) if kw else "?"


PREVIEW = 6  # умумий кўринишда ҳар бўлимдан нечта


@login_not_required
@require_safe
def bozor_list(request):
    """Икки бўлим: «Буюртмалар» (кимга нима керак) ва «Мутахассислар» (ким нима қилади). Тур танланса — шу турнинг
    тўлиқ рўйхати. Фильтрлар: хизмат тури, вилоят, масофадан, сўз. Тартиб — энг янгиси (ёки кўтарилгани) юқорида."""
    _gate(request)
    g = request.GET
    kind = g.get("kind", "") if g.get("kind", "") in dict(KINDS) else ""
    cat = g.get("cat", "") if g.get("cat", "") in dict(CATEGORIES) else ""
    reg = g.get("reg", "") if g.get("reg", "") in dict(REGIONS) else ""
    remote = g.get("remote") == "1"
    q = " ".join(g.get("q", "").split())[:100]
    qs = live_qs().select_related("owner")
    if reg:  # шу вилоят + ҳамма вилоятга / масофадан ишлайдиганлар
        qs = qs.filter(Q(region=reg) | Q(region="") | Q(remote=True))
    if remote:
        qs = qs.filter(remote=True)
    rows = list(qs)
    words = [w.casefold() for w in q.split()[:6]]
    if words:  # кирилл ҳарфлар ҳар базада катта-кичикдан қатъи назар топилсин
        rows = [l for l in rows
                if all(w in f"{l.title} {l.description} {l.price} {l.category_other}".casefold() for w in words)]
    counts = {}
    for l in rows:
        if not kind or l.kind == kind:
            counts[l.category] = counts.get(l.category, 0) + 1
    if cat:
        rows = [l for l in rows if l.category == cat]
    need = [l for l in rows if l.kind == "need"]
    offer = [l for l in rows if l.kind == "offer"]
    filt = {"cat": cat, "reg": reg, "remote": "1" if remote else "", "q": q}
    labels = {"q": f"«{q}»", "cat": cat_label(cat) if cat else "", "reg": region_label(reg) if reg else "",
              "remote": _("масофадан")}
    active = [{"label": labels[k], "url": _url(kind=kind, **{**filt, k: ""})} for k, v in filt.items() if v]
    ctx = {"kind": kind, "q": q, "cat": cat, "reg": reg, "remote": remote, "n_need": len(need), "n_offer": len(offer),
           "filtered": any(filt.values()), "active": active,
           "kind_urls": {"all": _url(**filt), "need": _url(kind="need", **filt), "offer": _url(kind="offer", **filt)},
           "clear_url": _url(kind=kind),
           "cats": [{"key": k, "label": cat_label(k), "n": counts.get(k, 0), "on": k == cat} for k, _l in CATEGORIES],
           "regions": [(k, region_label(k)) for k, _l in REGIONS],
           "reg_label": region_label(reg) if reg else "", "cat_label": cat_label(cat) if cat else "",
           "closed": not S.is_open(),
           "description": _("Қурилиш хизматлари: смета тузиш, Ф-2, Ф-3, М-29, АКТ, ҳажм ҳисоби, техназор — мутахассис "
                            "топинг ёки хизматингизни таклиф қилинг.")}
    S.log_hit(request, Hit.Kind.LIST, once="all")
    if q:  # нима қидирилди ва топилдими — панел → Статистика
        S.log_hit(request, Hit.Kind.SEARCH, q=q.casefold(), results=len(rows), once=q.casefold())
    if kind:
        page = Paginator(need if kind == "need" else offer, 24).get_page(g.get("page"))
        decorate(page.object_list)
        qd = urlencode({k: v for k, v in {"kind": kind, **filt}.items() if v})
        ctx.update(page=page, qd=qd)
    else:
        ctx.update(need=need[:PREVIEW], offer=offer[:PREVIEW])
        decorate(ctx["need"] + ctx["offer"])
    return render(request, "jobs/bozor_list.html", ctx)


def _seen_once(request, l, what) -> bool:
    """Кўриш ҳисоби: битта IP/фойдаланувчи — кунига бир марта (эгаси ҳисобланмайди)."""
    if request.user.is_authenticated and request.user.pk == l.owner_id:
        return False
    who = request.user.pk if request.user.is_authenticated else client_ip(request) or "?"
    key = f"bozor:{what}:{l.pk}:{who}"
    if cache.get(key):
        return False
    cache.set(key, 1, 86400)
    return True


@login_not_required
@require_safe
def bozor_detail(request, pk):
    _gate(request)
    l = get_object_or_404(Listing.objects.select_related("owner"), pk=pk)
    mine = request.user.is_authenticated and l.owner_id == request.user.pk
    if not l.live and not mine and not request.user.is_staff:
        raise Http404
    if l.live and _seen_once(request, l, "v"):
        Listing.objects.filter(pk=l.pk).update(views=F("views") + 1)
        S.log_hit(request, Hit.Kind.VIEW, listing=l)
    if l.live and request.user.is_authenticated and _seen_once(request, l, "c"):
        Listing.objects.filter(pk=l.pk).update(contact_views=F("contact_views") + 1)
        S.log_hit(request, Hit.Kind.CONTACT, listing=l)
    similar = list(live_qs().filter(kind=l.kind, category=l.category).exclude(pk=l.pk).select_related("owner")[:4])
    if len(similar) < 4:
        similar += list(live_qs().filter(kind=l.kind).exclude(pk__in=[l.pk, *[x.pk for x in similar]])
                        .select_related("owner")[:4 - len(similar)])
    decorate([l, *similar])
    url = request.build_absolute_uri(reverse("bozor_detail", args=[l.pk]))
    ctx = {"l": l, "mine": mine, "similar": similar,
           "login_url": reverse("login") + "?" + urlencode({"next": request.get_full_path()}),
           "tg_text": S.tg_text(l, url) if mine and l.live else "",
           "description": " ".join(l.description.split())[:155]}
    return render(request, "jobs/bozor_detail.html", ctx)


def _limit_info(user, exclude=None) -> dict:
    """Ҳар тур бўйича: чегара, ҳозирги «тирик» эълонлар (таҳрирланаётгани ҳисобга кирмайди)."""
    out = {}
    for k, _l in KINDS:
        qs = S.active_qs(user, k)
        if exclude:
            qs = qs.exclude(pk=exclude.pk)
        items = list(qs.order_by("-created")[:5])
        out[k] = {"max": S.max_for(k), "items": items, "full": len(items) >= S.max_for(k)}
    return out


def _form_ctx(request, l, v, errors, limits):
    texts = []
    for e in errors:
        n = limits["offer"]["max"] if e == "limit_offer" else limits["need"]["max"]
        texts.append(error_text(e).format(n))
    return {"l": l, "v": v, "errors": texts, "err_keys": set(errors), "limits": limits,
            "kinds": [(k, kind_form_label(k)) for k, _l in KINDS], "cats": [(k, cat_label(k)) for k, _l in CATEGORIES],
            "regions": [(k, region_label(k)) for k, _l in REGIONS], "day_choices": S.day_choices(),
            "max_days": S.max_days()}


FIELDS = ("kind", "category", "category_other", "title", "description", "region", "remote", "price", "term",
          "phone", "telegram", "days")


def bozor_edit(request, pk=None):
    _gate(request)
    l = get_object_or_404(Listing, pk=pk, owner=request.user) if pk else None
    if l and l.status == Listing.Status.CLOSED:
        raise Http404
    limits = _limit_info(request.user, exclude=l)
    v = {f: getattr(l, f) for f in FIELDS} if l else {"kind": request.GET.get("kind", "offer"), "remote": False,
                                                       "days": S.max_days()}
    errors = []
    if request.method == "POST":
        v, errors = S.validate(request.POST)
        if v["kind"] in limits and limits[v["kind"]]["full"]:  # тури ўзгартирилса ҳам чегара текширилади
            errors.append("limit_offer" if v["kind"] == "offer" else "limit_need")
        rkey = f"bozor:new:{request.user.pk}"
        if not l and not errors and cache.get(rkey, 0) >= NEW_PER_DAY:
            errors.append("limit")
        if not errors:
            obj = l or Listing(owner=request.user)
            for k, val in v.items():
                setattr(obj, k, val)
            obj.status = Listing.Status.PENDING  # ҳар ўзгариш — яна текширишга
            obj.reject_reason = ""
            obj.save()
            if not l:
                S.log_hit(request, Hit.Kind.NEW, listing=obj)
                cache.set(rkey, cache.get(rkey, 0) + 1, 86400)
            messages.success(request, _("Эълон юборилди. Админ текшириб чиққач сайтда кўринади."))
            return redirect("bozor_my")
    resp = render(request, "jobs/bozor_form.html", _form_ctx(request, l, v, errors, limits))
    resp["X-Robots-Tag"] = "noindex"
    return resp


def bozor_my(request):
    _gate(request)
    items = list(Listing.objects.filter(owner=request.user).order_by("-created"))
    decorate(items)
    resp = render(request, "jobs/bozor_my.html", {"items": items, "max_offer": S.max_for("offer"), "max_need": S.max_for("need"),
                                                     "bump_days": conf.get("bozor_bump_days"),
                                                     "max_days": S.max_days()})
    resp["X-Robots-Tag"] = "noindex"
    return resp


@require_POST
def bozor_action(request, pk):
    _gate(request)
    l = get_object_or_404(Listing, pk=pk, owner=request.user)
    act = request.POST.get("act")
    if act == "close" and l.status != Listing.Status.CLOSED:
        l.status = Listing.Status.CLOSED
        l.save(update_fields=["status", "updated"])
        messages.success(request, _("Эълон ёпилди."))
    elif act == "renew" and l.can_renew():
        l.approve()
        l.bump()  # узайтирилгани ҳам рўйхат бошига чиқади
        l.save(update_fields=["status", "reject_reason", "approved_at", "expires", "raised", "updated"])
        messages.success(request, _("Эълон яна {0} кунга узайтирилди.").format(l.days))
    elif act == "delete":  # эгаси ўз эълонини бутунлай ўчиради (тасдиқ — саҳифадаги confirm)
        l.delete()
        cache.delete("hub:counts")
        messages.success(request, _("Эълон ўчирилди."))
        return redirect("bozor_my")
    elif act == "bump":
        if l.can_bump():
            l.bump()
            l.save(update_fields=["raised", "updated"])
            messages.success(request, _("Эълон рўйхат бошига кўтарилди."))
        elif l.live:
            messages.error(request, _("Кейинги кўтариш: {0}.").format(timezone.localtime(l.next_bump()).strftime("%d.%m.%Y %H:%M")))
    nxt = request.POST.get("next", "")
    if nxt == "detail":
        return redirect("bozor_detail", l.pk)
    return redirect("bozor_my")
