# i18n: ok-file — бот матнлари
"""Ботда смета нархлаш (панел калити ``tg_smeta``): Excel ташланади → «Нархлаш» → натижа → «Excel олиш».

Сайтдаги «Автоматик» йўл билан бир хил: ``create_batch`` → ҳамма жуфтлик аниқ бўлсагина ўзи нархланади (picker.js
``certain`` қоидаси); шубҳа бўлса тахмин қилинмайди — листларни танлаш учун сайтга ҳавола берилади. Чекловлар
(соатига юклаш, диск, очилмаган ишлар) ва тўлов (``billing.gate`` калитлари) ҳам сайтдагидек.

Файл юклаш, ўқиш ва Excel юбориш webhook сўровида эмас, фонда (``run_worker`` ёки оқим): Telegram тез жавоб
кутади, кечикса хабарни қайта юборади — тугмалар шунинг учун ҳолатни шартли UPDATE билан алмаштиради."""
import datetime as dt
import logging
import os
import threading
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from . import api
from .models import TgAccount, TgSmeta

log = logging.getLogger(__name__)

EXT = (".xls", ".xlsx", ".xlsm")
MAX_GET = 20 * 1024 * 1024   # Bot API: бот шундан каттасини юклаб ололмайди
MAX_SEND = 50 * 1024 * 1024  # Bot API: бот шундан каттасини юбора олмайди
MAX_FILES = 5
COLLECT_FOR = dt.timedelta(minutes=30)
STALE = dt.timedelta(minutes=15)
MAX_TRIES = 2
St = TgSmeta.Status


def enabled() -> bool:
    from panel import conf
    return bool(conf.get("tg_smeta"))


def _user(tg_id):
    acc = TgAccount.objects.select_related("user").filter(tg_id=tg_id).first()
    return acc.user if acc and acc.user.is_active else None


def _say(s: TgSmeta, text: str, *rows, edit=False):
    markup = api.buttons(*rows) if rows else None
    try:
        if edit and s.msg_id:
            api.call("editMessageText", chat_id=s.chat_id, message_id=s.msg_id, text=text, reply_markup=markup)
            return
        m = api.send(s.chat_id, text, markup)
        if edit:
            TgSmeta.objects.filter(pk=s.pk).update(msg_id=m.get("message_id"))
    except api.ApiError as e:
        log.warning("tgbot: смета хабари кетмади: %s", e)


def _link(path: str) -> dict:
    from .services import site_url
    return {"url": site_url() + path}


# ===================== файл қабул қилиш =====================
def take(tg_id: int, chat_id: int, doc: dict) -> str:
    """Чатга файл ташланди. Қайтади: фойдаланувчига айтиладиган хато ёки бўш (ўзи жавоб берган)."""
    user = _user(tg_id)
    if user is None:
        return "nolink"
    name = Path(str(doc.get("file_name") or "")).name[:200]
    if Path(name).suffix.lower() not in EXT:
        return "Фақат Excel файл (.xls, .xlsx, .xlsm) юборинг. Папка ёки архив бўлса — сайтда юкланг."
    if int(doc.get("file_size") or 0) > MAX_GET:
        return "Файл 20 МБ дан катта — Telegram ботга бермайди. Сайтда юкланг: " + _link("/")["url"]
    item = {"id": doc.get("file_id"), "uid": doc.get("file_unique_id"), "name": name, "size": doc.get("file_size") or 0}
    with transaction.atomic():
        TgAccount.objects.select_for_update().get(tg_id=tg_id)  # бирга ташланган файллар бир вақтда келади
        s = TgSmeta.objects.filter(user=user, status=St.COLLECT, created__gt=timezone.now() - COLLECT_FOR).last()
        if s is None:
            s = TgSmeta.objects.create(user=user, chat_id=chat_id)
        if all(f["uid"] != item["uid"] for f in s.files):  # Telegram бир хабарни қайта юбориши мумкин
            if len(s.files) >= MAX_FILES:
                return f"Бир сметага кўпи билан {MAX_FILES} та файл. Кўпроғи — сайтда."
            s.files.append(item)
            s.save(update_fields=["files"])
    names = "\n".join(f"• {f['name']}" for f in s.files)
    _say(s, f"📄 Қабул қилинди:\n{names}\n\nНархлар (RES) алоҳида файлда бўлса — уни ҳам ташланг, кейин «Нархлаш»ни босинг.",
         [("▶️ Нархлаш", {"callback_data": f"s:{s.pk}"}), ("✖ Бекор", {"callback_data": f"c:{s.pk}"})], edit=True)
    return ""


