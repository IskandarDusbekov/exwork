"""Telegram орқали келганлар ҳақида панел учун маълумот: охирги фаоллик, профил расми ва телефон рақами.

* Фаоллик — ботга ҳар мурожаат (хабар, тугма, inline қидирув) ``touch()``: вақт, сони, username ва исм
  (Telegram'да ўзгартирса — бизда ҳам янгиланади).
* Расм — ``getUserProfilePhotos`` (бот кўра оладиган расм): кичик ўлчами ``MEDIA_ROOT/tg_photos/<id>.jpg`` га.
  Расм ўзгармаса (file_unique_id) қайта юкланмайди; ҳафтада бир марта текширилади. Сайтда очиқ эмас —
  фақат панелдан (ходим) кўрилади.
* Телефон — фақат одам ботда «Рақамни улашиш»ни ўзи босса ва бу унинг ЎЗ контакти бўлса. Бир марта
  сўралади (ҳисоб очилганда ёки боғланганда); /phone — қайта улашиш, /delphone — ўчириш.

Ҳамма функциялар асосий ишни бузмайди: хато логга ёзилади, холос."""
import logging
import re
import threading
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from . import api
from .models import TgAccount

log = logging.getLogger(__name__)

PHOTO_DIR = "tg_photos"
PHOTO_EVERY = timedelta(days=7)
PHOTO_SIZE = 160  # px — панелдаги аватар учун етарли
SHARE = "📱 Рақамни улашиш"  # i18n: ok — бот тугмаси
ASK = ("Рақамингизни улашсангиз, ёрдам хизмати керак бўлганда сиз билан тез боғланади. Бу ихтиёрий — "  # i18n: ok
       "пастдаги «📱 Рақамни улашиш» тугмасини босинг. Рақам бошқа ҳеч кимга кўрсатилмайди.\n\n"  # i18n: ok
       "Кейин ўчириш: /delphone")  # i18n: ok


def _sync() -> bool:
    return getattr(settings, "TELEGRAM_SYNC", False)


def _bg(fn, *args):
    """Орқа фонда (тестда — шу ерда): Telegram'дан жавоб кутиб вебхук ушланиб қолмасин."""
    def run():
        try:
            fn(*args)
        except Exception:  # noqa: BLE001
            log.exception("tgbot: профил")  # i18n: ok — лог
        finally:
            if not _sync():
                from django.db import close_old_connections
                close_old_connections()
    if _sync():
        run()
    else:
        threading.Thread(target=run, daemon=True, name="tg-profile").start()


# ===================== фаоллик =====================
def touch(frm: dict) -> None:
    """Ботга мурожаат: охирги фаоллик, сони ва Telegram'даги исм/username (ҳисоб боғланган бўлса)."""
    tg_id = frm.get("id")
    if not tg_id:
        return
    now = timezone.now()
    fields = {"last_seen": now, "hits": F("hits") + 1, "lang": (frm.get("language_code") or "")[:12],
              "premium": bool(frm.get("is_premium"))}
    for k, n in (("username", 64), ("first_name", 128), ("last_name", 128)):  # Telegram доим ҳозиргисини юборади
        fields[k] = (frm.get(k) or "")[:n]
    if not TgAccount.objects.filter(tg_id=tg_id).update(**fields):
        return
    acc = TgAccount.objects.filter(tg_id=tg_id).only("pk", "photo_at").first()
    if acc and (acc.photo_at is None or acc.photo_at < now - PHOTO_EVERY):
        TgAccount.objects.filter(pk=acc.pk).update(photo_at=now)  # бир вақтда иккита юклаш бошланмасин
        _bg(fetch_photo, acc.pk)


# ===================== расм =====================
def photo_path(acc: TgAccount) -> Path | None:
    if not acc.photo:
        return None
    p = (Path(settings.MEDIA_ROOT) / acc.photo).resolve()
    root = (Path(settings.MEDIA_ROOT) / PHOTO_DIR).resolve()
    return p if root in p.parents and p.is_file() else None


def _pick(sizes: list) -> dict:
    """Аватар учун: PHOTO_SIZE дан кичик бўлмаган энг кичиги (бўлмаса — энг каттаси)."""
    sizes = sorted((s for s in sizes if s.get("file_id")), key=lambda s: s.get("width") or 0)
    return next((s for s in sizes if (s.get("width") or 0) >= PHOTO_SIZE), sizes[-1] if sizes else {})


