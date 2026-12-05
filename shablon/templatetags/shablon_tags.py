"""``{% shablon_open as on %}`` — сайтда чоп этилган шаблон борми (менюдаги «Шаблонлар» ҳаволаси учун, кеш 60 с)."""
from django import template
from django.core.cache import cache

register = template.Library()
CACHE_KEY = "shablon:open"


@register.simple_tag
def shablon_open() -> bool:
    v = cache.get(CACHE_KEY)
    if v is None:
        from shablon.models import Shablon
        v = Shablon.objects.filter(status=Shablon.Status.PUBLISHED).exists()
        cache.set(CACHE_KEY, v, 60)
    return v
