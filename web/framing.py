"""Telegram Mini App: ботдаги «📊 Жадвал» тугмаси саҳифани Telegram ичида очади. Телефон ва компьютер иловасида —
ўз ойнасида (бу ерда ҳеч нарса керак эмас), web.telegram.org'да эса саҳифа рамка (iframe) ичида очилади.

Шунинг учун фақат очиқ, фақат ўқиладиган саҳифалар (расценка, каталог қидируви) Telegram'нинг ўз доменлари
рамкасига рухсат беради; қолган ҳамма саҳифа — аввалгидек ҳеч қаерда рамкада очилмайди (X-Frame-Options: DENY)."""
from django.conf import settings
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csp import csp_override

TELEGRAM_FRAMES = ["https://web.telegram.org", "https://*.web.telegram.org"]


def _policy():
    return {**settings.SECURE_CSP, "frame-ancestors": TELEGRAM_FRAMES}


def telegram_frame(view):
    return xframe_options_exempt(csp_override(_policy())(view))


def self_frame(view):
    """Муҳандис AI суҳбатидан смета / объект саҳифаси шу сайтнинг ўз ойнасида (модал) очилади: рамка фақат
    шу сайтнинг ўзига (SAMEORIGIN, ``frame-ancestors 'self'``) — бошқа сайтлар учун аввалгидек ёпиқ."""
    from django.utils.csp import CSP
    from django.views.decorators.clickjacking import xframe_options_sameorigin
    return xframe_options_sameorigin(csp_override({**settings.SECURE_CSP, "frame-ancestors": [CSP.SELF]})(view))
