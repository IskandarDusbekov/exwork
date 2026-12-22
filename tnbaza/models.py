"""TN Qurilish базаси: «TN Qurilish» смета дастурининг очиқ маълумотлари (SQLite экспорти) бўлимма-бўлим олинади.

Ҳар бўлим (``tnbaza/parts/``) ўз жадвалини тўлдиради. Ҳозир:
* ``Node`` — 1-бўлим «Иш каталоги»: КМК/ШНК тўпламлари → бўлимлар → жадваллар, жадвалнинг номи ва иш таркиби.
* ``Import`` — ҳар юклаш журнали: қайси бўлим, қайси файл, ким, қачон, нечта қатор.
"""
from django.conf import settings
from django.db import models

# Каталог илдизлари (TN'даги ``ish_katalogi``нинг энг юқори 6 та ёзуви) — қайси гуруҳга киради
ROOTS = [("shnk", "ШНК (амалдаги)"), ("kmk", "КМК (эски)"), ("res", "Ресурслар (материал, ускуна, ташиш, машина)")]


class Import(models.Model):
    """Битта юклаш: бир файлдан бир бўлим. Қайта юкланса — шу бўлимнинг эски маълумоти тўлиқ алмашади."""

    class Status(models.TextChoices):
        OK = "ok", "Олинди"
        FAILED = "failed", "Хато"

    part = models.CharField(max_length=20, db_index=True)  # бўлим номи: «katalog», …
    file_name = models.CharField(max_length=300)
    sha1 = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OK)
    rows = models.PositiveIntegerField(default=0)
    stats = models.JSONField(default=dict, blank=True)  # бўлимнинг ўз сонлари: {"tables": …, "books": …}
    error = models.CharField(max_length=500, blank=True)
    seconds = models.FloatField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.part}: {self.file_name}"