# ===================== тугмалар =====================
def press(data: str, tg_id: int) -> str:
    """``s`` нархлаш, ``c`` бекор, ``x`` Excel олиш, ``y`` тўловни тасдиқлаш. Қайтади: тугма устидаги қисқа ёзув."""
    act, *rest = data.split(":")
    user = _user(tg_id)
    s = TgSmeta.objects.select_related("batch").filter(pk=int(rest[0]), user=user).first() \
        if user and rest and rest[0].isdigit() else None
    if s is None:
        return "Топилмади"
    mine = TgSmeta.objects.filter(pk=s.pk)
    if act == "c":
        if mine.filter(status=St.COLLECT).update(status=St.FAILED):
            _say(s, "Бекор қилинди. Янги файл ташлашингиз мумкин.", edit=True)
        return ""
    if act == "s":
        if not enabled():
            return "Ботда нархлаш ҳозир ёпиқ"
        if mine.filter(status=St.COLLECT).update(status=St.QUEUED, tries=0, worker="", heartbeat=None):
            _say(s, "⏳ Файл ўқиляпти ва нархланяпти. Тайёр бўлгач шу ерга ёзаман.", edit=True)
            start(s.pk)
        return ""
    if s.batch is None or s.status not in (St.DONE, St.SENDING):
        return "Натижа ҳали тайёр эмас"
    return _excel(s, user, [int(x) for x in rest[1:] if x.isdigit()] if act == "y" else None)


def _excel(s: TgSmeta, user, agreed) -> str:
    """Excel сўралди: очиқ бўлса — юборилади, бўлмаса нимадан қанча кетиши айтилиб, тасдиқ сўралади.
    ``agreed`` — фойдаланувчи тасдиқлаган [сўм, дона]; шу орада ўзгарган бўлса — қайта сўралади."""
    from billing import gate
    from billing import services as bs
    items = gate.items_for(s.batch)
    if not items:
        return "Нархланган смета йўқ"
    q = bs.quote_items(user, items)
    if q.free or (not q.paid and agreed == [q.amount, q.docs]):
        try:
            bs.charge_items(user, items)
        except bs.BillingError:
            q = bs.quote_items(user, items)
        else:
            q.paid = True
    if not q.paid:
        if not q.ok:
            _say(s, f"Балансда {bs._fmt(q.amount - q.balance)} сўм етмайди.\nКерак {bs._fmt(q.amount)} сўм, "
                    f"балансда {bs._fmt(q.balance)} сўм.\nНатижа сақланган: тўлдириб, «Excel олиш»ни қайта босинг.",
                 [("💳 Тўлдириш", _link(reverse("billing:profile")))], [("📥 Excel олиш", {"callback_data": f"x:{s.pk}"})])
            return ""
        parts = [t for ok, t in ((q.docs, f"пакетдан {q.docs} дона"), (q.quota_rows, f"тарифдан {bs._fmt(q.quota_rows)} қатор"),
                                 (q.amount, f"балансдан {bs._fmt(q.amount)} сўм")) if ok]
        _say(s, f"Excel олиш учун ечилади: {', '.join(parts) or 'ҳеч нарса'}.\nБир марта — кейин қайта олиш бепул.",
             [("✅ Тасдиқлаш", {"callback_data": f"y:{s.pk}:{q.amount}:{q.docs}"})])
        return ""
    if TgSmeta.objects.filter(pk=s.pk, status=St.DONE).update(status=St.SENDING, tries=0, worker="", heartbeat=None):
        start(s.pk)
        return "Excel тайёрланяпти"
    return "Юбориляпти, бироз кутинг"


