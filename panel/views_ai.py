"""Панел → «Муҳандис AI»: харажат (кирувчи/чиқувчи токен, USD), кунлар бўйича; суҳбатлар — ҳар бир савол ва жавоб.

Манба — ``ai.Call``: ҳар савол-жавоб битта ёзув (AI, кеш, алгоритм, чеклов, хато). Суҳбат — браузердаги белги
(``chat``) + фойдаланувчи ёки меҳмон (IP хеши). Фақат кўриш — ўзгартириш йўқ."""
import datetime as dt

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Count, Max, Min, Q, Sum
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from .views import _ctx, staff_required

PERIODS = [("1", "Бугун"), ("7", "7 кун"), ("30", "30 кун"), ("90", "90 кун")]
STATUS_CSS = {"ok": "bg-violet-100 text-violet-800", "cache": "bg-sky-100 text-sky-800", "algo": "bg-emerald-100 text-emerald-800",
              "limit": "bg-amber-100 text-amber-800", "err": "bg-rose-100 text-rose-800"}


def _since(days: str):
    n = int(days) if days in dict(PERIODS) else 7
    day0 = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return n, day0 - dt.timedelta(days=n - 1)


def _actx(request, atab, **kw):
    return _ctx(request, "ai", atab=atab, status_css=STATUS_CSS, **kw)


def _sum(qs) -> dict:
    by = dict(qs.values_list("status").annotate(n=Count("id")).order_by())
    agg = qs.aggregate(t_in=Sum("tokens_in"), t_out=Sum("tokens_out"), cost=Sum("cost"))
    ok = by.get("ok", 0)
    cost = agg["cost"] or 0
    return {"all": sum(by.values()), "ok": ok, "cache": by.get("cache", 0), "algo": by.get("algo", 0),
            "limit": by.get("limit", 0), "err": by.get("err", 0), "t_in": agg["t_in"] or 0, "t_out": agg["t_out"] or 0,
            "cost": cost, "per": (cost / ok) if ok else 0,
            "free": by.get("cache", 0) + by.get("algo", 0)}


@staff_required
def ai_home(request):
    """Харажат ва ҳолат: давр бўйича жами, кунлар жадвали, энг кўп сарфлаганлар."""
    from ai import provider
    from ai import service as AI
    from ai.models import Call
    days, since = _since(request.GET.get("d", "7"))
    qs = Call.objects.filter(created__gte=since)
    rows = []
    for i in range(days):
        d0 = since + dt.timedelta(days=i)
        rows.append({"day": d0, **_sum(qs.filter(created__gte=d0, created__lt=d0 + dt.timedelta(days=1)))})
    rows.reverse()
    top = (qs.filter(status=Call.Status.OK).values("user", "user__email", "guest")
           .annotate(n=Count("id"), cost=Sum("cost"), t_in=Sum("tokens_in"), t_out=Sum("tokens_out"))
           .order_by("-cost")[:15])
    by_model = []
    for m in (qs.filter(status=Call.Status.OK).values("model")
              .annotate(n=Count("id"), cost=Sum("cost"), t_in=Sum("tokens_in"), t_out=Sum("tokens_out")).order_by("-cost")):
        p_in, p_out, known = AI.price_for(m["model"])
        by_model.append({**m, "p_in": p_in, "p_out": p_out, "known": known})
    pro = provider.model_name("pro")
    return render(request, "panel/ai_home.html", _actx(
        request, "home", periods=PERIODS, d=str(days), total=_sum(qs), rows=rows, top=top,
        on=AI.is_on(), key_ok=provider.ready(), model=provider.model_name(),
        limits={"user": AI.conf("ai_user_daily"), "all": AI.conf("ai_daily_calls"), "anon": AI.conf("ai_anon_daily"),
                "anon_all": AI.conf("ai_anon_calls")},
        price=AI.price_for(provider.model_name()), pro=pro if pro != provider.model_name() else "",
        pro_price=AI.price_for(pro), by_model=by_model))


def _who_filter(who: str) -> Q:
    """«u12» — фойдаланувчи, «g<хеш>» — меҳмон."""
    if who.startswith("u") and who[1:].isdigit():
        return Q(user_id=int(who[1:]))
    if who.startswith("g") and len(who) > 1:
        return Q(user__isnull=True, guest=who[1:])
    raise Http404


