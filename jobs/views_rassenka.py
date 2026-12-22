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
from django.urls import reverse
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
AI_EXAMPLES = ["розетка накладной", "ғишт терим 380 мм", "бетон М200 нархи", "яширин ишлар далолатномаси намунаси"]  # i18n: ok
# Бўш суҳбатдаги таклиф карталари: (сарлавҳа, изоҳ, юбориладиган савол, белги, фақат кирганга).
# Савол ``pick`` бўлса — карта файл танлаш ойнасини очади (смета → нархлаш, ai/ilova.py).
AI_CARDS = [  # i18n: ok
    ("Сметани нархлаш", "Файлни бириктиринг — тизим ўзи нархлайди", "pick", "upload", True),
    ("Охирги сметам", "ҚҚС, топилмаган қаторлар, иш ҳақи / материал / ускуна", "охирги сметам ндс ва харажатлари", "sheet", True),
    ("Ишларим ҳолати", "Қайси смета тайёр, қаерда эътибор керак", "ишларим ҳолати", "list", True),
    ("Офёрта қолдиғи", "Шартнома, бажарилган, қолдиқ — объектлар бўйича", "офёрталарим қолдиғи", "building", True),
    ("Расценка топиш", "Ишни ўз сўзингиз билан ёзинг", "розетка накладной", "search", False),
    ("Материал нархи", "Заводлар, вилоятлар, чораклар бўйича", "бетон М200 нархи", "tag", False),
    ("Ҳисоб-китоб", "Ғишт, бетон, арматура, ҚҚС — формула билан", "10 м² деворга 380 мм нечта ғишт", "calculator", False),
    ("Шаблон", "Акт, Ф-2, далолатнома — Word/Excel файли", "яширин ишлар далолатномаси намунаси", "file", False),
]
# «Нима қила оламан» — умумий сўзлар билан (бўш суҳбат пастида)
AI_CAPS = [  # i18n: ok
    ("upload", "Ҳужжат билан ишлайди", "Смета файлларини қабул қилиб, нархлаш жараёнини ўзи бошлайди; офёрта ва далолатномаларни кўради."),
    ("calculator", "Ҳисобни алгоритм қилади", "Нарх, масса, ҳажм, ҚҚС, қолдиқ — тизим формуласи билан; AI рақам ўйлаб топмайди."),
    ("database", "Сизнинг ишларингизни билади", "Ишлар ҳолати, нархланмаган қаторлар, сводка — фақат ўзингизга кўринади."),
    ("book", "Оддий тилда тушунтиради", "Қурилиш саволига билим китобларидан жавоб, кейинги қадам ва керакли бўлим."),
]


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


def _found(res):
    """Расценка жавоби топилдими: танлов бор — ҳа; «топилмади» — йўқ; таништирув, ҳийла, чеклов, хато — ҳисобга кирмайди."""
    from rassenka import aipick
    if res.picks:
        return True
    if res.error or res.source == "intro" or res.note == aipick.TRICK:
        return None
    return False


def _ai_log(request, res, chat) -> int:
    """Ҳар савол-жавоб панелда кўринсин: AI/кеш жавобига жавоб қисқаси ёзилади; AI'сиз жавобга — «алгоритм» ёзуви.
    (Чеклов ёки хато — ai.service ўзи ёзган.) Қайтаради: ``ai.Call`` id (сигналлар шунга боғланади) ёки 0."""
    from ai.models import Call
    if res.call_id:
        Call.objects.filter(pk=res.call_id).update(answer=res.summary(), intent="rassenka", found=_found(res))
        return res.call_id
    if res.error:
        return 0
    member = request.user if request.user.is_authenticated else None
    c = Call.objects.create(user=member, guest="" if member else _guest(request), task="rassenka", status=Call.Status.ALGO,
                            query=res.query.raw[:300], chat=chat, answer=res.summary(), intent="rassenka",
                            found=_found(res))
    return c.pk


def _ai_route_log(request, q, route, chat) -> int:
    """Ҳали қурилмаган турдаги савол (нарх, шаблон…): пулсиз, журналда тури билан — панелда навбат кўринади."""
    from ai.models import Call
    member = request.user if request.user.is_authenticated else None
    c = Call.objects.create(user=member, guest="" if member else _guest(request), task="router", status=Call.Status.ALGO,
                            query=q[:300], chat=chat, intent=route.intent, answer={"source": "route", "intent": route.intent})
    return c.pk


