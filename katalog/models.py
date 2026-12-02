"""Ишлаб чиқарувчилар нархлари каталоги («Каталог цен РУз N квартал») — нарх базасидан (narxbaza) алоҳида.

Тузилиш: Нашр (бир юклаш: бир чорак) → Лист (файл ичидаги ҳар лист: вилоят, валюта, саналар) → Таклиф (листдаги
ҳар маҳсулот қатори: қайси завод, НДС ставкаси, ойлар бўйича нархлар). Маҳсулот — номи + бирлиги (калит
``core.normalize.name_unit_key``), Завод — номи бўйича.

Бир неча нарх келса ҳеч нарса ўртачаланмайди ва ўчирилмайди — ҳаммаси сақланади:
* бир қаторда бир неча сана (01.05 / 01.06 / 01.07) — ``Offer.prices``; «жорий» нарх — охирги тўлдирилган сана;
* бир маҳсулотни бир неча завод берса — ҳар бири алоҳида таклиф; қидирувда паст / медиана / юқори ва манбалари;
* бир завод бир листда бир маҳсулотни икки марта берса — иккинчиси ``dup`` (нархи бир хил бўлса статистикага
  кирмайди, фарқ қилса — «зиддият» белгиси);
* турли чорак — турли нашр: ўсиш фоизи шулардан.
"""
from django.conf import settings
from django.db import models

from resbase.regions import REGIONS

CURRENCIES = [("UZS", "сўм"), ("USD", "АҚШ доллари")]


class Edition(models.Model):
    """Бир юклаш (одатда бир чорак каталоги): файл, архив ёки бир нечта файл."""

    class Status(models.TextChoices):
        READING = "reading", "Ўқилмоқда"
        REVIEW = "review", "Вилоят танланмаган лист бор"
        READY = "ready", "Тайёр"
        FAILED = "failed", "Ўқиб бўлмади"

    title = models.CharField("номи", max_length=300)
    year = models.PositiveSmallIntegerField("йил", null=True, blank=True)
    quarter = models.PositiveSmallIntegerField("чорак", null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.READING)
    progress = models.JSONField(default=dict, blank=True)  # stage, done, total, file, error, src, root, bad
    sha1 = models.CharField(max_length=40, blank=True, db_index=True)  # юкланган файл(лар) изи — такрор юклаш
    note = models.CharField(max_length=300, blank=True)
    public = models.BooleanField("сайтда очиқ", default=False)  # /katalog/ саҳифасида ҳамма қидира олади
    worker = models.CharField(max_length=120, blank=True)
    heartbeat = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-year", "-quarter", "-created"]

    def __str__(self):
        return self.title

    @property
    def period(self) -> str:
        if self.year and self.quarter:
            return f"{self.year} · {self.quarter}-чорак"
        return str(self.year or "")


class Sheet(models.Model):
    """Нашрдаги битта лист (архив ичидаги файлнинг листи ҳам). Вилоят — лист номидан ёки қўлда."""

    class Source(models.TextChoices):
        AUTO = "auto", "лист номидан"
        USER = "user", "қўлда танланган"
        NONE = "", "аниқланмади"

    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="sheets")
    order = models.PositiveIntegerField(default=0)
    file = models.CharField("файл", max_length=400)  # архив ичидаги йўли билан
    sheet = models.CharField("лист", max_length=120)
    view_path = models.CharField(max_length=400, blank=True)  # MEDIA_ROOT ичида .xlsx (Excel кўриниши)
    region = models.CharField("вилоят", max_length=20, choices=REGIONS, blank=True)
    region_src = models.CharField(max_length=4, choices=Source.choices, blank=True)
    region_why = models.CharField(max_length=80, blank=True)  # қайси сўз бўйича
    currency = models.CharField(max_length=3, choices=CURRENCIES, default="UZS")
    dates = models.JSONField(default=list, blank=True)  # нарх устунлари саналари ("2026-05-01", …)
    n_offers = models.PositiveIntegerField(default=0)
    n_firms = models.PositiveIntegerField(default=0)
    n_empty = models.PositiveIntegerField(default=0)  # нархи йўқ («-») маҳсулот қаторлари
    n_warn = models.PositiveIntegerField(default=0)  # НДС мос эмас, нарх ҳисобланди ва б.
    skip = models.BooleanField(default=False)  # фойдаланувчи четлатди (қидирувга кирмайди)
    note = models.CharField(max_length=300, blank=True)  # нега ўқилмади ва б.
    # reader.parse_sheet «layout»: ном/бирлик устуни, нарх устунлари (тури, санаси), завод/гуруҳ/нархсиз қаторлар
    layout = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["edition", "order"]

    def __str__(self):
        return f"{self.file} · {self.sheet}"

    @property
    def needs_region(self) -> bool:
        return not self.skip and self.n_offers > 0 and not self.region