@staff_required
def ai_chats(request):
    """Суҳбатлар рўйхати: ким, нечта савол, нечтаси AI, токен, харажат, биринчи савол. Қидирув — савол матнидан."""
    from ai.models import Call
    days, since = _since(request.GET.get("d", "7"))
    q = " ".join(request.GET.get("q", "").split())[:80]
    kind = request.GET.get("k", "")
    qs = Call.objects.filter(created__gte=since).exclude(chat="")
    if q:
        qs = qs.filter(chat__in=qs.filter(query__icontains=q).values("chat"))
    if kind == "user":
        qs = qs.filter(user__isnull=False)
    elif kind == "guest":
        qs = qs.filter(user__isnull=True)
    groups = (qs.values("chat", "user", "user__email", "guest")
              .annotate(n=Count("id"), n_ai=Count("id", filter=Q(status="ok")), first=Min("created"), last=Max("created"),
                        cost=Sum("cost"), t_in=Sum("tokens_in"), t_out=Sum("tokens_out"))
              .order_by("-last"))
    page = Paginator(groups, 50).get_page(request.GET.get("p"))
    chats = list(page.object_list)
    firsts = {}
    for c in Call.objects.filter(chat__in=[g["chat"] for g in chats]).order_by("created").values("chat", "user", "guest", "query"):
        firsts.setdefault((c["chat"], c["user"], c["guest"]), c["query"])
    for g in chats:
        g["title"] = firsts.get((g["chat"], g["user"], g["guest"]), "")
        g["who"] = f"u{g['user']}" if g["user"] else f"g{g['guest']}"
    return render(request, "panel/ai_chats.html", _actx(
        request, "chats", periods=PERIODS, d=str(days), q=q, k=kind, page=page, chats=chats, total=_sum(qs)))


@staff_required
def ai_chat(request, who: str, chat: str):
    """Битта суҳбат: ҳар савол, жавоб (қайси расценка, сабаби, аниқлаштирувчи савол), ҳолат, токен, нарх, вақт."""
    from ai.models import Call
    turns = list(Call.objects.filter(_who_filter(who), chat=chat).select_related("user").order_by("created"))
    if not turns:
        raise Http404
    return render(request, "panel/ai_chat.html", _actx(
        request, "chats", turns=turns, chat=chat, who=who, user_obj=turns[0].user, guest=turns[0].guest,
        total=_sum(Call.objects.filter(pk__in=[t.pk for t in turns]))))


@staff_required
def ai_questions(request):
    """Саволлар таҳлили: қайси турдаги саволлар кўп (кейинги кўникма навбати), расценка қанчасида топилди,
    топилмаган саволлар (синоним ёки китоб навбати) ва кўринмас баҳо — одам AI танлаганини нусхаладими/очдими."""
    from ai import router
    from ai.models import Call, Signal
    days, since = _since(request.GET.get("d", "7"))
    qs = Call.objects.filter(created__gte=since).exclude(intent="")
    by = dict(qs.values_list("intent").annotate(n=Count("id")).order_by())
    total = sum(by.values())
    intents = [{"key": k, "label": label, "n": by.get(k, 0), "pct": round(100 * by.get(k, 0) / total) if total else 0,
                "ready": k in router.READY} for k, label in router.INTENTS.items()]
    intents.sort(key=lambda x: -x["n"])
    rs = qs.filter(intent="rassenka", found__isnull=False)
    n_found, n_lost = rs.filter(found=True).count(), rs.filter(found=False).count()
    kind = request.GET.get("t", "")
    t = kind if kind in router.INTENTS else "rassenka"
    # жавоб берадиган тур — фақат топилмаганлари; ҳали кўникмаси йўқ тур — ҳамма саволлари (намуна)
    lost_qs = qs.filter(intent=t, found=False) if t in router.READY else qs.filter(intent=t)
    lost = {}
    for c in lost_qs.order_by("-created").values("query", "created", "chat", "user", "guest")[:2000]:
        k = " ".join(c["query"].lower().split())
        row = lost.setdefault(k, {"query": c["query"], "n": 0, "last": c["created"], "who": set(),
                                  "chat": c["chat"], "who_id": f"u{c['user']}" if c["user"] else f"g{c['guest']}"})
        row["n"] += 1
        row["who"].add(c["user"] or c["guest"])
    lost = sorted(lost.values(), key=lambda r: (-r["n"], -r["last"].timestamp()))[:100]
    for r in lost:
        r["people"] = len(r.pop("who"))
    # кўринмас баҳо: танлови бор жавоблардан нечтасида одам «энг мос»ни (1-ўрин) ёки бошқасини олди
    picked = qs.filter(intent="rassenka", found=True)
    n_picked = picked.count()
    sig = Signal.objects.filter(call__in=picked)
    took_top = sig.filter(rank=1, kind__in=["copy", "open", "good"]).values("call").distinct().count()
    took_other = (sig.filter(kind__in=["copy", "open"]).exclude(rank=1).values("call").distinct()
                  .exclude(call__in=sig.filter(rank=1).values("call")).count())
    bad = sig.filter(kind="bad").values("call").distinct().count()
    top_vals = (sig.filter(kind__in=["copy", "open"]).values("value").annotate(n=Count("id")).order_by("-n")[:15])
    return render(request, "panel/ai_questions.html", _actx(
        request, "questions", periods=PERIODS, d=str(days), total=total, intents=intents, n_found=n_found,
        n_lost=n_lost, found_pct=round(100 * n_found / (n_found + n_lost)) if (n_found + n_lost) else 0,
        lost=lost, t=t, t_ready=t in router.READY, t_label=router.INTENTS[t],
        n_picked=n_picked, took_top=took_top, took_other=took_other, bad=bad, top_vals=top_vals,
        silent=max(n_picked - took_top - took_other, 0)))


