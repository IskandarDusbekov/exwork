"""Бош саҳифадаги «Маълумот маркази»: ``{% hub_data as hub %}`` — ҳар очиқ базада нечта ёзув (кеш 5 дақиқа).

Ҳисоб бузилса ҳам бош саҳифа очилади: шу база учун 0 (карточка «тез орада» бўлиб кўринади)."""
import logging

from django import template
from django.core.cache import cache

register = template.Library()
log = logging.getLogger(__name__)
CACHE_KEY = "hub:counts"


def _counts() -> dict:
    out = {"rassenka": 0, "katalog": 0, "katalog_ed": None, "shablon": 0, "prochie": "", "bozor": 0}
    try:
        from rassenka.browse import public_qs
        out["rassenka"] = public_qs().count()
    except Exception:  # noqa: BLE001
        log.exception("hub: rassenka")
    try:
        from jobs.views_katalog import _kpi, public_editions
        eds = public_editions()
        if eds:
            out["katalog"] = _kpi(eds[0])["products"]
            out["katalog_ed"] = f"{eds[0].year}, {eds[0].quarter}"
    except Exception:  # noqa: BLE001
        log.exception("hub: katalog")
    try:
        from shablon.models import Shablon
        out["shablon"] = Shablon.objects.filter(status=Shablon.Status.PUBLISHED).count()
    except Exception:  # noqa: BLE001
        log.exception("hub: shablon")
    try:
        from prochie.models import current
        n = current()
        if n:
            out["prochie"] = f"{n.prochie.normalize():f}% + {n.profit.normalize():f}%"
    except Exception:  # noqa: BLE001
        log.exception("hub: prochie")
    try:
        from bozor.models import live_qs
        out["bozor"] = live_qs().count()
    except Exception:  # noqa: BLE001
        log.exception("hub: bozor")
    return out


@register.simple_tag
def hub_data() -> dict:
    data = cache.get(CACHE_KEY)
    if data is None:
        data = _counts()
        cache.set(CACHE_KEY, data, 300)
    return data
