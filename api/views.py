"""API v1 endpointлари. Ҳимоя — api.auth.api_view; бу ерда фақат маълумот."""
from .auth import api_view, ok

VERSION = "1"


@api_view(public=True)
def ping(request):
    return ok({"api": VERSION, "service": "mhisobot"})


@api_view(scope="read")
def me(request):
    user, tok = request.user, request.api_token
    from billing import services as bill
    acc = bill.account(user)
    p = bill.plan(user)
    return ok({
        "user": {"name": user.get_full_name(), "email": user.email, "email_verified": bool(user.email_verified)},
        "token": {"name": tok.name, "prefix": tok.prefix, "scopes": tok.scope_list, "expires": tok.expires.isoformat()},
        "billing": {"enabled": bill.enabled(), "balance": acc.balance, "bonus": acc.bonus,
                    "tariff": p.tariff.name if p.tariff else None,
                    "rows": p.rows, "rows_used": p.rows_used, "period_end": p.end.isoformat()},
    })