# ===================== Билим китоблари =====================
def _book_queue(days=30, limit=40) -> list:
    """Китобда жавоби йўқ умумий саволлар (бир хиллари бирлашган, кўпи тепада) — кейинги бўлим навбати."""
    from ai.models import Call
    since = timezone.now() - dt.timedelta(days=days)
    rows = {}
    for c in (Call.objects.filter(created__gte=since, intent__in=["savol", "hisob", "resurs"])
              .exclude(task="kitob").order_by("-created").values("query", "answer", "created")[:3000]):
        if (c["answer"] or {}).get("books"):
            continue
        k = " ".join((c["query"] or "").lower().split())
        if not k:
            continue
        r = rows.setdefault(k, {"query": c["query"], "n": 0, "last": c["created"]})
        r["n"] += 1
    return sorted(rows.values(), key=lambda r: (-r["n"], -r["last"].timestamp()))[:limit]


@staff_required
def ai_books(request):
    """Китоблар ва бўлимлар рўйхати; янги китоб; китобда жавоби йўқ саволлар (навбат)."""
    from django.shortcuts import redirect
    from ai.models import Bolim, Kitob
    if request.method == "POST":
        p = request.POST
        if p.get("act") == "kitob":
            title = " ".join(p.get("title", "").split())[:120]
            if title:
                kid = p.get("id", "")
                k = Kitob.objects.filter(pk=kid).first() if kid.isdigit() else Kitob()
                k.title, k.about = title, " ".join(p.get("about", "").split())[:300]
                k.order = int(p.get("order") or 0) if str(p.get("order", "")).isdigit() else 0
                k.save()
        elif p.get("act") in ("seed", "seed_ok"):  # тайёр китоблар (ai/kitob_seed.py): бор сарлавҳалар ўзгармайди
            from django.contrib import messages
            from ai import kitob_seed
            n = kitob_seed.load("ok" if p["act"] == "seed_ok" else "draft")
            messages.success(request, f"Қўшилди: {n['kitob']} та китоб, {n['bolim']} та бўлим."
                             + (" Тасдиқланган — AI жавобларида ишлатилади." if p["act"] == "seed_ok" else
                                " Қоралама — текшириб тасдиқланг."))
        elif p.get("act") == "approve" and str(p.get("id", "")).isdigit():  # китобдаги ҳамма қораламаларни тасдиқлаш
            Bolim.objects.filter(kitob_id=int(p["id"]), status="draft").update(status="ok")
        elif p.get("act") == "kitob_del" and str(p.get("id", "")).isdigit():
            Kitob.objects.filter(pk=int(p["id"]), bolimlar__isnull=True).delete()  # бўлими бор китоб ўчмайди
        return redirect("panel:ai_books")
    books = list(Kitob.objects.annotate(n=Count("bolimlar"), n_ok=Count("bolimlar", filter=Q(bolimlar__status="ok"))))
    secs = Bolim.objects.select_related("kitob").order_by("kitob__order", "kitob__title", "-status", "title")
    by = {}
    for b in secs:
        by.setdefault(b.kitob_id, []).append(b)
    from ai import kitob_seed
    from ai.models import Signal
    votes = {}
    for v in Signal.objects.filter(kind__in=["good", "bad"], value__regex=r"^(k\d+|t1)$").values("value", "kind").annotate(n=Count("id")):
        votes.setdefault(v["value"], {"good": 0, "bad": 0})[v["kind"]] = v["n"]
    for k in books:
        k.secs = by.get(k.pk, [])
        k.n_draft = k.n - k.n_ok
        for b in k.secs:
            b.votes = votes.get(f"k{b.pk}", {"good": 0, "bad": 0})
    return render(request, "panel/ai_books.html", _actx(
        request, "books", books=books, queue=_book_queue(), tu_votes=votes.get("t1", {"good": 0, "bad": 0}),
        seed_n=sum(len(x["sections"]) for x in kitob_seed.BOOKS),
        n_ok=Bolim.objects.filter(status="ok").count(), n_draft=Bolim.objects.filter(status="draft").count()))