def _ai_narx_log(request, q, nx, chat) -> int:
    from ai.models import Call
    member = request.user if request.user.is_authenticated else None
    c = Call.objects.create(user=member, guest="" if member else _guest(request), task="narx", status=Call.Status.ALGO,
                            query=q[:300], chat=chat, intent="narx", found=bool(nx.cards or nx.nb) if nx.words else None,
                            answer=nx.log())
    return c.pk


SKILLS = ("rassenka", "narx", "shablon", "savol", "hisob")


def _calc_resp(request, q, chat, calc):
    """Ҳисоб жавоби (ai/hisob.py): формула билан, AI'сиз (ёки AI фақат рақамларни ажратган — унинг ёзуви янгиланади)."""
    from ai.models import Call
    if calc.call_id:
        Call.objects.filter(pk=calc.call_id).update(answer=calc.log(), intent="hisob", found=calc.ready)
        call = calc.call_id
    else:
        member = request.user if request.user.is_authenticated else None
        call = Call.objects.create(user=member, guest="" if member else _guest(request), task="hisob",
                                   status=Call.Status.ALGO, query=q[:300], chat=chat, intent="hisob",
                                   found=calc.ready, answer=calc.log()).pk
    return render(request, "jobs/_rassenka_ai.html", {"calc": calc, "q": q, "call_id": call, "sug": calc.followups,
                                                      **_ai_left(request)})


def _general(request, q, route, chat, books, rassenka=None, deep=False, history=()):
    """Умумий савол. Аввал **тезкор жавоб** (``ai.tezkor``, арзон модель, ҳамма кирганларга) — 1–3 гап ва «Батафсил»
    тугмаси. «Батафсил» (``deep``): Pro — кўргазмали ``ai.tushuntir`` (чизма), бошқаларга — матнли батафсил.
    Китоб бўлими топилса — AI жавоби шунга асосланади; AI ёпиқ ёки чеклов тугаган бўлса — бўлимнинг ўзи (AI'сиз).
    Ҳеч бири бўлмаса — None (чақирган жой ўз жавобини беради).
    ``rassenka`` — аввал расценка қидирилиб топилмаган бўлса (журналда шу савол битта ёзув бўлиб қолади).
    ``history`` — суҳбат тарихи (``ai.kontekst.dialog``): «бу коэффициент…» олдинги жавобга ишора қилса."""
    from ai import kitob, tezkor, tushuntir
    from tnbaza import aiseek
    pro = tushuntir.allowed(request.user)
    tn = []
    if aiseek.allowed(request.user):  # ШНК техник қисми (TN, панел ``ai_tn``); давомли саволда — олдинги савол билан
        tn = aiseek.find_points(q) or (aiseek.find_points(f"{history[-1][0]} {q}") if history else [])
    deep = deep or tezkor.wants_deep(q)
    if not (deep and pro and route.intent == "savol") and tezkor.allowed(request.user):
        tz = tezkor.answer(request.user, q, deep=deep, lang=getattr(request, "LANGUAGE_CODE", "uz-cyrl"),
                           guest=_guest(request), chat=chat, books=books, tn=tn,
                           history=history)
        if not tz.error or (not books and rassenka is None):
            from ai.models import Call
            call = tz.call_id
            if call:
                Call.objects.filter(pk=call).update(answer=tz.log(), intent=route.intent,
                                                    found=bool(tz.answer or tz.sections))
            if not tz.error:
                kitob.mark_used(books)
            kb = [{"b": h.bolim, "html": kitob.render(kitob.excerpt(h.bolim.body, 1600))} for h in books[:1]] if not tz.error else []
            return render(request, "jobs/_rassenka_ai.html", {"tz": tz, "kb_more": kb, "q": q, "call_id": call, "pro": pro,
                                                              "sug": tz.followups, **_ai_left(request)})
        if rassenka is not None and not books:
            return None
    if route.intent == "savol" and pro and (deep or not tezkor.allowed(request.user)):
        tu = tushuntir.answer(request.user, q, lang=getattr(request, "LANGUAGE_CODE", "uz-cyrl"), chat=chat, books=books,
                              tn=tn, history=history)
        if tu.error and rassenka is not None:
            return None
        from ai.models import Call
        call = tu.call_id
        if call:
            Call.objects.filter(pk=call).update(answer=tu.log(), intent="savol", found=bool(tu.blocks or tu.answer))
        if not tu.error:
            kitob.mark_used(books)
        # AI жавоби остида китобнинг ўз матни ҳам: AI қайта ёзганда адашса ҳам, текширилган матн кўриниб турсин
        kb = [{"b": h.bolim, "html": kitob.render(kitob.excerpt(h.bolim.body, 1600))} for h in books[:1]] if not tu.error else []
        return render(request, "jobs/_rassenka_ai.html", {"tu": tu, "kb_more": kb, "q": q, "call_id": call,
                                                          "sug": tu.followups, **_ai_left(request)})
    if books:  # китобда бор — бўлимнинг ўзи, AI'сиз ва пулсиз
        kitob.mark_used(books)
        call = _ai_kitob_log(request, q, route, books, chat)
        kb = [{"b": h.bolim, "html": kitob.render(kitob.excerpt(h.bolim.body))} for h in books]
        return render(request, "jobs/_rassenka_ai.html", {"kb": kb, "q": q, "call_id": call,
                                                          "sug": [f"{h.bolim.title} ҳақида батафсил" for h in books[1:]],
                                                          **_ai_left(request)})
    return None


