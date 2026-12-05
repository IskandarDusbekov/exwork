"""Оддий гап билан расценка қидируви (AI'сиз): «gilam zavodi poliga epoksid bo'yoq» → номзодлар рўйхати.

Қадамлар (ҳаммаси бепул, базада):
1. Тозалаш — лотин ёзуви кириллга («epoksid» → «эпоксид»), кичик ҳарф, ортиқча сўзлар («учун», «қайси»…) тушади.
2. Синонимлар — халқ тилидаги ном расценка тилига («наполный» → «неутопл открыт»): ``SYNONYMS`` ва панелдаги ``Synonym``.
3. Ўзак — русча қўшимчалар кесилади («розетки» → «розетк»), шунда «розетка» ҳам, «розетки» ҳам топилади.
4. Балл — ҳар ўзакнинг оғирлиги базадаги камёблигига қараб (кам учрайдиган сўз — муҳимроқ); ном ҳамма ўзакни
   ўз ичига олса — «тўлиқ мос»; кўп смета­чи ишлатгани — бир оз юқорида.

``rank()`` номзодларни балл билан қайтаради; ``clear`` — битта аниқ ғолиб бўлса (AI чақириш шарт эмас)."""
import math
import re
from dataclasses import dataclass, field

from katalog.services import search_text

# ---- 1. лотин → кирилл (ўзбек ва русча лотинда ёзилгани) ----
_LAT2 = [("o'", "ў"), ("oʻ", "ў"), ("o‘", "ў"), ("o`", "ў"), ("g'", "ғ"), ("gʻ", "ғ"), ("g‘", "ғ"), ("g`", "ғ"),
         ("sh", "ш"), ("ch", "ч"), ("yo", "ё"), ("yu", "ю"), ("ya", "я"), ("ts", "ц"), ("zh", "ж"), ("kh", "х")]
_LAT1 = str.maketrans({"a": "а", "b": "б", "c": "ц", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х", "i": "и",
                       "j": "ж", "k": "к", "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "q": "қ", "r": "р",
                       "s": "с", "t": "т", "u": "у", "v": "в", "w": "в", "x": "х", "y": "й", "z": "з"})
_UZ_SOFT = str.maketrans({"ў": "у", "қ": "к", "ғ": "г", "ҳ": "х"})  # базадаги номлар — русча


def to_cyr(text: str) -> str:
    """Лотин ҳарфли сўзларни кириллга ўгиради; шифр («Е1101-011», «Ц08-03-591-9») ва рақамларга тегмайди."""
    out = []
    for w in text.lower().split():
        if re.search(r"\d", w) or not re.search(r"[a-z]", w):
            out.append(w)
            continue
        w = re.sub(r"\be", "э", w)  # сўз боши: «epoksid» → «эпоксид»
        for a, b in _LAT2:
            w = w.replace(a, b)
        out.append(w.translate(_LAT1).replace("'", "").replace("ʻ", ""))
    return " ".join(out)


# ---- 2. ортиқча сўзлар ва синонимлар ----
STOP = set("""учун қайси расценка расценкаси расценкани ратсенка рассенка расценк олса олиш бўлади бўладими
керак ассалому алайкум ассалом салом раҳмат рахмат олдиндан юқоридаги қўлласа қўллаш ишлатса шунга шу
бу ва ёки билан ҳам нима қандай қанақа мумкин мумкинми илтимос ака ука жон
для какой какая какую какие можно ли на в во и по с со из под над это этот эта есть нужно надо подскажите
пожалуйста здравствуйте привет спасибо расценки расценку какую-то
завод заводи заводга цех цехи бино биноси объект объекти уй уйга хона хонада""".split())

# салом-алик ва ёрдамчининг ўзи ҳақидаги сўзлар («нималар қила оласан») — иш эмас; бошланиши бўйича (хато ёзилса ҳам)
META = ("салом", "ассалом", "алейк", "алайк", "нима", "қила", "қилол", "олас", "олам", "билас", "ёрдам", "кимсан",
        "сенга", "сизга", "привет", "здравств", "умееш", "можеш", "расскаж", "кто ты", "hello", "хелло")
META_WORDS = {"сен", "сиз", "мен", "ким", "ты", "вы", "что", "кто", "как", "дела", "яхши", "зўр", "ок"}


def _meta(w: str) -> bool:
    return w in META_WORDS or any(w.startswith(p) for p in META)


