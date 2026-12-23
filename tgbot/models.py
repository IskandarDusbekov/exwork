# i18n: ok-file — модел майдонлари номи (фақат Django admin)
"""Telegram орқали кириш ва хабарлар.

``TgAccount`` — ҳисобга боғланган Telegram (бир Telegram — бир ҳисоб). Telegram орқали очилган ҳисобда ҳақиқий
почта йўқ: ``User.email`` да хат кетмайдиган ички манзил (``tg<id>@telegram.invalid``, ``tgbot.services.TG_DOMAIN``).

``TgLogin`` — бир марталик сўров: сайтда «Telegram орқали кириш» → ботга ``/start l<token>`` → ботда «Ҳа, кираман»
→ браузер (шу сессия) киради. 5 дақиқа амал қилади, бир марта ишлатилади."""
from django.conf import settings
from django.db import models


class TgAccount(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tg")
    tg_id = models.BigIntegerField("Telegram ID", unique=True)
    username = models.CharField(max_length=64, blank=True)
    first_name = models.CharField(max_length=128, blank=True)
    last_name = models.CharField(max_length=128, blank=True)
    notify = models.BooleanField("Хабарлар", default=True)
    blocked = models.BooleanField("Ботни блоклаган", default=False)  # хабар юборилмайди (бот /start билан қайтади)
    linked = models.DateTimeField(auto_now_add=True)
    last_login = models.DateTimeField(null=True, blank=True)
    # Панел учун (фақат ходим кўради). Рақам — фақат одам ботда ўзи «Рақамни улашиш»ни босса (ўз контакти);
    # расм — Telegram профил расми (бот кўра оладигани), MEDIA_ROOT/tg_photos/ да, сайтда очиқ эмас.
    phone = models.CharField("Телефон", max_length=32, blank=True)
    phone_at = models.DateTimeField(null=True, blank=True)
    phone_asked = models.DateTimeField(null=True, blank=True)  # ботда бир марта сўралади
    photo = models.CharField(max_length=200, blank=True)  # MEDIA_ROOT га нисбатан йўл
    photo_uid = models.CharField(max_length=64, blank=True)  # Telegram file_unique_id — ўзгармаса қайта юкланмайди
    photo_at = models.DateTimeField(null=True, blank=True)  # охирги текширилган пайт
    lang = models.CharField(max_length=12, blank=True)  # Telegram илова тили
    premium = models.BooleanField(default=False)
    last_seen = models.DateTimeField("Ботда охирги фаоллик", null=True, blank=True, db_index=True)
    hits = models.PositiveIntegerField("Ботга мурожаатлар", default=0)

    class Meta:
        verbose_name = "Telegram ҳисоб"
        verbose_name_plural = "Telegram ҳисоблар"

    def __str__(self):
        return f"@{self.username}" if self.username else f"tg:{self.tg_id}"

    @property
    def label(self) -> str:
        return f"@{self.username}" if self.username else (" ".join(x for x in (self.first_name, self.last_name) if x) or "Telegram")


class TgLogin(models.Model):
    class Kind(models.TextChoices):
        LOGIN = "login", "Кириш"
        LINK = "link", "Ҳисобга боғлаш"

    class Status(models.TextChoices):
        WAIT = "wait", "Ботда очилишини кутмоқда"
        ASKED = "asked", "Ботда сўралди"
        OK = "ok", "Тасдиқланди"
        NO = "no", "Рад этилди"
        USED = "used", "Ишлатилди"

    token = models.CharField(max_length=48, unique=True)
    kind = models.CharField(max_length=5, choices=Kind.choices, default=Kind.LOGIN)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=5, choices=Status.choices, default=Status.WAIT)
    tg_id = models.BigIntegerField(null=True, blank=True)
    tg = models.JSONField(default=dict, blank=True)  # {"username", "first_name", "last_name"}
    msg = models.JSONField(default=dict, blank=True)  # {"chat_id", "message_id"} — тасдиқдан кейин таҳрирланади
    next = models.CharField(max_length=300, blank=True)
    ip = models.CharField(max_length=64, blank=True)
    ua = models.CharField(max_length=200, blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Telegram кириш сўрови"
        verbose_name_plural = "Telegram кириш сўровлари"


class TgSmeta(models.Model):
    """Ботга ташланган смета (tgbot/smeta.py): файллар йиғилади → нархланади → Excel шу чатга қайтади.
    ``QUEUED`` ва ``SENDING`` — фон ишчиси олади (``worker`` + ``heartbeat``)."""

    class Status(models.TextChoices):
        COLLECT = "collect", "Файл йиғилмоқда"
        QUEUED = "queued", "Файл ўқилиши керак"
        PRICING = "pricing", "Нархланмоқда"
        DONE = "done", "Тайёр"
        SENDING = "sending", "Excel юборилиши керак"
        FAILED = "failed", "Тўхтади"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    chat_id = models.BigIntegerField()
    msg_id = models.BigIntegerField(null=True, blank=True)  # «Нархлаш» тугмали хабар — файл қўшилса таҳрирланади
    files = models.JSONField(default=list)  # [{"id", "uid", "name", "size"}]
    batch = models.ForeignKey("jobs.Batch", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.COLLECT, db_index=True)
    worker = models.CharField(max_length=120, blank=True)
    heartbeat = models.DateTimeField(null=True, blank=True)
    tries = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Ботдаги смета"
        verbose_name_plural = "Ботдаги сметалар"
