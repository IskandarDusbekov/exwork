from django.conf import settings
from django.db import models


class Event(models.Model):
    """Ҳаракатлар журнали: ким, қачон, қаердан (IP), нима қилди. Ўзгармайди — фақат қўшилади."""

    class Kind(models.TextChoices):
        REGISTER = "register", "Рўйхатдан ўтди"
        LOGIN = "login", "Кирди"
        LOGOUT = "logout", "Чиқди"
        LOGIN_FAILED = "login_failed", "Хато кириш"
        UPLOAD = "upload", "Юклади"
        DELETE = "delete", "Ўчирди"
        STOP = "stop", "Тўхтатди"
        RENAME = "rename", "Номини ўзгартирди"
        PASSWORD_RESET = "password_reset", "Паролни тиклади"
        EMAIL_VERIFIED = "email_verified", "Email тасдиқланди"
        ADMIN_USER = "admin_user", "Админ: фойдаланувчи ўзгартирилди"
        ADMIN_STOP = "admin_stop", "Админ: жараён тўхтатилди"
        ADMIN_DOWNLOAD = "admin_download", "Админ: файл юклаб олинди"
        ADMIN_VIEW = "admin_view", "Админ: иш кўрилди"
        ADMIN_SESSION = "admin_session", "Админ: сессия тугатилди"
        ADMIN_IP = "admin_ip", "Админ: IP блоки"
        ADMIN_LOGS = "admin_logs", "Админ: хатолар журнали"
        ADMIN_BASE = "admin_base", "Админ: ресурс базаси"
        BLOCKED_IP = "blocked_ip", "Блокланган IP'дан сўров"
        TEXNAZOR = "texnazor", "Техназор"
        TWOFA_ON = "2fa_on", "Икки босқичли кириш ёқилди"
        TWOFA_FAILED = "2fa_failed", "Хато код (иккинчи босқич)"
        TWOFA_RESET = "2fa_reset", "Икки босқичли кириш ўчирилди"
        ADMIN_SETTINGS = "admin_settings", "Админ: созламалар"
        ADMIN_BACKUP = "admin_backup", "Админ: захира нусха"
        ADMIN_SUPPORT = "admin_support", "Админ: ёрдам хизмати"
        ADMIN_BILLING = "admin_billing", "Админ: тўлов ва тарифлар"
        TG_LINK = "tg_link", "Telegram боғланди / узилди"
        API_TOKEN = "api_token", "API токен яратилди / бекор қилинди"

    created = models.DateTimeField(auto_now_add=True, db_index=True)
    kind = models.CharField(max_length=24, choices=Kind.choices, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+")
    target = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="+")  # админ ҳаракатида — кимнинг устидан
    email = models.CharField(max_length=254, blank=True)  # хато киришда киритилган email
    ip = models.GenericIPAddressField(null=True, blank=True)
    device = models.CharField(max_length=120, blank=True)  # «Chrome · Windows · компьютер»
    work_kind = models.CharField(max_length=10, blank=True)  # folder | object | smeta | texnazor | tn_my
    work_id = models.UUIDField(null=True, blank=True)
    detail = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["actor", "-created"]), models.Index(fields=["target", "-created"])]

    def __str__(self):
        return f"{self.created:%d.%m.%Y %H:%M} {self.get_kind_display()}"

    @property
    def is_admin(self):
        return self.kind.startswith("admin_")

    @property
    def is_alarm(self):
        return self.kind in (self.Kind.LOGIN_FAILED, self.Kind.BLOCKED_IP, self.Kind.TWOFA_FAILED)


