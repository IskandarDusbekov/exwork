"""Картага ўтказма (онлайн тўлов уланмагунча ёки ёнида): фойдаланувчи пулни ўз банк иловасидан сайтдаги картага
ўтказади, чек расмини юборади, админ банкида пулни кўриб панелда тасдиқлайди — шунда балансга тушади.

* Калит ва карта рақами — панел «Тўлов ва тарифлар» → «Созламалар». Рақам тўлиқ бўлмаса — усул кўринмайди.
* Дона пакет учун юборилган тўлов тасдиқланганда пакет ўзи ёқилади (юборилган пайтдаги нархда).
* Чек — далил эмас, фақат маълумот: пул келганини админ банкида текширади. Бир хил чек қайта юборилса — огоҳлантирилади.
* Тасдиқ бир марта: тўлов қатори қулфланади ва дафтарда ``ref=card:<id>``."""
import hashlib
import logging
from pathlib import Path

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from . import services as bs
from .models import Entry, Payment

log = logging.getLogger(__name__)

MAX_REVIEW = 3  # бир фойдаланувчида бир вақтда текширилаётган тўловлар
RECEIPT_EXT = {".png", ".jpg", ".jpeg", ".webp", ".pdf"}


def number() -> str:
    from panel import conf
    return "".join(c for c in str(conf.get("billing_card_number") or "") if c.isdigit())


def info() -> dict:
    """Фойдаланувчига кўрсатиладигани: рақам (4 тадан), эгаси, изоҳ."""
    from panel import conf
    n = number()
    return {"number": " ".join(n[i:i + 4] for i in range(0, len(n), 4)), "digits": n,
            "holder": conf.get("billing_card_holder"), "note": conf.get("billing_card_note")}


def ready() -> bool:
    from panel import conf
    return bool(conf.get("billing_card_on")) and len(number()) == 16


def start(user, amount: int, pack=None) -> Payment:
    """Тўлов ёзуви (чек кутилади). Худди шундай тугалланмагани бўлса — ўшаниси."""
    old = Payment.objects.filter(user=user, provider="card", status=Payment.Status.CREATED, amount=amount, pack=pack).first()
    raw = {"pack_price": pack.price} if pack else {}
    if old:
        if old.raw != raw:
            old.raw = raw
            old.save(update_fields=["raw"])
        return old
    return Payment.objects.create(user=user, provider="card", amount=amount, pack=pack, raw=raw)


def check_receipt(f) -> str:
    """Расм ёки PDF, ичи номига мос. Хато — ``BillingError`` (матни фойдаланувчига). Қайтаради: sha256."""
    from support.services import SupportError, check_file
    if f is None:
        raise bs.BillingError(_("Чек расмини танланг."))
    if Path(f.name or "").suffix.lower() not in RECEIPT_EXT:
        raise bs.BillingError(_("Чек — расм (PNG, JPG, WEBP) ёки PDF бўлсин."))
    try:
        check_file(f)
    except SupportError as e:
        raise bs.BillingError(str(e))
    h = hashlib.sha256()
    for chunk in f.chunks():
        h.update(chunk)
    f.seek(0)
    return h.hexdigest()


def send(p: Payment, upload, note: str = "") -> Payment:
    """Чек юборилди — текширувга. Админларга хабар кетади."""
    digest = check_receipt(upload)
    with transaction.atomic():
        bs.account(p.user)
        from .models import Account
        Account.objects.select_for_update().get(user=p.user)  # чегара бир вақтдаги сўровларда ҳам
        p = Payment.objects.select_for_update().get(pk=p.pk)
        if p.status != Payment.Status.CREATED:
            raise bs.BillingError(_("Бу тўлов аввал юборилган."))
        if Payment.objects.filter(user=p.user, provider="card", status=Payment.Status.REVIEW).count() >= MAX_REVIEW:
            raise bs.BillingError(_("Текширилаётган тўловларингиз кўп — аввалгилари тасдиқланишини кутинг."))
        p.receipt, p.receipt_hash, p.note = upload, digest, (note or "").strip()[:200]
        p.status, p.sent_at = Payment.Status.REVIEW, timezone.now()
        p.save()
    _tell_admins(p)
    return p


def _tell_admins(p: Payment):
    from django.contrib.auth import get_user_model
    from django.urls import reverse

    from tgbot.services import notify_safe
    who = p.user.get_full_name() or p.user.email
    what = f" · «{p.pack.name}»" if p.pack else ""
    for a in get_user_model().objects.filter(is_superuser=True, is_active=True):
        notify_safe(a, f"💳 Янги тўлов текширувда: {bs._fmt(p.amount)} сўм{what}\n{who}",  # i18n: ok — бот
                    url=reverse("panel:billing") + "?tab=payments", button="Текшириш")  # i18n: ok


def approve(pk: int, actor, amount: int = 0) -> tuple:
    """Пул келди: балансга ёзилади, пакет танланган бўлса — ёқилади. ``amount`` — ҳақиқатда келган сумма
    (бўш — ариза суммаси). Қайтаради: (тўлов, пакет ёки ``None``)."""
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=pk, provider="card")
        if p.status != Payment.Status.REVIEW:
            raise bs.BillingError("Бу тўлов аввал кўриб чиқилган")  # i18n: ok — панел
        asked, p.amount = p.amount, amount or p.amount
        if asked != p.amount:
            p.raw = {**p.raw, "asked": asked}
        bs.post(p.user, p.amount, Entry.Kind.TOPUP, _("Картага ўтказма"), ref=f"card:{p.pk}", actor=actor)
        p.status, p.paid_at = Payment.Status.PAID, timezone.now()
        p.reviewed_by, p.reviewed_at = actor, p.paid_at
        p.save()
        got = None
        if p.pack:
            try:
                got = bs.buy_pack(p.user, p.pack, price=int(p.raw.get("pack_price", p.pack.price)), actor=actor)
            except bs.NotEnough:
                pass  # кам ўтказган — пул балансда қолади
    from django.urls import reverse

    from tgbot.services import notify_safe
    text = f"✅ Тўлов тасдиқланди: {bs._fmt(p.amount)} сўм."  # i18n: ok — бот
    if got:
        text += f"\n«{got.name}» пакети ёқилди: {got.docs} дона."  # i18n: ok
    elif p.pack:
        text += "\nПакет учун сумма етмади — пул балансингизда."  # i18n: ok
    notify_safe(p.user_id, text, url=reverse("billing:profile"), button="Балансни кўриш")  # i18n: ok
    return p, got


def reject(pk: int, actor, reason: str) -> Payment:
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=pk, provider="card")
        if p.status != Payment.Status.REVIEW:
            raise bs.BillingError("Бу тўлов аввал кўриб чиқилган")  # i18n: ok — панел
        p.status, p.error = Payment.Status.CANCELLED, reason[:255]
        p.reviewed_by, p.reviewed_at = actor, timezone.now()
        p.save()
    from django.urls import reverse

    from tgbot.services import notify_safe
    notify_safe(p.user_id, f"❌ Тўлов тасдиқланмади ({bs._fmt(p.amount)} сўм).\nСабаби: {p.error}",  # i18n: ok — бот
                url=reverse("billing:card_pay", args=[p.pk]), button="Батафсил")  # i18n: ok
    return p


def waiting() -> int:
    return Payment.objects.filter(provider="card", status=Payment.Status.REVIEW).count()
