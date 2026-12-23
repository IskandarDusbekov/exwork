# i18n: ok-file — ички маълумот / тил номлари (ҳар бири ўз ёзувида)
"""Нархлаш web: email + parol bilan kirish; har bir smetachi faqat o'z ishlarini ko'radi."""
import os
import sys
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY o'rnatilmagan (production'da majburiy)")
    SECRET_KEY = "dev-only-not-for-production"
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "jobs",
    "panel",
    "resbase",
    "narxbaza",
    "katalog",
    "rassenka",
    "tgbot",
    "texnazor",
    "support",
    "news",
    "billing",
    "shablon",
    "ai",
    "prochie",
    "bozor",
    "api",
    "tnbaza",]

MIDDLEWARE = [
    "panel.access.AccessLogMiddleware",  # кириш уринишлари (хотирада йиғиб, дақиқада бир ёзади) — энг биринчи
    "panel.monitor.RequestMonitorMiddleware",  # панел «Тизим»: сўров вақти, айни пайтдаги сўровлар (кешда)
    "django.middleware.security.SecurityMiddleware",
    "panel.middleware.SecurityHeadersMiddleware",  # Permissions-Policy ва бошқа ҳимоя сарлавҳалари
    "whitenoise.middleware.WhiteNoiseMiddleware",  # static файллар (CSS, admin) — nginx'сиз ҳам
    "panel.middleware.BlockedIPMiddleware",  # блокланган IP — ҳеч нарса очилмайди
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "web.i18n.LanguageMiddleware",  # тил: ҳисобдаги танлов / cookie / асосий (кирилл); панел — доим кирилл
    # Hamma sahifa sukut bo'yicha yopiq: ochiqlari (kirish, ro'yxat, «Тизим ҳақида») @login_not_required
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "panel.middleware.StaffTwoFactorMiddleware",  # панел / админ — фақат икки босқичли кириш билан
    "panel.middleware.SessionTrackMiddleware",  # IP, қурилма, охирги фаоллик
    "panel.track.TrackMiddleware",  # фойдаланувчи йўли: юклаш → текшириш → нархлаш → натижа (панел «Фойдаланувчи йўли»)
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
]

ROOT_URLCONF = "web.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": False,  # юкловчи пастда: app_directories + кирилл матнни таржимага ўраш (web/tr.py)
        "OPTIONS": {
            "loaders": [("django.template.loaders.cached.Loader", ["web.tr.Loader"])],
            "builtins": ["web.tr"],  # {% tr %}, {% tra %}, {% trj %} — юкловчи қўйган теглар
            "context_processors": [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
            "accounts.context.signup",
            "tgbot.context.tg",
            "support.context.support",
            "news.context.news",
            "jobs.context.ui",
            "web.i18n.context",
        ]},
    },
]

WSGI_APPLICATION = "web.wsgi.application"

# ===================== baza, kesh, fondagi ishlar =====================
# DATABASE_URL=postgres://user:parol@host:5432/narxlash  — PostgreSQL (production'da majburiy)
# bo'lmasa — SQLite (faqat ishlab chiqish uchun: bir vaqtda ko'p yozishni ko'tarmaydi)
DATABASE_URL = os.environ.get("DATABASE_URL", "")
if DATABASE_URL:
    _db = urlsplit(DATABASE_URL)
    if _db.scheme not in ("postgres", "postgresql"):
        raise ImproperlyConfigured("DATABASE_URL: faqat postgres://… qo'llanadi")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(_db.path.lstrip("/")),
            "USER": unquote(_db.username or ""),
            "PASSWORD": unquote(_db.password or ""),
            "HOST": _db.hostname or "localhost",
            "PORT": _db.port or 5432,
            "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),  # ulanish qayta ishlatiladi
            "CONN_HEALTH_CHECKS": True,
            # ?sslmode=require kabi parametrlar to'g'ridan-to'g'ri psycopg'ga
            "OPTIONS": dict(parse_qsl(_db.query)),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            # timeout — papka fonda narxlanayotganda sahifa so'rovlari kutib turadi. IMMEDIATE — tranzaksiya yozish
            # qulfini boshida oladi: aks holda «o'qib-keyin-yozish» (update_or_create) parallel so'rovlarda kutmasdan
            # «database is locked» beradi. WAL — o'qish yozishni to'smaydi.
            "OPTIONS": {"timeout": 30, "transaction_mode": "IMMEDIATE",
                        "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;"},
        }
    }