def fetch_photo(pk: int) -> str:
    """Профил расмини янгилайди: "new", "same", "none" (расм йўқ ёки яширин) ёки "error"."""
    acc = TgAccount.objects.filter(pk=pk).first()
    if acc is None or not api.enabled():
        return "error"
    now = timezone.now()
    try:
        res = api.call("getUserProfilePhotos", user_id=acc.tg_id, limit=1)
        size = _pick((res.get("photos") or [[]])[0])
        if not size:
            if acc.photo:
                p = photo_path(acc)
                if p:
                    p.unlink(missing_ok=True)
            TgAccount.objects.filter(pk=pk).update(photo="", photo_uid="", photo_at=now)
            return "none"
        if size.get("file_unique_id") == acc.photo_uid and photo_path(acc):
            TgAccount.objects.filter(pk=pk).update(photo_at=now)
            return "same"
        f = api.call("getFile", file_id=size["file_id"])
        data = api.download(f["file_path"])
    except (api.ApiError, KeyError) as e:
        log.warning("tgbot: расм олинмади: %s", e)  # i18n: ok — лог
        TgAccount.objects.filter(pk=pk).update(photo_at=now)
        return "error"
    if not data.startswith(b"\xff\xd8"):  # Telegram профил расми — JPEG; бошқа нарса сақланмайди
        TgAccount.objects.filter(pk=pk).update(photo_at=now)
        return "error"
    rel = f"{PHOTO_DIR}/{int(acc.tg_id)}.jpg"
    path = Path(settings.MEDIA_ROOT) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    TgAccount.objects.filter(pk=pk).update(photo=rel, photo_uid=(size.get("file_unique_id") or "")[:64], photo_at=now)
    return "new"


def refresh_all(*, stale_only=True) -> None:
    """Панелдаги «Расмларни янгилаш»: эскирганлари (ёки ҳаммаси) — орқа фонда, бирин-кетин."""
    qs = TgAccount.objects.filter(blocked=False)
    if stale_only:
        from django.db.models import Q
        qs = qs.filter(Q(photo_at__isnull=True) | Q(photo_at__lt=timezone.now() - PHOTO_EVERY))
    pks = list(qs.values_list("pk", flat=True)[:500])

    def run():
        for pk in pks:
            fetch_photo(pk)
    _bg(run)


# ===================== телефон =====================
def norm_phone(s: str) -> str:
    d = re.sub(r"\D", "", s or "")
    return f"+{d}" if 7 <= len(d) <= 15 else ""


def ask_phone(acc: TgAccount, *, force=False) -> bool:
    """Ботда рақам сўрайди (бир марта; ``force`` — /phone буйруғи)."""
    if acc.phone and not force:
        return False
    if acc.phone_asked and not force:
        return False
    TgAccount.objects.filter(pk=acc.pk).update(phone_asked=timezone.now())
    try:
        api.send(acc.tg_id, ASK, api.contact_keyboard(SHARE))
    except api.ApiError as e:
        if e.code == 403:
            TgAccount.objects.filter(pk=acc.pk).update(blocked=True)
        log.warning("tgbot: рақам сўралмади: %s", e)  # i18n: ok — лог
        return False
    return True


def save_contact(frm: dict, contact: dict) -> str:
    """Ботга контакт келди: "ok", "other" (бошқа одамнинг рақами), "bad" ёки "nolink" (ҳисоб боғланмаган)."""
    if not contact or contact.get("user_id") != frm.get("id"):
        return "other"
    phone = norm_phone(contact.get("phone_number"))
    if not phone:
        return "bad"
    n = TgAccount.objects.filter(tg_id=frm.get("id")).update(phone=phone, phone_at=timezone.now())
    return "ok" if n else "nolink"


def drop_phone(tg_id) -> bool:
    return bool(TgAccount.objects.filter(tg_id=tg_id).exclude(phone="").update(phone="", phone_at=None))


def after_link(tg_id) -> None:
    """Ҳисоб очилди, боғланди ёки Telegram орқали кирди: расм (эскирган бўлса) ва рақам (бир марта) — орқа фонда."""
    if not api.enabled():
        return

    def run():
        acc = TgAccount.objects.filter(tg_id=tg_id).first()
        if acc is None:
            return
        if acc.photo_at is None or acc.photo_at < timezone.now() - PHOTO_EVERY:
            fetch_photo(acc.pk)
        ask_phone(acc)
    _bg(run)