# халқ тилидаги ном → расценка номидаги сўзлар (ўзак шаклида). Бўш жой — иккаласи ҳам керак; «|» — биттаси етарли.
# Панелдан қўшимчалари ``Synonym``'да (шу ёзувда).
SYNONYMS = {
    "наполный": "неутопл|открыт|наружн", "напольный": "неутопл|открыт|наружн", "накладной": "неутопл|открыт|наружн",
    "накладная": "неутопл|открыт|наружн", "наружный": "наружн|открыт", "внутренний": "утопл|скрыт",
    "ичкаридан": "утопл|скрыт", "яширин": "скрыт", "очиқ": "открыт",
    "бўёқ": "окраск", "бўяш": "окраск", "бўялган": "окраск", "краска": "окраск", "покраска": "окраск",
    "пол": "пол", "поли": "пол", "полга": "пол", "полы": "пол",
    "наливной": "наливн", "эпоксид": "эпоксид", "эпоксидка": "эпоксид",
    "девор": "стен", "деворга": "стен", "шифт": "потолк", "томга": "кровл", "том": "кровл",
    "сувоқ": "штукатурк", "шпаклёвка": "шпаклевк", "шпатлёвка": "шпаклевк", "шпаклевка": "шпаклевк",
    "ғишт": "кирпич", "ғиштли": "кирпич", "терим": "кладк", "блок": "блок",
    "эшик": "двер", "дераза": "окон", "ойна": "остеклен",
    "кафел": "плитк", "кафель": "плитк", "плитка": "плитк", "керамогранит": "керамогранит",
    "тупроқ": "грунт", "қазиш": "разработк грунт", "кўмиш": "засыпк",
    "арматура": "арматур", "темир": "арматур", "бетон": "бетон", "қуйиш": "бетон", "стяжка": "стяжк",
    "гидроизоляция": "гидроизоляц", "изоляция": "изоляц", "иссиқлик": "утеплен", "утеплитель": "утеплен",
    "кабел": "кабел", "кабель": "кабел", "сим": "провод", "провод": "провод", "чироқ": "светильник",
    "вилка": "розетк", "розетка": "розетк", "выключатель": "выключател", "автомат": "автомат",
    "қувур": "труб", "труба": "труб", "кран": "кран", "унитаз": "унитаз", "раковина": "умывальник",
    "демонтаж": "демонтаж", "бузиш": "разборк|демонтаж", "сокиш": "разборк|демонтаж",
    "ламинат": "ламинат", "линолеум": "линолеум", "паркет": "паркет", "гипсокартон": "гипсокартон",
}

# ---- 3. русча қўшимчаларни кесиш (содда ўзак) ----
_ENDINGS = sorted("""ами ями ого его ому ему ыми ими ая яя ое ее ые ие ый ий ой ов ев ам ям ах ях ом ем ую юю
ы и а я о е у ю ь й га да ни ли""".split(), key=len, reverse=True)


def stem(word: str) -> str:
    for end in _ENDINGS:
        if word.endswith(end) and len(word) - len(end) >= 4:
            word = word[:-len(end)]
            break
    return word[:8]


def _db_synonyms() -> dict:
    from django.core.cache import cache
    data = cache.get("rassenka:syn")
    if data is None:
        from .models import Synonym
        data = dict(Synonym.objects.values_list("term", "means"))
        cache.set("rassenka:syn", data, 300)
    return data


@dataclass
class Query:
    raw: str
    groups: list = field(default_factory=list)  # [[ўзак, муқобил…], …] — ҳар гуруҳдан биттаси номда бўлса етарли
    stems: list = field(default_factory=list)  # ҳамма ўзаклар текис рўйхатда (кеш калити, мисоллар учун)
    dropped: list = field(default_factory=list)  # тушиб қолган сўзлар (базада йўқ ёки ортиқча)
    shifr: str = ""  # сўровда шифр бўлса


def parse(text: str) -> Query:
    q = Query(raw=" ".join(text.split())[:300])
    m = re.search(r"[ЕЦEeЕеЦц]\s?\d[\d\-\. ]{3,}\d", q.raw)
    if m:
        q.shifr = m.group(0).replace(" ", "")
    text = q.raw.replace(q.shifr, " ") if q.shifr else q.raw
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)  # «3х2,5» бир сўз бўлиб қолсин
    words = re.findall(r"[^\s,;:!?«»\"()]+", to_cyr(text))
    words = [w.strip(".") for w in words]
    syn = {**SYNONYMS, **_db_synonyms()}
    groups = []
    for w in words:
        w = w.strip("-'").lower()
        if len(w) < 3 or w in STOP or w.isdigit() or _meta(w):
            continue
        means = syn.get(w) or syn.get(w.translate(_UZ_SOFT))
        for part in (means.split() if means else [stem(w)]):
            alts = [a for a in dict.fromkeys(search_text(x) for x in part.split("|")) if a]
            if alts and alts not in groups:
                groups.append(alts)
    q.groups = groups[:8]
    q.stems = [a for g in q.groups for a in g]
    return q


# ---- 4. балл ----
@dataclass
class Hit:
    rate: object
    score: float
    cover: float  # 0..1 — ўзакларнинг қанча қисми (оғирлик бўйича) номда бор
    matched: list


