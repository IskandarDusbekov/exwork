"""AI чақиришнинг ягона йўли: ёқилганми → кешда борми → чекловлар → провайдер → журнал → кеш.

Чекловлар (панел → «Созламалар» → «AI»):
* ``ai_on`` — умумий калит (ўчиқ бўлса ҳеч ким чақира олмайди, кешдаги жавоблар ҳам берилмайди);
* ``ai_user_daily`` — бир фойдаланувчига кунига нечта янги сўров (кешдан олингани ҳисобланмайди, админга чексиз);
* ``ai_daily_calls`` — ҳамма учун кунига нечта янги сўров (пулнинг устки чегараси).
Нарх — .env даги ``OPENAI_PRICE_IN`` / ``OPENAI_PRICE_OUT`` (USD, 1 млн токен учун); берилмаса — 0 деб ёзилади."""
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


def used_today(user=None) -> int:
    qs = Call.objects.filter(created__gte=_today(), status=Call.Status.OK)
    return qs.filter(user=user).count() if user is not None else qs.count()


def left_today(user) -> int:
    if user.is_staff:
        return 999
    return max(int(conf("ai_user_daily")) - used_today(user), 0)


def cost_of(tin: int, tout: int) -> Decimal:
    p_in = Decimal(str(getattr(settings, "OPENAI_PRICE_IN", "0") or "0"))
    p_out = Decimal(str(getattr(settings, "OPENAI_PRICE_OUT", "0") or "0"))
    return (p_in * tin + p_out * tout) / Decimal(1_000_000)


def run(task: str, *, user, key: str, query: str, system: str, prompt: str, check=None) -> dict:
    """Жавоб (dict) ва ``_cached`` белгиси. ``check(data) -> data`` — жавобни текшириб тозалайди (масалан, рўйхатда
    йўқ шифрни ташлаб юборади); бўш қайтарса — кешга ёзилмайди."""
    if not is_on():
        raise Refused("AI ёрдамчи ҳозир ўчиқ.")
    hit = Answer.objects.filter(key=key).first()
    if hit:
        Answer.objects.filter(pk=hit.pk).update(hits=hit.hits + 1)
        Call.objects.create(user=user, task=task, model=hit.model, status=Call.Status.CACHED)
        return {**hit.data, "_cached": True}
    if left_today(user) <= 0:
        Call.objects.create(user=user, task=task, status=Call.Status.LIMIT, error="фойдаланувчи чеклови")
        raise Refused("Бугунги AI сўровлари тугади. Эртага яна уриниб кўринг.")
    if used_today() >= int(conf("ai_daily_calls")):
        Call.objects.create(user=user, task=task, status=Call.Status.LIMIT, error="умумий кунлик чеклов")
        raise Refused("AI ёрдамчи бугунга банд. Эртага уриниб кўринг.")
    try:
        r = provider.complete(system, prompt)
    except provider.AIError as e:
        Call.objects.create(user=user, task=task, model=provider.model_name(), status=Call.Status.ERROR,
                            error=str(e)[:200])
        raise Refused("AI ҳозир жавоб бермади. Бироздан кейин уриниб кўринг.") from None
    Call.objects.create(user=user, task=task, model=r.model, status=Call.Status.OK, tokens_in=r.tokens_in,
                        tokens_out=r.tokens_out, cost=cost_of(r.tokens_in, r.tokens_out), ms=r.ms)
    data = check(r.data) if check else r.data
    if data:
        Answer.objects.update_or_create(key=key, defaults={"task": task, "query": query[:300], "data": data,
                                                           "model": r.model})
    return {**(data or {}), "_cached": False}
