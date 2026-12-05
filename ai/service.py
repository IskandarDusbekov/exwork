"""AI чақиришнинг ягона йўли: ёқилганми → кешда борми → чекловлар → провайдер → журнал → кеш.

Чекловлар (панел → «Созламалар» → «AI»):
* ``ai_on`` — умумий калит (ўчиқ бўлса ҳеч ким чақира олмайди, кешдаги жавоблар ҳам берилмайди);
* ``ai_user_daily`` — бир фойдаланувчига кунига нечта янги сўров (кешдан олингани ҳисобланмайди, админга чексиз);
* ``ai_daily_calls`` — ҳамма учун кунига нечта янги сўров (пулнинг устки чегараси);
* ``ai_anon_daily`` — рўйхатдан ўтмаган меҳмонга (IP бўйича) кунига нечта; 0 — меҳмонга ёпиқ;
* ``ai_anon_calls`` — ҳамма меҳмонлар учун кунига жами нечта (IP алмаштириб суиистеъмолга қарши);
* ``ai_quick`` — тезкор жавоб (``ai.tezkor``, арзон модель) кимга: off / members / all;
* ``ai_visual`` — кўргазмали тушунтириш (``ai.tushuntir``) кимга: off / admin / paid / members.
Нарх (USD, 1 млн токен учун) — ҳар модельга алоҳида: .env ``OPENAI_PRICES=gpt-6-luna:0.10/0.50,gpt-6-sol:2/10``;
рўйхатда йўқ модель — ``OPENAI_PRICE_IN`` / ``OPENAI_PRICE_OUT``; улар ҳам бўлмаса — 0. Жавобдаги модель номи
(«gpt-4o-2024-08-06») рўйхатдаги энг узун мос бошланишга қараб топилади. Нарх ёки модель ўзгарса, эски ёзувларни
``manage.py ai_recost`` қайта ҳисоблайди."""
import hashlib
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from . import provider
from .models import Answer, Call


class Refused(Exception):
    """Фойдаланувчига кўрсатиладиган сабаб (ўчиқ, чеклов тугади, хато)."""


def conf(key):
    from panel import conf as C
    return C.get(key)


def is_on() -> bool:
    return bool(conf("ai_on")) and provider.ready()


def make_key(*parts) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode()).hexdigest()


def _today():
    now = timezone.localtime()
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def guest_id(ip: str) -> str:
    """Меҳмон белгиси — IP'нинг хеши (IP'нинг ўзи сақланмайди)."""
    return hashlib.sha1(f"{settings.SECRET_KEY[:16]}|{ip or '?'}".encode()).hexdigest()[:16]


def _member(user):
    return user if (user is not None and getattr(user, "is_authenticated", False)) else None


def used_today(user=None, guest="") -> int:
    qs = Call.objects.filter(created__gte=_today(), status=Call.Status.OK)
    if _member(user):
        return qs.filter(user=user).count()
    if guest:
        return qs.filter(user=None, guest=guest).count()
    return qs.count()


def limit_for(user) -> int:
    return int(conf("ai_user_daily") if _member(user) else conf("ai_anon_daily"))


def left_today(user, guest="") -> int:
    if _member(user) and user.is_staff:
        return 999
    if not _member(user) and not guest:
        return 0
    return max(limit_for(user) - used_today(user, guest), 0)


# маълум моделлар (OpenAI расмий нархи); .env ``OPENAI_PRICES`` устун туради
KNOWN_PRICES = {"gpt-4o-mini": ("0.15", "0.60"), "gpt-4o": ("2.50", "10.00")}


def prices() -> dict:
    """{модель: (кирувчи, чиқувчи)} — Decimal, 1 млн токен учун. Хато ёзилган жуфтлик ташланади."""
    out = {k: (Decimal(a), Decimal(b)) for k, (a, b) in KNOWN_PRICES.items()}
    for part in str(getattr(settings, "OPENAI_PRICES", "") or "").split(","):
        name, _, pr = part.strip().partition(":")
        a, _, b = pr.partition("/")
        try:
            if name.strip():
                out[name.strip().lower()] = (Decimal(a.strip()), Decimal(b.strip()))
        except ArithmeticError:
            continue
    return out


