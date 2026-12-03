"""Сайтдаги «Расценкалар» (/rastsenka/): норма шифри бўйича иш таркиби — меҳнат, машиналар, материаллар (нархсиз).

Ким кўради: ҳамма — камида 2 та ҳар хил смета­чида учраган расценкалар; кирган — ҳаммаси ва Excel'га олиш.
Кимнинг сметасидан йиғилгани, объект номи, нархлар — чиқмайди (фақат «N та сметада» сони).
Хавфсизлик: фақат GET; битта сўровда чекланган натижа; IP бўйича сўров чеклови (базани кўчириб олишга қарши)."""
import re
from io import BytesIO
from urllib.parse import quote

from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from accounts.throttle import client_ip
from rassenka import browse as B
from rassenka import sitestats as S
from rassenka.models import Config, Rate
from resbase.services import book_label
from web import brand
from web.framing import telegram_frame

LIMIT_ANON, LIMIT_USER = 30, 80          # битта сўровда кўрсатиладиган расценка
RATE_WINDOW = 600                        # сония
RATE_ANON, RATE_USER = 80, 400           # шу ойнада нечта қидирув ёки расценка саҳифаси
EXAMPLES = ["Стяжка", "Бетонная подготовка", "Кладка кирпич", "Штукатурка", "Кабель", "Разработка грунта",  # i18n: ok — сметадаги номлар (рус)
            "Е1101"]  # i18n: ok


@login_not_required
@require_safe
def old_url(request, rest=""):
    """Эски манзил /rassenka/… (хато ёзилган) — /rastsenka/… га доимий (301) йўналтириш; сўров қатори сақланади.
    Ботда ва гуруҳларда улашилган эски ҳаволалар ишлайверади."""
    from django.http import HttpResponsePermanentRedirect
    url = "/rastsenka/" + rest
    if request.META.get("QUERY_STRING"):
        url += "?" + request.META["QUERY_STRING"]
    return HttpResponsePermanentRedirect(url)


def _limited(request) -> bool:
    ip = client_ip(request) or "?"
    key = f"rassenka:rate:{ip}"
    n = cache.get(key, 0) + 1
    cache.set(key, n, RATE_WINDOW)
    return n > (RATE_USER if request.user.is_authenticated else RATE_ANON)


def _url(q="", book="") -> str:
    out = {"q": q, "book": book}
    return "?" + urlencode({k: v for k, v in out.items() if v})


@login_not_required
@require_safe
@telegram_frame
def rassenka_public(request):
    g = request.GET
    q = " ".join(g.get("q", "").split())[:100]
    book = g.get("book", "")[:6]
    part = g.get("part") == "1"
    user = request.user
    limit = LIMIT_USER if user.is_authenticated else LIMIT_ANON
    cfg = Config.get()
    n_all, n_open = Rate.objects.count(), B.public_qs(cfg).count()
    ctx = {"q": q, "book": book, "examples": EXAMPLES, "items": [], "total": 0, "books": [], "blocked": False,
           "limit": limit, "searched": bool(q), "trust": cfg.trust, "cfg": cfg, "ai_on": _ai_on(),
           "note": cfg.note and not user.is_authenticated and n_open < n_all,
           "kpi": {"rates": B.visible(user).count(), "all": n_all, "open": n_open,
                   "books": B.visible(user).values("book").distinct().count(),
                   "trusted": Rate.objects.filter(n_owners__gte=cfg.trust).count()},
           "description": _("Расценкалар: иш тури бўйича меҳнат, машина ва материаллар нормаси — шифр ёки иш номи "
                            "бўйича бепул қидирув. Нархланган сметалардан йиғилган.")}
    status = 200
    browsing = bool(q or book)
    if browsing and _limited(request):
        ctx["blocked"], status = True, 429
    else:
        res = B.search(user, q=q, book=book, limit=limit)
        ctx.update(items=res["items"], total=res["total"])
        _mark_open(ctx["items"], cfg)
        if book and book not in dict(res["books"]):
            res["books"].append((book, 0))
        ctx["books"] = [{"k": k, "n": n, "label": book_label(k), "url": _url(q, "" if k == book else k)}
                        for k, n in res["books"]]
        ctx["book_all_url"] = _url(q, "")
        ctx["all_n"] = sum(n for _k, n in res["books"])
    ctx["clear_url"] = _url()
    ctx["book_label"] = book_label(book) if book else ""
    try:  # статистика — саҳифани ҳеч қачон бузмайди
        if not part:
            S.add(request, "views", book=book)
        if q and not ctx["blocked"]:
            S.searched(request, q, ctx["total"])
    except Exception:  # noqa: BLE001
        S.log.exception("rassenka: статистика")  # i18n: ok — лог
    resp = render(request, "jobs/_rassenka_results.html" if part else "jobs/rassenka.html", ctx, status=status)
    if part:
        resp["X-Robots-Tag"] = "noindex"
    return resp


