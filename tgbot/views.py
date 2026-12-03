"""Сайт томони: «Telegram орқали кириш» тугмаси (``tg_start``), кутиш (``tg_poll``), янги ҳисоб формаси (``tg_new``),
созламаларда боғлаш / узиш / хабарлар; бот webhook'и — ``hook.py``."""
from hmac import compare_digest

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.utils.translation import gettext as _

from accounts.throttle import client_ip
from accounts.views import HOME, _next_url, _pending
from panel.audit import log as audit
from panel.models import Event

from . import api, profile as P, services as S
from .models import TgAccount, TgLogin

START_LIMIT = 20  # бир IP'дан 10 дақиқада


def _enabled_or_404():
    if not api.enabled():
        raise Http404


@login_not_required
@require_POST
@never_cache
def tg_start(request):
    """Бир марталик сўров ва Telegram ҳаволаси. JS'сиз — тўғридан-тўғри Telegram'га."""
    _enabled_or_404()
    key = f"tg:start:{client_ip(request) or '?'}"
    if not cache.add(key, 1, 600) and cache.incr(key) > START_LIMIT:
        return JsonResponse({"error": _("Жуда кўп уриниш. 10 дақиқадан кейин қайта уриниб кўринг.")}, status=429)
    tl = S.start(request, next_url=_next_url(request))
    url = S.deep_link(tl)
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"url": url, "poll": reverse("tg_poll")})
    return redirect(url)


@login_not_required
@require_GET
@never_cache
def tg_poll(request):
    """Саҳифа ҳар 2 сонияда сўрайди: wait / denied / expired / done (+ url) / error (+ text)."""
    _enabled_or_404()
    tl = S.current(request)
    if tl is None:
        return JsonResponse({"state": "expired"})
    if tl.created < timezone.now() - S.TTL:
        return JsonResponse({"state": "expired"})
    if tl.status == TgLogin.Status.NO:
        return JsonResponse({"state": "denied"})
    if tl.status in (TgLogin.Status.WAIT, TgLogin.Status.ASKED):
        return JsonResponse({"state": "wait", "asked": tl.status == TgLogin.Status.ASKED})
    if tl.status == TgLogin.Status.USED or not S.claim(tl):
        return JsonResponse({"state": "expired"})
    request.session.pop(S.SESSION_KEY, None)
    url, error = _finish(request, tl)
    return JsonResponse({"state": "error", "text": error} if error else {"state": "done", "url": url})


def _finish(request, tl: TgLogin):
    """(қаерга, хато). Боғлаш — шу ҳисобга; кириш — бор ҳисобга ёки янги ҳисоб формасига."""
    if tl.kind == TgLogin.Kind.LINK:
        if not request.user.is_authenticated or request.user.pk != tl.user_id:
            return "", _("Сўров бошқа ҳисобдан — саҳифани янгиланг.")
        if S.link(request.user, tl) == "taken":
            return "", _("Бу Telegram бошқа ҳисобга боғланган. Аввал ўша ҳисобдан узинг.")
        audit(request, Event.Kind.TG_LINK, detail=f"tg:{tl.tg_id}")
        P.after_link(tl.tg_id)
        messages.success(request, _("Telegram боғланди: энди у орқали кира оласиз ва хабарлар келади."))
        return reverse("user_settings") + "#telegram", ""
    acc = S.account_of(tl.tg_id)
    if acc is not None:
        user = acc.user
        if not user.is_active:
            return "", _("Бу ҳисоб ўчирилган. Ёрдам хизматига ёзинг.")
        TgAccount.objects.filter(pk=acc.pk).update(last_login=timezone.now(), blocked=False, **S.tg_fields(tl))
        P.after_link(tl.tg_id)
        from accounts.models import TwoFactor
        if TwoFactor.objects.filter(user=user).exists():  # ходим: илова коди барибир сўралади
            _pending(request, user, tl.next)
            return reverse("login_code"), ""
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return tl.next or reverse(HOME), ""
    from panel import conf
    if conf.get("signup") != "open":
        return "", _("Бу Telegram билан ҳисоб йўқ, рўйхатдан ўтиш эса ҳозир ёпиқ.")
    request.session[S.NEW_KEY] = {"id": tl.tg_id, **S.tg_fields(tl), "at": int(timezone.now().timestamp()),
                                  "next": tl.next}
    return reverse("tg_new"), ""


@login_not_required
@never_cache
def tg_new(request):
    """Telegram тасдиқланди, ҳисоб йўқ: исм, фамилия ва шартлар — кейин ҳисоб очилади ва киради."""
    _enabled_or_404()
    tg = request.session.get(S.NEW_KEY)
    if not tg or timezone.now().timestamp() - tg.get("at", 0) > 1800:
        request.session.pop(S.NEW_KEY, None)
        messages.error(request, _("Вақт тугади — «Telegram орқали кириш»ни қайта босинг."))
        return redirect("register")
    from jobs.pages import terms
    t = terms()
    first = (request.POST.get("first_name") if request.method == "POST" else tg.get("first_name")) or ""
    last = (request.POST.get("last_name") if request.method == "POST" else tg.get("last_name")) or ""
    error = ""
    if request.method == "POST":
        from panel import conf
        if conf.get("signup") != "open":
            error = _("Рўйхатдан ўтиш ҳозир ёпиқ.")
        elif not first.strip() or not last.strip():
            error = _("Исм ва фамилияни ёзинг.")
        elif t["mode"] == "checkbox" and request.POST.get("agree") != "1":
            error = _("Рўйхатдан ўтиш учун шартларга рози бўлинг.")
        else:
            user = S.create_user(tg, first, last)
            if user is None:
                error = _("Бу Telegram билан ҳисоб аллақачон очилган — «Кириш»ни босинг.")
            else:
                request.session.pop(S.NEW_KEY, None)
                P.after_link(tg["id"])
                audit(request, Event.Kind.REGISTER, actor=user, detail=f"{user.get_full_name()} · Telegram")
                login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                return redirect(tg.get("next") or HOME)
    return render(request, "tgbot/new.html", {"tg": tg, "first": first, "last": last, "terms": t, "error": error})


@require_POST
def tg_settings(request):
    """Созламалар: хабарларни ёқиш/ўчириш, Telegram'ни узиш."""
    _enabled_or_404()
    acc = TgAccount.objects.filter(user=request.user).first()
    act = request.POST.get("act")
    if acc is None:
        return redirect(reverse("user_settings") + "#telegram")
    if act in ("on", "off"):
        acc.notify = act == "on"
        acc.save(update_fields=["notify"])
        messages.success(request, _("Хабарлар ёқилди.") if acc.notify else _("Хабарлар ўчирилди."))
    elif act == "unlink":
        if not S.can_unlink(request.user):
            messages.error(request, _("Узиб бўлмайди: ҳисобингизга фақат Telegram орқали кирасиз. Аввал почта ва пароль қўшинг."))
        else:
            acc.delete()
            audit(request, Event.Kind.TG_LINK, detail="узилди")  # i18n: ok
            messages.success(request, _("Telegram узилди."))
    return redirect(reverse("user_settings") + "#telegram")


@login_not_required
@csrf_exempt
@require_POST
def tg_hook(request):
    """Бот webhook'и: фақат Telegram (сирли сарлавҳа ``setWebhook`` да берилган) — бошқа сўров 403."""
    if not api.enabled():
        raise Http404
    got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not compare_digest(got.encode(), settings.TELEGRAM_WEBHOOK_SECRET.encode()):
        return HttpResponseForbidden()
    from .hook import handle
    handle(request.body)
    return JsonResponse({"ok": True})
