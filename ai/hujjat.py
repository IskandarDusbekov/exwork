"""Шаблон кўникмаси: «яширин ишлар акти намунаси», «Ф-2 бланк керак» → кутубхонадан мос шаблон ва файллари.
AI чақирилмайди — фақат алгоритм; чеклов ейилмайди.

Фақат чоп этилган шаблонлар (сайтдагидек). Файлни юклаб олиш — сайтдаги қоида билан (``can_download``): ёпиқ
шаблонни меҳмон кўради, лекин юклаш тугмаси «кириш»га олиб боради.

Қидирув: савол ва шаблон матни (номи ×3, тоифаси ×2, тавсифи ×1) бир шаклга келтирилади (лотин → кирилл, «қ» = «к»,
«Ф-2» = «ф2»), русча ва ўзбекча атамалар бир гуруҳ (``GROUPS``: «акт» = «далолатнома», «скрытых» = «яширин» =
«ёпиқ»…). Сўзнинг ўзаги (биринчи 5 ҳарфи) матнда бўлса — мос."""
import re
from dataclasses import dataclass, field

from django.urls import reverse
from django.utils.http import urlencode

from . import router

MAX_CARDS = 3

# бир маънодаги сўзлар (юмшоқ кирилл шаклида, ўзаги билан) — биттаси матнда бўлса етарли
GROUPS = [
    ("акт", "далолатнома", "освидетельств"),
    ("скрыт", "яширин", "епик"),
    ("выполн", "бажарил"),
    ("дефект", "дефектн", "нуксон"),
    ("журнал",),
    ("бетон",),
    ("входн", "кириш"),
    ("промежут", "оралик"),
    ("приемк", "приемочн", "кабул"),
    ("общ", "умумий"),
    ("расход", "сарф"),
    ("материал",),
    ("цен", "нарх"),
    ("согласов", "келишиш", "келишилган"),
    ("протокол", "баенном"),
    ("справк", "счет", "фактур"),
    ("ф2", "кс2"),
    ("ф3", "кс3"),
    ("м29",),
    ("арматур",),
    ("конструкц",),
    ("ремонт", "таъмир", "тамир"),
]
_STOP = set("""шаблон шаблони шаблонини намуна намунаси намунасини бланк бланки образец образцы скачать скачать юклаб олиш
ол бер беринг керак нужен нужна нужно дайте форма формаси формы шакл шакли файл файли word excel ворд эксел пример
как кандай килиб тулдириш тулдирилади заполнить заполняется учун для по на и ва ёки ham хам бу шу мен менга бир""".split())
_GROUP_OF = {s: g for g in GROUPS for s in g}


@dataclass
class Card:
    sh: object
    files: list = field(default_factory=list)  # [{"name", "kind", "ext", "size", "url"}]
    can: bool = False
    excerpt: str = ""
    cover: dict = field(default_factory=dict)
    main_ext: str = ""
    url: str = ""
    hits: list = field(default_factory=list)  # қайси сўзлар мос келди (панел учун)


@dataclass
class Result:
    query: str
    words: list = field(default_factory=list)
    cards: list = field(default_factory=list)
    total: int = 0
    more_url: str = ""
    note: str = ""

    def log(self) -> dict:
        return {"source": "shablon", "words": self.words, "total": self.total,
                "docs": [{"slug": c.sh.slug, "title": c.sh.title[:120]} for c in self.cards], "note": self.note}


def soft(text: str) -> str:
    """Солиштириш шакли: лотин → кирилл, кичик ҳарф, «қ» = «к», «ё» = «е», «Ф-2» = «ф2», тиниш белгиларсиз."""
    t = router.norm(text)
    t = re.sub(r"\bks(?=-?\s?\d)", "кс", t)  # лотин: «f3», «m29», «ks2» (рақамли сўз транслит қилинмайди)
    t = re.sub(r"\bf(?=-?\s?\d)", "ф", re.sub(r"\bm(?=-?\s?\d)", "м", t))
    t = re.sub(r"(?<=[а-яa-z])[\s\-‑–.]+(?=\d)", "", t)  # «ф-2», «ф 2», «м-29» → «ф2», «м29»
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


