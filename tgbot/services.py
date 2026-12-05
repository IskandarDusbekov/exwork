"""Telegram орқали кириш, ҳисобга боғлаш ва бот хабарлари.

Кириш тартиби (парол ва почтасиз):
  1. Сайтда «Telegram орқали кириш» → ``start()``: бир марталик ``TgLogin`` (токен шу браузер сессиясида).
  2. Telegram очилади: ``t.me/<бот>?start=l<токен>`` → бот «Сиз сўрадингизми? Браузер, вақт» деб сўрайди.
  3. Ботда «Ҳа, кираман» → сўров тасдиқланади (фақат сўровни очган Telegram ҳисоби тасдиқлай олади).
  4. Сайт саҳифаси ҳар 2 сонияда сўрайди (``poll``) → ``finish()``: кириш / янги ҳисоб / боғлаш.

Хавфсизлик: токен 5 дақиқа ва бир марта; браузерга фақат шу сессиядаги токен киради (бошқа бировнинг
тасдиғи сизнинг браузерингизга кирмайди); ботдаги хабарда браузер ва вақт кўрсатилади — ўзи сўрамаган
одам «Йўқ»ни босади; икки босқичли кириш ёқиқ ҳисобда барибир илова коди сўралади."""
import logging
import secrets
import threading
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import api
from .models import TgAccount, TgLogin

log = logging.getLogger(__name__)

TG_DOMAIN = "telegram.invalid"  # .invalid — RFC 2606: бу манзилга хат ҳеч қачон кетмайди
TTL = timedelta(minutes=5)
SESSION_KEY = "_tg_login"
NEW_KEY = "_tg_new"  # тасдиқланган, лекин ҳали ҳисоби йўқ Telegram (рўйхатдан ўтиш формаси)


def placeholder_email(tg_id: int) -> str:
    return f"tg{int(tg_id)}@{TG_DOMAIN}"


def is_placeholder(email: str) -> bool:
    return (email or "").lower().endswith("@" + TG_DOMAIN)


def site_url() -> str:
    if settings.SITE_URL:
        return settings.SITE_URL
    host = next((h.lstrip(".") for h in settings.ALLOWED_HOSTS if h not in ("*", "localhost", "127.0.0.1")), "")
    return f"https://{host}" if host else "http://localhost:8000"


# ===================== сўров =====================
def start(request, *, next_url="") -> TgLogin:
    """Янги сўров: кирган бўлса — шу ҳисобга боғлаш, бўлмаса — кириш."""
    from accounts.throttle import client_ip
    user = request.user if request.user.is_authenticated else None
    tl = TgLogin.objects.create(token=secrets.token_urlsafe(24), kind=TgLogin.Kind.LINK if user else TgLogin.Kind.LOGIN,
                                user=user, next=(next_url or "")[:300], ip=(client_ip(request) or "")[:64],
                                ua=(request.META.get("HTTP_USER_AGENT") or "")[:200])
    request.session[SESSION_KEY] = tl.token
    return tl


def deep_link(tl: TgLogin) -> str:
    return f"https://t.me/{settings.TELEGRAM_BOT_NAME}?start=l{tl.token}"


def fresh(qs):
    return qs.filter(created__gte=timezone.now() - TTL)


def current(request):
    token = request.session.get(SESSION_KEY)
    return TgLogin.objects.filter(token=token).first() if token else None


def browser(ua: str) -> str:
    """Ботдаги хабар учун: «Chrome, Windows» каби қисқа ном."""
    u = (ua or "").lower()
    name = next((n for k, n in (("edg/", "Edge"), ("yabrowser", "Яндекс"), ("opr/", "Opera"), ("firefox", "Firefox"),
                                ("chrome", "Chrome"), ("safari", "Safari")) if k in u), "браузер")
    osn = next((n for k, n in (("android", "Android"), ("iphone", "iPhone"), ("ipad", "iPad"), ("windows", "Windows"),
                               ("mac os", "macOS"), ("linux", "Linux")) if k in u), "")
    return f"{name}, {osn}" if osn else name


