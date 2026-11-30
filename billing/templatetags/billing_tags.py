"""Юклаб олиш тугмаси ёнидаги ёзув: «тарифдан», «2 444 сўм», «пул етмайди», «тўланган» (пулли режим ўчиқ — ҳеч нарса)."""
from django import template

from billing import gate

register = template.Library()


@register.simple_tag(takes_context=True)
def bill_hint(context, work):
    request = context.get("request")
    user = getattr(request, "user", None)
    if work is None or user is None or not user.is_authenticated or getattr(request, "viewing_owner", None):
        return {}
    h = gate.hint(user, work)
    return {**h, "text": gate.label(h)}


@register.simple_tag(takes_context=True)
def lk_sum(context, value, jobs):
    """Жами сумма (``som``) — ёки, рўйхатда очилмаган смета бўлса (пулли режим), хира сохта рақам.
    ``jobs`` — битта смета ёки сметалар рўйхати."""
    from django.utils.html import format_html
    from django.utils.translation import gettext as _

    from billing import lock
    from jobs.templatetags.narx import som
    request = context.get("request")
    user = getattr(request, "user", None)
    if jobs is not None and hasattr(jobs, "id") and not isinstance(jobs, (list, tuple)):
        jobs = [jobs]
    jobs = list(jobs or [])
    if value and lock.any_locked(user, jobs):
        seed = ",".join(sorted(str(j.id) for j in jobs))
        return format_html('<span class="lk-blur" title="{}">{}</span>', _("Смета очилмаган — жами очилгандан кейин кўринади"),
                           som(lock.fake_total(seed)))
    return som(value)
