"""Фойдаланувчининг «Баланс ва тариф» саҳифаси: баланс, тариф, шу ойда ишлатилгани, тарифлар ва сотиб олиш,
балансни тўлдириш (Click — 4-босқич), дафтар, тўловлар ва очилган файллар тарихи."""
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import FileResponse, Http404, JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import card
from . import services as bs
from .models import Account, Entry, Pack, Payment, Tariff

TOPUP_AMOUNTS = (10000, 50000, 100000, 500000, 1000000)
AVG_ROWS = 600  # ўртача локал смета қатори (базадан: ўртача ~611, медиана ~236) — «тахминан нечта смета» учун


def _fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def kind_labels() -> dict:
    """Дафтар турлари — фойдаланувчи тилида (моделдаги номлар фақат панел учун)."""
    return {Entry.Kind.TOPUP: _("Баланс тўлдирилди"), Entry.Kind.BONUS: _("Бонус"), Entry.Kind.ADMIN: _("Тузатиш"),
            Entry.Kind.SUBSCRIPTION: _("Тариф"), Entry.Kind.PACK: _("Дона пакет"), Entry.Kind.ROWS: _("Смета юклаб олинди"),
            Entry.Kind.OBJECT: _("Техназор объекти"), Entry.Kind.REFUND: _("Қайтарилди")}


def status_labels() -> dict:
    return {Payment.Status.CREATED: _("Кутилмоқда"), Payment.Status.PREPARED: _("Кутилмоқда"),
            Payment.Status.REVIEW: _("Текширилмоқда"),
            Payment.Status.PAID: _("Тўланди"), Payment.Status.CANCELLED: _("Бекор қилинди"),
            Payment.Status.FAILED: _("Ўтмади")}


def click_ready() -> bool:
    """Click маълумотлари серверда (.env) ёзилганми."""
    from . import click
    return click.ready()


def _paid_note(request, user):
    """Click'дан қайтгач (``?paid=<pk>``): тўлов ҳолатини бир марта айтиш."""
    pk = request.GET.get("paid", "")
    p = user.payments.filter(pk=int(pk)).first() if pk.isdigit() else None
    if p is None:
        return
    som = f"{p.amount:,}".replace(",", " ")
    if p.status == Payment.Status.PAID:
        messages.success(request, _("Тўлов ўтди: балансга {0} сўм тушди.").format(som))
    elif p.status in (Payment.Status.CANCELLED, Payment.Status.FAILED):
        messages.error(request, _("Тўлов ўтмади — балансдан ҳеч нарса ечилмади. Қайта уриниб кўринг."))
    else:
        messages.info(request, _("Тўлов текширилмоқда: Click тасдиқлаши билан {0} сўм балансга тушади — "
                                 "саҳифани бир оздан кейин янгиланг.").format(som))


def profile(request):
    user = request.user
    if request.GET.get("paid"):
        _paid_note(request, user)
        return redirect("billing:profile")
    acc = bs.account(user)
    plan = bs.plan(user)
    labels, st = kind_labels(), status_labels()
    tab = request.GET.get("t") if request.GET.get("t") in ("ledger", "payments", "files") else "ledger"
    page = Paginator(user.ledger.all(), 30).get_page(request.GET.get("page"))
    for e in page:
        e.label = labels.get(e.kind, e.kind)
    # Click'гача етмаган (саҳифа очилиб, тўланмаган) ёзувлар тарихни тўлдирмасин
    payments = list(user.payments.exclude(status=Payment.Status.CREATED)[:50])
    for p in payments:
        p.label = st.get(p.status, p.status)
    packs = list(Pack.objects.filter(active=True)) if bs.packs_on() else []
    for k in packs:
        k.afford = acc.total >= k.price
        k.need = max(0, k.price - acc.total)
    my_packs = [b for b in user.packs.all()[:20] if b.live]
    tariffs = list(Tariff.objects.filter(active=True))
    for t in tariffs:
        t.current = plan.tariff is not None and t.pk == plan.tariff.pk
        t.opts = []  # ҳар муддат учун: нарх, нима қилиш мумкин, пул етадими
        for m in (bs.PERIODS if not t.free else (1,)):
            o = bs.offer(user, t, m, p=plan)
            t.opts.append({"m": m, "o": o, "p": o.price, "afford": acc.total >= o.pay, "need": max(0, o.pay - acc.total)})
        t.smetas = t.rows // AVG_ROWS if t.rows else 0
    lo, hi = bs.topup_limits()
    periods = [{"m": m, "pct": bs.period_discount(m)} for m in bs.PERIODS]
    return render(request, "billing/profile.html", {
        "nav": "balance", "acc": acc, "plan": plan, "tariffs": tariffs, "on": bs.enabled(),
        "exempt": bs.exempt(user), "row_price": bs.row_price(), "object_price": bs.object_price(),
        "tab": tab, "page": page, "payments": payments, "unlocks": user.unlocks.filter(free=False)[:50],
        "amounts": [a for a in TOPUP_AMOUNTS if lo <= a <= hi], "topup_min": lo, "topup_max": hi,
        "click": click_ready(), "next_tariff": acc.next_tariff, "periods": periods, "avg_rows": AVG_ROWS,
        "card": card.ready(), "packs": packs, "my_packs": my_packs, "docs_left": sum(b.left for b in my_packs),
        "doc_rows": bs.doc_rows_cap(), "reviews": [p for p in payments if p.status == Payment.Status.REVIEW],
        "sub_end": plan.sub.end if plan.sub else plan.end, "need_verify": need_verify(user),
        "days_left": max(0, ((plan.sub.end if plan.sub else plan.end) - timezone.now()).days)})


