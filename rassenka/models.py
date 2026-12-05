"""Расценка базаси: норма шифри («Е1101-012-01») — ишнинг 1 бирлигига кетадиган ресурслар миқдори (нархсиз).

Манба — нархланган сметалар (``harvest``): ҳар сметадаги ҳар иш — битта кузатув (``RateUse``), ундан
жамланади (``Rate`` + ``RateRes``). Бир шифрнинг нормаси сметаларда фарқ қилса ҳеч нарса ўртачаланмайди:
энг кўп учраган қиймат — асосий, қолганлари ``variants``да сони билан. Кейин (3-босқич) — норматив базадан
импорт (``from_norm``). Кимнинг сметаси экани ташқарига чиқмайди: фақат сонлар (нечта смета, нечта смета­чи)."""
from django.conf import settings
from django.db import models

CATEGORIES = [("I", "Меҳнат"), ("J", "Машина ва механизмлар"), ("K", "Материал"), ("L", "Кабель"), ("M", "Ускуна")]


class Rate(models.Model):
    shifr = models.CharField(max_length=40, unique=True)
    book = models.CharField(max_length=6, db_index=True)  # тўплам — иш тури («Е11»)
    name = models.CharField(max_length=500)
    unit = models.CharField(max_length=60, blank=True)
    names = models.JSONField(default=list, blank=True)  # бошқа ёзилишлари (қидирув учун), энг кўпи биринчи
    search = models.TextField(blank=True)  # қидирув шакли: шифр, номлари (katalog.services.search_text)
    n_smeta = models.PositiveIntegerField(default=0)  # нечта сметада учраган
    n_owners = models.PositiveIntegerField(default=0)  # нечта ҳар хил смета­чида — ишонч шундан
    n_variants = models.PositiveSmallIntegerField(default=0)  # нормаси фарқ қиладиган ресурслар сони
    from_norm = models.BooleanField(default=False)  # норматив базада бор (импорт)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["shifr"]

    def __str__(self):
        return f"{self.shifr} {self.name}"


class RateRes(models.Model):
    """Расценка таркибидаги ресурс: ``norma`` — 1 бирлик ишга (асосий вариант). ``extra`` — нормада йўқ,
    смета­чилар иш ортидан қўшадиган материал (нормаси йўқ, фақат нечта сметада)."""
    rate = models.ForeignKey(Rate, on_delete=models.CASCADE, related_name="res")
    key = models.CharField(max_length=40)  # код ёки «n:…» (кодсиз — ном + бирлик)
    code = models.CharField(max_length=12, blank=True, db_index=True)
    name = models.CharField(max_length=500)
    unit = models.CharField(max_length=40, blank=True)
    category = models.CharField(max_length=1, choices=CATEGORIES, blank=True)
    norma = models.DecimalField(max_digits=20, decimal_places=6, null=True, blank=True)
    n = models.PositiveIntegerField(default=0)  # асосий норма нечта сметада
    n_seen = models.PositiveIntegerField(default=0)  # бу ресурс шу ишда нечта сметада учраган
    variants = models.JSONField(default=list, blank=True)  # бошқа нормалар [["0.52", 3], …]
    extra = models.BooleanField(default=False)
    from_norm = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)
    # алмашадиган материал: сметаларда бир-бирининг ўрнида келади (бир сметада бирга эмас), нормаси ва бирлиги
    # бир хил («раствор М-100» ёки «М-150») — бир гуруҳ рақами; 0 — ёлғиз
    slot = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["rate", "extra", "order"]
        constraints = [models.UniqueConstraint(fields=["rate", "key", "extra"], name="rateres_uniq")]