# REDIS_URL=redis://localhost:6379/0 — umumiy kesh: barcha sayt jarayonlari va worker'lar bir xil ko'radi
# (IP bloklar, onlayn holat, statistika keshi). Bo'lmasa — har jarayonning o'z xotirasi (faqat bitta jarayon uchun).
REDIS_URL = os.environ.get("REDIS_URL", "")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "narxlash",
            "TIMEOUT": 300,
        }
    }
# Sessiyalar bazada qoladi (kesh emas): admin sessiyani tugatsa yoki IP bloklasa — darhol kuchga kiradi.

# Fondagi ishlar (papka ochish/narxlash): "worker" — alohida ``manage.py run_worker`` jarayoni (production);
# "thread" — saytning o'zida oqim (ishlab chiqish). Production'da standart — worker.
# «Менинг офёрталарим» (narxlangan smetalardan ofyorta) — tugmalari hozircha yashirin; sahifalar URL bilan ochiladi
# Panel va Django admin — faqat ikki bosqichli kirish bilan (is_staff). O'chirish faqat favqulodda: 0
NARXLASH_STAFF_2FA = os.environ.get("NARXLASH_STAFF_2FA", "1") == "1"
# Ro'yxat formasida botga qarshi ko'rinmas tuzoq va vaqt tekshiruvi (captcha o'rniga). Testlarda — faqat @pytest.mark.botcheck
NARXLASH_FORM_BOTCHECK = os.environ.get("NARXLASH_FORM_BOTCHECK", "1") == "1"
# API v1 (docs/reja-api-v1.md): sukut — o'chiq; panel «Созламалар → API» kaliti bilan yoqiladi
NARXLASH_API = os.environ.get("NARXLASH_API", "0") == "1"
TEXNAZOR_MY_OFYORTA = os.environ.get("TEXNAZOR_MY_OFYORTA", "0") == "1"
# тайёр файлларда mhisobot.uz белгиси: файл номи ва LOG листидаги ёзув (файл хусусиятларидагиси — доим)
NARXLASH_BRAND = os.environ.get("NARXLASH_BRAND", "1") == "1"
# тендер жадваллари (ВОР, компонентлар, сводка) тугмалари — панелдан ўчирилиши мумкин
NARXLASH_TENDER_TABLES = os.environ.get("NARXLASH_TENDER_TABLES", "1") == "1"
# пулли режим (панел «Созламалар» → «Тўлов»): ўчиқ — ҳамма нарса бепул; нархлар — сўмда
# Telegram бот: кириш / рўйхатдан ўтиш ва хабарлар (tgbot). Учаласи ёзилса — ёқиқ, бўш бўлса — тугмалар йўқ.
# TELEGRAM_BOT_NAME — @ сиз (masalan mhisobot_bot); токен — @BotFather дан; SECRET — webhook сири (ўзингиз ўйлаб топасиз)
TELEGRAM_BOT_NAME = os.environ.get("TELEGRAM_BOT_NAME", "").lstrip("@")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")  # хабардаги ҳаволалар учун; бўш — ALLOWED_HOSTS дан
BILLING_ON = os.environ.get("BILLING_ON", "0") == "1"
BILLING_ROW_PRICE = int(os.environ.get("BILLING_ROW_PRICE", "4"))  # тарифдан ошган ҳар қатор
BILLING_OBJECT_PRICE = int(os.environ.get("BILLING_OBJECT_PRICE", "5000"))  # тарифдан ошган техназор объекти, ойига
BILLING_TOPUP_MIN = int(os.environ.get("BILLING_TOPUP_MIN", "10000"))  # бир тўловда энг кам / энг кўп сумма
BILLING_TOPUP_MAX = int(os.environ.get("BILLING_TOPUP_MAX", "5000000"))
BILLING_DISC_3 = int(os.environ.get("BILLING_DISC_3", "10"))  # узоқ муддат чегирмаси, %
BILLING_DISC_6 = int(os.environ.get("BILLING_DISC_6", "15"))
BILLING_DISC_12 = int(os.environ.get("BILLING_DISC_12", "25"))
# очилмаган смета: бошидаги шунча фоиз қатор очиқ, қолгани хира (billing/lock.py)
BILLING_PREVIEW_PCT = int(os.environ.get("BILLING_PREVIEW_PCT", "25"))
# 30 кунда очилмай турган ишлар чегараси (шундан кейин янгисини юклаш учун биронтасини очиш керак); 0 — чексиз
BILLING_UNOPENED_MAX = int(os.environ.get("BILLING_UNOPENED_MAX", "5"))
# Click (SHOP API) — Click берган маълумотлар. Учаласи ёзилса — «Балансни тўлдириш» ишлайди (billing/click.py).
# Click кабинетида: Prepare URL — https://<сайт>/balance/click/prepare/, Complete URL — .../balance/click/complete/
# Дона пакет ва картага ўтказма — панелда ёқилади (карта рақами ҳам ўша ерда)
BILLING_PACKS_ON = os.environ.get("BILLING_PACKS_ON", "0") == "1"
BILLING_DOC_ROWS = int(os.environ.get("BILLING_DOC_ROWS", "2000"))  # 1 дона — шунча қаторгача смета
BILLING_CARD_ON = os.environ.get("BILLING_CARD_ON", "0") == "1"
BILLING_CARD_NUMBER = os.environ.get("BILLING_CARD_NUMBER", "")
BILLING_CARD_HOLDER = os.environ.get("BILLING_CARD_HOLDER", "")
BILLING_CARD_NOTE = os.environ.get("BILLING_CARD_NOTE", "")
TELEGRAM_SMETA = os.environ.get("TELEGRAM_SMETA", "0") == "1"  # ботга ташланган сметани нархлаш (панелда)
CLICK_SERVICE_ID = os.environ.get("CLICK_SERVICE_ID", "")
CLICK_MERCHANT_ID = os.environ.get("CLICK_MERCHANT_ID", "")
CLICK_SECRET_KEY = os.environ.get("CLICK_SECRET_KEY", "")
CLICK_MERCHANT_USER_ID = os.environ.get("CLICK_MERCHANT_USER_ID", "")  # ихтиёрий
NARXLASH_TASKS = os.environ.get("NARXLASH_TASKS", "thread" if DEBUG else "worker")
if NARXLASH_TASKS not in ("thread", "worker"):
    raise ImproperlyConfigured("NARXLASH_TASKS: thread yoki worker")

