"""«Нарх базаси» (/narx-baza/) саҳифасида ким нимани қидирди: ёзиш (``save``) ва панел ҳисоботи (``report``).

Жонли қидирувда ҳар ҳарфда сўров келади («ц», «це», «цем»…) — ҳаммаси ёзилмайди. Натижа билан бирга имзоланган
белги (``token``) кетади; одам тўхтаб натижага қараса ёки нархни нусхаласа, саҳифа уни қайтаради ва шунда битта
қидирув ёзилади. Белги имзоланган — матн ва топилган сонни саҳифа ўзи ўйлаб топа олмайди."""
from datetime import timedelta

from django.core import signing
from django.core.cache import cache
from django.db.models import Count, Max, Q
from django.utils import timezone

from .models import NarxQuery

SALT = "narxbaza.query"
TOKEN_AGE = 3600        # сония: белги шунча вақт яроқли
REPEAT = timedelta(minutes=10)  # шу вақт ичида айнан шу қидирув (саҳифани янгилаш) — янги ёзув эмас
KEEP_DAYS = 365         # эскиси ўчирилади
FIELDS = ("text", "src", "region", "year", "edition", "n_narx", "n_zavod")


def norm(text: str) -> str:
    return " ".join(text.lower().split())[:120]


def token(user, **kw) -> str:
    """Натижа билан кетадиган белги; бир ҳарфли қидирув ёзилмайди."""
    if len(kw["text"]) < 2:
        return ""
    return signing.dumps([user.pk] + [kw[f] for f in FIELDS], salt=SALT)


def save(user, tok: str):
    """Белгидаги қидирувни ёзади. Бузилган, эскирган ёки бошқа одамники бўлса — ``None``."""
    try:
        pk, *vals = signing.loads(tok, salt=SALT, max_age=TOKEN_AGE)
    except signing.BadSignature:
        return None
    if pk != user.pk or len(vals) != len(FIELDS):
        return None
    d, now = dict(zip(FIELDS, vals)), timezone.now()
    d["norm"] = norm(d["text"])
    same = NarxQuery.objects.filter(user=user, created__gte=now - REPEAT, norm=d["norm"], src=d["src"],
                                    region=d["region"], year=d["year"], edition=d["edition"]).first()
    if same:
        for k, v in d.items():
            setattr(same, k, v)
        same.created = now
        same.save()
        return same
    if cache.add("narxquery:prune", 1, 24 * 3600):
        NarxQuery.objects.filter(created__lt=now - timedelta(days=KEEP_DAYS)).delete()
    return NarxQuery.objects.create(user=user, created=now, **d)


EMPTY = (Q(n_narx=0) | Q(n_narx=None)) & (Q(n_zavod=0) | Q(n_zavod=None))


def report(days: int, *, user=None, q="", empty=False) -> dict:
    """``days`` кун ичида: жами сонлар, одамлар, энг кўп қидирилганлар, топилмаганлар ва рўйхат (``rows``).
    Одамлар рўйхати ``user`` фильтрига қарамайди — бошқасини танлаш мумкин бўлсин."""
    base = NarxQuery.objects.filter(created__gte=timezone.now() - timedelta(days=days))
    people = list(base.values("user_id", "user__first_name", "user__last_name", "user__email", "user__is_staff")
                  .annotate(n=Count("id"), bad=Count("id", filter=EMPTY), last=Max("created")).order_by("-n", "-last"))
    for p in people:
        p["name"] = (f"{p['user__first_name'] or ''} {p['user__last_name'] or ''}".strip() or p["user__email"]
                     or "Ўчирилган фойдаланувчи")
    qs = base.filter(user=user) if user else base
    by_text = qs.order_by().values("norm").annotate(n=Count("id"), users=Count("user", distinct=True),
                                                    bad=Count("id", filter=EMPTY))
    rows = qs.select_related("user")
    if q:
        rows = rows.filter(norm__contains=norm(q))
    if empty:
        rows = rows.filter(EMPTY)
    total, bad = qs.count(), qs.filter(EMPTY).count()
    return {"days": days, "people": people, "total": total, "bad": bad,
            "bad_pct": round(100 * bad / total) if total else None,
            "n_people": qs.exclude(user=None).order_by().values("user").distinct().count(),
            "top": list(by_text.order_by("-n", "norm")[:10]),
            "missed": list(by_text.filter(bad__gt=0).order_by("-bad", "norm")[:10]), "rows": rows}