@require_POST
def buy(request, pk):
    """Тарифни танлаш: йўқ бўлса — сотиб олиш, қимматроғи — ҳозир (фарқи), арзонроғи — кейинги даврдан."""
    t = get_object_or_404(Tariff, pk=pk, active=True)
    if need_verify(request.user):
        return _verify_first(request)
    months = int(request.POST.get("months") or 1) if str(request.POST.get("months") or "1").isdigit() else 1
    if months not in bs.PERIODS:
        months = 1
    before = bs.offer(request.user, t, months)
    try:
        how, sub = bs.change(request.user, t, months)
    except bs.NotEnough as e:
        messages.error(request, _("Балансда пул етмайди: керак {0} сўм, балансда {1} сўм. Аввал балансни тўлдиринг.")
                       .format(_fmt(e.need), _fmt(e.balance)))
        return redirect("billing:profile")
    except bs.BillingError as e:
        messages.error(request, str(e))
    else:
        if how == "next":
            cur = bs.current_sub(request.user)
            end = cur.end if cur else timezone.now()
            messages.success(request, _("«{0}» тарифига {1:%d.%m.%Y} дан ўтасиз — ҳозирги тарифингиз шу кунгача ишлайди. "
                                        "Пул ўша куни балансдан ечилади.").format(t.name, timezone.localtime(end)))
        else:
            msg = _("«{0}» тарифи ёқилди — {1:%d.%m.%Y} гача.").format(t.name, timezone.localtime(sub.end))
            if before.kind == "upgrade" and before.back:
                msg += " " + _("Олдинги тарифдан ортиб қолган {0} сўм балансга қайтди.").format(_fmt(before.back))
            elif before.kind == "upgrade" and before.credit:
                msg += " " + _("Олдинги тарифдан {0} сўм ҳисобга олинди, балансдан {1} сўм ечилди.").format(
                    _fmt(before.credit), _fmt(before.pay))
            messages.success(request, msg)
    return redirect("billing:profile")


@require_POST
def cancel_next(request):
    bs.cancel_next(request.user)
    messages.success(request, _("Тариф алмашиши бекор қилинди — ҳозирги тарифингиз давом этади."))
    return redirect("billing:profile")


@require_POST
def renew(request):
    bs.account(request.user)
    on = request.POST.get("auto_renew") == "1"
    Account.objects.filter(user=request.user).update(auto_renew=on)
    messages.success(request, _("Тариф муддати тугаганда балансдан ўзи янгиланади.") if on else
                     _("Ўзи янгиланиш ўчирилди — тариф муддати тугагач, бепул тарифга ўтасиз."))
    return redirect("billing:profile")


def need_verify(user) -> bool:
    """Email тасдиқланмаган бўлса — пул тўлаш ва тариф сотиб олиш ёпиқ: парол унутилса ҳисобни (ва пулни)
    email орқали тиклаб бўлмайди. Ходимлар тўламайди — уларга тегишли эмас."""
    return not bs.verified(user)


def _verify_first(request):
    messages.error(request, _("Аввал email манзилингизни тасдиқланг: парол эсдан чиқса, ҳисобингиз ва ундаги пул "
                              "фақат шу email орқали тикланади."))
    return redirect("billing:profile")


def _amount(raw) -> int:
    """«50 000», «50000» — бўлади; «50.5», «-100», «1e6» — йўқ (0)."""
    s = str(raw or "").replace(" ", "").replace(" ", "").replace(" ", "").replace(",", "")
    return int(s) if s.isdigit() and len(s) <= 12 else 0


