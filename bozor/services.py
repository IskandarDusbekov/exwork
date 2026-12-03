# i18n: ok-file — хато матнлари jobs/views_bozor.py да таржима қилинади (калит орқали)
"""Бозор: очиқлик калити, «сайт орқали N та иш» белгиси, форма текшируви."""
import re

from django.core.cache import cache

from resbase.regions import REGION_LABELS

from .models import CATEGORIES, KINDS, Listing

PHONE_RE = re.compile(r"^\+?998\d{9}$")
TG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
LINK_RE = re.compile(r"(https?://|www\.|t\.me/)", re.I)


def is_open() -> bool:
    from panel import conf
    return bool(conf.get("bozor_open"))


def work_count(user_id) -> int:
    """«Сайт орқали N та иш»: нархланган сметалар + тайёр техназор объектлари (тизим ўзи билади, кеш 1 соат)."""
    if not user_id:
        return 0
    key = f"bozor:works:{user_id}"
    n = cache.get(key)
    if n is None:
        from jobs.models import Job
        from texnazor.models import SiteObject
        n = (Job.objects.filter(owner_id=user_id, status=Job.Status.DONE).count()
             + SiteObject.objects.filter(owner_id=user_id, status=SiteObject.Status.READY).count())
        cache.set(key, n, 3600)
    return n


def clean_phone(s: str) -> str:
    d = re.sub(r"[^\d+]", "", s or "")
    if d and not d.startswith("+"):
        d = ("+998" + d) if len(d) == 9 else ("+" + d)
    return d


def clean_tg(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"^(https?://)?(t\.me/|telegram\.me/)", "", s, flags=re.I)
    return s.lstrip("@").strip("/")


def validate(data) -> tuple[dict, list]:
    """POST → (тоза қийматлар, хато калитлари). Хато калитлари: title, description, kind, category, region,
    contact, phone, telegram, link."""
    v = {
        "kind": data.get("kind", ""), "category": data.get("category", ""),
        "category_other": " ".join(data.get("category_other", "").split())[:60],
        "title": " ".join(data.get("title", "").split())[:120],
        "description": (data.get("description", "") or "").strip()[:3000],
        "region": data.get("region", ""), "remote": data.get("remote") == "1",
        "price": " ".join(data.get("price", "").split())[:80], "term": " ".join(data.get("term", "").split())[:80],
        "phone": clean_phone(data.get("phone", "")), "telegram": clean_tg(data.get("telegram", "")),
        "days": _int(data.get("days"), max_days()),
    }
    if v["days"] not in day_choices():
        v["days"] = max_days()
    err = []
    if v["kind"] not in dict(KINDS):
        err.append("kind")
    if v["category"] not in dict(CATEGORIES):
        err.append("category")
    if v["category"] == "boshqa":
        if len(v["category_other"]) < 3:
            err.append("category_other")
    else:
        v["category_other"] = ""
    if len(v["title"]) < 8:
        err.append("title")
    if len(v["description"]) < 30:
        err.append("description")
    if v["region"] and v["region"] not in REGION_LABELS:
        err.append("region")
    if not v["phone"] and not v["telegram"]:
        err.append("contact")
    if v["phone"] and not PHONE_RE.match(v["phone"]):
        err.append("phone")
    if v["telegram"] and not TG_RE.match(v["telegram"]):
        err.append("telegram")
    if LINK_RE.search(v["title"] + " " + v["description"] + " " + v["price"]):
        err.append("link")  # ҳаволалар — спам; алоқа фақат телефон/Telegram майдонида
    return v, err


def _int(x, default: int) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def max_days() -> int:
    from panel import conf
    return conf.get("bozor_max_days")


def day_choices() -> list[int]:
    """Эгаси танлайдиган муддатлар: 2 … энг кўпи (панелда)."""
    return list(range(2, max(2, max_days()) + 1))


def log_hit(request, kind, listing=None, q="", results=None, once="") -> bool:
    """Статистикага битта воқеа. Ходимлар ёзилмайди. ``once`` берилса — шу киши шу калит билан кунига бир марта."""
    from accounts.throttle import client_ip

    from .models import Hit
    user = request.user if request.user.is_authenticated else None
    if user and user.is_staff:
        return False
    if once:
        who = user.pk if user else (client_ip(request) or "?")
        key = f"bozor:hit:{kind}:{once}:{who}"
        if cache.get(key):
            return False
        cache.set(key, 1, 86400)
    Hit.objects.create(kind=kind, user=user, listing=listing, q=q[:100], results=results)
    return True


def active_qs(user, kind):
    """Эгасининг шу турдаги «тирик» эълонлари: текширишда ёки сайтда (рад этилган, ёпилган, муддати ўтган — эмас)."""
    from django.db.models import Q
    from django.utils import timezone
    return Listing.objects.filter(owner=user, kind=kind).filter(
        Q(status=Listing.Status.PENDING) | Q(status=Listing.Status.APPROVED, expires__gt=timezone.now()))


def max_for(kind) -> int:
    from panel import conf
    return conf.get("bozor_max_offer" if kind == "offer" else "bozor_max_need")


def cat_name(l) -> str:
    """Карточкадаги тоифа номи (кирилл): «Бошқа» бўлса — ўзи ёзгани."""
    if l.category == "boshqa" and l.category_other:
        return l.category_other
    return dict(CATEGORIES).get(l.category, l.category)


def tg_text(l: Listing, url: str) -> str:
    """Гуруҳга ташлаш учун тайёр матн (бот ўзи ёзмайди — фойдаланувчи нусха олади)."""
    head = "🛠 Қилиб бераман" if l.kind == "offer" else "🔎 Керак"
    lines = [f"{head}: {l.title}", cat_name(l)]
    if l.region or l.remote:
        lines.append("📍 " + ", ".join(x for x in [REGION_LABELS.get(l.region, ""), "масофадан" if l.remote else ""] if x))
    if l.price:
        lines.append("💰 " + l.price)
    if l.term:
        lines.append("⏱ " + l.term)
    lines.append("")
    lines.append(url)
    return "\n".join(lines)