class Node(models.Model):
    """Иш каталогидаги битта тугун. ``id`` — TN'даги ``ish_katalogi.id`` (қайта юкланганда ҳам ўзгармайди).

    Даражалар (ШНК мисолида): «ШНК» → «ШНК 4.02.00-04 Общестроительные работы» → «Е08-Конструкции из кирпича…»
    (тўплам) → «03-Конструкции из легких блоков…» (бўлим) → «E8-3-1 Кладка из крупных…» (жадвал).
    Сметадаги шифр жадвалга ``key`` орқали уланади (``tnbaza.codes``)."""

    class Kind(models.TextChoices):
        GROUP = "group", "Гуруҳ"  # тўплам, бўлим — ичида бошқа тугунлар бор
        TABLE = "table", "Жадвал"  # охирги даража: норма жадвали (ёки ресурс)

    id = models.IntegerField(primary_key=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    root = models.CharField(max_length=4, choices=ROOTS, db_index=True)
    family = models.CharField(max_length=1, blank=True)  # TN'даги ``tipbook`` (A…S) — қайси китоблар тўплами
    kind = models.CharField(max_length=5, choices=Kind.choices)
    depth = models.PositiveSmallIntegerField(default=0)
    pos = models.PositiveIntegerField(default=0)  # TN'даги тартиби
    book = models.CharField(max_length=6, blank=True, db_index=True)  # «Е08», «Ц41», «У01»
    code = models.CharField(max_length=40, blank=True)  # TN'да қандай ёзилган: «E8-3-1»
    key = models.CharField(max_length=40, blank=True, db_index=True)  # солиштириш калити: «Е8-3-1»
    name = models.CharField(max_length=600)  # коди олиб ташланган номи
    works = models.TextField(blank=True)  # иш таркиби (состав работ)
    search = models.TextField(blank=True)  # қидирув шакли: номи ва иш таркиби (``katalog.services.search_text``)
    n_children = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["pos"]

    def __str__(self):
        return f"{self.code} {self.name}".strip()


# ===================== 2-бўлим: ДОПОЛНЕНИЕ нормалари =====================
CHANGES = [("", "Янги норма"), ("fix", "Тузатилган"), ("add", "Ресурс қўшилади"), ("excl", "Ресурс олиб ташланади")]


class DopNorm(models.Model):
    """ДОПОЛНЕНИЕ 01–06 даги битта норма (жадвалнинг битта устуни): 1 бирлик ишга ресурслар.

    ``change`` — бу ёзув нима: «» — янги норма (тўлиқ); «fix» — мавжуд норма тузатилган («Следует читать»);
    «add» / «excl» — мавжуд нормага ресурс қўшилади / олиб ташланади (фақат ўша ресурслар, тўлиқ норма эмас).
    Бир шифр бир неча дополнениеда бўлиши мумкин — ``current`` — энг охиргиси (тўлиқ ёки тузатилган)."""
    shifr = models.CharField(max_length=40)  # кўриниши: «Е01-03-015-01»
    code = models.CharField(max_length=40)  # ҳужжатда қандай: «01-03-015-01» (ҳарфсиз)
    key = models.CharField(max_length=40, db_index=True)  # солиштириш калити: «Е1-3-15-1» (``tnbaza.codes``)
    table_key = models.CharField(max_length=40, db_index=True)  # каталогдаги жадвал: «Е1-3-15»
    book = models.CharField(max_length=6, db_index=True)  # «Е01»
    dop = models.PositiveSmallIntegerField(db_index=True)  # нечанчи дополнение (1–6)
    change = models.CharField(max_length=4, choices=CHANGES, blank=True, db_index=True)
    current = models.BooleanField(default=False, db_index=True)
    table_code = models.CharField(max_length=40, blank=True)
    table_title = models.CharField(max_length=600, blank=True)
    name = models.CharField(max_length=600)
    unit = models.CharField(max_length=200, blank=True)
    works = models.TextField(blank=True)
    n_res = models.PositiveSmallIntegerField(default=0)
    search = models.TextField(blank=True)  # шифр ва ном (``katalog.services.search_text``)
    pos = models.PositiveIntegerField(default=0, db_index=True)  # рақамлар бўйича тартиб (Е1-1-14-2 → Е1-1-14-10)

    class Meta:
        ordering = ["pos", "dop"]
        constraints = [models.UniqueConstraint(fields=["key", "dop", "change"], name="tnbaza_dopnorm_uniq")]

    def __str__(self):
        return f"{self.shifr} {self.name}"


class DopRes(models.Model):
    """Нормадаги ресурс. ``norma`` — 1 бирлик ишга; рақам бўлмаса (масалан «П» — лойиҳа бўйича) — ``raw``да."""
    norm = models.ForeignKey(DopNorm, on_delete=models.CASCADE, related_name="res")
    order = models.PositiveSmallIntegerField(default=0)
    category = models.CharField(max_length=1, blank=True)  # I меҳнат, J машина, K материал, M ускуна (Расценка каби)
    code = models.CharField(max_length=20, blank=True)
    name = models.CharField(max_length=500)
    unit = models.CharField(max_length=40, blank=True)
    norma = models.DecimalField(max_digits=20, decimal_places=6, null=True, blank=True)
    raw = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["norm", "order"]


# ===================== 3-бўлим: қисман ШНК нормалари =====================
class ShnkNorm(models.Model):
    """TN базасидан очиқ ўқилган битта иш нормаси (``normalar_ish``): 1 бирлик ишга ресурслар.

    Бу дастур нормаларининг кичик қисми (≈700 та) — тўлиқ база паролли ва ўқилмайди.
    ``kind`` — TN'даги тури (``tipbook``): H — асосий Е-нормалар, K, N, S, M — бошқа китоблар."""
    shifr = models.CharField(max_length=40)  # «Е01-01-001-01»
    key = models.CharField(max_length=40, unique=True)  # «Е1-1-1-1» (``tnbaza.codes``)
    table_key = models.CharField(max_length=40, db_index=True)
    book = models.CharField(max_length=6, db_index=True)
    kind = models.CharField(max_length=2, blank=True, db_index=True)
    name = models.CharField(max_length=800)
    unit = models.CharField(max_length=200, blank=True)
    unit_guess = models.BooleanField(default=False)  # бирлик TN'нинг бирлик рақамидан (``kodi``) тахмин қилинган
    n_res = models.PositiveSmallIntegerField(default=0)
    search = models.TextField(blank=True)
    pos = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["pos"]

    def __str__(self):
        return f"{self.shifr} {self.name}"


class ShnkRes(models.Model):
    """Нормадаги ресурс. ``code`` — TN ресурс коди (``kodr``, Расценка билан шу мос келади), ``alt`` — СНК коди
    (``kodm``: «С206-247»). Номи ва бирлиги ``resurs_lugati``дан; топилмаса ``name`` бўш."""
    norm = models.ForeignKey(ShnkNorm, on_delete=models.CASCADE, related_name="res")
    order = models.PositiveSmallIntegerField(default=0)
    category = models.CharField(max_length=1, blank=True)  # I меҳнат, J машина, K материал
    code = models.CharField(max_length=20, blank=True)
    alt = models.CharField(max_length=30, blank=True)
    name = models.CharField(max_length=500, blank=True)
    unit = models.CharField(max_length=40, blank=True)
    norma = models.DecimalField(max_digits=20, decimal_places=6, null=True, blank=True)
    raw = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["norm", "order"]


# ===================== 4-бўлим: техник қисмлар =====================
class TexDoc(models.Model):
    """Битта техник қисм (``texnik_qism/*.txt``): тўплам («Е11 Полы») ёки умумий ШНК («ШНК 4.02.00-04»)."""
    class Kind(models.TextChoices):
        BOOK = "book", "Тўплам"
        GENERAL = "general", "Умумий ШНК"

    kind = models.CharField(max_length=8, choices=Kind.choices, db_index=True)
    book = models.CharField(max_length=6, blank=True, db_index=True)  # «Е11», «Ц08», «У03»; умумийда бўш
    title = models.CharField(max_length=300)  # «Полы» ёки «Общестроительные работы»
    shnk = models.CharField(max_length=60, blank=True)  # матндан: «ШНК 4.02.11-04»
    replaces = models.CharField(max_length=120, blank=True)  # «КМК 4.02.11-96»
    file_name = models.CharField(max_length=300)
    text = models.TextField()  # бутун матн (тозаланган)
    n_points = models.PositiveIntegerField(default=0)
    n_coef = models.PositiveIntegerField(default=0)
    pos = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["pos"]

    def __str__(self):
        return f"{self.book or self.shnk} {self.title}"


class TexPoint(models.Model):
    """Техник қисмнинг битта банди: «1.4. При устройстве стяжек …», изоҳ ёки жадвал.
    ``coef`` — матнда коэффициент ҳақида гап бор; ``TexRef`` — қайси жадвалларни тилга олади."""
    class Kind(models.TextChoices):
        POINT = "point", "Банд"
        TEXT = "text", "Матн"
        TABLE = "table", "Жадвал"

    doc = models.ForeignKey(TexDoc, on_delete=models.CASCADE, related_name="points")
    order = models.PositiveIntegerField(default=0)
    kind = models.CharField(max_length=6, choices=Kind.choices, default=Kind.POINT)
    num = models.CharField(max_length=20, blank=True)  # «1.4», «3.12»; жадвалда «Таблица 1-2»
    section = models.CharField(max_length=300, blank=True)  # «1. Общие указания»
    text = models.TextField()
    coef = models.BooleanField(default=False, db_index=True)
    search = models.TextField(blank=True)

    class Meta:
        ordering = ["doc", "order"]


class TexRef(models.Model):
    """Банд тилга олган каталог жадвали: «табл. 01-011» (Е11 тўпламида) → «Е11-1-11»."""
    point = models.ForeignKey(TexPoint, on_delete=models.CASCADE, related_name="refs")
    table_key = models.CharField(max_length=40, db_index=True)