class RateJob(models.Model):
    """Йиғилган манба (смета ёки юкланган файл): ``fp`` — ишлари ва нормалари изи (ўзгармаган бўлса қайта
    йиғилмайди; юкланган файл — бир хил из иккинчи марта кирмайди)."""
    job_id = models.UUIDField(primary_key=True)
    owner_id = models.IntegerField(null=True, blank=True)
    fp = models.CharField(max_length=40, blank=True)
    # «smeta» — нархланган смета (job_id — Job); «upload» — панелдан юкланган файл (job_id — изидан, ``upload_file``)
    source = models.CharField(max_length=6, default="smeta", db_index=True)
    upload_file = models.ForeignKey("UploadFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    works = models.PositiveIntegerField(default=0)
    updated = models.DateTimeField(auto_now=True)


class RateUse(models.Model):
    """Битта сметадаги битта иш (бир шифр сметада бир неча марта бўлса — биринчиси; нормаси бир хил).
    ``res`` — [[калит, код, ном, бирлик, тур, норма|null, extra], …]."""
    job_id = models.UUIDField(db_index=True)
    owner_id = models.IntegerField(null=True, blank=True)
    rate = models.ForeignKey(Rate, on_delete=models.CASCADE, related_name="uses")
    raw = models.CharField(max_length=120, blank=True)  # файлда қандай ёзилган («Е1001-47-2 ДОП. 4»)
    name = models.CharField(max_length=500)
    unit = models.CharField(max_length=60, blank=True)
    res = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job_id", "rate"], name="rateuse_uniq")]


# ===================== панелдан юклаш =====================
class Upload(models.Model):
    """Панелдан юкланган файл(лар), архив ёки папка: локал сметалар орасидан расценкаси борлари ажратилади,
    админ тасдиқлагач базага йиғилади (``uploads.commit``)."""

    class Status(models.TextChoices):
        READING = "reading", "Ўқилмоқда"
        REVIEW = "review", "Текширилмоқда"
        DONE = "done", "Базага йиғилди"
        FAILED = "failed", "Ўқиб бўлмади"

    title = models.CharField(max_length=300)
    sha1 = models.CharField(max_length=40, blank=True, db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.READING, db_index=True)
    # {"stage", "step", "done", "total", "file", "error", "src": [[номи, йўли, архивми]], "root", "bad": [[номи, сабаби]]}
    progress = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    worker = models.CharField(max_length=100, blank=True)
    heartbeat = models.DateTimeField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    committed = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title


class UploadFile(models.Model):
    """Юклашдаги битта Excel файл: ичидаги ишлар (``harvest.job_works`` кўринишида), янги шифрлар сони, такрорми."""

    class State(models.TextChoices):
        OK = "ok", "Олинади"
        SKIP = "skip", "Олинмайди"

    upload = models.ForeignKey(Upload, on_delete=models.CASCADE, related_name="files")
    name = models.CharField(max_length=500)  # архив ичидаги йўли билан
    sheets = models.JSONField(default=list, blank=True)  # ишлар топилган листлар
    works = models.JSONField(default=list, blank=True)
    n_works = models.PositiveIntegerField(default=0)
    n_res = models.PositiveIntegerField(default=0)
    n_new = models.PositiveIntegerField(default=0)  # базада йўқ шифрлар
    fp = models.CharField(max_length=40, blank=True, db_index=True)  # ишлар изи — бир хил файл икки марта кирмасин
    dup = models.CharField(max_length=300, blank=True)  # такрор: қаерда бор (база ёки шу юклашдаги файл)
    error = models.CharField(max_length=300, blank=True)
    state = models.CharField(max_length=4, choices=State.choices, default=State.OK)

    class Meta:
        ordering = ["upload", "-n_works", "name"]


# ===================== сайтда кўриниш ва статистика =====================
SITE_MODES = [("trust", "Текширилганлари (камида N та смета­чида)"), ("top", "Энг кўп ишлатиладиган N таси"),
              ("all", "Ҳаммаси"), ("off", "Ёпиқ (фақат кирганларга)")]


class Config(models.Model):
    """Ягона ёзув (pk=1): сайтда кирмаганларга нечта расценка кўринади. Кирганга — доим ҳаммаси."""
    site_mode = models.CharField(max_length=6, choices=SITE_MODES, default="trust")
    trust = models.PositiveSmallIntegerField(default=2)  # «trust»: камида шунча ҳар хил смета­чи (юклаш — ҳар файл бир)
    top_n = models.PositiveIntegerField(default=500)  # «top»: энг кўп сметада учраган шунчаси
    note = models.BooleanField(default=True)  # сайтда «очиқ рўйхатда N та, кирсангиз M та» ёзуви
    updated = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    @classmethod
    def get(cls) -> "Config":
        return cls.objects.get_or_create(pk=1)[0]


class SiteDay(models.Model):
    """Сайтдаги «Расценкалар» кунлик жамланмаси (хотирада йиғилиб, дақиқада бир марта қўшилади). Фақат сонлар."""
    day = models.DateField(unique=True)
    views = models.PositiveIntegerField(default=0)  # рўйхат саҳифаси
    visitors = models.PositiveIntegerField(default=0)
    rate_views = models.PositiveIntegerField(default=0)  # расценка саҳифаси очилди
    searches = models.PositiveIntegerField(default=0)
    empty = models.PositiveIntegerField(default=0)
    locked = models.PositiveIntegerField(default=0)  # кирмаган одам ёпиқ расценкага урилди
    excel = models.PositiveIntegerField(default=0)
    extra = models.JSONField(default=dict)  # {"src": {манба: n}, "rate": {шифр: n}, "book": {тўплам: n}}

    class Meta:
        ordering = ["-day"]


class SiteQuery(models.Model):
    day = models.DateField()
    text = models.CharField(max_length=60)
    n = models.PositiveIntegerField(default=0)
    empty = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["day", "text"], name="rassenka_sitequery_day_text")]
        indexes = [models.Index(fields=["day"])]


class Synonym(models.Model):
    """Халқ тилидаги сўз → расценка номидаги сўзлар («наполный» → «неутопл открыт»). Коддаги ``smart.SYNONYMS``га
    қўшимча; панелдан қўшилади. Сўз ва маъноси кичик ҳарфда, кирилл (лотинни қидирув ўзи ўгиради)."""
    term = models.CharField(max_length=40, unique=True)
    means = models.CharField(max_length=120)
    created = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["term"]

    def __str__(self):
        return f"{self.term} → {self.means}"