# ===================== тил (web/i18n.py) =====================
# асосий — кирилл ўзбекча (манба матнлар шу тилда); лотин ва рус — locale/ даги таржималар
LANGUAGE_CODE = "uz-cyrl"
LANGUAGES = [("uz-cyrl", "Ўзбекча"), ("uz-latn", "Oʻzbekcha"), ("ru", "Русский")]
LOCALE_PATHS = [BASE_DIR / "locale"]
# сон ва сана кўриниши уччала тилда ҳам аввалгидек (рус: 1 234,56; 23.11.2026)
FORMAT_MODULE_PATH = ["web.formats"]
from django.conf.locale import LANG_INFO  # noqa: E402 — Django бу иккита кодни билмайди

LANG_INFO.update({
    "uz-cyrl": {"bidi": False, "code": "uz-cyrl", "name": "Uzbek (Cyrillic)", "name_local": "Ўзбекча"},
    "uz-latn": {"bidi": False, "code": "uz-latn", "name": "Uzbek (Latin)", "name_local": "Oʻzbekcha"},
})
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True

# ===================== auth va xavfsizlik =====================
AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"  # киргандан кейин — «Иш столи»
# Django admin va boshqaruv paneli manzillari — production'da taxmin qilib bo'lmaydigan uzun yo'l qo'ying
ADMIN_URL = os.environ.get("NARXLASH_ADMIN_URL", "admin/")
PANEL_URL = os.environ.get("NARXLASH_PANEL_URL", "panel/")
for _name, _url in (("NARXLASH_ADMIN_URL", ADMIN_URL), ("NARXLASH_PANEL_URL", PANEL_URL)):
    if not re.fullmatch(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*/", _url):
        raise ImproperlyConfigured(f"{_name}: faqat lotin harf, raqam, - va _, oxirida / (masalan: boshqaruv-7f3a9c/)")
if ADMIN_URL == PANEL_URL:
    raise ImproperlyConfigured("NARXLASH_ADMIN_URL va NARXLASH_PANEL_URL bir xil bo'lmasin")

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",  # eng kuchli; eski PBKDF2 xeshlar kirishda yangilanadi
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
     "OPTIONS": {"user_attributes": ("email", "first_name", "last_name")}},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