def price_for(model: str = "") -> tuple:
    """(кирувчи, чиқувчи, топилдими) — модель номининг энг узун мос бошланиши бўйича."""
    m = (model or "").lower()
    table = prices()
    key = max((k for k in table if m == k or m.startswith(k + "-")), key=len, default=None)
    if key:
        return (*table[key], True)
    p_in = Decimal(str(getattr(settings, "OPENAI_PRICE_IN", "0") or "0"))
    p_out = Decimal(str(getattr(settings, "OPENAI_PRICE_OUT", "0") or "0"))
    return p_in, p_out, False


def cost_of(tin: int, tout: int, model: str = "") -> Decimal:
    p_in, p_out, _ok = price_for(model)
    return (p_in * tin + p_out * tout) / Decimal(1_000_000)


def run(task: str, *, user, key: str, query: str, system: str, prompt: str, check=None, guest="", chat="",
        max_tokens=None, model=None) -> dict:
    """Жавоб (dict) ва ``_cached`` белгиси. ``check(data) -> data`` — жавобни текшириб тозалайди (масалан, рўйхатда
    йўқ шифрни ташлаб юборади); бўш қайтарса — кешга ёзилмайди. Меҳмон: ``user`` — None/аноним, ``guest`` — белгиси."""
    member = _member(user)
    who = {"user": member, "guest": "" if member else guest, "query": query[:300], "chat": chat[:16]}
    if not is_on():
        raise Refused("AI ёрдамчи ҳозир ўчиқ.")
    hit = Answer.objects.filter(key=key).first()
    if hit:
        Answer.objects.filter(pk=hit.pk).update(hits=hit.hits + 1)
        c = Call.objects.create(**who, task=task, model=hit.model, status=Call.Status.CACHED)
        return {**hit.data, "_cached": True, "_call": c.pk}
    if left_today(member, who["guest"]) <= 0:
        Call.objects.create(**who, task=task, status=Call.Status.LIMIT, error="фойдаланувчи чеклови",
                            answer={"error": "кунлик чеклов тугади"})
        if member:
            raise Refused("Бугунги AI сўровлари тугади. Эртага яна уриниб кўринг.")
        raise Refused(f"Меҳмон учун бугунги {int(conf('ai_anon_daily'))} та савол тугади. "
                      f"Рўйхатдан ўтсангиз — кунига {int(conf('ai_user_daily'))} та, бепул.")
    if not member and Call.objects.filter(created__gte=_today(), status=Call.Status.OK, user=None).count() \
            >= int(conf("ai_anon_calls")):
        Call.objects.create(**who, task=task, status=Call.Status.LIMIT, error="меҳмонлар кунлик чеклови")
        raise Refused("Меҳмонлар учун бугунги саволлар тугади. Кириб фойдаланинг — рўйхатдан ўтиш бепул.")
    if used_today() >= int(conf("ai_daily_calls")):
        Call.objects.create(**who, task=task, status=Call.Status.LIMIT, error="умумий кунлик чеклов")
        raise Refused("AI ёрдамчи бугунга банд. Эртага уриниб кўринг.")
    try:
        r = provider.complete(system, prompt, max_tokens=max_tokens, **({"model": model} if model else {}))
    except provider.AIError as e:
        Call.objects.create(**who, task=task, model=model or provider.model_name(), status=Call.Status.ERROR,
                            error=str(e)[:200])
        raise Refused("AI ҳозир жавоб бермади. Бироздан кейин уриниб кўринг.") from None
    c = Call.objects.create(**who, task=task, model=r.model, status=Call.Status.OK, tokens_in=r.tokens_in,
                        tokens_out=r.tokens_out, cost=cost_of(r.tokens_in, r.tokens_out, r.model), ms=r.ms)
    data = check(r.data) if check else r.data
    if data:
        Answer.objects.update_or_create(key=key, defaults={"task": task, "query": query[:300], "data": data,
                                                           "model": r.model})
    return {**(data or {}), "_cached": False, "_call": c.pk}
