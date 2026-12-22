"""Сайтдаги «API токенлар» саҳифаси: фойдаланувчи ўзи яратади, кўради ва бекор қилади.
Токен фақат яратилган жавобда бир марта кўрсатилади (сессияга ҳам, хабарларга ҳам ёзилмайди)."""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from panel.audit import log as audit
from panel.models import Event

from . import tokens
from .auth import enabled
from .models import ApiToken


def _need_api():
    if not enabled():
        raise Http404


@never_cache
@require_http_methods(["GET", "POST"])
def tokens_page(request):
    _need_api()
    user = request.user
    allowed, why = tokens.can_have(user)
    new_token, error = None, None
    if request.method == "POST" and allowed:
        try:
            tok, new_token = tokens.create(user, request.POST.get("name", ""), request.POST.getlist("scopes"))
            audit(request, Event.Kind.API_TOKEN, detail=f"яратилди: {tok.name} (mh_{tok.prefix}, {tok.scopes})")
        except tokens.TokenError as e:
            error = str(e)
    items = ApiToken.objects.filter(user=user)
    resp = render(request, "api/tokens.html", {
        "nav": "settings", "allowed": allowed, "why": why, "new_token": new_token, "error": error,
        "active": [t for t in items if t.active], "old": [t for t in items if not t.active][:10],
        "scopes": ApiToken.Scope.choices, "max_active": tokens.MAX_ACTIVE})
    if new_token:
        resp["Cache-Control"] = "no-store"  # токенли саҳифа браузер кешида қолмасин
    return resp


@require_POST
def token_revoke(request, pk):
    _need_api()
    tok = get_object_or_404(ApiToken, pk=pk, user=request.user)
    if tok.revoked is None:
        tokens.revoke(tok)
        audit(request, Event.Kind.API_TOKEN, detail=f"бекор қилинди: {tok.name} (mh_{tok.prefix})")
        messages.success(request, f"«{tok.name}» токени бекор қилинди — у билан энди кириб бўлмайди.")
    return redirect("api_tokens")