SESSION_COOKIE_AGE = 7 * 24 * 3600
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
# «Кириш уринишлари» (panel.access): тестларда ўчиқ — бошқа тестлардаги сўровлар саналмасин
NARXLASH_ACCESS_LOG = os.environ.get("NARXLASH_ACCESS_LOG", "1") == "1" and sys.argv[1:2] != ["test"]
CSRF_FAILURE_VIEW = "panel.access.csrf_failure"  # рад этилиш «Кириш уринишлари»да кўринади
CSRF_COOKIE_HTTPONLY = True  # JS tokenni formadagi yashirin maydondan oladi, cookie'dan emas
X_FRAME_OPTIONS = "DENY"
# Content-Security-Policy: skript, uslub, rasm va so'rovlar faqat o'z saytimizdan (shriftlar — Google Fonts).
# XSS bo'lib qolsa ham begona saytdan skript yuklab bo'lmaydi va ma'lumot boshqa domenga yuborilmaydi (connect-src,
# form-action). Sahifalardagi kichik ichki <script> / onclick lar hozircha bor — shuning uchun 'unsafe-inline'.
from django.utils.csp import CSP  # noqa: E402

SECURE_CSP = {
    "default-src": [CSP.SELF],
    # googletagmanager / mc.yandex.ru — панел «SEO» да аналитика ёқилса (фақат очиқ саҳифаларда уланади)
    "script-src": [CSP.SELF, CSP.UNSAFE_INLINE, "https://www.googletagmanager.com", "https://mc.yandex.ru"],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE, "https://fonts.googleapis.com"],
    "font-src": [CSP.SELF, "https://fonts.gstatic.com", "data:"],
    "img-src": [CSP.SELF, "data:", "blob:", "https://i.ytimg.com", "https://*.google-analytics.com", "https://www.googletagmanager.com",
                "https://mc.yandex.ru"],
    "connect-src": [CSP.SELF, "https://*.google-analytics.com", "https://*.analytics.google.com",
                    "https://www.googletagmanager.com", "https://mc.yandex.ru", "https://mc.yandex.com"],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
    # 6-босқич: панелда қўшилган видео дарслар — фақат YouTube'нинг cookie'сиз манзили ва унинг расмлари
    # 'self' — Муҳандис AI смета / объект жадвалини модалда очади (у саҳифалар фақат шу сайтга рамка рухсат беради)
    "frame-src": [CSP.SELF, "https://www.youtube-nocookie.com"],
}
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
# Berilmasa — production'da ALLOWED_HOSTS dagi domenlardan: mhisobot.uz → https://mhisobot.uz,
# .mhisobot.uz → https://*.mhisobot.uz (localhost va IP — kerak emas)
if not CSRF_TRUSTED_ORIGINS and not DEBUG:
    CSRF_TRUSTED_ORIGINS = [
        "https://" + ("*" + h if h.startswith(".") else h) for h in ALLOWED_HOSTS
        if h not in ("*", "localhost") and not re.fullmatch(r"[\d.:\[\]]+", h)
    ]
# Nginx kabi proksi ortida: X-Forwarded-For / X-Forwarded-Proto ga faqat shunda ishoniladi.
# Qiymat — sayt oldidagi proksilar soni: faqat nginx — 1; Cloudflare + nginx — 2; to'g'ridan-to'g'ri — 0.
# Proksi ortida 0 qolsa, hamma foydalanuvchi bitta IP (proksi manzili) bo'lib ko'rinadi: kirish cheklovi va
# IP bloklash hammaga birdan ta'sir qiladi.
try:
    NARXLASH_TRUST_PROXY = max(0, int(os.environ.get("NARXLASH_TRUST_PROXY", "0") or 0))
