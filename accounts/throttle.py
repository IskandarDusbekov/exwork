"""Уринишлар чеклови: битта email ёки IP'дан кўп хато кириш бўлса — вақтинча блок."""
import ipaddress
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import AuthAttempt, normalize_email

WINDOW = timedelta(minutes=15)
LOGIN_PER_EMAIL = 5     # 15 дақиқада битта ҳисобга 5 та хато пароль
LOGIN_PER_IP = 20       # битта IP'дан турли ҳисобларга
REGISTER_PER_IP = 5     # битта IP'дан 15 дақиқада нечта рўйхат
RESET_PER_IP = 5        # паролни тиклаш хати: битта IP'дан
RESET_PER_EMAIL = 3     # битта email'га (бировнинг почтасини хат билан тўлдириб бўлмасин)
VERIFY_PER_EMAIL = 3    # email тасдиқлаш хати: 15 дақиқада 3 та
VERIFY_GAP = 60         # хатлар орасида камида 60 сония


def _valid_ip(value):
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def client_ip(request):
    """Прокси ортида бўлса (NARXLASH_TRUST_PROXY=N — проксилар сони) X-Forwarded-For'нинг охиридан N-манзил,
    акс ҳолда REMOTE_ADDR. Мижоз ўзи ёзган манзиллар рўйхат бошида бўлади — улар ҳисобга олинмайди.
    Масалан, фақат nginx — 1; Cloudflare + nginx — 2. Нотўғри қиймат бўлса — REMOTE_ADDR."""
    remote = request.META.get("REMOTE_ADDR") or None
    hops = getattr(settings, "NARXLASH_TRUST_PROXY", 0)
    if hops:
        parts = [p for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
        if len(parts) >= hops:
            return _valid_ip(parts[-hops]) or remote
    return remote


def _recent(kind):
    return AuthAttempt.objects.filter(kind=kind, created__gte=timezone.now() - WINDOW)


def login_blocked(request, email) -> bool:
    recent = _recent(AuthAttempt.Kind.LOGIN)
    ip = client_ip(request)
    return (recent.filter(email=normalize_email(email)).count() >= LOGIN_PER_EMAIL
            or (ip is not None and recent.filter(ip=ip).count() >= LOGIN_PER_IP))


def register_blocked(request) -> bool:
    ip = client_ip(request)
    return ip is not None and _recent(AuthAttempt.Kind.REGISTER).filter(ip=ip).count() >= REGISTER_PER_IP


def reset_blocked(request, email) -> bool:
    recent = _recent(AuthAttempt.Kind.RESET)
    ip = client_ip(request)
    return (recent.filter(email=normalize_email(email)).count() >= RESET_PER_EMAIL
            or (ip is not None and recent.filter(ip=ip).count() >= RESET_PER_IP))


def verify_wait(email) -> int:
    """Тасдиқлаш хатини яна юборишгача неча сония кутиш керак (0 — юбориш мумкин)."""
    recent = _recent(AuthAttempt.Kind.VERIFY).filter(email=normalize_email(email))
    if recent.count() >= VERIFY_PER_EMAIL:
        first = recent.order_by("created").first().created
        return max(1, int((first + WINDOW - timezone.now()).total_seconds()))
    last = recent.order_by("-created").first()
    if last is not None:
        return max(0, int(VERIFY_GAP - (timezone.now() - last.created).total_seconds()))
    return 0


FLOOD_WINDOW = 3600     # сония
# битта IP'дан бир соатда битта формага нечта POST — одам бунча юбормайди. Бот рўйхатни соатига ~60 марта
# (дақиқасига бир) айлантирарди: 10 дақиқалик чегара уни ушламасди.
FLOOD_LIMITS = {"register": 15, "password": 15, "login": 40,
                "api_auth": 20}  # API: нотўғри токен билан урилиш (токен танлаш)


def flood(request, scope) -> bool:
    """Формага кетма-кет POST юбораётган бот: бир соатда ``FLOOD_LIMITS[scope]`` дан ошса IP ўзи блокланади
    (панел «Блокланган IP'лар»да «Авто» сабаби билан; блокдан чиқариш — ўша ерда). True — шу сўровни рад этиш.
    Ички ва локал манзиллар ҳеч қачон блокланмайди: прокси нотўғри созланса ҳамма nginx IP'си билан келади."""
    from django.core.cache import cache
    ip = client_ip(request)
    if ip is None:
        return False
    addr = ipaddress.ip_address(ip)
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        return False
    key = f"auth:flood:{scope}:{ip}"
    cache.add(key, 0, FLOOD_WINDOW)
    try:
        n = cache.incr(key)
    except ValueError:  # калит шу орада эскирди
        cache.set(key, 1, FLOOD_WINDOW)
        n = 1
    if n < FLOOD_LIMITS[scope]:
        return False
    from panel import sessions
    from panel.audit import log as audit
    from panel.models import BlockedIP, Event
    _, created = BlockedIP.objects.get_or_create(
        ip=ip, defaults={"reason": f"Авто: {FLOOD_WINDOW // 60} дақиқада {n} та POST /{scope}/"})
    if created:
        sessions.blocked_changed()
        audit(request, Event.Kind.ADMIN_IP, actor=False, detail=f"{ip}: авто-блок, /{scope}/ га {n} та POST")
    return True


# ===================== ро'йхат формасида бот текшируви (captcha ўрнига) =====================
# Одам кўрмайдиган тузоқ майдони (бот ҳамма майдонни тўлдиради) ва вақт: саҳифа очилгандан бери камида
# FORM_MIN_SECONDS ўтган бўлиши керак (бот GET'дан 1 сония кейин POST юборарди; одам 5 майдонни тўлдиради).
HONEYPOT = "fax_extra"
FORM_TOKEN = "form_t"
FORM_MIN_SECONDS = 3
FORM_MAX_AGE = 6 * 3600
_FORM_SALT = "accounts.register.form_t"


def form_token(at=None) -> str:
    from django.core import signing
    import time
    return signing.dumps(int(at if at is not None else time.time()), salt=_FORM_SALT)


def bot_post(request) -> bool:
    """True — POST одамдан эмас: тузоқ тўлдирилган, вақт белгиси йўқ/сохта/эскирган ёки жуда тез юборилган."""
    if not getattr(settings, "NARXLASH_FORM_BOTCHECK", True):
        return False
    if request.POST.get(HONEYPOT, "").strip():
        return True
    from django.core import signing
    import time
    try:
        at = signing.loads(request.POST.get(FORM_TOKEN, ""), salt=_FORM_SALT, max_age=FORM_MAX_AGE)
    except signing.BadSignature:  # SignatureExpired ҳам шу ерда
        return True
    age = time.time() - int(at)
    return not FORM_MIN_SECONDS <= age <= FORM_MAX_AGE


def record(request, kind, email=""):
    if kind == AuthAttempt.Kind.LOGIN:
        request.access_kind = "login_fail"  # панел «Кириш уринишлари»
    AuthAttempt.objects.filter(created__lt=timezone.now() - timedelta(days=1)).delete()  # эскилари керак эмас
    AuthAttempt.objects.create(kind=kind, email=normalize_email(email), ip=client_ip(request))


def clear_login_failures(email):
    AuthAttempt.objects.filter(kind=AuthAttempt.Kind.LOGIN, email=normalize_email(email)).delete()