def _switch(request, current) -> list:
    """Топилмаганда «бошқа йўл билан» тугмалари: савол турини одам ўзи танлайди (йўналтирувчи адашган бўлса)."""
    from ai import tushuntir
    out = [("rassenka", "Расценка сифатида", "search"), ("narx", "Нархини қидириш", "tag"),
           ("shablon", "Шаблон сифатида", "file")]
    if tushuntir.allowed(request.user):
        out.append(("savol", "Тушунтириб бер", "sparkles"))
    return [{"skill": k, "label": lb, "icon": ic} for k, lb, ic in out if k != current]


def _ai_kitob_log(request, q, route, books, chat) -> int:
    from ai.models import Call
    member = request.user if request.user.is_authenticated else None
    c = Call.objects.create(user=member, guest="" if member else _guest(request), task="kitob", status=Call.Status.ALGO,
                            query=q[:300], chat=chat, intent=route.intent, found=True,
                            answer={"source": "kitob", "books": [h.bolim.pk for h in books],
                                    "titles": [h.bolim.title for h in books]})
    return c.pk


def _route_links(route, q) -> list:
    """Тайёр саҳифаларга ҳавола (савол белгилари ташланган қидирув билан)."""
    from ai import router
    words = router.search_words(q)
    qs = f"?{urlencode({'q': words})}" if words else ""
    if route.intent == "narx":
        return [{"url": reverse("katalog_public") + qs, "label": "Каталогдан нархини қидириш", "icon": "tag"}]
    if route.intent == "shablon":
        return [{"url": reverse("shablon_list") + qs, "label": "Шаблонлар кутубхонасидан қидириш", "icon": "file"}]
    return []


@login_not_required
@require_safe
def rassenka_ai_page(request):
    """«Муҳандис AI» саҳифаси: чапда суҳбатлар тарихи (браузерда), ўнгда чат. Меҳмонга — кунига бир-икки савол
    (панелда ``ai_anon_daily``), кейин «рўйхатдан ўтинг». ``?q=`` — «Расценкалар»даги матн майдонга тушади."""
    q = " ".join(request.GET.get("q", "").split())[:300]
    member = request.user.is_authenticated
    cards = [list(c) for c in AI_CARDS if member or not c[4]]
    if member:  # «Охирги сметам» — шу одамнинг охирги тайёр сметаси номи билан
        from .models import Job
        j = Job.objects.filter(owner=request.user, status=Job.Status.DONE).order_by("-created").only(
            "local_name", "batch_label").first()
        for c in cards:
            if c[2].startswith("охирги сметам") and j:
                c[1] = f"«{(j.batch_label or j.local_name)[:40]}» — ҚҚС, топилмаганлар, харажатлар"
    return render(request, "jobs/rassenka_ai.html", {"q": q, "ai_on": _ai_on(), "ai_examples": AI_EXAMPLES,
                                                     "ai_cards": cards, "ai_caps": AI_CAPS, "ai_try": _ai_try(request.user),
                                                     **_ai_left(request)})