class Track(models.Model):
    """Фойдаланувчи йўли (``panel.track``): смета юклашдан натижагача қайси қадамга етди, қаерда тўхтади, қайтиб
    келдими. Хавфсизлик журнали (``Event``) эмас — фақат маъноли қадамлар; ташқи хизматсиз, ўзимизда."""
    created = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    step = models.CharField(max_length=32, db_index=True)  # panel.track.STEPS калити
    work_id = models.UUIDField(null=True, blank=True, db_index=True)  # папка / объект / смета
    detail = models.CharField(max_length=200, blank=True)  # масалан юклаш хатоси ёки белгиланган устун

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["step", "created"], name="panel_track_step_cr_idx"),
                   models.Index(fields=["user", "created"], name="panel_track_user_cr_idx")]

    def __str__(self):
        return f"{self.created:%d.%m %H:%M} {self.step}"


class NarxQuery(models.Model):
    """«Нарх базаси» (/narx-baza/) саҳифасидаги битта қидирув: ким, қачон, нимани, қайси манбадан, нечта топилди.
    Ёзиш ва ҳисобот — ``panel.narxquery``."""
    created = models.DateTimeField(db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    text = models.CharField(max_length=120)
    norm = models.CharField(max_length=120, db_index=True)  # кичик ҳарф, бўшлиқлар йиғилган — санаш ва қидириш учун
    src = models.CharField(max_length=5, blank=True)  # "" — иккаласи, narx, zavod
    region = models.CharField(max_length=20, blank=True)
    year = models.PositiveSmallIntegerField(null=True, blank=True)  # нарх базаси йили (танланган бўлса)
    edition = models.CharField(max_length=60, blank=True)  # каталог чораги (танланган бўлса)
    n_narx = models.PositiveIntegerField(null=True, blank=True)  # нечта топилди; бўш — бу манбадан қидирилмаган
    n_zavod = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["user", "-created"], name="panel_narxq_user_cr_idx")]

    def __str__(self):
        return f"{self.created:%d.%m %H:%M} {self.text}"

    @property
    def found(self) -> bool:
        return bool(self.n_narx or self.n_zavod)