def _ai_on() -> bool:
    try:
        from ai import service as AI
        return AI.is_on()
    except Exception:  # noqa: BLE001 — AI созламаси саҳифани ҳеч қачон бузмасин
        return False


def _mark_open(items, cfg):
    """Ҳар қаторга ``is_open`` — кирмаганларга ҳам кўринадими (кирганга «текширилмаган» белгиси учун)."""
    ids = set(B.public_qs(cfg).filter(id__in=[r.id for r in items]).values_list("id", flat=True))
    for r in items:
        r.is_open = r.id in ids


def _rate(request, shifr) -> Rate:
    rate = get_object_or_404(Rate, shifr=shifr)
    if not rate.n_smeta and not rate.from_norm:
        raise Http404
    return rate


@login_not_required
@require_safe
@telegram_frame
def rassenka_rate(request, shifr):
    rate = _rate(request, shifr)
    if _limited(request):
        return render(request, "jobs/rassenka_rate.html", {"blocked": True, "rate": rate}, status=429)
    cfg = Config.get()
    public = B.is_public(rate, cfg)
    hidden = not public and not request.user.is_authenticated
    try:
        S.add(request, "locked" if hidden else "rate_views", rate=rate.shifr)
    except Exception:  # noqa: BLE001
        S.log.exception("rassenka: статистика")  # i18n: ok — лог
    ctx = {"rate": rate, "hidden": hidden, "public": public, "book_label": book_label(rate.book), "trust": cfg.trust,
           "book_url": "?" + urlencode({"book": rate.book}),
           "description": f"{rate.shifr} — {rate.name[:120]} ({rate.unit}): " + _("меҳнат, машина ва материаллар нормаси")}
    if not hidden:
        ctx.update(B.detail(rate))
    resp = render(request, "jobs/rassenka_rate.html", ctx)
    if not public:
        resp["X-Robots-Tag"] = "noindex"
    return resp