@require_POST
def topup(request):
    """Балансни тўлдириш: суммани текшириб, тўлов тизимига юборади. Email тасдиқланмаган бўлса — йўқ."""
    if need_verify(request.user):
        return _verify_first(request)
    lo, hi = bs.topup_limits()
    pack = None
    if request.POST.get("pack"):  # дона пакет учун: сумма серверда — балансда етмагани (энг ками — созламадаги)
        pack = Pack.objects.filter(pk=_amount(request.POST["pack"]), active=True).first() if bs.packs_on() else None
        if pack is None:
            messages.error(request, _("Бу пакет ҳозир сотувда йўқ"))
            return redirect("billing:profile")
        amount = max(lo, pack.price - bs.account(request.user).total)
        hi = max(hi, amount)
    else:
        amount = _amount(request.POST.get("amount"))
    if not lo <= amount <= hi:
        messages.error(request, _("Сумма {0} дан {1} сўмгача бўлсин.").format(_fmt(lo), _fmt(hi)))
        return redirect("billing:profile")
    if card.ready() and (request.POST.get("method") == "card" or not click_ready()):
        return redirect("billing:card_pay", pk=card.start(request.user, amount, pack).pk)
    if not click_ready():
        messages.error(request, _("Онлайн тўлов ҳали уланмаган. Балансни тўлдириш учун «Ёрдам хизмати»га ёзинг."))
        return redirect("billing:profile")
    from . import click
    return redirect(click.pay_url(request, amount))


@require_POST
def buy_pack(request, pk):
    """Дона пакетни балансдан олиш (пул етмаса — саҳифада карта ёки Click орқали тўлаш тугмаси)."""
    pack = get_object_or_404(Pack, pk=pk, active=True)
    if need_verify(request.user):
        return _verify_first(request)
    try:
        b = bs.buy_pack(request.user, pack)
    except bs.BillingError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, _("«{0}» пакети ёқилди: {1} дона.").format(b.name, b.docs))
    return redirect("billing:profile")


@never_cache
def card_pay(request, pk):
    """Картага ўтказма: қанча, қайси картага, чек юбориш; юборилгач — ҳолати."""
    p = get_object_or_404(Payment.objects.select_related("pack"), pk=pk, user=request.user, provider="card")
    waiting = p.status == Payment.Status.CREATED
    if request.method == "POST" and waiting:
        if request.POST.get("action") == "cancel":
            Payment.objects.filter(pk=p.pk, status=Payment.Status.CREATED).delete()
            return redirect("billing:profile")
        if not card.ready():
            messages.error(request, _("Картага ўтказма ҳозир ёпиқ. Пул ўтказган бўлсангиз — «Ёрдам хизмати»га ёзинг."))
            return redirect("billing:profile")
        try:
            card.send(p, request.FILES.get("receipt"), request.POST.get("note", ""))
        except bs.BillingError as e:
            messages.error(request, str(e))
        return redirect("billing:card_pay", pk=p.pk)
    return render(request, "billing/card_pay.html", {
        "nav": "balance", "p": p, "waiting": waiting, "card": card.info() if waiting and card.ready() else None})


@never_cache
@require_GET
def receipt(request, pk):
    """Чек файли: фақат эгасига ёки ходимга."""
    p = get_object_or_404(Payment, pk=pk)
    u = request.user
    if not p.receipt or (p.user_id != u.pk and not (u.is_active and u.is_staff)):
        raise Http404
    try:
        fh = p.receipt.open("rb")
    except OSError:
        raise Http404
    resp = FileResponse(fh, filename=f"chek-{p.pk}{Path(p.receipt.name).suffix}",
                        as_attachment=p.receipt.name.endswith(".pdf"))
    resp["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


@require_POST
def confirm(request):
    """Тасдиқлаш саҳифасидаги «Тасдиқлаш» (billing/gate.py): имзоланган ``pay`` даги файллар учун тариф / балансдан
    ечиб, ``next`` га қайтади — у ерда дарвоза «очилган» деб ўтказади. Нарх шу орада ўзгарган, пул етмаса ёки
    email тасдиқланмаган бўлса — ечилмайди, ``next`` дарвозаси нима бўлганини ўзи кўрсатади."""
    from django.utils.http import url_has_allowed_host_and_scheme

    from . import gate
    nxt = request.POST.get("next") or ""
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        nxt = reverse("billing:profile")
    got = gate.read_token(request.POST.get("pay"), request.user)
    if got is None:
        messages.error(request, _("Тасдиқлаш муддати ўтди — қайта уриниб кўринг."))
        return redirect(nxt)
    items, amount, docs = got
    q = bs.quote_items(request.user, items)
    if q.paid or q.free or not bs.verified(request.user):
        return redirect(nxt)
    if (q.amount, q.docs) != (amount, docs):
        messages.info(request, _("Нарх ўзгарди — қайта текшириб, тасдиқланг."))
        return redirect(nxt)
    try:
        bs.charge_items(request.user, items)
    except bs.NotEnough:
        pass  # ``next`` дарвозаси «пул етмайди» саҳифасини кўрсатади
    return redirect(nxt)


def _click_view(fn):
    @csrf_exempt
    @login_not_required
    @require_POST
    def view(request):
        from . import click
        d = request.POST.dict()
        res = getattr(click, fn)(d)
        if res["error"] != click.OK:
            click.log.info("Click %s: %s (%s) — %s", fn, res["error"], res["error_note"], d.get("merchant_trans_id"))
        return JsonResponse(res)
    view.__name__ = f"click_{fn}"
    return view


click_prepare = _click_view("prepare")
click_complete = _click_view("complete")