except ValueError:
    raise ImproperlyConfigured("NARXLASH_TRUST_PROXY: proksilar soni (0, 1, 2 …)")
if NARXLASH_TRUST_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SSL_REDIRECT", "1") == "1"
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

# ===================== loglar =====================
# Konsol + fayl (logs/narxlash.log, 10 MB × 5 ta, aylanib turadi) + panel («Хатолар»: WARNING va undan yuqori).
LOG_DIR = Path(os.environ.get("NARXLASH_LOG_DIR", BASE_DIR / "logs"))
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {"format": "%(asctime)s %(levelname)s %(name)s [%(process)d %(threadName)s] %(message)s"},
    },
    "filters": {"skip_noise": {"()": "panel.logs.SkipNoise"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
        "file": {"class": "logging.handlers.RotatingFileHandler", "filename": LOG_DIR / "narxlash.log",
                 "maxBytes": 10 * 1024 * 1024, "backupCount": 5, "encoding": "utf-8", "formatter": "verbose",
                 "delay": True},
        "panel": {"class": "panel.logs.DBLogHandler", "level": "WARNING", "filters": ["skip_noise"]},
    },
    "root": {"level": "INFO", "handlers": ["console", "file", "panel"]},
    "loggers": {
        "django.server": {"level": "INFO", "handlers": ["console"], "propagate": False},  # runserver сўровлари
        "django.db.backends": {"level": "WARNING"},
    },
}

# ===================== email (паролни тиклаш) =====================
# SMTP созламалари — панел «Почта» бўлимида (базада, пароль шифрланган) ёки шу ердаги .env да:
# EMAIL_HOST, EMAIL_PORT, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, EMAIL_USE_TLS / EMAIL_USE_SSL. Иккаласида ҳам
# сервер бўлмаса — хатлар консолга чиқади (ишлаб чиқиш). panel.mail.PanelMailBackend ҳар сафар қайта ўқийди.
_email_host = os.environ.get("EMAIL_HOST", "")
NARXLASH_EMAIL_ON = bool(_email_host)  # фақат .env ҳақида; ҳақиқий ҳолат — panel.mail.configured()
MAILERS = {"default": {"BACKEND": "panel.mail.PanelMailBackend", "OPTIONS": {}}}
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "mhisobot <noreply@localhost>")
PASSWORD_RESET_TIMEOUT = 2 * 3600  # ҳавола 2 соат амал қилади
PASSWORD_RESET_CODE_MINUTES = 15  # хатдаги 6 рақамли код (шу браузерда киритилади)
EMAIL_VERIFY_LINK_HOURS = 48  # рўйхатдан ўтгандаги хат: тасдиқлаш ҳаволаси (код — PASSWORD_RESET_CODE_MINUTES)

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "web" / "static"]  # css/app.css — frontend/ да йиғилади (npm run build)
STATIC_ROOT = Path(os.environ.get("NARXLASH_STATIC_ROOT", BASE_DIR / "staticfiles"))  # manage.py collectstatic
STATIC_ROOT.mkdir(parents=True, exist_ok=True)  # WhiteNoise бўш бўлса ҳам кутади (ишлаб чиқишда огоҳлантирмасин)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # production: номида хеш (браузер кеши янгиланишда бузилмайди) ва gzip/brotli; collectstatic шарт
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG
                    else "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Yuklangan va natija fayllar: media/jobs/<uuid>/