def _weights(qs, stems) -> dict:
    total = max(qs.count(), 1)
    out = {}
    for s in stems:
        df = qs.filter(search__contains=s).count()
        out[s] = 0.0 if df == 0 else math.log((total + 1) / (df + 0.5)) + 1.0
    return out


def _word_re(a):
    """Ўзак сўз бошида бўлиши керак; қисқаси (≤4 ҳарф) — деярли бутун сўз: «пол» → «пол», «пола», лекин
    «поливинил» эмас."""
    tail = r"\S{0,3}(?=\s|$)" if len(a) <= 4 else ""
    return re.compile(r"(?:^|\s)" + re.escape(a) + tail)


def canon(shifr: str) -> str:
    """Шифрнинг ягона шакли: «Ц08-03-591-8» = «Ц803-591-8» = «Ц8-3-591-8» = «Ц0803-591-08» → «ц0803.591.8».
    Тўрт бўлакли ёзувда биринчи иккитаси — тўплам ва бўлим (08 + 03), уч бўлаклида — биринчиси бирга (0803)."""
    s = search_text(shifr)
    parts = [int(x) for x in re.findall(r"\d+", s)]
    if not s or len(parts) < 3:
        return s
    head = f"{parts[0]:02d}{parts[1]:02d}" if len(parts) >= 4 else f"{parts[0]:04d}"
    rest = parts[2:] if len(parts) >= 4 else parts[1:]
    return s[0] + head + "." + ".".join(str(x) for x in rest)


def _dedupe(hits):
    """Бир иш турли ёзилган шифрлар билан («Ц08-03-591-8», «Ц803-591-8», «Ц8-3-591-8») — биттаси қолади:
    энг кўп сметада учрагани. Бир хил ном ва бирлик — ҳам бир иш."""
    best, order = {}, []
    for h in hits:
        keys = (("s", canon(h.rate.shifr)), ("n", search_text(h.rate.name), search_text(h.rate.unit).replace(" ", "")))
        twin = next((best[k] for k in keys if k in best), None)
        if twin is None:
            order.append(h)
        elif h.rate.n_smeta > twin.rate.n_smeta and h.cover >= twin.cover:
            order[order.index(twin)] = h
            twin = None
        for k in keys:
            if twin is None or k not in best:
                best[k] = h if twin is None else twin
    return order


def rank(qs, query: Query, limit=30):
    """``qs`` — кўринадиган расценкалар. Қайтаради: (hits, weights). Базада умуман йўқ ўзак — ҳисобга олинмайди."""
    from django.db.models import Q
    fields = ("id", "shifr", "book", "name", "unit", "n_smeta", "n_owners", "n_variants", "search")
    if query.shifr and not query.groups:
        s = search_text(query.shifr)
        rows = list(qs.filter(search__contains=s).only(*fields)[:limit])
        return [Hit(r, 10.0, 1.0, [s]) for r in rows], {s: 1.0}
    w = _weights(qs, query.stems)
    groups = [[a for a in g if w[a] > 0] for g in query.groups]
    query.dropped = [g[0] for g, live in zip(query.groups, groups) if not live]
    groups = [g for g in groups if g]
    if not groups:
        return [], w
    cond = Q()
    for g in groups:
        for a in g:
            cond |= Q(search__contains=a)
    gw = [max(w[a] for a in g) for g in groups]  # гуруҳ оғирлиги — энг камёб муқобили бўйича
    pats = {a: _word_re(a) for g in groups for a in g}
    total_w = sum(gw)
    hits = []
    for r in qs.filter(cond).only(*fields).order_by("-n_smeta")[:3000]:
        m, got = [], 0.0
        for g, gwt in zip(groups, gw):
            found = [a for a in g if pats[a].search(r.search)]
            if found:
                m += found
                got += gwt
        # бир хил мосликда — кўп смета­чи ишлатгани ва қисқа номлиси (ортиқча иш қўшилмаган) олдинда
        score = got + 0.25 * math.log1p(r.n_owners) + 0.1 * math.log1p(r.n_smeta) - 0.002 * len(r.name)
        hits.append(Hit(r, score, got / total_w, m))
    hits.sort(key=lambda h: (-h.cover, -h.score, h.rate.shifr))
    return _dedupe(hits)[:limit], w


def clear(hits) -> bool:
    """Битта аниқ ғолиб (AI шарт эмас): биринчиси деярли ҳамма муҳим сўзни ўз ичига олади, кейингиси анча паст."""
    if not hits or hits[0].cover < 0.8:
        return False
    full = [h for h in hits if h.cover >= 0.999]
    if len(full) > 1:
        return False
    return len(hits) == 1 or hits[1].cover <= 0.5