@require_safe
def rassenka_excel(request, shifr):
    """Кирган фойдаланувчи: расценка таркиби Excel'да (нархсиз)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    rate = _rate(request, shifr)
    if _limited(request):
        return HttpResponse(status=429)
    d = B.detail(rate)
    try:
        S.add(request, "excel", rate=rate.shifr)
    except Exception:  # noqa: BLE001
        S.log.exception("rassenka: статистика")  # i18n: ok — лог
    wb = Workbook()
    ws = wb.active
    ws.title = "Расценка"  # i18n: ok — лист номи
    ws.append([rate.shifr, rate.name])
    ws.append([_("Бирлиги"), rate.unit])
    ws.append([_("Манба"), _("%(n)s та нархланган сметадан (mhisobot)") % {"n": rate.n_smeta}])
    ws.append([])
    ws.append([_("Код"), _("Номи"), _("Бирлиги"), _("Норма (1 бирликка)"), _("Сметаларда")])
    for c in ws[5]:
        c.font = Font(bold=True)
    ws["A1"].font = Font(bold=True, size=12)
    for g in d["groups"]:
        ws.append([g["label"]])
        ws.cell(ws.max_row, 1).font = Font(bold=True)
        for row in g["rows"]:
            for x in [row, *row.get("alts", [])]:
                r = x["r"]
                ws.append([r.code, r.name, r.unit, float(r.norma) if r.norma is not None else None,
                           f"{r.n_seen} / {rate.n_smeta}"])
    if d["extras"]:
        ws.append([])
        ws.append([_("Смета­чилар қўшадиган материаллар (нормада йўқ)")])
        ws.cell(ws.max_row, 1).font = Font(bold=True)
        for r in d["extras"]:
            ws.append([r.code, r.name, r.unit, None, f"{r.n_seen} / {rate.n_smeta}"])
    for col, w in zip("ABCDE", (12, 70, 12, 18, 12)):
        ws.column_dimensions[col].width = w
    buf = BytesIO()
    wb.save(buf)
    name = brand.name(f"{rate.shifr}.xlsx")
    resp = HttpResponse(brand.xlsx(buf.getvalue()), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f"attachment; filename*=utf-8''{quote(name)}"
    return resp


# ===================== AI ёрдамчи: расценка танлаш =====================
AI_EXAMPLES = ["розетка накладной", "девор сувоқ цемент", "цех полига эпоксид наливной пол", "ғишт терим 380 мм"]  # i18n: ok


def _guest(request) -> str:
    """Кирмаган меҳмон белгиси (IP хеши); кирганга — бўш."""
    from ai import service as AI
    return "" if request.user.is_authenticated else AI.guest_id(client_ip(request))


def _ai_left(request) -> dict:
    """Қолган сўровлар: кирганга — ўз чеклови; меҳмонга — IP бўйича (``ai_anon_daily``; 0 — меҳмонга ёпиқ)."""
    from ai import service as AI
    user, guest = request.user, _guest(request)
    if not user.is_authenticated and not int(AI.conf("ai_anon_daily")):
        return {"ai_guest": True, "ai_closed": True}
    return {"ai_left": AI.left_today(user, guest), "ai_limit": AI.limit_for(user), "ai_guest": not user.is_authenticated,
            "ai_member_limit": AI.conf("ai_user_daily")}


def _ai_msg(request, q, msg, status=200):
    return render(request, "jobs/_rassenka_ai.html", {"msg": msg, "q": q, **_ai_left(request)}, status=status)


def _ai_log(request, res, chat):
    """Ҳар савол-жавоб панелда кўринсин: AI/кеш жавобига жавоб қисқаси ёзилади; AI'сиз жавобга — «алгоритм» ёзуви.
    (Чеклов ёки хато — ai.service ўзи ёзган.)"""
    from ai.models import Call
    if res.call_id:
        Call.objects.filter(pk=res.call_id).update(answer=res.summary())
    elif not res.error:
        member = request.user if request.user.is_authenticated else None
        Call.objects.create(user=member, guest="" if member else _guest(request), task="rassenka", status=Call.Status.ALGO,
                            query=res.query.raw[:300], chat=chat, answer=res.summary())


@login_not_required
@require_safe
def rassenka_ai_page(request):
    """«Муҳандис AI» саҳифаси: чапда суҳбатлар тарихи (браузерда), ўнгда чат. Меҳмонга — кунига бир-икки савол
    (панелда ``ai_anon_daily``), кейин «рўйхатдан ўтинг». ``?q=`` — «Расценкалар»даги матн майдонга тушади."""
    q = " ".join(request.GET.get("q", "").split())[:300]
    return render(request, "jobs/rassenka_ai.html", {"q": q, "ai_on": _ai_on(), "ai_examples": AI_EXAMPLES,
                                                     **_ai_left(request)})


@login_not_required
@require_POST
def rassenka_ai(request):
    """Оддий гап → энг мос 1–3 расценка ва сабаби, керак бўлса — аниқлаштирувчи савол.
    Кирганга — ўз чеклови; меҳмонга — IP бўйича кунлик чеклов (0 бўлса — «Кириб фойдаланинг»)."""
    from ai import service as AI
    from rassenka import aipick
    q = " ".join(request.POST.get("q", "").split())[:300]
    if len(q) < 3:
        return _ai_msg(request, q, "Ишни бир-икки сўз билан ёзинг.")
    if not AI.is_on():
        return _ai_msg(request, q, "Муҳандис AI ҳозир ўчиқ. Оддий қидирувдан фойдаланинг.")
    if not request.user.is_authenticated and not int(AI.conf("ai_anon_daily")):
        return _ai_msg(request, q, "Муҳандис AI — рўйхатдан ўтганларга. Кириб фойдаланинг, бу бепул.")
    if _limited(request):
        return _ai_msg(request, q, "Жуда кўп сўров бўлди. Бироздан кейин уриниб кўринг.", status=429)
    chat = request.POST.get("chat", "")
    chat = chat if re.fullmatch(r"[a-z0-9]{1,16}", chat) else ""
    res = aipick.choose(request.user, q, lang=getattr(request, "LANGUAGE_CODE", "uz-cyrl"), guest=_guest(request), chat=chat)
    _ai_log(request, res, chat)
    return render(request, "jobs/_rassenka_ai.html", {"res": res, "q": res.query.raw, **_ai_left(request)})


@require_POST
def rassenka_ai_vote(request):
    """«Тўғри» / «Нотўғри» баҳо. Битта жавобга 2 та «нотўғри» — кешдан ўчади (кейинги сафар AI қайта ўйлайди)."""
    from django.http import JsonResponse
    from ai.models import Answer, Vote
    from rassenka import smart
    p = request.POST
    q, pick, key = p.get("q", "")[:300], p.get("shifr", "")[:40], p.get("key", "")[:40]
    if not q or not Rate.objects.filter(shifr=pick).exists():
        return JsonResponse({"ok": False}, status=400)
    good = p.get("good") == "1"
    Vote.objects.update_or_create(
        task="rassenka", query=q, pick=pick, user=request.user,
        defaults={"key": key, "good": good, "better": p.get("better", "")[:40],
                  "stems": " ".join(smart.parse(q).stems)[:300]})
    if key and not good and Vote.objects.filter(key=key, good=False).values("user").distinct().count() >= 2:
        Answer.objects.filter(key=key).delete()
    return JsonResponse({"ok": True})
