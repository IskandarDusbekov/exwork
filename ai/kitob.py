"""Билим китоблари: умумий саволга мос бўлимни топиш (AI'сиз, пулсиз) ва бўлим матнини хавфсиз HTML қилиш.

Қидирув: савол ва бўлим сўзлари бир хил шаклга келтирилади (лотин → кирилл, ў=у, қ=к…), ҳар сўзнинг боши
(``STEM`` ҳарф) солиштирилади — «гидроизоляцияси» = «гидроизоляция». Балл: сарлавҳа ва калит сўз ×3, матн ×1.
Камида битта сўз сарлавҳа ёки калит сўзда бўлиши ва савол сўзларининг ``MIN_SHARE`` қисми топилиши керак —
тасодифий мослик AI'га берилмайди.

Фақат «Тасдиқланган» бўлимлар ишлатилади. Бўлим топилса:
* Pro — ``ai.tushuntir`` жавобни шунга асослайди ва манбани кўрсатади;
* бошқалар — бўлим матнининг ўзи кўрсатилади (AI'сиз).
Бўлим ҳеч нарсага мос келмаса — панел «Саволлар»да топилмаган умумий саволлар кўринади: кейинги бўлим навбати."""
import re
from dataclasses import dataclass

from django.utils.html import escape
from django.utils.safestring import mark_safe

from . import router

STEM = 5
MIN_SHARE = 0.5
_STOP = {
    "нима", "учун", "керак", "кандай", "канча", "качон", "кайси", "каерда", "нега", "бу", "шу", "ва", "билан", "хам",
    "менга", "мен", "бизга", "ози", "булади", "болади", "килинади", "киламиз", "кил", "килиш", "бер", "айт", "тушунтир",
    "тушунтириб", "иш", "иши", "ишлари", "ишлатилади", "нимада", "нимага", "дегани", "деган", "хакида", "буйича",
    "что", "как", "для", "это", "такое", "нужно", "нужен", "зачем", "почему", "какой", "какая", "где", "или", "при",
    "про", "мне", "чем", "ли", "надо", "делать", "сделать", "объясни", "расскажи", "кнд", "плиз", "илтимос",
}
# солиштириш сўзлари — мавзу эмас (мавзу — солиштирилаётган нарсалар); бошқа сўз қолмаса («Ф-2 ва Ф-3 фарқи») — қолади
_CMP_STOP = {
    "яхши", "яхширок", "яхшиси", "кайсиси", "фарк", "фарки", "фаркли", "еки", "солиштир", "солиштириш", "лучше",
    "разница", "отличие", "отличается", "или", "сравнение", "сравни", "versus",
}
# солиштириш саволи: «A ёки B», «қайси яхши», «фарқи», «A vs B» — ҳамма нарса бўлимда бўлиши шарт
_CMP = re.compile(r"(^|\s)(кайси(си)? яхши|фарк\w*|еки|или|vs|вс|versus|солиштир\w*|сравн\w*|разниц\w*|отлич\w*|лучше)(\s|$)")


@dataclass
class Hit:
    bolim: object
    score: float


def _words(text: str, cmp_stop: bool = True) -> list:
    t = router.norm(text).replace("ё", "е")
    out = []
    for w in re.split(r"[^\w]+", t):
        if len(w) >= 3 and w not in _STOP and not (cmp_stop and w in _CMP_STOP) and not w.isdigit():
            out.append(w[:STEM])
    out = list(dict.fromkeys(out))
    return out if out or not cmp_stop else _words(text, False)


def find(text: str, limit: int = 2, drafts: bool = False) -> list:
    """Саволга мос тасдиқланган бўлимлар (энг мосидан). Бўлимлар кам (юзлаб) — Python'да ҳисобланади.
    ``drafts`` — панелдаги «Синаш» учун қораламалар ҳам (сайтда ҳеч қачон)."""
    from .models import Bolim
    words = _words(text)
    if not words:
        return []
    need = max(1, round(len(words) * MIN_SHARE))
    if _CMP.search(router.norm(text).replace("ё", "е")):  # «ғишт ёки газоблок» — фақат ғишт ҳақидаги бўлим чиқмасин
        need = len(words) if len(words) <= 4 else len(words) - 1
    hits = []
    qs = Bolim.objects.all() if drafts else Bolim.objects.filter(status=Bolim.Status.OK)
    for b in qs.select_related("kitob"):
        head = set(_words(f"{b.title} {b.keywords.replace(',', ' ')}", False))
        body = set(_words(b.body[:4000], False))
        near = {x[:4] for x in head | body if len(x) >= 5}  # хато ёзилгани: «ясалган» ≈ «ясаган», «максадд» ≈ «максад»
        strong = [w for w in words if w in head or (len(w) >= 5 and w[:4] in {x[:4] for x in head if len(x) >= 5})]
        found = [w for w in words if w in head or w in body or (len(w) >= 5 and w[:4] in near)]
        if not strong or len(found) < need:
            continue
        score = (3 * len(strong) + len(found)) / len(words)
        hits.append(Hit(b, round(score, 3)))
    hits.sort(key=lambda h: -h.score)
    if hits:
        best = hits[0].score
        hits = [h for h in hits if h.score >= best * 0.6]  # анча кучсизлари — йўқ
    return hits[:limit]


