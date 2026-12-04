"""AI чақирувлари: журнал (токен, нарх, вақт), тайёр жавоблар кеши, фойдаланувчи баҳоси.

Ҳар вазифа (``task``) — алоҳида ном: «rassenka» (расценка танлаш), кейин «audit», «tender»… Бир хил асос."""
from django.conf import settings
from django.db import models


class Call(models.Model):
    """Битта савол-жавоб: AI сўрови (пулли), кешдан ёки алгоритм жавоби (пулсиз). Админ панелда суҳбат бўйича кўради:
    савол (``query``), жавоб қисқаси (``answer``), суҳбат белгиси (``chat`` — браузердаги суҳбат)."""

    class Status(models.TextChoices):
        OK = "ok", "Бажарилди"
        CACHED = "cache", "Кешдан"
        ERROR = "err", "Хато"
        LIMIT = "limit", "Чеклов"
        ALGO = "algo", "Алгоритм (AI'сиз)"

    created = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    guest = models.CharField(max_length=16, blank=True, db_index=True)  # меҳмон (кирмаган): IP хеши
    task = models.CharField(max_length=20, db_index=True)
    model = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=5, choices=Status.choices, default=Status.OK)
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(max_digits=10, decimal_places=6, default=0)  # USD; .env да нарх берилмаса — 0
    ms = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=200, blank=True)
    query = models.CharField(max_length=300, blank=True)  # фойдаланувчи ёзгани
    answer = models.JSONField(default=dict, blank=True)  # {source, picks:[{shifr,name,why}], ask, options, note, error}
    chat = models.CharField(max_length=16, blank=True, db_index=True)  # браузердаги суҳбат белгиси
    intent = models.CharField(max_length=12, blank=True, db_index=True)  # ai.router: rassenka, narx, shablon…
    # жавоб топилдими: True — танлов бор; False — «топилмади» (панелда «топилмаганлар» → кейинги иш навбати);
    # None — ҳисобга кирмайди (таништирув, чеклов, хато)
    found = models.BooleanField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]


class Signal(models.Model):
    """Жавобдан кейин одам нима қилди — кўринмас баҳо: нусхалади, очди, шаблонни юклаб олди, 👍/👎 босди.
    AI'нинг тўғри-нотўғри танлаганини ўлчаш ва синоним/мисол таклифи учун. Бир жавобга бир хил ҳаракат — бир марта."""

    class Kind(models.TextChoices):
        COPY = "copy", "Нусхалади"
        OPEN = "open", "Очди"
        DOWN = "down", "Юклаб олди"
        GOOD = "good", "👍"
        BAD = "bad", "👎"

    call = models.ForeignKey(Call, on_delete=models.CASCADE, related_name="signals")
    kind = models.CharField(max_length=5, choices=Kind.choices)
    value = models.CharField(max_length=40)  # расценка шифри (кейин: нарх/шаблон белгиси)
    rank = models.PositiveSmallIntegerField(default=0)  # жавобдаги ўрни: 1 — «энг мос», 0 — «бошқа номзодлар»да
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]
        constraints = [models.UniqueConstraint(fields=["call", "kind", "value"], name="ai_signal_once")]


class Answer(models.Model):
    """Тайёр жавоб: бир хил савол + бир хил номзодлар → қайта пул сарфланмайди. Ёмон баҳо олса — ўчирилади."""
    task = models.CharField(max_length=20)
    key = models.CharField(max_length=40, unique=True)
    query = models.CharField(max_length=300)  # фойдаланувчи ёзгани (панелда кўриш учун)
    data = models.JSONField(default=dict)
    model = models.CharField(max_length=60, blank=True)
    hits = models.PositiveIntegerField(default=0)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]


class Vote(models.Model):
    """«Тўғри / нотўғри» баҳо. Тўғри деб тасдиқланганлари кейинги сўровларда мисол сифатида AI'га берилади."""
    task = models.CharField(max_length=20, db_index=True)
    key = models.CharField(max_length=40, blank=True)  # Answer.key (бўлса)
    query = models.CharField(max_length=300)
    stems = models.CharField(max_length=300, blank=True)  # қидирув ўзаклари — ўхшаш саволни топиш учун
    pick = models.CharField(max_length=40)  # баҳоланган жавоб (расценка шифри)
    good = models.BooleanField()
    better = models.CharField(max_length=40, blank=True)  # «бошқа шифр тўғри» — фойдаланувчи ёзгани
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    confirmed = models.BooleanField(default=False)  # админ тасдиқлади → мисол бўлади
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]
        constraints = [models.UniqueConstraint(fields=["task", "query", "pick", "user"], name="ai_vote_once")]


class Kitob(models.Model):
    """Билим китоби: мавзу бўйича қисқа бўлимлар тўплами («Ғишт терими», «Ф-2/Ф-3 тўлдириш»…). Панелда ёзилади;
    Муҳандис AI умумий саволга мос бўлимни топиб, жавобни шунга асослайди ва манбасини кўрсатади (``ai.kitob``)."""
    title = models.CharField("Номи", max_length=120)
    about = models.CharField("Қисқача", max_length=300, blank=True)
    order = models.PositiveSmallIntegerField("Тартиб", default=0)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "title"]

    def __str__(self):
        return self.title


class Bolim(models.Model):
    """Китоб бўлими (150–400 сўз). Фақат «Тасдиқланган» бўлим AI'га ва сайтга чиқади; AI қоралама ёзса — «Қоралама»,
    одам текшириб тасдиқлагач чиқади. Норматив рақамлар фақат манбадан (``source``)."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Қоралама"
        OK = "ok", "Тасдиқланган"

    kitob = models.ForeignKey(Kitob, on_delete=models.CASCADE, related_name="bolimlar", verbose_name="Китоб")
    title = models.CharField("Сарлавҳа", max_length=160)
    body = models.TextField("Матн", help_text="## сарлавҳа, - рўйхат, 1. рақамли рўйхат, **қалин**")
    keywords = models.CharField("Калит сўзлар", max_length=400, blank=True,
                                help_text="вергул билан: ўзбекча, русча, лотинча (гидроизоляция, ертўла, подвал)")
    source = models.CharField("Манба", max_length=200, blank=True, help_text="ШНК банди, қарор рақами ёки «амалиёт»")
    author = models.CharField("Муаллиф", max_length=120, blank=True)
    status = models.CharField("Ҳолат", max_length=5, choices=Status.choices, default=Status.DRAFT, db_index=True)
    by_ai = models.BooleanField("AI қораламаси", default=False)
    hits = models.PositiveIntegerField("Ишлатилди", default=0)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kitob__order", "title"]

    def __str__(self):
        return self.title