def _ai_try(user) -> list:
    """Бўш экрандаги «Сўраб кўринг» саволлари: ҳар тур бўйича биттадан, шу одамга очиқ манбалар билан."""
    from tnbaza import aiseek
    out = [("search", "Расценка", "ғишт терим 380 мм ташқи девор"),
           ("tag", "Нарх", "бетон М300 нархи Тошкентда"),
           ("calculator", "Ҳисоб", "10 м² деворга 380 мм нечта ғишт"),
           ("book", "Тушунтириш", "гидроизоляция қандай кетма-кетликда қилинади")]
    if aiseek.allowed(user):
        out.insert(3, ("layers", "ШНК", "тор шароитда ишлаш коэффициенти"))
    return out


@login_not_required
@require_POST
def rassenka_ai(request):
    """Оддий гап → энг мос 1–3 расценка ва сабаби, керак бўлса — аниқлаштирувчи савол.
    Кирганга — ўз чеклови; меҳмонга — IP бўйича кунлик чеклов (0 бўлса — «Кириб фойдаланинг»)."""
    from ai import service as AI
    from ai import router
    from rassenka import aipick
    q = " ".join(request.POST.get("q", "").split())[:300]
    files = request.FILES.getlist("files")[:10]
    if files and len(q) < 3:
        q = "Шу файлларни нархлаб бер"  # i18n: ok — фақат файл юборилди
    if len(q) < 3:
        return _ai_msg(request, q, "Ишни бир-икки сўз билан ёзинг.")
    if files and not request.user.is_authenticated:
        return _ai_msg(request, q, "Сметани нархлаш учун тизимга киринг — бу бепул.")
    if not AI.is_on():
        return _ai_msg(request, q, "Муҳандис AI ҳозир ўчиқ. Оддий қидирувдан фойдаланинг.")
    if not request.user.is_authenticated and not int(AI.conf("ai_anon_daily")):
        return _ai_msg(request, q, "Муҳандис AI — рўйхатдан ўтганларга. Кириб фойдаланинг, бу бепул.")
    if _limited(request):
        return _ai_msg(request, q, "Жуда кўп сўров бўлди. Бироздан кейин уриниб кўринг.", status=429)
    chat = request.POST.get("chat", "")
    chat = chat if re.fullmatch(r"[a-z0-9]{1,16}", chat) else ""
    skill = request.POST.get("skill", "")
    # ўз иши: бириктирилган файллар → нархлаш, «ишларим», смета натижаси, техназор — AI'сиз (ai/ilova.py)
    if request.user.is_authenticated and not skill:
        from ai import ilova
        kind = ilova.detect(q, files)
        if kind:
            from ai.models import Call
            left = _ai_left(request)
            user = request.user

            def card(il):
                call = Call.objects.create(user=user, task="ilova", status=Call.Status.ALGO, query=q[:300],
                                           chat=chat, intent="ilova", found=not il.error, answer=il.log()).pk
                return {"il": il, "q": q, "call_id": call, "sug": il.sug, "user": user, **left}
            if kind == "narxlash":
                from ai import yuklash
                if not yuklash.inline():
                    # файлларни очиш (.xls ўгириш) — фонда: сўров дарҳол қайтади, чат ҳолатни сўраб туради
                    from django.template.loader import render_to_string
                    token = yuklash.start(user, files, lambda il: render_to_string("jobs/_rassenka_ai.html", card(il)))
                    return render(request, "jobs/_ai_yuklash.html", {"token": token, "files": [f.name for f in files], **left})
            il = ilova.answer(request.user, kind, q, files)
            return render(request, "jobs/_rassenka_ai.html", card(il))
    deep = request.POST.get("mode", "") == "deep"  # «Батафсил» тугмаси
    # суҳбат контексти: вилоят эслаб қолинади; «Самарқандда-чи?», «380 мм бўлса-чи», «нархи қанча?» — олдингиси билан
    from ai import kontekst
    ctx = kontekst.load(request.user, _guest(request), chat)
    if not skill:
        fu = kontekst.followup(q, ctx)
        if fu:
            q, skill, request.ai_followup = fu
    # «Бошқа йўл билан» тугмаси: одам савол турини ўзи танлади
    route = router.Route(skill, skill in router.READY) if skill in SKILLS else router.route(q)
    if skill in ("", "hisob"):  # ҳисоб-китоб: формула билан, AI'сиз; тур топилмаса — арзон AI фақат рақамларни ажратади
        from ai import hisob, tezkor
        calc = hisob.parse(q)
        if skill == "hisob" or hisob.strong(q, calc) or (route.intent == "hisob" and calc.kind):
            return _calc_resp(request, q, chat, calc)
        if route.intent == "hisob" and not calc.kind and tezkor.allowed(request.user):
            calc = hisob.extract(request.user, q, guest=_guest(request), chat=chat)
            if calc.kind or calc.error:
                return _calc_resp(request, q, chat, calc)
    if route.intent == "narx":  # нарх — каталог ва нарх базасидан, AI'сиз (чеклов ейилмайди)
        from ai import narx
        nx = narx.answer(request.user, q, region_hint=ctx.region)
        call = _ai_narx_log(request, q, nx, chat)
        found = bool(nx.cards or nx.nb)
        return render(request, "jobs/_rassenka_ai.html", {"nx": nx, "q": q, "call_id": call, "sug": nx.sug,
                                                          "switch": [] if found else _switch(request, "narx"),
                                                          **_ai_left(request)})
    if route.intent == "shablon":  # шаблон — кутубхонадан, AI'сиз (чеклов ейилмайди)
        from ai import hujjat
        hj = hujjat.answer(request.user, q)
        member = request.user if request.user.is_authenticated else None
        from ai.models import Call
        call = Call.objects.create(user=member, guest="" if member else _guest(request), task="shablon",
                                   status=Call.Status.ALGO, query=q[:300], chat=chat, intent="shablon",
                                   found=bool(hj.cards) if hj.words else None, answer=hj.log()).pk
        return render(request, "jobs/_rassenka_ai.html", {"hj": hj, "q": q, "call_id": call,
                                                          "switch": [] if hj.cards else _switch(request, "shablon"),
                                                          **_ai_left(request)})
    if route.intent in ("savol", "hisob", "resurs"):  # умумий савол: китоб бўлими ва/ёки Pro кўргазмали жавоби
        from ai import kitob
        resp = _general(request, q, route, chat, kitob.find(q), deep=deep, history=kontekst.dialog(q, ctx))
        if resp:
            return resp
    if not route.ready:  # шаблон… — ҳали кўникма йўқ: ҳавола ва «расценка сифатида қидириш», пулсиз
        call = _ai_route_log(request, q, route, chat)
        return render(request, "jobs/_rassenka_ai.html", {"route": route, "links": _route_links(route, q), "q": q,
                                                          "call_id": call, **_ai_left(request)})
    res = aipick.choose(request.user, q, lang=getattr(request, "LANGUAGE_CODE", "uz-cyrl"), guest=_guest(request), chat=chat)
    call = _ai_log(request, res, chat)
    from tnbaza import aiseek
    tn_card = aiseek.rate_card(res.picks[0].rate.shifr) if res.picks and aiseek.allowed(request.user) else None
    lost = not res.picks and not res.ask and not res.error and res.source != "intro"
    if lost and not route.sure:  # иш номи эмас экан: китобдан ёки Pro'га тушунтириш («mhisobot'ни ким яратган?»)
        from ai import kitob
        resp = _general(request, q, router.Route("savol", False), chat, kitob.find(q), rassenka=res,
                        history=kontekst.dialog(q, ctx))
        if resp:
            return resp
    return render(request, "jobs/_rassenka_ai.html", {"res": res, "q": res.query.raw, "call_id": call, "tn_card": tn_card,
                                                      "switch": _switch(request, "rassenka") if lost else [],
                                                      **_ai_left(request)})


