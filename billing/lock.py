"""Очилмаган смета (пулли режим): натижанинг бошидаги бир қисми (панелда, стандарт 25%) очиқ, қолган нарх ва
суммалар, жами, НДС ва сводка — **сохта** рақам (саҳифада хира).

Қоида: ҳақиқий рақам браузерга умуман бормайди — HTML, JSON ва Excel кўринишида ҳам. Хира қилиш (CSS) фақат
кўриниш учун; F12 ёки саҳифа манбасида сохта рақамлар туради. Сохта рақам ҳақиқийсига боғлиқ эмас (ҳатто хонаси
ҳам) — ундан ҳеч нарса чиқариб бўлмайди; бир смета учун доим бир хил (саҳифа янгиланганда «сакрамасин»).

Очиш — ``gate.check`` (юклаб олиш билан бир хил калит ``job:<id>``): бир марта очилгани — ҳамма нарса, Excel ҳам.
Пулли режим ўчиқ, ходим ёки аввал очилган — ҳеч нарса яширилмайди."""
import copy
import hashlib
import math
import re
from typing import Iterable, Optional

from . import services as bs
from .models import Unlock

ROW_MONEY = ("g", "h", "suggested_price", "near_sum")
PRICE_COL = 7  # G — нарх; G дан ўнгдагилари (H, I…M, қўшимча устунлар) — суммалар
# матн ичидаги пул: «12 345 678,90», «1234567,8», «150000»
MONEY_TEXT = re.compile(r"\d{1,3}(?:[  ]\d{3})+(?:[.,]\d+)?|\d{4,}[.,]\d+|\d{5,}")


def share() -> int:
    from panel import conf
    return max(0, min(100, int(conf.get("billing_preview_pct"))))


def _unlocked(user) -> dict:
    """Шу фойдаланувчи очган сметалар: ``{"job:<id>": тўланган қатор}`` — сўров давомида бир марта ўқилади."""
    got = getattr(user, "_lk_unlocked", None)
    if got is None:
        got = bs.paid_rows(user)
        user._lk_unlocked = got
    return got


def opened(paid: dict, job) -> bool:
    """Очилган ва шундан бери катталашмаган (тўланган қатор ≥ ҳозирги)."""
    k = bs.job_key(job.id)
    return k in paid and paid[k] >= int(getattr(job, "rows_done", 0) or 0)


def active(user) -> bool:
    """Шу фойдаланувчига умуман яшириш борми (пулли режим, ходим эмас)."""
    return bool(user is not None and getattr(user, "is_authenticated", False) and bs.enabled() and not bs.exempt(user))


def locked(user, job) -> bool:
    if job is None or getattr(job, "status", None) != "done" or not active(user):
        return False
    return not opened(_unlocked(user), job)


def any_locked(user, jobs: Iterable) -> bool:
    """Рўйхатдаги бирорта нархланган смета очилмаган — жами сумма ҳам ёпиқ."""
    if not active(user):
        return False
    return any(locked(user, j) for j in jobs)


def forget(user):
    """Очгандан кейин (шу сўровнинг ўзида) қайта ўқилсин."""
    if hasattr(user, "_lk_unlocked"):
        del user._lk_unlocked


# ---------------- сохта рақам ----------------
def fake(seed, *parts, lo: float = 1e4, hi: float = 5e7) -> int:
    """``lo``…``hi`` орасида (логарифмик текис), юзликкача яхлит; ``seed`` ва ``parts`` бўйича доим бир хил."""
    h = hashlib.sha256("|".join(map(str, (seed,) + parts)).encode()).digest()
    u = int.from_bytes(h[:8], "big") / 2 ** 64
    x = math.exp(math.log(lo) + u * (math.log(hi) - math.log(lo)))
    return int(round(x, -2)) if x >= 1000 else int(round(x))


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fake_text(seed, text: str, *parts) -> str:
    """Матн ичидаги пул рақамлари — сохтасига (бўшлиқ билан, вергулли)."""
    def sub(m):
        n = fake(seed, "t", m.start(), *parts, lo=1e5, hi=5e9)
        return f"{n:,}".replace(",", " ") + (",00" if re.search(r"[.,]\d+$", m.group(0)) else "")
    return MONEY_TEXT.sub(sub, text)


# ---------------- натижа (``job.result``) ----------------
def cut(res: dict) -> tuple:
    """(охирги очиқ қатор рақами, очиқ ресурс қаторлари, жами ресурс қаторлари). Тартиб — сметадагидек."""
    rows = sorted(r["row"] for r in (res or {}).get("rows", []) if r.get("name") and isinstance(r.get("row"), int))
    n = len(rows)
    k = min(n, math.ceil(n * share() / 100)) if n else 0
    return (rows[k - 1] if k else 0), k, n


def seed_of(job) -> str:
    return f"lk:{job.id}"


