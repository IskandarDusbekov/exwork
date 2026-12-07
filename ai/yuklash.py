"""Муҳандис AI: чатга бириктирилган файлларни фонда очиш (сўров узилиб қолмасин).

.xls → .xlsx (LibreOffice / Gnumeric) ва листларни таҳлил қилиш бир неча дақиқа олиши мумкин; сўров ичида қилинса —
прокси / gunicorn вақти тугаб, браузер «Файлларни юбориб бўлмади» дерди. Энди:

1. сўров файлларни ``MEDIA_ROOT/ai_upload/<token>/`` га сақлайди ва дарҳол «очиляпти» карточкасини қайтаради;
2. фон оқими ``ilova.narxlash`` ни бажаради (навбат — ``jobs.lo_queue``), натижа HTML'ини шу папкага ёзади;
3. браузер ``status`` ни сўраб туради: навбатда / очиляпти / тайёр (карточка) / хато (сабаби билан).

Ҳолат файлда — қайси сайт жараёни (gunicorn worker) жавоб берса ҳам бир хил кўради (Redis шарт эмас).
Синовда (``AI_UPLOAD_INLINE``) — шу сўровнинг ўзида."""
import json
import logging
import shutil
import threading
import time
import uuid
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections

log = logging.getLogger(__name__)
KEEP_SECONDS = 24 * 3600  # эски ҳолат папкалари шундан кейин ўчирилади


def root() -> Path:
    return Path(settings.MEDIA_ROOT) / "ai_upload"


def inline() -> bool:
    return bool(getattr(settings, "AI_UPLOAD_INLINE", False))


def _dir(token: str) -> Path:
    if not token or not token.replace("-", "").isalnum() or len(token) > 40:
        raise ValueError("token")
    return root() / token


def _write(d: Path, **state):
    tmp = d / "status.json.tmp"
    tmp.write_text(json.dumps({**state, "at": time.time()}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / "status.json")


def status(token: str, user_id) -> dict:
    """{"state": "wait"|"done"|"error"|"gone", "text": …, "html": …} — фақат ўз файллари."""
    try:
        d = _dir(token)
        st = json.loads((d / "status.json").read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"state": "gone", "text": "Юклаш топилмади — файлларни қайта бириктиринг."}
    if st.get("user") != user_id:
        return {"state": "gone", "text": "Юклаш топилмади."}
    out = {"state": st.get("state"), "text": st.get("text", "")}
    if st.get("state") == "done":
        try:
            out["html"] = (d / "result.html").read_text(encoding="utf-8")
        except OSError:
            out = {"state": "error", "text": "Натижани ўқиб бўлмади — қайта уриниб кўринг."}
    elif st.get("state") == "wait" and time.time() - st.get("at", 0) > 600:
        out = {"state": "error", "text": "Файлларни очиш жуда узоқ давом этди. Файлни .xlsx қилиб сақлаб, қайта юборинг."}
    return out


def _prune():
    try:
        now = time.time()
        for d in root().iterdir():
            if d.is_dir() and now - d.stat().st_mtime > KEEP_SECONDS:
                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


def start(user, files, render) -> str:
    """Файлларни сақлайди ва фон оқимини бошлайди. ``render(il) -> html`` — натижа карточкаси (сўровдан тайёрланган).
    Қайтаради: token."""
    _prune()
    token = uuid.uuid4().hex
    d = root() / token
    (d / "in").mkdir(parents=True, exist_ok=True)
    saved = []
    for i, f in enumerate(files):
        name = Path(f.name).name[:200] or f"file{i}"
        p = d / "in" / f"{i}_{name}"
        with open(p, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        saved.append((p, name))
    _write(d, user=user.pk, state="wait", text="Файллар очиляпти…")
    args = (token, user.pk, saved, render)
    if inline():
        _run(*args)
    else:
        threading.Thread(target=_run, args=args, daemon=True, name=f"ai-upload-{token[:8]}").start()
    return token


def _run(token, user_id, saved, render):
    from django.contrib.auth import get_user_model
    from django.core.files import File
    from jobs import lo_queue
    from . import ilova
    d = root() / token
    handles = []
    try:
        user = get_user_model().objects.get(pk=user_id)

        def waiting(busy_n, ahead, waited):  # LibreOffice навбати — чатда кўринсин
            if busy_n is not None:
                _write(d, user=user_id, state="wait", text=lo_queue.wait_text(busy_n, ahead, waited))
            else:
                _write(d, user=user_id, state="wait", text="Файллар очиляпти…")
        files = []
        for p, name in saved:
            fh = open(p, "rb")
            handles.append(fh)
            files.append(File(fh, name=name))
        with lo_queue.notify(waiting, max_wait=900):  # фонда — сўров вақтига боғлиқ эмас
            il = ilova.narxlash(user, files, queue=False)
        (d / "result.html").write_text(render(il), encoding="utf-8")
        _write(d, user=user_id, state="done")
    except Exception:  # noqa: BLE001 — фон оқими: хато чатда кўринсин, сайт йиқилмасин
        log.exception("ai upload %s", token)
        _write(d, user=user_id, state="error", text="Файлларни очиб бўлмади. Файл бузилмаганини текшириб, қайта юборинг.")
    finally:
        for fh in handles:
            fh.close()
        shutil.rmtree(d / "in", ignore_errors=True)  # create_batch ўзига кўчириб олган
        if not inline():  # фон оқимининг ўз уланиши; синовда — сўровнинг уланиши, ёпилмасин
            close_old_connections()
