"""Ботга келган янгиланишлар (webhook): ``/start``, ``/start l<токен>``, тасдиқ тугмалари, ``/stop`` ва ``/on``,
ботни блоклаш / қайта очиш. Хато бўлса ҳам Telegram'га 200 қайтади — бир хабар такрор-такрор юборилмасин."""
import json
import logging

from django.conf import settings

from . import api, profile as P, services as S, smeta
from .models import TgAccount, TgLogin

log = logging.getLogger(__name__)

HELLO = ("Салом! Бу — mhisobot.uz боти.\n\n"  # i18n: ok — бот матни
         "• Қидирув: иш номи, шифр ёки материал ёзинг — «бетон тайёрлаш», «Е0601-001-01», «цемент». "  # i18n: ok
         "Расценка таркиби ва завод нархлари келади.\n"  # i18n: ok
         "• Исталган чатда: @{bot} ва сўз — натижани ўша чатга юборасиз.\n"  # i18n: ok
         "• Сайтга кириш: сайтда «Telegram орқали кириш»ни босинг.\n"  # i18n: ok
         "• Хабарлар: смета нархланса, ёрдам хизмати жавоб берса — шу ерга келади.\n\n"  # i18n: ok
         "/stop — хабарларни ўчириш, /on — қайта ёқиш.\n"  # i18n: ok
         "/phone — рақамни улашиш, /delphone — рақамни ўчириш.")  # i18n: ok
NOT_LINKED = "Бу Telegram ҳали mhisobot ҳисобига боғланмаган. Сайтда «Telegram орқали кириш»ни босинг."  # i18n: ok


def handle(body: bytes) -> None:
    try:
        upd = json.loads(body.decode() or "{}")
    except ValueError:
        return
    try:
        for k in ("message", "callback_query", "inline_query"):  # ким ва қачон — панелдаги «охирги фаоллик»
            if k in upd and ((upd[k].get("chat") or {}).get("type", "private") == "private"):
                P.touch(upd[k].get("from") or {})
                break
    except Exception:  # noqa: BLE001
        log.exception("tgbot: фаоллик")  # i18n: ok — лог
    try:
        if "callback_query" in upd:
            _callback(upd["callback_query"])
        elif "message" in upd:
            _message(upd["message"])
        elif "inline_query" in upd:
            _inline(upd["inline_query"])
        elif "my_chat_member" in upd:
            _member(upd["my_chat_member"])
    except Exception:  # noqa: BLE001
        log.exception("tgbot: янгиланиш")  # i18n: ok — лог


def _reply(chat_id, text, markup=None, html=False):
    try:
        api.send(chat_id, text, markup, html=html)
    except api.ApiError as e:
        if html and e.code == 400:  # белгилашни Telegram қабул қилмади — оддий матн бўлиб кетсин
            import re
            from html import unescape
            plain = unescape(re.sub(r"<[^>]+>", "", text))
            try:
                api.send(chat_id, plain, markup)
                return
            except api.ApiError as e2:
                e = e2
        log.warning("tgbot: жавоб кетмади: %s", e)  # i18n: ok — лог


def _message(m: dict) -> None:
    chat, frm = m.get("chat") or {}, m.get("from") or {}
    if chat.get("type") != "private" or not frm.get("id"):
        return  # гуруҳларда жим (1-босқич)
    text = (m.get("text") or "").strip()
    cmd, _sp, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    TgAccount.objects.filter(tg_id=frm["id"], blocked=True).update(blocked=False)  # ёзди — демак блокламаган
    if m.get("contact"):
        _contact(chat["id"], frm, m["contact"])
        return
    if m.get("document") and smeta.enabled():
        err = smeta.take(frm["id"], chat["id"], m["document"])
        if err:
            _reply(chat["id"], NOT_LINKED if err == "nolink" else err,
                   api.buttons([("Сайтга кириш", {"url": S.site_url() + "/"})]) if err == "nolink" else None)  # i18n: ok
        return
    if cmd == "/start" and arg.startswith("l") and len(arg) > 8:
        tl = TgLogin.objects.filter(token=arg[1:]).first()
        state = S.ask(tl, frm, chat["id"]) if tl else "expired"
        if state == "expired":
            _reply(chat["id"], "Бу ҳавола эскирган ёки ишлатилган. Сайтда «Telegram орқали кириш»ни қайта босинг.")  # i18n: ok
        elif state == "other":
            _reply(chat["id"], "Бу ҳавола бошқа Telegram ҳисоби учун очилган.")  # i18n: ok
        return
    if cmd == "/start" and arg.startswith("r_"):  # гуруҳда улашилган хабардаги «🤖 Ботда очиш» — шу расценка
        _search(chat["id"], frm["id"], arg[2:])
        return
    acc = TgAccount.objects.filter(tg_id=frm["id"]).select_related("user").first()
    if cmd == "/stop":
        if acc:
            TgAccount.objects.filter(pk=acc.pk).update(notify=False)
        _reply(chat["id"], "Хабарлар ўчирилди. Қайта ёқиш: /on" if acc else NOT_LINKED)  # i18n: ok
    elif cmd == "/phone":
        if acc:
            P.ask_phone(acc, force=True)
        else:
            _reply(chat["id"], NOT_LINKED)
    elif cmd == "/delphone":
        _reply(chat["id"], ("Рақамингиз ўчирилди." if P.drop_phone(frm["id"]) else "Сақланган рақам йўқ.")  # i18n: ok
               if acc else NOT_LINKED, api.REMOVE_KEYBOARD)
    elif cmd == "/on":
        if acc:
            TgAccount.objects.filter(pk=acc.pk).update(notify=True)
        _reply(chat["id"], "Хабарлар ёқилди." if acc else NOT_LINKED)  # i18n: ok
    elif text and not text.startswith("/"):
        _search(chat["id"], frm["id"], text)
    else:
        tail = f"\n\nҲисобингиз: {acc.user.get_full_name() or acc.label}" if acc else ""  # i18n: ok
        head = "📄 Сметани нархлаш: Excel файлни шу ерга ташланг — нархланганини қайтараман.\n\n" if smeta.enabled() else ""  # i18n: ok
        _reply(chat["id"], head + HELLO.format(bot=settings.TELEGRAM_BOT_NAME) + tail, api.buttons([("mhisobot.uz", {"url": S.site_url() + "/"})]))