# ===================== фондаги иш =====================
def _queue():
    return TgSmeta.objects.filter(status__in=(St.QUEUED, St.SENDING))


def _claim(pk, worker: str) -> bool:
    free = Q(worker="") | Q(heartbeat__isnull=True) | Q(heartbeat__lt=timezone.now() - STALE)
    return bool(_queue().filter(free, pk=pk).update(worker=worker, heartbeat=timezone.now(), tries=F("tries") + 1))


def claim_next(worker: str):
    for pk in _queue().order_by("id").values_list("pk", flat=True)[:10]:
        if _claim(pk, worker):
            return pk
    return None


def start(pk):
    from jobs.pricing import worker_mode
    if getattr(settings, "TELEGRAM_SYNC", False):  # тестлар
        run_now(pk)
    elif not worker_mode():
        threading.Thread(target=_thread, args=(pk,), daemon=True, name=f"tg-smeta-{pk}").start()


def _thread(pk):
    from django.db import close_old_connections
    try:
        run_now(pk)
    finally:
        close_old_connections()


def run_now(pk):
    me = f"thread:{os.getpid()}:{threading.get_ident()}"
    if _claim(pk, me):
        run(pk, me)


def run(pk, worker: str):
    from jobs.services import UploadError
    s = _queue().select_related("user", "batch").filter(pk=pk, worker=worker).first()
    if s is None:
        return
    sending = s.status == St.SENDING
    try:
        if s.tries > MAX_TRIES:  # ишчи шу файлда икки марта йиқилган
            raise UploadError("файлни ишлаб бўлмади")
        (_send if sending else _price)(s)
    except Exception as e:  # noqa: BLE001 — сабаби фойдаланувчига, ишчи тўхтамайди
        if not isinstance(e, UploadError):
            log.exception("tgbot: смета %s", pk)
        text = str(e) if isinstance(e, UploadError) else "кутилмаган хато"
        TgSmeta.objects.filter(pk=pk).update(status=St.DONE if sending else St.FAILED, worker="", error=text[:300])
        where = reverse("batch", args=[s.batch_id]) if s.batch_id else "/"
        _say(s, f"❌ {'Excel юборилмади' if sending else 'Нархлаб бўлмади'}: {text}", [("Сайтда очиш", _link(where))])


def _fetch(f: dict) -> bytes:
    from jobs.services import UploadError
    try:
        path = api.call("getFile", file_id=f["id"]).get("file_path") or ""
        return api.download(path, limit=MAX_GET, timeout=60)
    except api.ApiError as e:
        log.warning("tgbot: файл олинмади: %s", e)
        raise UploadError(f"«{f['name']}» Telegram'дан олинмади — қайта юборинг") from None


def decisions_for(batch):
    """Саволсиз нархласа бўладими: ``(танлов, "")`` ёки ``(None, сабаби)`` — picker.js ``summary`` / ``certain`` каби."""
    from jobs.views import _picker_ctx
    ctx = _picker_ctx(batch)
    pairs = ctx["pk_pairs"]
    if not pairs:
        return None, "Файлда локал смета топилмади."
    if not all(p["include"] and p["res"] for p in pairs):
        return None, "Нархлар (RES) листи топилмади ёки ҳамма сметага тўғри келмади."
    unsure = ctx["pk_unclear"] or ctx["pk_unmarked"] or (ctx["pk_idle"] and not ctx["pk_idle_res"])
    for p in pairs:
        if p["res"] == ctx["base_res"]:
            continue
        o = next((o for o in p["options"] if o["key"] == p["res"]), None)
        if not o or o["struct"] or o["key"] in ctx["pk_unpriced"] or (o["overlap"] or 0) < 0.7:
            unsure = True
    if unsure:
        return None, "Қайси лист қайси сметага тегишлилиги аниқ эмас."
    return {p["n"]: {"include": True, "res": p["res"], "label": p["label"]} for p in pairs}, ""


