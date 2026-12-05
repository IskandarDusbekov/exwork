# i18n: ok-file — панел (доим кирилл)
"""Шаблонлар кутубхонаси (/shablonlar/): AKT, Ф-2/Ф-3, М-29, ижро ҳужжатлари намуналари — фақат админ тўлдиради.

* ``Category`` — тоифа (панелда тахрирланади, кодда қотирилмайди).
* ``Shablon`` — битта шаблон: номи, тавсифи (Google ўқийди), аудитория, кириш (ҳамма / рўйхатдан ўтган), ҳолат.
* ``ShablonFile`` — шаблоннинг файли (Word/Excel/PDF). Битта «ўрин» (``slot``) нинг бир неча версияси бўлади:
  янги версия эскисини ўчирмайди — у архивга ўтади (``archived``), сайтда фақат охиргиси.
* ``DayStat`` — кунлик кўриш ва юклаб олишлар.

Файллар ``MEDIA_ROOT/shablon/`` да, очиқ URL йўқ: фақат ``/shablonlar/<slug>/f/<id>/`` орқали, рухсат текширилиб."""
import uuid

from django.conf import settings
from django.db import models

AUDIENCES = [("smetachi", "Смета­чи"), ("pto", "ПТО"), ("texnazor", "Техназор"), ("quruvchi", "Қурувчи / фирма"),
             ("buxgalter", "Бухгалтер")]
BRIDGES = [("", "йўқ"), ("texnazor", "Ф-2/Ф-3 → Техназор"), ("narxlash", "Смета → Нархлаш")]


class Category(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=80, unique=True, allow_unicode=False)
    order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class Shablon(models.Model):
    class Access(models.TextChoices):
        ALL = "all", "Ҳаммага"
        USER = "user", "Рўйхатдан ўтганларга"

    class Status(models.TextChoices):
        DRAFT = "draft", "Қоралама"
        PUBLISHED = "published", "Чоп этилган"

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(blank=True)  # нима учун, қачон, қайси ШНК асосида
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="items")
    audience = models.JSONField(default=list, blank=True)  # AUDIENCES калитлари
    access = models.CharField(max_length=8, choices=Access.choices, default=Access.USER)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    bridge = models.CharField(max_length=12, choices=BRIDGES, blank=True)  # саҳифа остидаги восита ҳаволаси
    views = models.PositiveIntegerField(default=0)
    downloads = models.PositiveIntegerField(default=0)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["-updated"]

    def __str__(self):
        return self.title

    @property
    def published(self) -> bool:
        return self.status == self.Status.PUBLISHED

    def audience_labels(self) -> list:
        d = dict(AUDIENCES)
        return [d[a] for a in self.audience if a in d]

    def current_files(self):
        return self.files.filter(archived=False).order_by("order", "id")


def _uuid_hex():
    return uuid.uuid4().hex


class ShablonFile(models.Model):
    shablon = models.ForeignKey(Shablon, on_delete=models.CASCADE, related_name="files")
    slot = models.CharField(max_length=32, default=_uuid_hex, db_index=True)  # бир файлнинг ҳамма версиялари
    version = models.PositiveSmallIntegerField(default=1)
    archived = models.BooleanField(default=False)  # янги версия келгач — архивда (сайтда кўринмайди)
    name = models.CharField(max_length=200)  # юклаб олишдаги номи (кенгайтмаси билан)
    ext = models.CharField(max_length=6)  # docx | xlsx | pdf | doc | xls
    path = models.CharField(max_length=200)  # MEDIA_ROOT/shablon/ ичида
    size = models.PositiveIntegerField(default=0)
    sha1 = models.CharField(max_length=40, blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    downloads = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.name} v{self.version}"


class DayStat(models.Model):
    shablon = models.ForeignKey(Shablon, on_delete=models.CASCADE, related_name="days")
    day = models.DateField()
    views = models.PositiveIntegerField(default=0)
    downloads = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["shablon", "day"], name="shablon_day_uniq")]
        ordering = ["-day"]
