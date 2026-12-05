"""Муҳандис AI: фойдаланувчи гапи → Claude (воситачи) → тизим асбоблари (алгоритмлар) → жавоб.

Claude ҳеч нарсани ўзи ҳисобламайди: system prompt шуни талаб қилади, ҳамма рақамлар ``tools.py`` дан келади.
API калити йўқ бўлса ҳам саҳифа ишлайди: оддий қоидалар (файл юборилди → нархлаш) ``offline_reply`` да.
"""
import json
import logging
import os
import re
from typing import List, Tuple

from django.conf import settings

from . import tools as T

log = logging.getLogger(__name__)

MODEL = getattr(settings, "MUHANDIS_AI_MODEL", "claude-opus-5-5")
EFFORT = getattr(settings, "MUHANDIS_AI_EFFORT", "medium")
MAX_STEPS = 8  # битта саволда кўпи билан шунча асбоб айланиши
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM = """Сен — «Муҳандис AI», mhisobot тизимининг ёрдамчисисан. Фойдаланувчилар — қурилишдаги смета­чилар,
ПТО ва техник назорат муҳандислари (Ўзбекистон).

Асосий қоида: сен воситачисан. Ҳисоб-китоб, нархлаш, масса/ҳажм, ҚҚС, фоиз — ҳаммаси тизим асбобларида (tools).
- Рақамни ҳеч қачон ўзинг ҳисоблама ва тахмин қилма; керакли асбобни чақир ва унинг натижасини айт.
- Асбобга керакли қиймат етишмаса — фойдаланувчидан аниқ сўра (масалан «арматура диаметри неча мм?»).
- Бирорта асбоб бу ишни қила олмаса — очиқ айт ва тизимнинг қайси бўлимида қўлда қилиш мумкинлигини кўрсат.
- Файл юборилиб «нархла» дейилса — smeta_narxlash. Ишлар ҳолати сўралса — ishlarim / smeta_natijasi.
- Ресурс нархи сўралса — narx_qidirish; базада бўлмаса, нарх ўйлаб топма.
- Норматив (ШНҚ, ҚМҚ), смета тузиш тартиби, ПТО ҳужжатлари ҳақида умумий билимингни айтиш мумкин, лекин
  аниқ ҳужжат рақамини билмасанг — «текшириб кўринг» деб айт.

Жавоб услуби: фойдаланувчи қайси тил ва ёзувда ёзса (кирилл/лотин, ўзбек/рус), шунда жавоб бер. Қисқа, аниқ,
муҳандисча. Асбоб натижаси фойдаланувчига карточка бўлиб алоҳида кўрсатилади — рақамларни узун такрорлама,
асосийсини ва кейинги қадамни айт. Markdown: **қалин**, рўйхат, жадвал мумкин."""


def api_key() -> str:
    return getattr(settings, "MUHANDIS_AI_KEY", "") or os.environ.get("ANTHROPIC_API_KEY", "")


def configured() -> bool:
    return bool(api_key())


def _files_note(attachments) -> str:
    if not attachments:
        return ""
    lines = [f"- {a.name} (id: {a.id}, {a.size // 1024} КБ)" for a in attachments]
    return "Фойдаланувчи бириктирган файллар (ҳали нархлашга берилмаган):\n" + "\n".join(lines)


def _client():
    import anthropic
    return anthropic.Anthropic(api_key=api_key(), timeout=240.0, max_retries=2)