class Firm(models.Model):
    key = models.CharField(max_length=300, unique=True)
    name = models.CharField(max_length=300)
    head = models.CharField("раҳбари", max_length=200, blank=True)

    def __str__(self):
        return self.name


class Product(models.Model):
    key = models.CharField(max_length=560, unique=True)  # core.normalize.name_unit_key
    name = models.CharField(max_length=500)
    unit = models.CharField(max_length=40)
    search = models.CharField(max_length=600, db_index=True)  # кичик ҳарф, ё→е (SQLite'да кирилл LIKE учун)
    sig_key = models.CharField(max_length=200, blank=True, db_index=True)  # params.signature: тури + асосий ўлчами
    sig = models.JSONField(default=dict, blank=True)  # {"kind", "key", "label", "attrs"} ёки {}

    def __str__(self):
        return f"{self.name} [{self.unit}]"


class Offer(models.Model):
    """Листдаги битта маҳсулот қатори — бир заводнинг бир маҳсулотга нархи (ойлар бўйича)."""
    edition = models.ForeignKey(Edition, on_delete=models.CASCADE, related_name="offers")
    sheet = models.ForeignKey(Sheet, on_delete=models.CASCADE, related_name="offers")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="offers")
    firm = models.ForeignKey(Firm, null=True, blank=True, on_delete=models.PROTECT, related_name="offers")
    region = models.CharField(max_length=20, blank=True)  # листникидан (лист ўзгарса — шу ҳам)
    currency = models.CharField(max_length=3, default="UZS")
    row = models.PositiveIntegerField()  # Excel қатори
    name = models.CharField(max_length=500)  # файлда қандай ёзилган
    group = models.CharField(max_length=300, blank=True)
    nds = models.FloatField(null=True, blank=True)  # заводнинг НДС ставкаси (0.12); 0 — НДС тўламайди
    prices = models.JSONField(default=list)  # [[сана, НДС билан, НДС'сиз, ҳисобланганми], …]
    date = models.DateField(null=True, blank=True)  # жорий нарх санаси (охирги тўлдирилгани)
    net = models.FloatField(null=True, blank=True)  # жорий нарх, НДС'сиз
    gross = models.FloatField(null=True, blank=True)  # жорий нарх, НДС билан
    calc = models.BooleanField(default=False)  # жорий нархнинг бири ставкадан ҳисобланган (файлда йўқ)
    warn = models.CharField(max_length=200, blank=True)
    dup = models.BooleanField(default=False)  # шу заводнинг шу листдаги такрор қатори
    off = models.BooleanField(default=False)  # админ ҳисобдан чиқарган («Тозалаш»): ўчирилмайди, қайтариш мумкин

    class Meta:
        indexes = [models.Index(fields=["product", "region"]), models.Index(fields=["edition", "region"])]

    def __str__(self):
        return self.name


# ===================== сайтдаги очиқ каталог статистикаси (katalog/sitestats.py) =====================
class SiteDay(models.Model):
    """Бир кунлик жамланма: ҳар кириш алоҳида ёзилмайди — хотирада йиғилиб, дақиқада бир марта қўшилади.
    IP ва бошқа шахсий маълумот сақланмайди — фақат сонлар."""
    day = models.DateField(unique=True)
    views = models.PositiveIntegerField(default=0)       # саҳифа очилди
    visitors = models.PositiveIntegerField(default=0)    # шу куни ноёб одамлар (тахминан: IP + браузер)
    searches = models.PositiveIntegerField(default=0)    # якунланган қидирувлар
    empty = models.PositiveIntegerField(default=0)       # шулардан — ҳеч нарса топилмади
    live = models.PositiveIntegerField(default=0)        # жонли қидирув сўровлари (ёзиш пайтида)
    copies = models.PositiveIntegerField(default=0)      # ном / нарх нусхаланди
    expands = models.PositiveIntegerField(default=0)     # «Заводлар» очилди
    dwell_sec = models.PositiveIntegerField(default=0)   # саҳифада ўтказилган вақт (кўриниб турган), жами
    dwell_n = models.PositiveIntegerField(default=0)     # шу вақт келган ташрифлар сони
    extra = models.JSONField(default=dict)  # {"src": {манба: n}, "dwell": {оралиқ: n}, "region": {вилоят: n}}

    class Meta:
        ordering = ["-day"]

    def __str__(self):
        return str(self.day)


class SiteQuery(models.Model):
    """Кун бўйича қидирилган матн (кичик ҳарф, бўшлиқлар йиғилган) ва неча марта; ``empty`` — топилмаганлари."""
    day = models.DateField()
    text = models.CharField(max_length=60)
    n = models.PositiveIntegerField(default=0)
    empty = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["day", "text"], name="katalog_sitequery_day_text")]
        indexes = [models.Index(fields=["day"])]

    def __str__(self):
        return f"{self.day} {self.text}"
