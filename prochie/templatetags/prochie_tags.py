"""``{% prochie_open as on %}`` — «Прочие затраты» сайтда очиқми (панел → Функциялар; ёпиқ бўлса менюда ҳам йўқ)."""
from django import template

register = template.Library()


def is_open() -> bool:
    from panel import conf
    return bool(conf.get("prochie_open"))


@register.simple_tag
def prochie_open() -> bool:
    return is_open()
