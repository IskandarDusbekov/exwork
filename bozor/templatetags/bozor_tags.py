"""``{% bozor_open as on %}`` — «Хизматлар» бозори сайтда очиқми (панел → Функциялар)."""
from django import template

register = template.Library()


@register.simple_tag
def bozor_open() -> bool:
    from bozor.services import is_open
    return is_open()
