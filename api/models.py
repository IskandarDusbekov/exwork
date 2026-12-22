"""API токенлари. Базада фақат токеннинг SHA-256 хеши сақланади — база ўғирланса ҳам токенлар ишламайди.
Токен бир марта (яратилганда) кўрсатилади; йўқолса — янгиси яратилади. Батафсил: docs/reja-api-v1.md."""
from django.conf import settings
from django.db import models
from django.utils import timezone


class ApiToken(models.Model):
    class Scope(models.TextChoices):
        READ = "read", "Ўқиш: ҳисоб, ишлар, ҳолат, қидирув"
        PRICE = "price", "Нархлаш: файл юклаш, бошлаш, натижа (пул сарфлайди)"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="api_tokens")
    name = models.CharField("Номи", max_length=60)
    prefix = models.CharField(max_length=12, unique=True)  # токеннинг очиқ қисми: журналда қайси токен эканини кўрсатади
    digest = models.CharField(max_length=64, unique=True)  # sha256(токен) — токеннинг ўзи сақланмайди
    scopes = models.CharField(max_length=60, default="read")  # вергул билан: read,price
    # парол ўзгарса (ёки тикланса) — токен ишламай қолади: яратилгандаги парол изи билан солиштирилади
    pw_mark = models.CharField(max_length=64)
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField()
    last_used = models.DateTimeField(null=True, blank=True)
    last_ip = models.GenericIPAddressField(null=True, blank=True)
    revoked = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        verbose_name = "API токен"
        verbose_name_plural = "API токенлар"

    def __str__(self):
        return f"{self.name} (mh_{self.prefix}_…)"

    @property
    def scope_list(self) -> list:
        return [s for s in self.scopes.split(",") if s]

    @property
    def active(self) -> bool:
        return self.revoked is None and self.expires > timezone.now()
