# i18n: ok-file — панел (доим кирилл); сайтдаги номлар jobs/views_bozor.py да таржима қилинади
"""Хизматлар бозори (/xizmatlar/): «Қилиб бераман» ва «Керак» эълонлари — смета, Ф-2/Ф-3, АКТ, ҳажм ҳисоби ва б.

Қоидалар (docs/reja-malumot-markazi.md, 8-бўлим):
* Пулни орада ушламаймиз — фақат эълон ва алоқа. Иш сўраш (резюме) йўқ.
* Ҳар эълон админ тасдиғидан ўтади; эгаси ўзгартирса — яна текширишга қайтади.
* Эълон муддати — эгаси танлайди: 2…``bozor_max_days`` кун (стандарт 5, ``days``); тугаса — ўзи ёпилади
  (``expires``), эгаси узайтиради ёки ўчиради. Админ қўшгани узоқроқ ҳам бўлади (``ADMIN_DAYS``).
* Статистика (``Hit``): рўйхатга кириш, эълон/алоқа кўриш, қидирув (топилмагани ҳам), янги эълон — панелда.
* Алоқа (телефон, Telegram) — фақат рўйхатдан ўтганларга кўринади.
* Битта одам — бир вақтда ``bozor_max_offer`` та «Хизмат кўрсатаман» (стандарт 1: ҳамма хизматлари битта эълонда)
  ва ``bozor_max_need`` та «Керак» (стандарт 2). Админ қўшгани чекланмайди.
* Кўтариш (рўйхат бошига) — ҳозирча бепул: эгаси ``bozor_bump_days`` кунда бир марта (панелда ўзгаради);
  кейин пуллик кўтариш шу майдонга уланади (``raised``).
* Админ эгаси йўқ эълон ҳам қўша олади (``owner`` бўш, ``author_name``) — бозор очилишидан олдин 20 та карточка йиғиш учун."""
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

KINDS = [("offer", "Қилиб бераман"), ("need", "Керак")]
CATEGORIES = [  # кенг тоифалар — тор хизмат «Бошқа» да ўзи ёзилади (category_other)
    ("smeta", "Смета ва нархлаш"),
    ("hujjat", "Ижро ҳужжатлари (Ф-2, Ф-3, АКТ)"),
    ("hajm", "Ҳажм ҳисоби ва чизма"),
    ("nazorat", "Техназор ва экспертиза"),
    ("buxgalter", "Бухгалтерия ва ҳисобот"),
    ("boshqa", "Бошқа"),
]
ADMIN_DAYS = (2, 3, 4, 5, 7, 14, 30)  # панелда админ танлайди (очилишдан олдин йиғилган карточкалар узоқ турсин)
OLD_CATEGORIES = {"forma": "hujjat", "akt": "hujjat", "ekspertiza": "nazorat", "texnazor": "nazorat"}


class Listing(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Текширишда"
        APPROVED = "approved", "Тасдиқланган"
        REJECTED = "rejected", "Рад этилган"
        CLOSED = "closed", "Ёпилган"

    kind = models.CharField(max_length=8, choices=KINDS, default="offer")
    category = models.CharField(max_length=16, choices=CATEGORIES)
    category_other = models.CharField(max_length=60, blank=True)  # «Бошқа» бўлса — хизмат номини ўзи ёзади
    title = models.CharField(max_length=120)
    description = models.TextField(max_length=3000)
    region = models.CharField(max_length=24, blank=True)  # resbase.regions калити; бўш — «Ҳамма вилоят / масофадан»
    remote = models.BooleanField(default=False)  # масофадан ҳам бўлади
    price = models.CharField(max_length=80, blank=True)  # эркин матн: «1 лист — 50 000 сўм», «келишилади»
    term = models.CharField(max_length=80, blank=True)  # муддат: «2–3 кун»
    phone = models.CharField(max_length=20, blank=True)
    telegram = models.CharField(max_length=40, blank=True)  # @username, ҳаволасиз
    author_name = models.CharField(max_length=120, blank=True)  # кўринадиган исм (бўш бўлса — эгасининг исми)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                              related_name="bozor_listings")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reject_reason = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    expires = models.DateTimeField(null=True, blank=True)
    raised = models.DateTimeField(null=True, blank=True)  # рўйхатда шу вақт бўйича тартибланади (тасдиқ / кўтариш)
    days = models.PositiveSmallIntegerField(default=5)  # сайтда неча кун туради (эгаси танлайди)
    views = models.PositiveIntegerField(default=0)
    contact_views = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-raised", "-id"]
        indexes = [models.Index(fields=["status", "expires"]), models.Index(fields=["-raised"])]

    def __str__(self):
        return self.title

    @property
    def expired(self) -> bool:
        return bool(self.expires and self.expires <= timezone.now())

    @property
    def live(self) -> bool:
        """Сайтда кўринадими."""
        return self.status == self.Status.APPROVED and not self.expired

    @property
    def name(self) -> str:
        if self.author_name:
            return self.author_name
        return self.owner.get_full_name() if self.owner_id else ""

    def approve(self, days: int | None = None):
        now = timezone.now()
        self.status = self.Status.APPROVED
        self.reject_reason = ""
        self.approved_at = self.approved_at or now
        self.raised = self.raised or now
        self.expires = now + timedelta(days=days or self.days or settings.BOZOR_DAYS)

    def can_renew(self) -> bool:
        """Узайтириш: тасдиқланган ва муддати тугаган ёки 1 кундан кам қолган."""
        if self.status != self.Status.APPROVED or not self.expires:
            return False
        return self.expires - timezone.now() < timedelta(days=1)

    @property
    def days_left(self) -> int:
        """Сайтда яна неча кун (бошланган кун ҳам ҳисобланади); тугаган бўлса — 0."""
        if not self.expires:
            return 0
        sec = (self.expires - timezone.now()).total_seconds()
        return max(0, -int(-sec // 86400))


    def next_bump(self):
        """Эгаси яна қачон кўтара олади (None — ҳозир мумкин)."""
        from panel import conf
        if not self.raised:
            return None
        t = self.raised + timedelta(days=conf.get("bozor_bump_days"))
        return t if t > timezone.now() else None

    def can_bump(self) -> bool:
        return self.live and self.next_bump() is None

    def bump(self):
        self.raised = timezone.now()


class Hit(models.Model):
    """Бозор статистикаси учун битта воқеа. Ходимлар ёзилмайди; бир киши кунига бир марта (рўйхат, кўриш, қидирув)."""
    class Kind(models.TextChoices):
        LIST = "list", "Рўйхатга кирди"
        VIEW = "view", "Эълонни кўрди"
        CONTACT = "contact", "Алоқани кўрди"
        SEARCH = "search", "Қидирди"
        NEW = "new", "Эълон берди"

    kind = models.CharField(max_length=8, choices=Kind.choices)
    listing = models.ForeignKey(Listing, null=True, blank=True, on_delete=models.SET_NULL, related_name="hits")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    q = models.CharField(max_length=100, blank=True)  # қидирув сўзи (кичик ҳарфда)
    results = models.PositiveIntegerField(null=True, blank=True)  # қидирувда нечта топилди (0 — топилмади)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["kind", "created"])]


def live_qs():
    return Listing.objects.filter(status=Listing.Status.APPROVED, expires__gt=timezone.now())