def _stem(w: str) -> str:
    return w[:5] if len(w) > 5 else w


def terms(text: str) -> list:
    """Савол сўзлари (ўзак): ортиқча сўзлар ва 3 ҳарфдан қисқаси ташланади («ф2», «м29» қолади)."""
    out = []
    for w in soft(text).split():
        if w in _STOP or (len(w) < 3 and not re.search(r"\d", w)):
            continue
        s = _stem(w)
        if s not in out:
            out.append(s)
    return out[:8]


def _variants(stem: str) -> tuple:
    g = _GROUP_OF.get(stem) or next((g for g in GROUPS if any(stem.startswith(x) or x.startswith(stem) for x in g)), None)
    return g or (stem,)


def _has(text: str, stem: str) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(v)}", text) for v in _variants(stem))


def _score(sh, words) -> tuple:
    title, cat, desc = soft(sh.title), soft(sh.category.name if sh.category else ""), soft(sh.description)
    score, hits = 0, []
    for w in words:
        pts = 3 if _has(title, w) else 2 if _has(cat, w) else 1 if _has(desc, w) else 0
        if pts:
            hits.append(w)
            score += pts
    return score, hits


def _card(sh, user) -> Card:
    from jobs.views_shablon import can_download
    from shablon import services as S
    files = list(sh.current_files())
    main = next((f for f in files if f.ext in ("docx", "xlsx")), files[0] if files else None)
    c = Card(sh=sh, can=can_download(sh, user), url=reverse("shablon_detail", args=[sh.slug]),
             main_ext=main.ext if main else "", cover=S.cover(main) if main and main.ext in ("docx", "xlsx") else {})
    for f in files:
        stem = f.name.rsplit(".", 1)[0]
        c.files.append({"id": f.pk, "name": f.name, "ext": f.ext, "kind": S.KIND_LABEL.get(f.ext, f.ext.upper()),
                        "label": stem if len(stem) <= 26 else stem[:25] + "…",
                        "size": f.size, "url": reverse("shablon_file", args=[sh.slug, f.pk])})
    text = " ".join(sh.description.split())
    c.excerpt = text if len(text) <= 230 else text[:230].rsplit(" ", 1)[0] + "…"
    return c


def answer(user, text: str) -> Result:
    from jobs.views_shablon import published
    res = Result(query=" ".join((text or "").split())[:300])
    res.words = terms(text)
    if not res.words:
        res.note = "Қайси ҳужжат керак? Масалан: «яширин ишлар далолатномаси», «Ф-2 бланк», «М-29»."
        return res
    rows = []
    for sh in published().select_related("category"):
        score, hits = _score(sh, res.words)
        if score:
            rows.append((score, len(hits), sh.downloads, sh, hits))
    need = max(1, (len(res.words) + 1) // 2)  # сўзларнинг камида ярми мос келсин
    rows = [r for r in rows if r[1] >= need]
    rows.sort(key=lambda r: (-r[1], -r[0], -r[2], r[3].title))
    if rows:  # энг яхшисидан анча кам мослари (масалан, фақат тоифа номи бўйича) — шовқин
        top = rows[0][0]
        rows = [r for r in rows if r[0] >= top * 0.7]
    res.total = len(rows)
    for _s, _n, _d, sh, hits in rows[:MAX_CARDS]:
        card = _card(sh, user)
        card.hits = hits
        res.cards.append(card)
    res.more_url = reverse("shablon_list") + "?" + urlencode({"q": router.search_words(text)[:100]}) \
        if router.search_words(text) else reverse("shablon_list")
    if not res.cards:
        res.note = ("Бундай шаблон кутубхонада ҳали йўқ — саволингиз сақланди, кўп сўралганини биринчи қўшамиз. "
                    "Ҳамма шаблонларни кўриб чиқинг.")
    return res