def _price(s: TgSmeta):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from billing import lock
    from jobs import pricing
    from jobs.services import UploadError, check_quota, create_batch
    from panel.audit import log as audit
    from panel.models import Event
    if s.batch is None:
        check_quota(s.user)
        blocked = lock.upload_block(s.user)
        if blocked:
            raise UploadError(blocked)
        s.batch = create_batch(s.user, [SimpleUploadedFile(f["name"], _fetch(f)) for f in s.files], auto=True)
        s.save(update_fields=["batch"])
        audit(None, Event.Kind.UPLOAD, actor=s.user, work=s.batch, work_kind="object", detail=f"бот: {s.batch.name}")
    decisions, why = decisions_for(s.batch)
    if decisions is None:
        TgSmeta.objects.filter(pk=s.pk).update(status=St.FAILED, worker="", error=why)
        _say(s, f"🟡 {why}\nНотўғри нарх қўймаслик учун тўхтадим. Файлингиз сайтда турибди: листларни кўрсатиб, «Бошлаш»ни босинг.",
             [("Сайтда давом этиш", _link(reverse("batch", args=[s.batch_id])))])
        return
    TgSmeta.objects.filter(pk=s.pk).update(status=St.PRICING, worker="")  # натижа — ``finished`` да
    if pricing.queue(s.batch, decisions):
        pricing.start(s.batch_id)


def finished(batch, error: str = "") -> bool:
    """``jobs.pricing.run`` тугади. Ботдан келган иш бўлса — натижани шу ерда айтади (``True``: умумий хабар керак эмас)."""
    s = TgSmeta.objects.select_related("user").filter(batch=batch, status=St.PRICING).first()
    if s is None:
        return False
    TgSmeta.objects.filter(pk=s.pk).update(status=St.FAILED if error else St.DONE, error=error[:300])
    site = ("Сайтда кўриш", _link(reverse("batch", args=[batch.pk])))
    if error:
        _say(s, "❌ Нархлашда хато чиқди. Файлингиз сайтда сақланган.", [site])
        return True
    from billing import gate, lock
    from jobs.templatetags.narx import som
    jobs = list(batch.jobs.filter(status="done").order_by("batch_order"))
    lines = [f"✅ «{batch.name}» нархланди."]
    if len(jobs) > 1:
        lines.append(f"Сметалар: {len(jobs)} та")
    lines.append(f"Қатор: {som(sum(j.rows_done or 0 for j in jobs))}")
    total = sum(j.sum_total for j in jobs if isinstance(j.sum_total, (int, float)))
    if lock.any_locked(s.user, jobs):
        lines.append("Жами сумма Excel'ни олганингизда очилади.")
    elif total:
        lines.append(f"Жами (НДС билан): {som(total)} сўм")
    missing = sum(j.sum_not_priced or 0 for j in jobs)
    if missing:
        lines.append(f"⚠️ {missing} та қаторга нарх топилмади — уларни сайтда қўйишингиз мумкин.")
    if any(j.sum_checks for j in jobs):
        lines.append("⚠️ Текшириладиган жойлари бор — сайтда кўринг.")
    price = gate.label(gate.hint(s.user, batch))
    _say(s, "\n".join(lines), [("📥 Excel олиш" + (f" · {price}" if price else ""), {"callback_data": f"x:{s.pk}"})], [site])
    return True


def _send(s: TgSmeta):
    from billing import gate
    from billing import services as bs
    from jobs.services import UploadError, build_combined
    from web import brand
    items = gate.items_for(s.batch)
    if not items or not (q := bs.quote_items(s.user, items)).paid and not q.free:
        raise UploadError("смета шу орада ўзгарган — «Excel олиш»ни қайта босинг")
    path = Path(build_combined(s.batch))
    if path.stat().st_size > MAX_SEND:
        raise UploadError("файл 50 МБ дан катта, сайтдан юклаб олинг")
    try:
        api.send_file(s.chat_id, path, brand.name(path.name))
    except api.ApiError as e:
        log.warning("tgbot: Excel кетмади: %s", e)
        raise UploadError("Telegram файлни қабул қилмади, бироздан кейин қайта босинг") from None
    TgSmeta.objects.filter(pk=s.pk).update(status=St.DONE, worker="", error="")
