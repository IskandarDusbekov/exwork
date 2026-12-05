"""Муҳандис AI саҳифаси: суҳбатлар рўйхати, суҳбат, хабар юбориш (файллар билан)."""
import datetime as dt
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import calc, engine
from .models import Attachment, Chat, Message

ALLOWED = {".xls", ".xlsx", ".xlsm"}
MAX_FILES = 10
DAILY = getattr(settings, "MUHANDIS_AI_DAILY", 150)  # битта фойдаланувчи кунига шунча савол (ходимлар — чексиз)

# Бўш суҳбатдаги таклифлар: (сарлавҳа, изоҳ, фойдаланувчи номидан ёзиладиган матн)
SUGGEST = [
    ("Сметани нархлаш", "Локал смета ва ресурс файлини юборинг — тизим нархлайди", "Шу файлларни нархлаб бер"),
    ("Ишларим ҳолати", "Қайси смета тайёр, қаерда нархланмаган қатор бор", "Сўнгги ишларим ҳолатини кўрсат"),
    ("Арматура массаси", "Диаметр ва узунлик бўйича — формуласи билан", "Ø12 арматура, 6 метрдан 150 дона — неча кг?"),
    ("Бетон ҳажми", "Пойдевор, плита, устун", "Лента пойдевор 48 м, эни 0,6 м, баландлиги 1,2 м — неча куб бетон?"),
    ("ҚҚС ҳисоби", "Қўшиш ёки ажратиш", "1 250 000 000 сўмдан ҚҚСни ажратиб бер"),
    ("Нарх базасидан", "Ресурснинг паст / ўрта / юқори нархи", "Цемент М400 нархи қанча?"),
]

CAPS = [
    ("upload", "Ҳужжат билан ишлайди", "Excel сметаларни қабул қилиб, нархлаш, текшириш ва йиғиш жараёнини ўзи бошлайди."),
    ("calculator", "Ҳисобни алгоритм қилади", "Масса, ҳажм, сарф, ҚҚС, фоизлар — тизим формуласи билан, қадамлари кўрсатилган ҳолда."),
    ("database", "Сизнинг маълумотингизни билади", "Ишларингиз ҳолати, нархланмаган қаторлар, офёрта ва далолатномалар."),
    ("message", "Оддий тилда тушунтиради", "Савол беринг — кейинги қадамни ва керакли бўлимни кўрсатади."),
]


def _chats(user):
    return Chat.objects.filter(owner=user).only("id", "title", "updated")[:60]


def _page(request, chat=None):
    msgs = list(chat.messages.all()) if chat else []
    return render(request, "muhandis/chat.html", {
        "nav": "ai", "chats": _chats(request.user), "chat": chat, "msgs_json": [_msg_json(m) for m in msgs],
        "suggest": SUGGEST, "caps": CAPS,
        "online": engine.configured(), "calc_count": len(calc.CALCS), "q": request.GET.get("q", "")[:2000]})


def index(request):
    return _page(request)


def chat_page(request, chat_id):
    return _page(request, get_object_or_404(Chat, pk=chat_id, owner=request.user))


@require_POST
def chat_delete(request, chat_id):
    chat = get_object_or_404(Chat, pk=chat_id, owner=request.user)
    import shutil
    shutil.rmtree(chat.dir, ignore_errors=True)
    chat.delete()
    return redirect("muhandis:index")


def _limit_hit(user) -> bool:
    if user.is_staff or not DAILY:
        return False
    key = f"muhandis:n:{user.pk}:{dt.date.today():%Y%m%d}"
    n = cache.get(key, 0)
    if n >= DAILY:
        return True
    cache.set(key, n + 1, 60 * 60 * 26)
    return False


def _save_files(chat, files):
    from panel import conf
    max_b = conf.get("max_upload_mb")
    out = []
    for f in files:
        ext = Path(f.name).suffix.lower()
        if ext not in ALLOWED:
            raise ValueError(f"{f.name}: фақат .xls, .xlsx, .xlsm файллар")
        if f.size > max_b:
            raise ValueError(f"{f.name}: файл жуда катта")
        a = Attachment(chat=chat, name=Path(f.name).name[:255], size=f.size)
        a.path = f"{a.id}{ext}"
        a.abs.parent.mkdir(parents=True, exist_ok=True)
        with open(a.abs, "wb") as fh:
            for chunk in f.chunks():
                fh.write(chunk)
        a.save()
        out.append(a)
    return out


def _msg_json(m: Message) -> dict:
    return {"role": m.role, "text": m.text, "cards": m.cards, "files": m.files}


@require_POST
def send(request):
    text = (request.POST.get("text") or "").strip()[:8000]
    files = request.FILES.getlist("files")
    if not text and not files:
        return JsonResponse({"ok": False, "error": "Савол ёзинг ёки файл бириктиринг."}, status=400)
    if len(files) > MAX_FILES:
        return JsonResponse({"ok": False, "error": f"Бир марта кўпи билан {MAX_FILES} та файл."}, status=400)
    chat_id = request.POST.get("chat")
    if chat_id:
        try:
            chat = Chat.objects.get(pk=chat_id, owner=request.user)
        except (Chat.DoesNotExist, ValidationError, ValueError):  # нотўғри UUID ҳам
            raise Http404
    else:
        chat = Chat(owner=request.user, title=(text or (files[0].name if files else ""))[:80])
        chat.save()
    if _limit_hit(request.user):
        return JsonResponse({"ok": False, "error": "Бугунги саволлар чегарасига етдингиз. Эртага давом этамиз."}, status=429)
    try:
        fresh = _save_files(chat, files)
    except ValueError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    um = Message.objects.create(chat=chat, role=Message.Role.USER, text=text,
                                files=[{"id": str(a.id), "name": a.name, "size": a.size} for a in fresh])
    pending = list(chat.attachments.filter(used=False).order_by("created"))
    run = engine.reply if engine.configured() else engine.offline_reply
    answer, cards = run(chat, request.user, text, fresh, pending)
    am = Message.objects.create(chat=chat, role=Message.Role.ASSISTANT, text=answer or "", cards=cards)
    chat.save()  # api ва updated
    return JsonResponse({"ok": True, "chat": str(chat.id), "url": reverse("muhandis:chat", args=[chat.id]),
                         "title": str(chat), "user": _msg_json(um), "assistant": _msg_json(am)})
