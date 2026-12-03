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

    class Meta:
        ordering = ["-created"]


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
