# i18n: ok-file — панел (доим кирилл)
"""Прочие затраты подрядчика: ҳукумат қарори (ҳозир — ВМҚ 21.10.2026 № 583) белгилаган фоизлар.

Битта ёзув (``Norm``) — битта ҳужжат таҳрири: фоизлар, кучга кириш санаси, манба, 2-илова моддалари. Қарор 9-бандига
кўра фоизлар ҳар йил кўриб чиқилиши мумкин — янгиси қўшилади, эскиси ўчмайди (тарих). Сайтда: кучга кирган энг
охиргиси; ҳали кучга кирмагани бўлса — «… дан кучга киради» деб кўрсатилади. Фоизлар тахмин қилинмайди — фақат
ҳужжат матнидан панелда киритилади."""
from django.conf import settings
from django.db import models
from django.utils import timezone


class Norm(models.Model):
    title = models.CharField(max_length=300)  # «ВМҚ 21.10.2026 № 583 …»
    number = models.CharField(max_length=40, blank=True)
    doc_date = models.DateField(null=True, blank=True)
    effective = models.DateField()  # кучга кириш санаси
    source = models.CharField(max_length=300, blank=True)  # lex.uz ҳаволаси ёки «расмий матн (docx)»
    scope = models.TextField(blank=True)  # кимга татбиқ этилади
    prochie = models.DecimalField(max_digits=5, decimal_places=2)  # % тўғридан-тўғри харажатлардан
    profit = models.DecimalField(max_digits=5, decimal_places=2)  # зарурий фойда, %
    new_org = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # 1 йилгача бўлган ташкилот
    prod = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # ишлаб чиқариш билан боғлиқ
    prod_hard = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # тоғли, чўл, бориш қийин
    wage_mrzp = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # 1 киши-соат = ЭКИҲ нинг %
    articles = models.JSONField(default=list, blank=True)  # [{"n": 1, "name": "…", "pct": 9.9}]
    note = models.TextField(blank=True)
    published = models.BooleanField(default=True)
    created = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["-effective", "-id"]

    def __str__(self):
        return f"{self.title} ({self.effective:%d.%m.%Y})"

    @property
    def total(self):
        return self.prochie + self.profit

    @property
    def in_force(self) -> bool:
        return self.effective <= timezone.localdate()

    def articles_sum(self):
        return round(sum(float(a.get("pct") or 0) for a in self.articles), 2)


def current():
    """Сайтда кўрсатиладигани: кучга кирган энг охиргиси, бўлмаса — энг яқин келажакдагиси."""
    qs = Norm.objects.filter(published=True)
    today = timezone.localdate()
    return qs.filter(effective__lte=today).first() or qs.filter(effective__gt=today).order_by("effective").first()


def upcoming():
    """Кучга ҳали кирмаган (энг яқини) — жорийдан бошқа бўлса."""
    return Norm.objects.filter(published=True, effective__gt=timezone.localdate()).order_by("effective").first()