# ===================== бот томони =====================
def ask(tl: TgLogin, frm: dict, chat_id: int) -> str:
    """``/start l<токен>`` келди: сўровни очган Telegram ёзилади, тасдиқ тугмалари юборилади."""
    with transaction.atomic():
        tl = TgLogin.objects.select_for_update().get(pk=tl.pk)
        if tl.status not in (TgLogin.Status.WAIT, TgLogin.Status.ASKED) or tl.created < timezone.now() - TTL:
            return "expired"
        if tl.tg_id and tl.tg_id != frm.get("id"):
            return "other"  # бошқа Telegram аввал очган — бу сўров ўшаники
        tl.status, tl.tg_id = TgLogin.Status.ASKED, frm.get("id")
        tl.tg = {k: (frm.get(k) or "")[:128] for k in ("username", "first_name", "last_name")}
        tl.save(update_fields=["status", "tg_id", "tg"])
    when = timezone.localtime(tl.created).strftime("%H:%M")
    if tl.kind == TgLogin.Kind.LINK:
        who = tl.user.get_full_name() or tl.user.email if tl.user else ""
        text = (f"mhisobot.uz: Telegram'ни «{who}» ҳисобига боғлаш сўралди.\n"  # i18n: ok — бот матни
                f"Браузер: {browser(tl.ua)} · {when}\n\nСиз сўраган бўлсангиз — «Ҳа, боғлайман»ни босинг.")  # i18n: ok
        yes = "✅ Ҳа, боғлайман"  # i18n: ok
    else:
        text = (f"mhisobot.uz сайтига кириш сўралди.\nБраузер: {browser(tl.ua)} · {when}\n\n"  # i18n: ok
                "Сиз сўраган бўлсангиз — «Ҳа, кираман»ни босинг. Сўрамаган бўлсангиз — «Йўқ»: "  # i18n: ok
                "бу ҳаволани бошқа бировга берманг.")  # i18n: ok
        yes = "✅ Ҳа, кираман"  # i18n: ok
    try:
        m = api.send(chat_id, text, api.buttons([(yes, {"callback_data": f"ok:{tl.pk}"}),
                                                 ("✖ Йўқ", {"callback_data": f"no:{tl.pk}"})]))  # i18n: ok
        TgLogin.objects.filter(pk=tl.pk).update(msg={"chat_id": chat_id, "message_id": m.get("message_id")})
    except api.ApiError as e:
        log.warning("tgbot: тасдиқ хабари кетмади: %s", e)  # i18n: ok — лог
    return "asked"


def answer(pk: int, ok: bool, frm: dict) -> str:
    """Ботдаги тугма босилди. Фақат сўровни очган Telegram, фақат 5 дақиқа ичида."""
    with transaction.atomic():
        tl = TgLogin.objects.select_for_update().filter(pk=pk).first()
        if tl is None or tl.tg_id != frm.get("id"):
            return "bad"
        if tl.status != TgLogin.Status.ASKED or tl.created < timezone.now() - TTL:
            return "expired"
        tl.status = TgLogin.Status.OK if ok else TgLogin.Status.NO
        tl.save(update_fields=["status"])
    return "ok" if ok else "no"


# ===================== сайт томони =====================
def claim(tl: TgLogin) -> bool:
    """Тасдиқланган сўров бир марта ишлатилади (иккита бир вақтдаги ``poll`` — биттаси)."""
    return bool(fresh(TgLogin.objects.filter(pk=tl.pk, status=TgLogin.Status.OK)).update(status=TgLogin.Status.USED))


def tg_fields(tl: TgLogin) -> dict:
    return {"username": tl.tg.get("username", "")[:64], "first_name": tl.tg.get("first_name", "")[:128],
            "last_name": tl.tg.get("last_name", "")[:128]}


