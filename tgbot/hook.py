"""Ботга келган янгиланишлар (webhook): ``/start``, ``/start l<токен>``, тасдиқ тугмалари, ``/stop`` ва ``/on``,
ботни блоклаш / қайта очиш. Хато бўлса ҳам Telegram'га 200 қайтади — бир хабар такрор-такрор юборилмасин."""
import json
import logging

from . import api, services as S
from .models import TgAccount, TgLogin

log = logging.getLogger(__name__)

HELLO = ("Салом! Бу — mhisobot.uz боти.\n\n"  # i18n: ok — бот матни
         "• Сайтга кириш: сайтда «Telegram орқали кириш»ни босинг.\n"  # i18n: ok
         "• Хабарлар: смета нархланса, ёрдам хизмати жавоб берса — шу ерга келади.\n\n"  # i18n: ok
         "/stop — хабарларни ўчириш, /on — қайта ёқиш.")  # i18n: ok
NOT_LINKED = "Бу Telegram ҳали mhisobot ҳисобига боғланмаган. Сайтда «Telegram орқали кириш»ни босинг."  # i18n: ok


def handle(body: bytes) -> None:
    try:
        upd = json.loads(body.decode() or "{}")
    except ValueError:
        return
    try:
        if "callback_query" in upd:
            _callback(upd["callback_query"])
        elif "message" in upd:
            _message(upd["message"])
        elif "my_chat_member" in upd:
            _member(upd["my_chat_member"])
    except Exception:  # noqa: BLE001
        log.exception("tgbot: янгиланиш")  # i18n: ok — лог


def _reply(chat_id, text, markup=None):
    try:
        api.send(chat_id, text, markup)
    except api.ApiError as e:
        log.warning("tgbot: жавоб кетмади: %s", e)  # i18n: ok — лог


def _message(m: dict) -> None:
    chat, frm = m.get("chat") or {}, m.get("from") or {}
    if chat.get("type") != "private" or not frm.get("id"):
        return  # гуруҳларда жим (1-босқич)
    text = (m.get("text") or "").strip()
    cmd, _sp, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    TgAccount.objects.filter(tg_id=frm["id"], blocked=True).update(blocked=False)  # ёзди — демак блокламаган
    if cmd == "/start" and arg.startswith("l") and len(arg) > 8:
        tl = TgLogin.objects.filter(token=arg[1:]).first()
        state = S.ask(tl, frm, chat["id"]) if tl else "expired"
        if state == "expired":
            _reply(chat["id"], "Бу ҳавола эскирган ёки ишлатилган. Сайтда «Telegram орқали кириш»ни қайта босинг.")  # i18n: ok
        elif state == "other":
            _reply(chat["id"], "Бу ҳавола бошқа Telegram ҳисоби учун очилган.")  # i18n: ok
        return
    acc = TgAccount.objects.filter(tg_id=frm["id"]).select_related("user").first()
    if cmd == "/stop":
        if acc:
            TgAccount.objects.filter(pk=acc.pk).update(notify=False)
        _reply(chat["id"], "Хабарлар ўчирилди. Қайта ёқиш: /on" if acc else NOT_LINKED)  # i18n: ok
    elif cmd == "/on":
        if acc:
            TgAccount.objects.filter(pk=acc.pk).update(notify=True)
        _reply(chat["id"], "Хабарлар ёқилди." if acc else NOT_LINKED)  # i18n: ok
    else:
        tail = f"\n\nҲисобингиз: {acc.user.get_full_name() or acc.label}" if acc else ""  # i18n: ok
        _reply(chat["id"], HELLO + tail, api.buttons([("mhisobot.uz", {"url": S.site_url() + "/"})]))


def _callback(q: dict) -> None:
    data, frm = q.get("data") or "", q.get("from") or {}
    act, _sp, pk = data.partition(":")
    result = S.answer(int(pk), act == "ok", frm) if act in ("ok", "no") and pk.isdigit() else "bad"
    note = {"ok": "Тасдиқланди — браузерга қайтинг", "no": "Бекор қилинди",  # i18n: ok
            "expired": "Сўров эскирган — сайтда қайта босинг", "bad": "Бу сўров сизники эмас"}[result]  # i18n: ok
    try:
        api.call("answerCallbackQuery", callback_query_id=q.get("id"), text=note)
        msg = q.get("message") or {}
        if msg.get("message_id") and result in ("ok", "no", "expired"):
            done = {"ok": "✅ Тасдиқланди. Браузерга қайтинг — саҳифа ўзи киради.",  # i18n: ok
                    "no": "✖ Бекор қилинди. Сўрамаган бўлсангиз — ҳеч ким кирмади.",  # i18n: ok
                    "expired": "Сўров эскирган. Сайтда «Telegram орқали кириш»ни қайта босинг."}[result]  # i18n: ok
            api.call("editMessageText", chat_id=(msg.get("chat") or {}).get("id"), message_id=msg["message_id"], text=done)
    except api.ApiError as e:
        log.warning("tgbot: тугма жавоби: %s", e)  # i18n: ok — лог


def _member(u: dict) -> None:
    frm, new = u.get("from") or {}, (u.get("new_chat_member") or {}).get("status")
    if (u.get("chat") or {}).get("type") != "private" or not frm.get("id"):
        return
    if new in ("kicked", "left"):
        TgAccount.objects.filter(tg_id=frm["id"]).update(blocked=True)
    elif new == "member":
        TgAccount.objects.filter(tg_id=frm["id"]).update(blocked=False)