def mark_used(hits) -> None:
    from django.db.models import F

    from .models import Bolim
    if hits:
        Bolim.objects.filter(pk__in=[h.bolim.pk for h in hits]).update(hits=F("hits") + 1)


_BOLD = re.compile(r"\*\*(.+?)\*\*")


def _inline(line: str) -> str:
    return _BOLD.sub(r"<b>\1</b>", escape(line))


def render(body: str):
    """Оддий белгилаш → HTML: «## сарлавҳа», «- рўйхат», «1. рўйхат», «**қалин**», бўш қатор — янги абзац.
    Аввал ҳамма матн эскейп қилинади — ҳеч қандай HTML ўтмайди."""
    out, lst, para = [], None, []

    def flush_para():
        if para:
            out.append("<p>" + "<br>".join(_inline(x) for x in para) + "</p>")
            para.clear()

    def flush_list():
        nonlocal lst
        if lst:
            tag, items = lst
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + f"</{tag}>")
            lst = None

    for raw in (body or "").splitlines():
        line = raw.strip()
        m_ul, m_ol = re.match(r"^[-*•]\s+(.+)", line), re.match(r"^\d+[.)]\s+(.+)", line)
        if not line:
            flush_para(); flush_list()
        elif line.startswith("#"):
            flush_para(); flush_list()
            out.append(f"<h4>{_inline(line.lstrip('#').strip())}</h4>")
        elif m_ul or m_ol:
            flush_para()
            tag = "ul" if m_ul else "ol"
            if not lst or lst[0] != tag:
                flush_list()
                lst = (tag, [])
            lst[1].append((m_ul or m_ol).group(1))
        else:
            flush_list()
            para.append(line)
    flush_para(); flush_list()
    return mark_safe("".join(out))


def excerpt(body: str, n: int = 900) -> str:
    """Сайтда AI'сиз кўрсатиш учун: бўлимнинг боши (абзац чегарасида кесилади)."""
    body = (body or "").strip()
    if len(body) <= n:
        return body
    cut = body.rfind("\n", 0, n)
    return body[:cut if cut > n // 2 else n].rstrip() + "\n…"


DRAFT_PROMPT = """Сен қурилиш ва смета бўйича тажрибали муҳандиссан. Билим китоби учун бўлим қоралама матнини ёз.
Талаблар: 150–400 сўз, амалий ва аниқ; «## » билан 2–4 кичик сарлавҳа, рўйхатлар «- » ёки «1. » билан, муҳим сўз **қалин**.
Аниқ билмаган сон, ШНК/ГОСТ/КМК банди ва рақамини ЎЙЛАБ ТОПМА — ўрнига «[манбадан текширинг]» деб ёз.
Нарх ёзма. Тил: ўзбек, кирилл (атама русча бўлса — қавсда).
Фақат JSON: {"body":"", "keywords":"вергул билан 5–10 сўз (ўзбекча, русча, лотинча)"}"""


def draft(user, kitob_title: str, title: str, hint: str = "") -> dict:
    """AI қораламаси (админ тугмаси): {"body", "keywords"}. Бўлим «Қоралама» бўлиб сақланади — одам тасдиқлайди."""
    from . import service as AI

    def check(d):
        body = str(d.get("body") or "").strip() if isinstance(d, dict) else ""
        return {"body": body[:6000], "keywords": str(d.get("keywords") or "")[:400]} if len(body) > 80 else {}

    prompt = f"КИТОБ: {kitob_title}\nБЎЛИМ: {title}" + (f"\nИЗОҲ: {hint[:300]}" if hint else "")
    key = AI.make_key("kitob", "d1", AI.provider.model_name("pro"), kitob_title, title, hint)
    return AI.run("kitob", user=user, key=key, query=title[:300], system=DRAFT_PROMPT, prompt=prompt, check=check,
                  max_tokens=1500, model=AI.provider.model_name("pro"))