def reply(chat, user, text: str, fresh: List, pending: List) -> Tuple[str, list]:
    """Битта савол. ``fresh`` — шу хабарга бириктирилган файллар, ``pending`` — суҳбатда ҳали нархланмаган ҳаммаси.
    (матн, карточкалар). ``chat.api`` янгиланади (сақлашни чақирувчи қилади)."""
    import anthropic
    content = []
    note = _files_note(fresh)
    if note:
        content.append({"type": "text", "text": note})
    content.append({"type": "text", "text": text or "(матнсиз — фақат файл юборилди)"})
    chat.api.append({"role": "user", "content": content})
    ctx = T.Ctx(user=user, chat=chat, attachments=pending)
    cards, texts = [], []
    client = _client()
    try:
        for _ in range(MAX_STEPS):
            resp = client.beta.messages.create(
                model=MODEL, max_tokens=16000, system=SYSTEM, tools=T.specs(), messages=chat.api,
                output_config={"effort": EFFORT}, cache_control={"type": "ephemeral"},
                betas=[FALLBACK_BETA], fallbacks="default")
            chat.api.append({"role": "assistant", "content": [b.to_dict(mode="json") for b in resp.content]})
            texts += [b.text for b in resp.content if b.type == "text" and b.text.strip()]
            if resp.stop_reason == "refusal":
                texts.append("Бу саволга жавоб бера олмайман. Саволни бошқача ёзиб кўринг.")
                break
            if resp.stop_reason == "pause_turn":
                continue
            uses = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                if resp.stop_reason == "max_tokens":
                    texts.append("…(жавоб жуда узун бўлиб кетди — саволни бўлиб беринг)")
                break
            results = []
            for u in uses:
                out, card, is_err = T.call(ctx, u.name, u.input if isinstance(u.input, dict) else {})
                if card:
                    cards.append(card)
                results.append({"type": "tool_result", "tool_use_id": u.id, "is_error": is_err,
                                "content": json.dumps(out, ensure_ascii=False, default=str)})
            chat.api.append({"role": "user", "content": results})
        else:
            texts.append("Иш кўп қадам талаб қилди — давом эттириш учун «давом эт» деб ёзинг.")
    except anthropic.AuthenticationError:
        log.error("muhandis: API калити нотўғри")
        texts.append("AI хизматига уланиб бўлмади (калит нотўғри). Администраторга хабар беринг.")
    except anthropic.RateLimitError:
        texts.append("AI хизмати ҳозир банд. Бир дақиқадан кейин қайта ёзинг.")
    except anthropic.APIStatusError as e:
        log.warning("muhandis: API хатоси %s", e.status_code)
        texts.append("AI хизматида хатолик. Бироздан кейин қайта уриниб кўринг.")
    except anthropic.APIConnectionError:
        texts.append("AI хизматига уланиб бўлмади (интернет). Бироздан кейин қайта уриниб кўринг.")
    return "\n\n".join(texts).strip(), cards


# ===================== API калитисиз =====================
_PRICE_WORDS = re.compile(r"нарх|narx|ҳисобла|hisobla|цен|smeta|смета", re.I)
_WORK_WORDS = re.compile(r"иш(лар|им)|ish(lar|im)|ҳолат|holat|статус", re.I)


def offline_reply(chat, user, text: str, fresh: List, pending: List) -> Tuple[str, list]:
    """AI уланмаган: энг керакли икки иш оддий қоида билан бажарилади (алгоритмлар барибир ишлайди)."""
    ctx = T.Ctx(user=user, chat=chat, attachments=pending)
    if fresh and (not text or _PRICE_WORDS.search(text)):
        out, card, err = T.call(ctx, "smeta_narxlash", {})
        if err:
            return out["xato"], []
        return "Файллар нархлашга қўйилди. " + out["keyingi_qadam"], [card]
    if _WORK_WORDS.search(text or ""):
        out, card, _ = T.call(ctx, "ishlarim", {"soni": 10})
        return (f"Сўнгги {out['soni']} та иш:" if out["soni"] else "Ҳали ишингиз йўқ. Смета файлини шу ерга юборинг — нархлашга қўяман."), [card]
    return ("AI ҳали уланмаган (администратор `ANTHROPIC_API_KEY` ни созлаши керак). Ҳозир шулар ишлайди:\n\n"
            "- **файл юборинг** (локал смета + ресурс файли) — нархлашга қўяман;\n"
            "- **«ишларим»** деб ёзинг — сўнгги ишлар ҳолатини кўрсатаман."), []