def mask_result(job, res: Optional[dict] = None) -> dict:
    """``res`` (стандарт — ``job.result``) нинг нусхаси: очиқ қисмдан кейинги қаторларда нарх ва суммалар, ҳамма
    жамилар — сохта. Асл натижага тегилмайди (сақланмасин!). ``_lock`` — очиқ қисм ҳақида."""
    res = copy.deepcopy(job.result if res is None else res)
    last, shown, total = cut(res)
    seed = seed_of(job)
    for r in res.get("rows", []):
        if not isinstance(r.get("row"), int) or r["row"] <= last:
            continue
        r["_lk"] = True
        for k in ROW_MONEY:
            if _num(r.get(k)):
                lo, hi = (1e3, 5e6) if k in ("g", "suggested_price") else (1e4, 5e7)
                r[k] = fake(seed, r["row"], k, lo=lo, hi=hi)
        near = r.get("near")
        if isinstance(near, dict) and _num(near.get("price")):
            r["near"] = {**near, "price": fake(seed, r["row"], "near", lo=1e3, hi=5e6)}
    totals = res.get("totals") or {}
    for k, v in list(totals.items()):
        if _num(v):
            totals[k] = fake(seed, "total", k, lo=1e7, hi=5e10)
    res["_lock"] = {"last": last, "shown": shown, "total": total}
    return res


def fake_total(seed) -> int:
    """Рўйхатлардаги жами («Всего с НДС») ўрнига."""
    return fake(seed, "list", lo=1e8, hi=5e10)


# ---------------- Excel кўриниши (``xlview.render``) ----------------
def sheet_mask(job) -> dict:
    """Нархланган смета кўриниши учун: қайси катак яширилади (``xlview.render(mask=…)``)."""
    res = job.result or {}
    last, _shown, _total = cut(res)
    rows = [r["row"] for r in res.get("rows", []) if isinstance(r.get("row"), int)]
    return {"show": frozenset(r for r in rows if r <= last), "res_rows": frozenset(rows),
            "first": min(rows) if rows else 0, "seed": seed_of(job), "key": f"lk{last}"}


def hides(mask: dict, main: bool, r: int, c: int) -> bool:
    """Шу катакдаги рақам (ёки матндаги пул) яшириладими. ``main`` — смета листи (бошқа листлар — ҳаммаси)."""
    if not main:
        return True
    if r in mask["show"]:
        return False
    if r in mask["res_rows"] or r < mask["first"]:
        return c >= PRICE_COL  # ресурс ва сарлавҳа қаторларида номи, бирлиги, миқдори очиқ — нарх ва сумма ёпиқ
    return True  # бўлим жамлари, «Итого», сводка


def hides_text(mask: dict, main: bool, r: int, c: int) -> bool:
    """Матндаги пул («Сметная стоимость 12 345 тыс. сум» — одатда сарлавҳада, A устунида): ресурс қаторининг
    коди ва номидан ташқари ҳамма жойда."""
    if not main:
        return True
    if r in mask["show"]:
        return False
    if r in mask["res_rows"]:
        return c >= PRICE_COL
    return True


# ---------------- очилмаган ишлар чегараси ----------------
UNOPENED_DAYS = 30


def unopened(user, now=None) -> int:
    """Охирги 30 кунда нархланиб, ичида очилмаган сметаси бор ишлар (папка, объект ёки алоҳида смета) сони."""
    from datetime import timedelta

    from django.utils import timezone

    from jobs.models import Job
    from .models import Seen
    since = (now or timezone.now()) - timedelta(days=UNOPENED_DAYS)
    keys = _unlocked(user)
    roots = {tuple(r.split(":", 1)) for r in Seen.objects.filter(user=user, created__gte=since).values_list("root", flat=True)}
    for jid, bid, pid, rows in Job.objects.filter(owner=user, status="done", created__gte=since).values_list(
            "id", "batch_id", "batch__project_id", "rows_done"):
        k = bs.job_key(jid)
        if k not in keys or keys[k] < (rows or 0):
            roots.add(_root(jid, bid, pid))
    return len(roots)


def _root(jid, bid, pid) -> tuple:
    return ("p", str(pid)) if pid else ("b", str(bid)) if bid else ("j", str(jid))


def on_job_delete(sender, instance, **kw):
    """Смета ўчиряпти (ўзи, объекти ёки папкаси билан): очилмаган бўлса — ``Seen`` (чегарада 30 кун саналади)."""
    job = instance
    if getattr(job, "status", None) != "done" or not job.owner_id:
        return
    owner = job.owner
    if not locked(owner, job):
        return
    from jobs.models import Batch

    from .models import Seen
    pid = Batch.objects.filter(pk=job.batch_id).values_list("project_id", flat=True).first() if job.batch_id else None
    Seen.objects.get_or_create(user=owner, root=":".join(_root(job.id, job.batch_id, pid)))


def upload_block(user) -> str:
    """Янги иш юклаш ёпиқ бўлса — сабаби (матн), очиқ бўлса — бўш. Бир файлни қатор тартибини алмаштириб
    қайта-қайта юклаб, ҳар сафар бошқа 25% ини кўришга қарши."""
    from django.utils.translation import gettext as _

    from panel import conf
    if not active(user):
        return ""
    limit = int(conf.get("billing_unopened_max"))
    if not limit:
        return ""
    n = unopened(user)
    if n < limit:
        return ""
    return _("Охирги {0} кунда {1} та иш нархланиб, очилмай турибди (чегара — {2} та). Янгисини юклашдан олдин "
             "биронтасини очинг — смета саҳифасидаги «Очиш» тугмаси.").format(UNOPENED_DAYS, n, limit)