class LoginSession(models.Model):
    """Ҳар бир кириш (сессия): қайси IP ва қурилмадан, қачон охирги марта фаол бўлган.
    Админ уни тугатса — фойдаланувчи дарҳол тизимдан чиқади."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="login_sessions")
    session_key = models.CharField(max_length=40, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)
    browser = models.CharField(max_length=60, blank=True)
    os = models.CharField(max_length=60, blank=True)
    device = models.CharField(max_length=20, blank=True)  # computer | phone | tablet | bot
    created = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(db_index=True)
    ended = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=20, blank=True)  # logout | revoked | blocked

    class Meta:
        ordering = ["-last_seen"]
        indexes = [models.Index(fields=["user", "-last_seen"])]

    @property
    def device_label(self):
        return {"phone": "Телефон", "tablet": "Планшет", "bot": "Бот"}.get(self.device, "Компьютер")


class SiteSetting(models.Model):
    """Панелдан ўзгартирилган созлама (``panel.conf``). Йўқ бўлса — .env / settings даги стандарт."""
    key = models.CharField(max_length=64, unique=True)
    value = models.JSONField()
    updated = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    def __str__(self):
        return f"{self.key}={self.value}"


class BlockedIP(models.Model):
    """Блокланган манзил: ундан ҳеч қандай саҳифа очилмайди (кириш саҳифаси ҳам)."""
    ip = models.GenericIPAddressField(unique=True)
    reason = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.ip


class ServerLog(models.Model):
    """Сервер хатолари ва огоҳлантиришлари (``logging`` → panel.logs.DBLogHandler) — панелдаги «Хатолар»."""
    created = models.DateTimeField(auto_now_add=True, db_index=True)
    level = models.PositiveSmallIntegerField(db_index=True)  # logging.WARNING=30, ERROR=40, CRITICAL=50
    logger = models.CharField(max_length=100)
    message = models.TextField()
    traceback = models.TextField(blank=True)
    path = models.CharField(max_length=500, blank=True)
    method = models.CharField(max_length=10, blank=True)
    status = models.PositiveSmallIntegerField(null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    @property
    def level_name(self):
        return {30: "Огоҳлантириш", 40: "Хато", 50: "Жиддий"}.get(self.level, str(self.level))

    @property
    def title(self):
        """Рўйхат учун: биринчи қатор (traceback бўлса — охирги қатори, яъни хатонинг ўзи)."""
        if self.traceback:
            last = [ln for ln in self.traceback.strip().splitlines() if ln.strip()]
            if last:
                return last[-1][:300]
        return self.message.splitlines()[0][:300] if self.message else ""


class AccessStat(models.Model):
    """Сайтга кириш уринишлари — соат бўйича йиғилган (panel.access): битта IP битта саҳифага шу соатда неча марта
    урилди, қандай жавоб олди. Ҳар бир сўров алоҳида қатор эмас — ``count`` ошиб боради."""

    class Kind(models.TextChoices):
        USER = "user", "Кирган фойдаланувчи"
        GUEST = "guest", "Меҳмон"
        BOT = "bot", "Бот / дастур"
        SCANNER = "scanner", "Сканер"
        BAD_HOST = "bad_host", "Бегона Host"
        LOGIN_FAIL = "login_fail", "Хато кириш"
        CSRF = "csrf", "CSRF рад этилди"
        BLOCKED = "blocked", "Блокланган IP"

    hour = models.DateTimeField(db_index=True)  # соат боши
    ip = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    kind = models.CharField(max_length=16, choices=Kind.choices, db_index=True)
    method = models.CharField(max_length=10, blank=True)
    path = models.CharField(max_length=300, blank=True)
    status = models.PositiveSmallIntegerField(null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    host = models.CharField(max_length=200, blank=True)  # бегона Host бўлса — нима ёзиб келгани
    user_agent = models.CharField(max_length=300, blank=True)  # охиргиси
    count = models.PositiveIntegerField(default=0)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-last_seen"]
        indexes = [models.Index(fields=["hour", "kind"]), models.Index(fields=["ip", "hour"])]

    def __str__(self):
        return f"{self.ip} {self.path} ×{self.count}"


class Category(models.Model):
    """Блог мақолалари бўлими (очиқ саҳифа /blog/c/<slug>/) — панел «Блог» → «Бўлимлар»."""
    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=90, unique=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class Post(models.Model):
    """Блог мақоласи (очиқ саҳифа /blog/<slug>/) — панел «Сайт: бош саҳифа ва блог» бўлимида ёзилади.
    Матн оддий: бўш қатор — хатбоши, «## » — сарлавҳа, «- » — рўйхат (``jobs.site.render_body``; HTML ёзилмайди)."""
    title = models.CharField(max_length=160)
    slug = models.SlugField(max_length=90, unique=True)
    summary = models.CharField(max_length=300, blank=True)  # рўйхатда ва қидирув тавсифида
    body = models.TextField()
    published = models.BooleanField(default=False, db_index=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="posts")
    # "html" — панелдаги муҳаррир (``jobs.richtext.sanitize`` дан ўтган); "text" — эски оддий матн (``render_body``)
    fmt = models.CharField(max_length=8, default="text")
    cover = models.CharField(max_length=200, blank=True)  # /img/… — рўйхатдаги расм (бўш — матндаги биринчи расм)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title


class ViewCount(models.Model):
    """Очиқ саҳифа неча марта кўрилди: kind="post" (key — мақола id) ёки "video" (key — YouTube id).
    Бир одам (IP + браузер) 6 соат ичида қайта очса — қўшилмайди; бот ва админлар ҳисобланмайди (``jobs.pages.hit``)."""
    kind = models.CharField(max_length=10)
    key = models.CharField(max_length=40)
    n = models.PositiveIntegerField(default=0)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind", "key"], name="viewcount_kind_key")]

    def __str__(self):
        return f"{self.kind}:{self.key}={self.n}"