MEDIA_ROOT = Path(os.environ.get("NARXLASH_MEDIA_ROOT", BASE_DIR / "media"))
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024
NARXLASH_MAX_UPLOAD = 30 * 1024 * 1024  # bitta fayl uchun
TEXNAZOR_MAX_UPLOAD = 60 * 1024 * 1024  # техназор офёрта файли
SHABLON_MAX_UPLOAD = 20 * 1024 * 1024  # шаблонлар кутубхонаси: битта файл (панелда ўзгаради)
# «Прочие затраты» (/prochie/): ВМҚ № 583 2027-01-01 дан кучга киради, матни ҳали текширилмоқда — бошида ёпиқ
PROCHIE_OPEN = os.environ.get("PROCHIE_OPEN", "0") == "1"
# Захира нусхалар (deploy/backup.sh ва панелдаги «Захира нусха»): db/ — база, media/<сана>/ — файллар
NARXLASH_BACKUP_DIR = Path(os.environ.get("NARXLASH_BACKUP_DIR", (BASE_DIR / "backups") if DEBUG else (BASE_DIR.parent / "backups")))
NARXLASH_MAX_ARCHIVE = 700 * 1024 * 1024  # ZIP/RAR arxiv (ichida PDF, chizmalar ham bo'ladi)
# .xls → .xlsx: сервер бўйича бир вақтда нечта LibreOffice (``jobs.lo_queue``); 2 ядро / 4 ГБ учун 2
NARXLASH_LO_SLOTS = int(os.environ.get("NARXLASH_LO_SLOTS", "2"))
# ўгирилган .xlsx кеши (мазмуни бўйича, ``core.convert.set_cache``): такрор .xls қайта ўгирилмайди.
# media/ дан ташқарида — захира нусхага кирмайди; бўш қийматли муҳит ўзгарувчиси — кешсиз
NARXLASH_CONVERT_CACHE = os.environ.get("NARXLASH_CONVERT_CACHE", str(BASE_DIR / "cache" / "xlsx"))
NARXLASH_CONVERT_CACHE_MB = int(os.environ.get("NARXLASH_CONVERT_CACHE_MB", "2048"))
# доимий LibreOffice (deploy/office, ``narxlash-office@<порт>``): «127.0.0.1:2003,127.0.0.1:2004» — нусхалар сони
# NARXLASH_LO_SLOTS га тенг бўлсин (ҳар нусхага бир вақтда биттадан файл). Бўш — ҳар .xls учун алоҳида soffice
NARXLASH_OFFICE = os.environ.get("NARXLASH_OFFICE", "")
# Bitta foydalanuvchi serverni (disk, CPU) to'ldira olmasin. Xodimlar (is_staff) — cheklovsiz. 0 — cheklov yo'q.
NARXLASH_UPLOADS_PER_HOUR = int(os.environ.get("NARXLASH_UPLOADS_PER_HOUR", "30"))
NARXLASH_USER_QUOTA_MB = int(os.environ.get("NARXLASH_USER_QUOTA_MB", "5000"))
# Нархлаш қоидалари (панел «Созламалар» → «Нархлаш» да ўзгаради; бу ер — стандарт)
NARXLASH_AUTO_MIN_SCORE = 90  # «Автоматик»: яқин ресурс таклифи шу фоиздан ўхшаш бўлсагина ўзи олинади
NARXLASH_AUTO_SAME_WORD = True  # … ва номининг биринчи сўзи бир хил («МУСОР …» ≠ «ГВОЗДИ …»)
NARXLASH_AUTO_SAME_UNIT = True  # … ва бирлиги бир хил
NARXLASH_FUZZY_DEFAULT = 95  # янги сметада «ўхшаш» деб нархлаш чегараси (смета­чи ўзи 80–100 оралиғида ўзгартиради)
NARXLASH_MAX_FILES = 10  # 6-босқич: панелда ўзгаради — битта юклашда алоҳида Excel файллар
NARXLASH_MAX_PROJECT_FILES = 400  # битта папка / архивдаги файллар
NARXLASH_LM_OWNERS_MIN = 2  # L/M базаси: RES далилисиз — шунча ҳар хил смета­чи бир хил деса
NARXLASH_LM_STRONG_VOTES = 3  # L/M базаси: шунча бир хил овоз, қарама-қаршиси йўқ — ишончли
NARXLASH_LM_PERSONAL = True  # L/M: смета­чининг ўзи кўчиргани — унинг сметаларида ишончли таклиф
NARXLASH_PRICE_STALE_DAYS = 365  # нарх базаси: шунча кундан бери янги нарх келмаса — «эскирган»
NARXLASH_BASE_PRICE_RATIO = 3  # ресурс базаси: медианадан шунча баравар фарқ қилган нарх — шубҳали
NARXLASH_BASE_LOOSE = True  # нарх базаси: фақат тиниш белгилари бошқа ном — ўша ресурс (базада битта бўлса)
NARXLASH_BASE_NEAR_MIN = 92  # нарх базаси: шу фоиздан ўхшаш ном (рақамлари бир хил) — таклиф; 0 — ўчиқ
# Ro'yxatdan o'tish: open — hamma o'zi ochadi; closed — hisobni faqat admin yaratadi (Django admin)
NARXLASH_SIGNUP = os.environ.get("NARXLASH_SIGNUP", "open")
if NARXLASH_SIGNUP not in ("open", "closed"):
    raise ImproperlyConfigured("NARXLASH_SIGNUP: open yoki closed")