def link(user, tl: TgLogin) -> str:
    """Telegram'ни ҳисобга боғлайди: "ok", ёки "taken" — бу Telegram бошқа ҳисобда."""
    with transaction.atomic():
        other = TgAccount.objects.select_for_update().filter(tg_id=tl.tg_id).exclude(user=user).first()
        if other is not None:
            return "taken"
        TgAccount.objects.update_or_create(user=user, defaults={"tg_id": tl.tg_id, "blocked": False, **tg_fields(tl)})
    return "ok"


def account_of(tg_id):
    return TgAccount.objects.select_related("user").filter(tg_id=tg_id).first()


def create_user(tg: dict, first_name: str, last_name: str):
    """Telegram орқали янги ҳисоб: почта — ички (хат кетмайди), пароль йўқ (фақат Telegram орқали киради)."""
    from django.contrib.auth import get_user_model

    from jobs.pages import terms
    User = get_user_model()
    t = terms()
    agreed = t["mode"] != "off"
    with transaction.atomic():
        if TgAccount.objects.filter(tg_id=tg["id"]).exists():
            return None
        user = User.objects.create_user(placeholder_email(tg["id"]), None, first_name=first_name.strip()[:150],
                                        last_name=last_name.strip()[:150],
                                        terms_accepted_at=timezone.now() if agreed else None,
                                        terms_version=t["version"] if agreed else None)
        TgAccount.objects.create(user=user, tg_id=tg["id"], username=(tg.get("username") or "")[:64],
                                 first_name=(tg.get("first_name") or "")[:128], last_name=(tg.get("last_name") or "")[:128])
    return user


def can_unlink(user) -> bool:
    """Telegram'ни узиш мумкинми: ҳақиқий почта ва пароль бўлса (акс ҳолда ҳисобга кириб бўлмай қолади)."""
    return not is_placeholder(user.email) and user.has_usable_password()


# ===================== хабарлар =====================
def _sync() -> bool:
    return getattr(settings, "TELEGRAM_SYNC", False)


def _deliver(acc_pk: int, chat_id: int, text: str, markup):
    try:
        api.send(chat_id, text, markup)
    except api.ApiError as e:
        if e.code == 403:  # фойдаланувчи ботни блоклаган — /start қилгунча юбормаймиз
            TgAccount.objects.filter(pk=acc_pk).update(blocked=True)
        else:
            log.warning("tgbot: хабар кетмади: %s", e)  # i18n: ok — лог
    finally:
        if not _sync():
            from django.db import close_old_connections
            close_old_connections()


def notify(user, text: str, *, url: str = "", button: str = "") -> bool:
    """Фойдаланувчига бот орқали хабар (Telegram боғланган, хабарлар ёқиқ ва бот блокланмаган бўлса).
    Асосий ишни ҳеч қачон бузмайди ва кутдирмайди (орқа фонда)."""
    if not api.enabled() or user is None:
        return False
    try:
        acc = TgAccount.objects.filter(user_id=getattr(user, "pk", user), notify=True, blocked=False).first()
    except Exception:  # noqa: BLE001
        return False
    if acc is None:
        return False
    if url and not url.startswith("http"):
        url = site_url() + url
    markup = api.buttons([(button or "Очиш", {"url": url})]) if url else None  # i18n: ok — бот тугмаси
    if _sync():
        _deliver(acc.pk, acc.tg_id, text, markup)
    else:
        threading.Thread(target=_deliver, args=(acc.pk, acc.tg_id, text, markup), daemon=True, name="tg-notify").start()
    return True


def notify_safe(user, text: str, **kw) -> bool:
    try:
        return notify(user, text, **kw)
    except Exception:  # noqa: BLE001 — хабар учун иш бузилмасин
        log.exception("tgbot: хабар")  # i18n: ok — лог
        return False
