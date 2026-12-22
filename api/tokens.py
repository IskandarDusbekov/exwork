"""Токен яратиш ва текшириш. Кўриниши: ``mh_<prefix>_<secret>`` — prefix (8 белги) базадан топиш учун,
secret — 43 белги (``token_urlsafe(32)``, 256 бит). Базада — sha256(бутун токен)."""
import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Optional, Tuple

from django.db import transaction
from django.utils import timezone

from .models import ApiToken

MAX_ACTIVE = 10            # бир кишига фаол токенлар
LIFETIME = timedelta(days=365)
_ALPHA = "abcdefghijkmnpqrstuvwxyz23456789"  # prefix: адаштирадиган l, o, 0, 1 йўқ


class TokenError(Exception):
    pass


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _pw_mark(user) -> str:
    # Django сессиясидаги каби: парол хеши + SECRET_KEY'дан HMAC. Парол ўзгарса — из ўзгаради
    return user.get_session_auth_hash()


def can_have(user) -> Tuple[bool, str]:
    """Ходим ва админга токен берилмайди: панел икки босқичли кириш билан ҳимояланган, API уни четлаб ўтмасин."""
    if not user.is_active:
        return False, "Ҳисоб фаол эмас."
    if user.is_staff or user.is_superuser:
        return False, "Ходим ва админ ҳисобларига API токен берилмайди — алоҳида оддий ҳисоб очинг."
    return True, ""


def create(user, name: str, scopes) -> Tuple[ApiToken, str]:
    """Янги токен: (ёзув, токеннинг ўзи — фақат шу ерда, бир марта)."""
    ok, why = can_have(user)
    if not ok:
        raise TokenError(why)
    name = (name or "").strip()[:60]
    if not name:
        raise TokenError("Токенга ном беринг (масалан: «Excel — иш компьютери»).")
    valid = {s.value for s in ApiToken.Scope}
    scopes = sorted({s for s in scopes if s in valid}) or ["read"]
    with transaction.atomic():
        active = ApiToken.objects.select_for_update().filter(user=user, revoked__isnull=True, expires__gt=timezone.now())
        if active.count() >= MAX_ACTIVE:
            raise TokenError(f"Фаол токенлар {MAX_ACTIVE} тадан ошмайди — кераксизини бекор қилинг.")
        for _ in range(5):
            prefix = "".join(secrets.choice(_ALPHA) for _ in range(8))
            if not ApiToken.objects.filter(prefix=prefix).exists():
                break
        else:  # pragma: no cover — 32^8 ичида деярли имконсиз
            raise TokenError("Токен яратиб бўлмади, қайта уриниб кўринг.")
        raw = f"mh_{prefix}_{secrets.token_urlsafe(32)}"
        tok = ApiToken.objects.create(user=user, name=name, prefix=prefix, digest=_digest(raw), scopes=",".join(scopes),
                                      pw_mark=_pw_mark(user), expires=timezone.now() + LIFETIME)
    return tok, raw


def authenticate(raw: str) -> Optional[ApiToken]:
    """Токен тўғри, фаол ва эгаси ҳамон токенга лойиқ бўлса — ёзув, акс ҳолда None (сабаби айтилмайди)."""
    raw = (raw or "").strip()
    parts = raw.split("_")
    if len(raw) > 100 or len(parts) < 3 or parts[0] != "mh" or len(parts[1]) != 8:
        return None
    tok = ApiToken.objects.select_related("user").filter(prefix=parts[1]).first()
    if tok is None:
        hmac.compare_digest(_digest(raw), _digest(raw + "x"))  # топилмаганда ҳам вақт деярли бир хил
        return None
    if not hmac.compare_digest(tok.digest, _digest(raw)):
        return None
    user = tok.user
    if not tok.active or not can_have(user)[0] or not hmac.compare_digest(tok.pw_mark, _pw_mark(user)):
        return None
    return tok


def revoke(tok: ApiToken):
    if tok.revoked is None:
        tok.revoked = timezone.now()
        tok.save(update_fields=["revoked"])
