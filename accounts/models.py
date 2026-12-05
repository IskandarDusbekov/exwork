# i18n: ok-file — модел майдонлари номи (фақат Django admin)
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


def normalize_email(email: str) -> str:
    """Email катта-кичик ҳарфсиз сақланади: Ali@Mail.uz ва ali@mail.uz — битта ҳисоб."""
    return (email or "").strip().lower()


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra):
        email = normalize_email(email)
        if not email:
            raise ValueError("Email керак")
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra.update(is_staff=True, is_superuser=True)
        return self._create_user(email, password, **extra)

    def get_by_natural_key(self, email):
        return self.get(email=normalize_email(email))


class User(AbstractBaseUser, PermissionsMixin):
    """Смета­чи: email билан киради (username йўқ). ``email_verified`` — хатдаги код ёки ҳавола билан тасдиқланади
    (тасдиқланмаган ҳисобга паролни тиклаш хати юборилмайди)."""
    email = models.EmailField("Email", unique=True)
    first_name = models.CharField("Исм", max_length=150)
    last_name = models.CharField("Фамилия", max_length=150)
    email_verified = models.BooleanField("Email тасдиқланган", default=False)
    is_active = models.BooleanField("Фаол", default=True)
    is_staff = models.BooleanField("Админ панелга киради", default=False)
    date_joined = models.DateTimeField("Рўйхатдан ўтган", default=timezone.now)
    # кўрилган саҳифа қўлланмалари (jobs.guide.GUIDE_PAGES): янги фойдаланувчига ҳар бири бир марта ўзи очилади
    guides_seen = models.JSONField("Кўрилган қўлланмалар", default=list, blank=True)
    quota_mb = models.PositiveIntegerField("Диск чегараси (МБ)", null=True, blank=True)  # бўш — умумий (панел созламаси)
    # рўйхатдан ўтишда «Фойдаланиш шартлари»га рози бўлган вақт ва шартлар таҳрири (``jobs.pages.terms``)
    terms_accepted_at = models.DateTimeField("Шартларга рози бўлган", null=True, blank=True)
    terms_version = models.PositiveIntegerField("Шартлар таҳрири", null=True, blank=True)
    # тизим тили (web/i18n.py): uz-cyrl / uz-latn / ru; бўш — cookie ёки асосий (кирилл)
    language = models.CharField("Тил", max_length=8, blank=True, default="")

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    class Meta:
        verbose_name = "Фойдаланувчи"
        verbose_name_plural = "Фойдаланувчилар"

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        self.email = normalize_email(self.email)
        super().save(*args, **kwargs)

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name

    @property
    def tg_only(self) -> bool:
        """Telegram орқали очилган ҳисоб: почта ички (``tg<id>@telegram.invalid``) — хат кетмайди, кўрсатилмайди."""
        return (self.email or "").lower().endswith("@telegram.invalid")

    @property
    def email_shown(self) -> str:
        """Экранда кўрсатиладиган манзил: ички почта ўрнига «Telegram»."""
        return "Telegram" if self.tg_only else self.email


class AuthAttempt(models.Model):
    """Кириш/рўйхатдан ўтиш уринишлари — пароль танлаб топишга (brute force) қарши чеклов учун."""

    class Kind(models.TextChoices):
        LOGIN = "login", "Кириш (хато)"
        REGISTER = "register", "Рўйхатдан ўтиш"
        RESET = "reset", "Паролни тиклаш сўрови"
        VERIFY = "verify", "Email тасдиқлаш хати"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    email = models.CharField(max_length=254, blank=True, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["kind", "created"])]


class TwoFactor(models.Model):
    """Икки босқичли кириш (телефондаги илова коди). Панел ва админга кирадиганлар (``is_staff``) учун мажбурий."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="two_factor")
    secret = models.CharField(max_length=64)
    confirmed = models.DateTimeField(auto_now_add=True)
    last_step = models.BigIntegerField(default=0)  # охирги ишлатилган код қадами — бир код икки марта ўтмайди

    class Meta:
        verbose_name = "Икки босқичли кириш"
        verbose_name_plural = "Икки босқичли кириш"

    def __str__(self):
        return self.user.email
