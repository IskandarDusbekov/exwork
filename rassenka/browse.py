"""Расценка базасидан қидирув ва битта расценка таркиби (сайтдаги /rastsenka/ саҳифалари учун).

Кимга нима: ҳамма — камида ``TRUST`` та ҳар хил смета­чида учраган расценкалар (битта одамнинг хатоси
ҳаммага кўринмасин); кирганга — ҳаммаси, «1 смета­чида» белгиси билан."""
from collections import Counter
from decimal import Decimal

from katalog.services import search_text
from resbase import normbook

from .models import Rate

TRUST = 2  # стандарт: очиқ кўриниш учун камида нечта ҳар хил смета­чи (амалдагиси — ``Config.trust``)
GROUPS = [("I", "Меҳнат"), ("J", "Машина ва механизмлар"), ("K", "Материаллар")]  # L, M — материаллар қаторида


def public_qs(cfg=None):
    """Кирмаганларга кўринадиганлари — панелдаги «Сайтда кўриниш» созламаси бўйича."""
    from .models import Config
    cfg = cfg or Config.get()
    qs = Rate.objects.all()
    if cfg.site_mode == "all":
        return qs
    if cfg.site_mode == "off":
        return qs.none()
    if cfg.site_mode == "top":
        ids = list(qs.order_by("-n_smeta", "shifr").values_list("id", flat=True)[:cfg.top_n])
        return qs.filter(id__in=ids)
    return qs.filter(n_owners__gte=max(cfg.trust, 1))


def is_public(rate, cfg=None) -> bool:
    return public_qs(cfg).filter(pk=rate.pk).exists()


def visible(user):
    if user and user.is_authenticated:
        return Rate.objects.all()
    return public_qs()


def trust_level() -> int:
    from .models import Config
    return Config.get().trust


def _words(q: str) -> list:
    return [w for w in search_text(q).split() if w][:8]


def search(user, q="", book="", limit=30) -> dict:
    """{items, total, books: [(калит, сони)], words}. Сўз — ҳар бири номда ёки шифрда бўлиши керак."""
    qs = visible(user)
    words = _words(q)
    for w in words:
        qs = qs.filter(search__contains=w)
    books = Counter(dict(qs.values_list("book").annotate(n=_count()).order_by()))
    if book:
        qs = qs.filter(book=book)
    rows = list(qs.only("shifr", "book", "name", "unit", "n_smeta", "n_owners", "n_variants", "search")
                .order_by("-n_smeta", "shifr")[:2000])
    if words:
        rows.sort(key=_relevance(words))
    if not rows and len(words) >= 2:  # оддий гап («gilam zavodi poliga epoksid») — ҳар сўз шарт эмас, балл билан
        return _smart(user, q, book, limit)
    return {"items": rows[:limit], "total": len(rows) if len(rows) < 2000 else qs.count(), "words": words,
            "books": sorted(books.items(), key=lambda kv: normbook.book_sort(kv[0])), "smart": False}


def _smart(user, q, book, limit):
    from . import smart
    hits, _w = smart.rank(visible(user), smart.parse(q), limit=300)
    hits = [h for h in hits if h.cover >= 0.6]  # битта четки сўз мос келгани — шовқин
    books = Counter(h.rate.book for h in hits)
    if book:
        hits = [h for h in hits if h.rate.book == book]
    return {"items": [h.rate for h in hits[:limit]], "total": len(hits), "words": _words(q), "smart": True,
            "books": sorted(books.items(), key=lambda kv: normbook.book_sort(kv[0]))}


def _count():
    from django.db.models import Count
    return Count("id")


def _relevance(words):
    """Шифр сўз билан бошланса — олдин; кейин ном биринчи сўз билан бошланадигани; кейин кўп ишлатилгани."""
    w0 = words[0]
    joined = " ".join(words)

    def key(r):
        s = search_text(r.shifr)
        name = search_text(r.name)
        return (not s.startswith(joined), not name.startswith(w0), -r.n_smeta, r.shifr)
    return key


def _num(d):
    """Норма кўриниши: ортиқча ноллар йўқ, минглик бўлагичсиз («39.51», «0.0012»)."""
    if d is None:
        return ""
    d = Decimal(d).normalize()
    return format(d, "f") if d else "0"


def detail(rate: Rate) -> dict:
    """Таркиби гуруҳларда: меҳнат, машиналар, материаллар (алмашадиганлари бир гуруҳда), қўшимча материаллар."""
    res = list(rate.res.all())
    main = [r for r in res if not r.extra]
    groups = []
    for key, label in GROUPS:
        cats = ("K", "L", "M", "") if key == "K" else (key,)
        items = [r for r in main if r.category in cats]
        if not items:
            continue
        # алмашадиганлар ёнма-ён: гуруҳ биринчисининг ўрнида
        items.sort(key=lambda r: (r.slot or r.order + 1, r.slot == 0, -r.n_seen))
        rows, seen_slot = [], {}
        for r in items:
            row = {"r": r, "norma": _num(r.norma), "share": round(100 * r.n_seen / rate.n_smeta) if rate.n_smeta else 0,
                   "variants": [{"norma": _num(v), "n": n, "k": _ratio(v, r.norma)} for v, n in r.variants[:4]],
                   "more": max(len(r.variants) - 4, 0)}
            if r.slot:
                if r.slot in seen_slot:
                    seen_slot[r.slot]["alts"].append(row)
                    continue
                row["alts"] = []
                seen_slot[r.slot] = row
            rows.append(row)
        groups.append({"key": key, "label": label, "rows": rows})
    extras = sorted((r for r in res if r.extra), key=lambda r: -r.n_seen)
    return {"groups": groups, "extras": extras[:30], "n_extras": len(extras),
            "n_variants": rate.n_variants, "trusted": is_public(rate)}


def _ratio(v, main):
    """Вариант асосийдан неча баравар («×1.2») — коэффициент қўлланганини кўрсатади; аниқ бўлмаса бўш."""
    try:
        v, main = Decimal(v), Decimal(main)
    except Exception:  # noqa: BLE001
        return ""
    if not main or not v:
        return ""
    k = (v / main).quantize(Decimal("0.01"))
    return "" if k == 1 else f"×{_num(k)}"