@staff_required
def ai_bolim(request, pk=None):
    """Бўлим ёзиш / таҳрир: матн, калит сўзлар, манба, муаллиф, ҳолат; «AI қоралама» (қоралама бўлиб сақланади);
    «Синаш» — қайси саволда шу бўлим топилишини текшириш. ``?q=`` — навбатдаги саволдан янги бўлим."""
    from django.contrib import messages
    from django.shortcuts import get_object_or_404, redirect
    from ai import kitob as KB
    from ai import service as AI
    from ai.models import Bolim, Kitob
    b = get_object_or_404(Bolim.objects.select_related("kitob"), pk=pk) if pk else None
    kitoblar = list(Kitob.objects.all())
    test_q, test_hits = request.GET.get("test", "")[:200], None
    if request.method == "POST":
        p = request.POST
        if p.get("act") == "delete" and b:
            b.delete()
            messages.success(request, "Бўлим ўчирилди.")
            return redirect("panel:ai_books")
        k = Kitob.objects.filter(pk=p.get("kitob")).first() if str(p.get("kitob", "")).isdigit() else None
        title = " ".join(p.get("title", "").split())[:160]
        if not k or not title:
            messages.error(request, "Китоб ва сарлавҳа шарт.")
            return redirect(request.get_full_path())
        b = b or Bolim()
        b.kitob, b.title = k, title
        b.body = p.get("body", "").replace("\r\n", "\n").strip()[:20000]
        b.keywords = " ".join(p.get("keywords", "").split())[:400]
        b.source = " ".join(p.get("source", "").split())[:200]
        b.author = " ".join(p.get("author", "").split())[:120]
        b.status = Bolim.Status.OK if p.get("status") == "ok" or p.get("act") == "save_ok" else Bolim.Status.DRAFT
        if p.get("act") == "draft":  # AI қоралама: матн бўш бўлса ёки одам сўраса — фақат қоралама бўлиб сақланади
            try:
                d = KB.draft(request.user, k.title, title, p.get("hint", ""))
            except AI.Refused as e:
                messages.error(request, str(e))
                return redirect(request.get_full_path())
            if d.get("body"):
                b.body, b.by_ai, b.status = d["body"], True, Bolim.Status.DRAFT
                b.keywords = b.keywords or d.get("keywords", "")[:400]
                messages.success(request, "AI қоралама ёзди. Текширинг, манбасини ёзинг ва тасдиқланг.")
            else:
                messages.error(request, "AI қоралама ёза олмади.")
        elif len(b.body) < 40:
            messages.error(request, "Матн жуда қисқа.")
            return redirect(request.get_full_path())
        else:
            messages.success(request, "Сақланди." + (" Бўлим энди AI жавобларида ишлатилади." if b.status == "ok" else
                                                     " Қоралама — сайтда кўринмайди."))
        b.save()
        return redirect("panel:ai_bolim", pk=b.pk)
    if test_q:
        test_hits = [(h.bolim, h.score) for h in KB.find(test_q, limit=5, drafts=True)]
    return render(request, "panel/ai_bolim.html", _actx(
        request, "books", b=b, kitoblar=kitoblar, new_title=request.GET.get("q", "")[:160],
        new_kitob=request.GET.get("kitob", ""), preview=KB.render(b.body) if b else "",
        test_q=test_q, test_hits=test_hits, author_default=request.user.get_full_name()))