def _contact(chat_id, frm, contact):
    """Пастдаги «📱 Рақамни улашиш» тугмаси — одамнинг ўз рақами. Бошқанинг контакти сақланмайди."""
    state = P.save_contact(frm, contact)
    text = {"ok": "✅ Рақам сақланди. Ўчириш: /delphone",  # i18n: ok
            "other": "Фақат ўзингизнинг рақамингизни улашинг — пастдаги «📱 Рақамни улашиш» тугмаси билан.",  # i18n: ok
            "bad": "Рақам ўқилмади. Қайта уриниб кўринг: /phone",  # i18n: ok
            "nolink": NOT_LINKED}[state]
    _reply(chat_id, text, api.REMOVE_KEYBOARD)


BUSY = "Жуда кўп сўров. 10 дақиқадан кейин қайта ёзинг."  # i18n: ok


def _search(chat_id, tg_id, text):
    from . import search as Q
    user = Q.user_of(tg_id)
    if Q.limited(tg_id, user):
        _reply(chat_id, BUSY)
        return
    q = Q.clean(text)
    if len(q) < 2:
        _reply(chat_id, "Камида 2 ҳарф ёзинг: иш номи, шифр ёки материал.")  # i18n: ok
        return
    body, markup = Q.answer_text(user, q)
    _reply(chat_id, body, markup, html=True)


def _rate(q: dict) -> None:
    """«Е0601-001-01» тугмаси — таркиби янги хабарда."""
    from . import search as Q
    frm, shifr = q.get("from") or {}, (q.get("data") or "")[2:]
    user = Q.user_of(frm.get("id"))
    chat_id = ((q.get("message") or {}).get("chat") or {}).get("id") or frm.get("id")
    rate = Q.find_rate(user, shifr) if not Q.limited(frm.get("id"), user) else None
    try:
        api.call("answerCallbackQuery", callback_query_id=q.get("id"), text="" if rate else BUSY)
    except api.ApiError as e:
        log.warning("tgbot: тугма жавоби: %s", e)  # i18n: ok — лог
    if rate is not None:
        _reply(chat_id, Q.rate_text(user, rate), Q.rate_buttons(rate), html=True)


def _inline(iq: dict) -> None:
    from . import search as Q
    frm = iq.get("from") or {}
    q = Q.clean(iq.get("query"))
    user = Q.user_of(frm.get("id"))
    if len(q) < 2:
        results = []
    elif Q.limited(frm.get("id"), user):
        results = []
    else:
        results = Q.inline_results(user, q)
    try:
        api.call("answerInlineQuery", inline_query_id=iq.get("id"), results=results, cache_time=300, is_personal=True)
    except api.ApiError as e:
        log.warning("tgbot: inline: %s", e)  # i18n: ok — лог


def _callback(q: dict) -> None:
    data, frm = q.get("data") or "", q.get("from") or {}
    if data.startswith("r:"):
        _rate(q)
        return
    if data[:2] in ("s:", "c:", "x:", "y:"):
        note = smeta.press(data, frm.get("id"))
        try:
            api.call("answerCallbackQuery", callback_query_id=q.get("id"), text=note)
        except api.ApiError as e:
            log.warning("tgbot: тугма жавоби: %s", e)  # i18n: ok — лог
        return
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