def _save_signal(request, call_id, kind, value) -> bool:
    """Сигнал фақат шу одамнинг ўз жавобига (``ai.Call``) ва шу жавобда кўрсатилган шифрга ёзилади."""
    from ai.models import Call, Signal
    if not str(call_id).isdigit():
        return False
    mine = {"user": request.user} if request.user.is_authenticated else {"user": None, "guest": _guest(request)}
    call = Call.objects.filter(pk=int(call_id), **mine).only("id", "answer").first()
    if call is None:
        return False
    ans = call.answer or {}
    shown = [x.get("shifr") for x in ans.get("picks", [])]
    # нарх жавоби: «c2» — каталогдаги 2-карта, «n1» — нарх базасидаги 1-қатор
    shown += [f"c{i}" for i in range(1, len(ans.get("cards", [])) + 1)]
    nb = [f"n{i}" for i in range(1, len(ans.get("nb", [])) + 1)]
    nb += [f"s{i}" for i in range(1, len(ans.get("docs", [])) + 1)]  # шаблон жавоби: «s1» — 1-шаблон
    if ans.get("source") == "hisob":
        nb.append("h1")  # ҳисоб натижаси (нусха, баҳо)
    if ans.get("source") in ("tushuntir", "tezkor"):
        nb.append("t1")  # тушунтириш жавобининг ўзи
    nb += [f"k{pk}" for pk in ans.get("books", [])]  # китоб бўлими (id)
    if value in shown:
        rank = int(value[1:]) if value[:1] == "c" and value[1:].isdigit() else shown.index(value) + 1
    elif value in nb:
        rank = 1 if value[:1] in "tkh" else int(value[1:])
    elif value in ans.get("others", []):
        rank = 0
    else:
        return False
    if kind in (Signal.Kind.GOOD, Signal.Kind.BAD):  # баҳо ўзгарса — эскиси ўчади
        Signal.objects.filter(call=call, value=value, kind__in=(Signal.Kind.GOOD, Signal.Kind.BAD)).exclude(kind=kind).delete()
    Signal.objects.get_or_create(call=call, kind=kind, value=value, defaults={"rank": rank})
    return True


