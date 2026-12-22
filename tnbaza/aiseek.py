"""TN Qurilish базаси → Муҳандис AI. Тамойил: **алгоритм топади, AI фақат танлайди ва тушунтиради.** AI'сиз, пулсиз.

Нима беради:
* ``works_for(rates)`` — расценка номзодларининг расмий иш таркиби («Состав работ», 1-бўлим каталогидан):
  AI бир-бирига ўхшаш номзодларни шу билан ажратади (``rassenka.aipick``);
* ``rate_card(shifr)`` — танланган расценканинг расмий манбаси: каталог жадвали, амалдаги ДОПОЛНЕНИЕ нормаси
  ва техник қисмнинг шу жадвални тилга олган (аввал коэффициентли) бандлари — жавоб остида кўрсатилади;
* ``find_points(q)`` — умумий саволга («қишда қандай коэффициент», «стяжка агрессив грунт») мос техник қисм
  бандлари — тезкор / батафсил жавоб шуларга асосланади ва манба кўрсатилади (``ai.tezkor``, ``ai.tushuntir``).

Кимга: панел → «Созламалар» → «AI» → ``ai_tn``. TN маълумоти лицензия текширилгунча фақат панелда, шунинг учун
сукут — «Фақат админ» (сайтдаги одамлар AI жавобида TN матнини кўрмайди)."""
import re
from dataclasses import dataclass

from katalog.services import search_text

from . import codes, lookup

MAX_POINT = 700  # AI'га битта банддан нечта ҳарф
MIN_WORDS = 2  # савол сўзларидан камида нечтаси бандда бўлиши шарт


def allowed(user) -> bool:
    """TN манбаси шу одамнинг AI жавобларида ишлатиладими (панел ``ai_tn``: off / admin / members)."""
    from panel import conf as C
    who = C.get("ai_tn")
    if who == "off" or not getattr(user, "is_authenticated", False):
        return False
    return user.is_staff if who == "admin" else who == "members"


def _lines(text, n) -> str:
    return "; ".join(x.strip(" .;") for x in (text or "").splitlines() if x.strip())[:n]


def _works(text, size) -> str:
    """«01. Бурение … 02. Наращивание …» → «Бурение…; Наращивание…» (рақамлар бир қаторда ҳам бўлади)."""
    return _lines(re.sub(r"(?:^|\s)\d{1,2}\.\s+", "\n", text or ""), size)


def works_for(rates, size=140) -> dict:
    """{rate.id: «Разработка грунта; Зачистка дна…»} — каталогда (ШНК олдин) иш таркиби бор номзодлар учун."""
    out = {}
    for r in rates:
        tables = lookup.tables_by_key(codes.rate_table_key(r.shifr))
        works = next((t.works for t in tables if t.works), "")
        if works:
            out[r.id] = _works(works, size)
    return out


def rate_card(shifr):
    """Расценка учун расмий манба ёки None: {"table", "works", "dop", "points"}."""
    from .models import DopNorm
    tables = lookup.tables_by_key(codes.rate_table_key(shifr))
    table = tables[0] if tables else None
    dop = DopNorm.objects.filter(key=lookup.full_key(shifr), current=True).first()
    tex = lookup.tex_for(shifr)
    points = sorted((p for p in tex["points"] if p.kind == "point"), key=lambda p: not p.coef)[:3]
    if not table and not dop and not points:
        return None
    return {"table": table, "works": _works(table.works, 300) if table else "", "dop": dop, "points": points,
            "doc": tex["doc"]}


# --------------------------- умумий савол → техник қисм бандлари ---------------------------
@dataclass
class PointHit:
    point: object
    score: float


# техник қисм атамалари: ўзбекча сўз боши → русча ўзак (расценка синонимларидан ташқари: ``rassenka.smart``)
UZ_TEX = {
    "киш": "зимн", "совук": "зимн", "тор": "стеснен", "сикик": "стеснен", "тигиз": "стеснен",
    "баланд": "высот", "таъмир": "ремонт", "тамир": "ремонт", "кулда": "вручн", "кул билан": "вручн",
    "куллан": "примен", "кулла": "примен", "коэф": "коэффициент", "коэфф": "коэффициент", "чукур": "глубин",
    "хажм": "объем", "хисобла": "исчислен|определен", "сув ост": "под водой", "ер ост": "подзем",
    "ишлаб турган": "действующ", "мавжуд бино": "эксплуатируем", "портлаш": "взрыв", "иссик": "горяч",
    "коеф": "коэффициент", "шароит": "услови", "корхона": "предприят", "бино": "здан", "иншоот": "сооружен",
}
_SKIP = ("ишла", "кил", "бул", "бол", "кандай", "канака", "керак")  # феъл ва савол сўзлари — мавзу эмас