DATA_UPLOAD_MAX_NUMBER_FILES = 1000  # butun papka yuklanadi
DATA_UPLOAD_MAX_NUMBER_FIELDS = 3000

# Хизматлар бозори (/xizmatlar/): бошида ёпиқ — 20 та карточка йиғилгач панелда очилади
BOZOR_OPEN = os.environ.get("BOZOR_OPEN", "0") == "1"

# AI ёрдамчи (ai/): калит ва модель — фақат .env да; ёқиш ва чекловлар — панелда
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_MODEL_PRO = os.environ.get("OPENAI_MODEL_PRO", "")  # кўргазмали тушунтириш (Pro) учун кучлироқ модель; бўш — асосийси
OPENAI_MAX_TOKENS = int(os.environ.get("OPENAI_MAX_TOKENS", "800"))
OPENAI_PRICE_IN = os.environ.get("OPENAI_PRICE_IN", "0")  # USD, 1 млн кирувчи токен учун (журналдаги нарх учун)
OPENAI_PRICE_OUT = os.environ.get("OPENAI_PRICE_OUT", "0")
# ҳар модельга нарх: «gpt-6-luna:0.10/0.50,gpt-6-sol:2/10» (рўйхатда йўғига — OPENAI_PRICE_IN/OUT)
OPENAI_PRICES = os.environ.get("OPENAI_PRICES", "")
AI_ON = os.environ.get("AI_ON", "0") == "1"
AI_USER_DAILY = int(os.environ.get("AI_USER_DAILY", "10"))
AI_DAILY_CALLS = int(os.environ.get("AI_DAILY_CALLS", "300"))
AI_ANON_DAILY = int(os.environ.get("AI_ANON_DAILY", "2"))  # рўйхатдан ўтмаган меҳмонга (IP бўйича)
AI_ANON_CALLS = int(os.environ.get("AI_ANON_CALLS", "100"))  # ҳамма меҳмонларга жами
NDS_RATE = float(os.environ.get("NDS_RATE", "12"))  # НДС ставкаси, % (Муҳандис AI ҳисоби — ai/hisob.py)
AI_QUICK = os.environ.get("AI_QUICK", "members")  # тезкор AI жавоби (арзон модель): off / members / all
AI_VISUAL = os.environ.get("AI_VISUAL", "admin")  # кўргазмали тушунтириш: off / admin / paid / members
NARXBAZA_PAGE = os.environ.get("NARXBAZA_PAGE", "granted")  # сайтдаги «Нарх базаси»: off / granted / members
AI_TN = os.environ.get("AI_TN", "admin")  # TN Qurilish базаси AI жавобларида: off / admin / members (лицензия — tnbaza)
BOZOR_DAYS = 5  # эски эълонлар учун захира; эгаси 2…BOZOR_MAX_DAYS кун танлайди
BOZOR_MAX_DAYS = 5  # эълон энг кўпи шунча кун туради (панелда ўзгаради)
BOZOR_MAX_OFFER = 1  # битта одам: «Хизмат кўрсатаман» эълонлари (ҳамма хизматлари битта эълонда)
BOZOR_MAX_NEED = 2  # битта одам: «Керак» эълонлари бир вақтда
BOZOR_BUMP_DAYS = 3  # бепул кўтариш: эгаси шунча кунда бир марта (панелда ўзгаради)
