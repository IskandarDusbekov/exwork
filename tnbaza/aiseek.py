"""TN Qurilish базаси → Муҳандис AI. Тамойил: **алгоритм топади, AI фақат танлайди ва тушунтиради.** AI'сиз, пулсиз.

Нима беради:
* ``works_for(rates)`` — расценка номзодларининг расмий иш таркиби («Состав работ», 1-бўлим каталогидан):
  AI бир-бирига ўхшаш номзодларни шу билан ажратади (``rassenka.aipick``);
* ``rate_card(shifr)`` — танланган расценканинг расмий манбаси: каталог жадвали, амалдаги ДОПОЛНЕНИЕ нормаси
  ва техник қисмнинг шу жадвални тилга олган (аввал коэффициентли) бандлари — жавоб остида кўрсатилади;
* ``find_points(q)`` — умумий саволга («тор шароитда коэффициент», «стяжка агрессив грунт») мос техник қисм
  бандлари ва коэффициент жадваллари — тезкор / батафсил жавоб шуларга асосланади ва манба кўрсатилади (``ai.tezkor``, ``ai.tushuntir``).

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
    topic: list = None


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


# умумий сўзлар: деярли ҳар бир бандда бор — мавзуни белгиламайди («коэффициент», «условия», «применяется»)
GENERIC = ("коэффици", "услови", "примен", "работ", "производ", "норм", "смет", "исчисл", "определ", "учитыв")
_GENERIC = tuple(search_text(w) for w in GENERIC)
_COEF = search_text("коэффици")
MAX_TABLE = 1500  # жадвалдан AI'га нечта ҳарф (фақат мавзу сўзи бор қаторлар)


def _generic(group) -> bool:
    return any(a.startswith(_GENERIC) for a in group)


def find_points(text: str, limit: int = 3) -> list:
    """Саволга мос бандлар ва коэффициент жадваллари (энг мосидан).

    Сўзлар ўзак шаклида (ўзбекчаси русчага ўгирилиб) солиштирилади. **Мавзу сўзи** («зимн», «стеснен») бандда
    бўлиши шарт — фақат умумий сўзлар («коэффициент», «условия») билан топилган банд олинмайди. Савол
    коэффициент ҳақида бўлса — фақат коэффициентли банд ёки жадвал. Ҳужжат номида савол сўзи бўлса — устун."""
    from django.db.models import Q

    from .models import TexPoint
    groups = _groups(text)
    topic = [g for g in groups if not _generic(g)]
    if len(groups) < MIN_WORDS or not topic:
        return []  # битта сўз ёки фақат умумий сўзлар — мавзу аниқ эмас: китоб ёки AI'нинг ўзи
    need_topic = len(topic) if len(topic) <= 2 else (len(topic) + 1) // 2
    need = max(MIN_WORDS, (len(groups) + 1) // 2)
    want_coef = any(any(a.startswith(_COEF) for a in g) for g in groups)
    cond = Q()
    for g in topic:
        for a in g:
            cond |= Q(search__contains=a)
    hits, seen = [], set()
    rows = TexPoint.objects.filter(cond, kind__in=("point", "table")).select_related("doc")[:800]
    for p in rows:
        if want_coef and not p.coef:
            continue
        found_topic = sum(any(a in p.search for a in g) for g in topic)
        found = found_topic + sum(any(a in p.search for a in g) for g in groups if _generic(g))
        if found_topic < need_topic or found < need or p.text[:120] in seen:
            continue
        seen.add(p.text[:120])
        title = search_text(f"{p.doc.title} {p.section}")
        score = (found + found_topic + 0.5 * sum(any(a in title for a in g) for g in groups)
                 + (0.5 if p.coef else 0) + (0.3 if p.kind == "table" else 0)
                 + (1 if not p.doc.book else 0))  # умумий ШНК (сборникка боғлиқ эмас) — ҳамма ишга тегишли
        hits.append(PointHit(p, score))
    hits.sort(key=lambda h: (-h.score, h.point.doc.pos, h.point.order))
    out = hits[:limit]
    for h in out:
        h.topic = topic
    return out


def excerpt(hit) -> str:
    """AI'га бериладиган матн: банд — бошидан; жадвал — фақат мавзу сўзи бор қаторлар ва уларнинг коэффициенти."""
    p = hit.point
    if p.kind != "table":
        return p.text[:MAX_POINT]
    topic = getattr(hit, "topic", None) or []
    cells = [c.strip() for c in p.text.split("·")]
    keep = set()
    for i, c in enumerate(cells):
        if any(any(a in search_text(c) for a in g) for g in topic):
            keep.update(j for j in (i - 1, i, i + 1) if 0 <= j < len(cells))
    if not keep:
        return p.text[:MAX_TABLE]
    head = " · ".join(cells[:3])
    body = " · ".join(cells[j] for j in sorted(keep) if j >= 3)
    return f"{head} … {body}"[:MAX_TABLE]


def where(p) -> str:
    """«2.3-банд», «Таблица 3.1» ёки «коэффициентлар жадвали»."""
    if p.kind != "table":
        return f"{p.num}-банд"
    return p.num if p.num.lower().startswith("таблиц") else "коэффициентлар жадвали"


def label(p) -> str:
    d = p.doc
    return f"{d.book or d.shnk} {d.title}".strip()


def prompt_text(hits) -> str:
    """AI'га бериладиган манба (``tezkor`` ва ``tushuntir`` қоидаси: «КИТОБ берилган бўлса — асосий манба»)."""
    out = ["Қуйидаги ШНК бандларини алгоритм топди — саволга тегишли бўлмаганини ишлатма ва манба сифатида тилга олма."]
    for h in hits:
        p = h.point
        src = f" (манба: {p.doc.shnk})" if p.doc.shnk else ""
        out.append(f"КИТОБ «ШНК техник қисми: {label(p)}» → «{where(p)}»{src}:\n{excerpt(h)}")
    return "\n\n".join(out)


def sources(hits) -> list:
    """Жавоб остидаги манба рўйхати (шаблон китоб манбаи билан бир хил шаклда)."""
    return [{"id": 0, "tn": h.point.pk, "kitob": f"ШНК техник қисми: {label(h.point)}", "title": where(h.point),
             "source": h.point.doc.shnk, "author": ""} for h in hits]


def key_part(hits) -> str:
    return ",".join(f"tn{h.point.pk}" for h in hits)