@require_POST
def rassenka_ai_price(request, batch_id):
    """Чатнинг ўзида нархлашни бошлаш (ai/ilova.py → start): танланган нарх манбаи билан, фонда. Жавоб — JSON:
    жараённи кўриш манзили (``batch_progress``) ва тугагач натижа карточкаси (``rassenka_ai_result``)."""
    from django.http import JsonResponse
    from ai import ilova
    from jobs.models import Batch
    batch = get_object_or_404(Batch, pk=batch_id, owner=request.user, project__isnull=True)
    error = ilova.start(request.user, batch, request.POST.get("source", ""), request.POST)
    if error:
        return JsonResponse({"ok": False, "error": error, "url": reverse("batch", args=[batch.id])}, status=400)
    return JsonResponse({"ok": True, "progress": reverse("batch_progress", args=[batch.id]),
                         "result": reverse("rassenka_ai_result", args=[batch.id])})


@require_POST
def rassenka_ai_clientlog(request):
    """Чатда браузер томонидаги хато (файлни юбориб / ўқиб бўлмади) — сервер журналига (панел → «Тизим»), сабабини
    кўриш учун: файл номи, ҳажми, хато тури. Фойдаланувчига 10 дақиқада кўпи билан 20 та."""
    import logging
    from django.http import JsonResponse
    key = f"ai:clientlog:{request.user.pk}"
    n = cache.get(key, 0)
    if n < 20:
        cache.set(key, n + 1, 600)
        logging.getLogger("ai.chat").warning("Муҳандис AI (браузер): %s | %s", request.POST.get("kind", "")[:40],
                                             request.POST.get("detail", "")[:600], extra={"request": request})
    return JsonResponse({"ok": True})


@require_safe
def rassenka_ai_upload(request, token):
    """Фонда очилаётган файллар ҳолати (ai/yuklash.py): JSON {state, text, html}."""
    from django.http import JsonResponse
    from ai import yuklash
    return JsonResponse(yuklash.status(token, request.user.pk))


@require_safe
def rassenka_ai_result(request, batch_id):
    """Нархлаш натижаси чат учун (HTML бўлак): сумма, сводка, топилмаганлар ва таклифлар — AI'сиз."""
    from ai import ilova
    from jobs.models import Batch
    batch = get_object_or_404(Batch, pk=batch_id, owner=request.user)
    return render(request, "jobs/_ai_natija.html", ilova.result(request.user, batch))


@login_not_required
@require_POST
def rassenka_ai_signal(request):
    """Жавобдан кейинги ҳаракат (нусхалаш, очиш) — кўринмас баҳо. Фақат шу одамнинг ўз жавобига ва фақат шу жавобда
    кўрсатилган шифрга ёзилади (бошқа ёзувларни бузиб бўлмайди); бир хил ҳаракат бир марта."""
    from django.http import JsonResponse
    from ai.models import Signal
    p = request.POST
    kind, value = p.get("kind", ""), p.get("value", "")[:40]
    if kind not in (Signal.Kind.COPY, Signal.Kind.OPEN, Signal.Kind.DOWN, Signal.Kind.GOOD, Signal.Kind.BAD):
        return JsonResponse({"ok": False}, status=400)
    if _limited(request):
        return JsonResponse({"ok": False}, status=429)
    if not _save_signal(request, p.get("call", ""), kind, value):
        return JsonResponse({"ok": False}, status=400)
    return JsonResponse({"ok": True})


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
    _save_signal(request, p.get("call", ""), "good" if good else "bad", pick)
    return JsonResponse({"ok": True})