def _translate(text) -> str:
    """Ўзбекча сўзлар → техник қисм тилидаги русча сўзлар; савол сўзлари («қандай», «учун») ташланади."""
    from ai import kitob, router
    from rassenka.smart import to_cyr
    raw = to_cyr(text or "").lower().replace("ё", "е")
    soft = router.norm(raw).replace("ё", "е")
    for uz, ru in sorted(UZ_TEX.items(), key=lambda x: -len(x[0])):  # икки сўзли атамалар — аввал
        if " " in uz and uz in soft:
            soft = soft.replace(uz, ru.split("|")[0])
            raw = soft  # ўрин алмашди — юмшатилган матн билан давом этамиз
    out = []
    # асл сўз (қ, ғ, ў билан) сақланади — расценка синонимлари («сувоқ» → «штукатурк») шунга қараб топилади
    for w, sw in zip(re.split(r"[^\w]+", raw), re.split(r"[^\w]+", router.norm(raw))):
        if len(sw) < 3 or sw in kitob._STOP or sw.startswith(_SKIP):
            continue
        ru = next((v for k, v in UZ_TEX.items() if " " not in k and sw.startswith(k)), None)
        out.append(ru.replace("|", " ") if ru else w)
    return " ".join(out)


def _groups(text) -> list:
    """[[муқобил ўзаклар…], …] — ҳар гуруҳдан биттаси бандда бўлса, шу сўз топилган ҳисобланади."""
    from rassenka import smart
    return smart.parse(_translate(text)).groups


def find_points(text: str, limit: int = 3) -> list:
    """Саволга мос бандлар (энг мосидан). Сўзлар ўзак шаклида (ўзбекчаси русчага ўгирилиб) солиштирилади;
    коэффициентли банд ва савол сўзи ҳужжат номида бўлса — устун. Тасодифий мослик (битта сўз) олинмайди."""
    from django.db.models import Q

    from .models import TexPoint
    groups = _groups(text)
    if len(groups) < MIN_WORDS:
        return []  # битта сўз — мавзу аниқ эмас (масалан «бетон»): китоб ёки AI'нинг ўзи
    need = max(MIN_WORDS, (len(groups) + 1) // 2)
    cond = Q()
    for g in groups:
        for a in g:
            cond |= Q(search__contains=a)
    hits, seen = [], set()
    for p in TexPoint.objects.filter(cond, kind="point").select_related("doc")[:600]:
        found = [g for g in groups if any(a in p.search for a in g)]
        if len(found) < need or p.text[:120] in seen:
            continue
        seen.add(p.text[:120])
        title = search_text(f"{p.doc.title} {p.section}")
        score = len(found) + 0.5 * sum(any(a in title for a in g) for g in groups) + (0.5 if p.coef else 0)
        hits.append(PointHit(p, score))
    hits.sort(key=lambda h: (-h.score, h.point.doc.pos, h.point.order))
    return hits[:limit]


def label(p) -> str:
    d = p.doc
    return f"{d.book or d.shnk} {d.title}".strip()


def prompt_text(hits) -> str:
    """AI'га бериладиган манба (``tezkor`` ва ``tushuntir`` қоидаси: «КИТОБ берилган бўлса — асосий манба»)."""
    out = ["Қуйидаги ШНК бандларини алгоритм топди — саволга тегишли бўлмаганини ишлатма ва манба сифатида тилга олма."]
    for h in hits:
        p = h.point
        src = f" (манба: {p.doc.shnk})" if p.doc.shnk else ""
        out.append(f"КИТОБ «ШНК техник қисми: {label(p)}» → «{p.num}-банд»{src}:\n{p.text[:MAX_POINT]}")
    return "\n\n".join(out)


def sources(hits) -> list:
    """Жавоб остидаги манба рўйхати (шаблон китоб манбаи билан бир хил шаклда)."""
    return [{"id": 0, "tn": h.point.pk, "kitob": f"ШНК техник қисми: {label(h.point)}", "title": f"{h.point.num}-банд",
             "source": h.point.doc.shnk, "author": ""} for h in hits]


def key_part(hits) -> str:
    return ",".join(f"tn{h.point.pk}" for h in hits)
