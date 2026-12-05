"""Нарх кўникмаси: «M200 бетон нархи Самарқандда» → каталог ва нарх базасидан нарх карталари. AI чақирилмайди.

Ҳамма сонни алгоритм ҳисоблайди (ўртачаланмайди — паст / медиана / юқори ҳақиқий нархлардан), хулоса матни ҳам
шаблон билан ёзилади: нархни AI ҳеч қачон айтмайди ва ўзгартирмайди.

Манбалар:
* **каталог** (``katalog``) — сайтда очиқ нашрлар (энг янгиси): заводлар нархи, вилоятлар, олдинги чоракдан ўзгариш,
  нашрлар бўйича тренд. Ҳамма кўради (``/katalog/`` саҳифасида ҳам очиқ);
* **нарх базаси** (``narxbaza.Stat``) — сметалардан йиғилган нархлар: вилоят × йил, паст / ўрта / юқори. Фақат кирган
  фойдаланувчига; ким юклагани, файл, объект — чиқмайди.

Қидирув: савол белгилари ва вилоят сўзлари ташланади, лотин → кирилл, халқ номлари → каталогдаги русча ном
(``FOLK``), «ишчи ҳаққи» → «затраты труда рабочих» (``_PHRASES``); йил («2026») — алоҳида, сўз эмас. Ҳамма сўз мос
келмаса — энг камёб сўз қолдирилиб, қолганлари бўйича яна қидирилади. Нарх базасида хато ёзилган сўз ҳам топилади
(«затради» ≈ «затраты», «страителий» ≈ «строителей»)."""
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from django.urls import reverse
from django.utils.http import urlencode

from katalog import browse as B
from katalog import services as K
from resbase.regions import REGION_LABELS, guess_region

from . import router

DEFAULT_REGION = "toshkent_sh"
MAX_CARDS = 4
MAX_FIRMS = 5

# ўзбекча / халқ номи (кирилл, юмшоқ ҳарфлар билан) → каталогдаги сўз
FOLK = {
    "семент": "цемент", "гишт": "кирпич", "гишти": "кирпич", "кум": "песок", "куми": "песок", "шагал": "щебень",
    "шебен": "щебень", "кувур": "труба", "кувури": "труба", "буёк": "краска", "буеги": "краска", "мих": "гвоздь",
    "сим": "провод", "тахта": "доска", "ойна": "стекло", "охак": "известь", "кабел": "кабель", "арматура": "арматура",
    "темир": "арматура", "пенопласт": "пенополистирол", "шифер": "шифер", "черепица": "черепица", "плита": "плит",
    "плитка": "плитка", "блок": "блок", "газоблок": "газобетон", "профнастил": "профнастил", "гипсокартон": "гипсокартон",
}
# бир неча сўзли халқ номи (кирилл, юмшоқ ҳарфлар билан) → сметадаги ном
_PHRASES = [
    (re.compile(r"\b(ишчи(лар)?(нинг)? (иш )?хакк?и\w*|иш хакк?и\w*|ишчи ойлиг\w*|ойлик|зарплат\w*|оплат\w* труда|"
                r"иш кучи\w*|ставк\w* рабоч\w*|затрат\w* труда?|ишчи соат\w*)"), "затраты труда рабочих"),
]
# саломлашиш ва тўлдирувчи сўзлар (нарх қидирувига кирмайди)
_FILL = {"салом", "ассалому", "алайкум", "алейкум", "здравствуйте", "привет", "менга", "мен", "бизга", "шу", "бу", "йил",
         "йилги", "йилга", "йилда", "йилнинг", "учун", "мне", "нам", "нужно", "нужен", "этот", "этого", "год", "года",
         "году", "для", "на", "илтимос", "пожалуйста", "кандай", "какие", "какой", "буйича", "по", "хозирги", "текущий"}
_PLACE_RX = re.compile(r"^(вило[яа]?т|вилоят|облас|туман|район)\w*$")  # «вилоатини» каби хато ёзилгани ҳам
_YEAR = re.compile(r"\b(20[1-4]\d)\b")
# вилоят сўзидан кейин келадиган қўшимча сўзлар (қидирувга кирмайди)
_PLACE = {"вилояти", "вилоят", "вилоятида", "шахри", "шахар", "шахрида", "области", "область", "город", "г", "да", "даги"}


@dataclass
class Card:
    """Битта маҳсулотнинг нархи (каталог)."""
    name: str
    unit: str
    region: str
    region_label: str
    currency: str
    low: float | None
    mid: float | None
    high: float | None
    firms_n: int
    date: object
    growth: float | None
    firms: list = field(default_factory=list)  # [{"name", "net"}] — арзонидан
    regions: list = field(default_factory=list)  # [{"key", "label", "mid", "pct", "on"}] — арзонидан
    trend: list = field(default_factory=list)  # [{"label", "mid"}] — эскидан янгига
    spark: str = ""  # SVG polyline нуқталари
    mid_pct: int = 50  # ўрта нарх паст–юқори оралиғининг қаерида (шкала)
    g_pct: int = 0  # олдинги чоракдан ўзгариш, % (бутун, ишорасиз); 0 — кўрсатилмайди
    url: str = ""
    copy: str = ""


@dataclass
class NbRow:
    """Нарх базасидан (сметалардан йиғилган) битта ресурс."""
    name: str
    unit: str
    low: float
    mid: float | None
    high: float
    n: int
    year: int
    region_label: str


@dataclass
class Result:
    query: str
    words: str = ""
    region: str = ""
    region_label: str = ""
    region_asked: bool = False
    region_from_chat: bool = False  # вилоят саволда эмас — суҳбатда аввал айтилган
    year: int | None = None  # сўровда айтилган йил (нарх базаси учун)
    edition: object = None
    cards: list = field(default_factory=list)
    total: int = 0
    more_url: str = ""
    nb: list = field(default_factory=list)
    summary: list = field(default_factory=list)  # хулоса — қисқа гаплар
    note: str = ""
    loose: bool = False  # ҳамма сўз мос келмади — бир сўзсиз топилди
    elsewhere: bool = False  # сўралган вилоятда йўқ — бошқа вилоятлардан
    weak: bool = False  # каталогда фақат ўхшаши («цементная штукатурка») — нарх базаси олдин кўрсатилади
    sug: list = field(default_factory=list)  # кейинги савол таклифлари (босса — шу савол юборилади)

    def log(self) -> dict:
        """Панел учун жавоб қисқаси (``ai.Call.answer``)."""
        return {"source": "narx", "words": self.words, "region": self.region, "asked": self.region_asked, "total": self.total,
                "cards": [{"name": c.name[:120], "unit": c.unit, "mid": c.mid, "region": c.region} for c in self.cards],
                "nb": [{"name": r.name[:120], "mid": r.mid} for r in self.nb], "note": self.note}


def _region_and_words(text: str):
    """(вилоят калити, сўровда айтилганми, қидирув сўзлари)."""
    region, _why = guess_region([router.norm(text), (text or "").lower()])
    tosh = False
    if not region and re.search(r"(^|\s)тошкент", router.norm(text)):  # «Тошкентда» (вилоят деб айтилмаса) — шаҳар
        region, tosh = "toshkent_sh", True
    words = []
    for w in router.search_words(text).split():
        n = router.norm(w).strip("?.,!")
        if n in _PLACE or _PLACE_RX.match(n) or (region and guess_region([n, w.lower()])[0]) or (tosh and n.startswith("тошкент")):
            continue
        words.append(w)
    return (region or DEFAULT_REGION), bool(region), " ".join(words)


def _terms(words: str) -> list:
    """Қидирув сўзлари каталог шаклида: лотин → кирилл, халқ номи → русча, ``search_text``."""
    out = []
    t = re.sub(r"\bиш чи(лар)?\b", r"ишчи\1", router.norm(words))  # «ish chi haqqi» — бўлиб ёзилган «ишчи»
    for rx, to in _PHRASES:
        t = rx.sub(to, t)
    for w in t.split():
        w = w.strip("?.,!")
        if not w or w in _FILL or w.startswith("йил") or _YEAR.fullmatch(w) or (len(w) < 2 and not w.isdigit()):
            continue
        w = FOLK.get(w, FOLK.get(w.rstrip("и"), w))
        out += [x for x in K.search_text(w).split() if x and x not in _UNITS]
    return list(dict.fromkeys(out))[:8]


_UNITS = {"мм", "см", "м", "кг", "т", "тн", "шт", "м2", "м3", "л", "п", "пм"}

# бошқа хил маҳсулотни билдирувчи сўзлар: сўровда бўлмаса — шу номлар пастга («арматура 12» → аввал пўлат,
# «базальтовая / стеклокомпозитная арматура» — кейин). Бу сўзлар бор номлар бошқа товар ва кўпинча бошқа бирликда.
_ALT_WORDS = ("базальт", "стекл", "композит", "пластик", "полимер", "фибр", "углепласт", "пвх", "полиэтилен")
_ALT = None


def _alt_words():
    global _ALT
    if _ALT is None:
        _ALT = tuple(K.search_text(w) for w in _ALT_WORDS)
    return _ALT


def _is_alt(toks, terms) -> bool:
    """Номда сўровда йўқ «бошқа хил» сўзи борми (масалан, «базальтовая», «стеклокомпозитная»)."""
    alt = [a for a in _alt_words() if not any(a in t or t.startswith(a[:4]) for t in terms)]
    return any(a in tok for tok in toks for a in alt)


# бирликларни солиштириш учун бир шаклга
_UNIT_KEY = {"т": "т", "тн": "т", "тонна": "т", "тонн": "т", "кг": "кг", "м": "м", "пм": "м", "мп": "м", "погм": "м",
             "шт": "шт", "дона": "шт", "м2": "м2", "квм": "м2", "м3": "м3", "кубм": "м3", "куб": "м3", "л": "л"}


def unit_key(unit: str) -> str:
    u = re.sub(r"[\s.\-]+", "", (unit or "").lower()).replace("²", "2").replace("³", "3")
    return _UNIT_KEY.get(u, u)


# пўлат арматура: 1 м оғирлиги, кг (ГОСТ 34028 / 5781, номинал диаметр, мм)
REBAR_KG_M = {6: 0.222, 8: 0.395, 10: 0.617, 12: 0.888, 14: 1.21, 16: 1.58, 18: 2.0, 20: 2.47, 22: 2.98, 25: 3.85,
              28: 4.83, 32: 6.31, 36: 7.99, 40: 9.87}


def _rebar_dia(name: str, words: str = ""):
    for src in (words, name):
        for m in re.finditer(r"(?<![\d.,])(\d{1,2})(?![\d.,])", src or ""):
            d = int(m.group(1))
            if d in REBAR_KG_M:
                return d
    return None


def rebar_line(name: str, unit: str, mid, cur: str = "сўм", words: str = "") -> str:
    """Пўлат арматура нархини тонна ↔ метрга ўгириш (ГОСТ оғирлиги бўйича). Композит ва бошқа товарга — йўқ."""
    n = router.norm(name)
    if mid is None or "арматур" not in n or any(w in n for w in ("базальт", "стекл", "композит", "пластик")):
        return ""
    u, d = unit_key(unit), _rebar_dia(name, words)
    if not d or u not in ("т", "м"):
        return ""
    kg = REBAR_KG_M[d]
    if u == "т":
        return (f"Пўлат арматура Ø{d}: 1 м ≈ {str(kg).replace('.', ',')} кг → 1 т ≈ {_num(1000 / kg)} м; "
                f"{_num(mid)} {cur}/т ≈ {_num(mid * kg / 1000)} {cur}/м.")
    return (f"Пўлат арматура Ø{d}: 1 м ≈ {str(kg).replace('.', ',')} кг; {_num(mid)} {cur}/м ≈ "
            f"{_num(mid * 1000 / kg)} {cur}/т.")


def _score(name_tokens, terms):
    """Ҳар сўз учун: сўзнинг ўзи — 3, сўз боши — 2, ичида — 1, йўқ — 0 (рўйхат)."""
    out = []
    for t in terms:
        best = 0
        for tok in name_tokens:
            if tok == t:
                best = 3
                break
            if tok.startswith(t):
                best = max(best, 2)
            elif t in tok and not t.isdigit():
                best = max(best, 1)
        out.append(best)
    return out


def _tokens(search: str) -> list:
    """Номдаги сўзлар + қўшни ҳарф/рақам бўлаклари бирга («М-200» → «м 200» → яна «м200»; «1 ПК» → «1пк»)."""
    toks = search.split()
    glued = [a + b for a, b in zip(toks, toks[1:]) if len(a) <= 3 and (b[:1].isdigit() or a[-1:].isdigit())]
    return toks + glued


def _find(ed, terms, region, eds):
    """(маҳсулотлар, бир сўзсиз топилдими, аниқми). Сўз номдаги сўзнинг бошига мос келиши керак («М200» ≠ «RM200»).
    Тартиб: биринчи сўз номнинг бошида (асосий нарса — «Кирпич…», «(на кирпич)» эмас), кейин мослик. «Аниқ» —
    биринчисида биринчи сўз алоҳида сўз бўлиб, номнинг бошида бор. Ҳамма сўз мос келмаса — битта сўзсиз."""
    if not terms:
        return [], False, False
    items = B.browse(ed, region=region, eds=eds)["items"]
    meta = B._base(ed)[1]
    scored = []
    for it in items:
        toks = _tokens(meta[it["pk"]]["search"])
        sc = _score(toks, terms)
        hit = [x >= 2 for x in sc]
        scored.append((it, toks, sc, sum(hit), _is_alt(toks, terms)))
    need = len(terms)
    for want, loose in ((need, False), (need - 1, True)):
        if want < 1 or (loose and need < 2):
            break
        rows = [r for r in scored if r[3] >= want]
        if rows:
            first = terms[0]

            def pos(r):  # биринчи сўз номнинг қаерида (олдинда — асосий нарса: «Кирпич…», «(на кирпич)» эмас)
                return next((i for i, tok in enumerate(r[1]) if tok.startswith(first)), 99)
            rows.sort(key=lambda r: (pos(r) > 2, r[4], -sum(r[2]), pos(r), -r[0]["st"]["firms"], len(r[1])))
            return [r[0] for r in rows], loose, rows[0][2][0] == 3 and pos(rows[0]) <= 2 and not loose
    return [], False, False


def _spark(values, w=120, h=28) -> str:
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    step = w / (len(vals) - 1)
    return " ".join(f"{i * step:.1f},{h - 3 - (v - lo) / span * (h - 6):.1f}" for i, v in enumerate(vals))


def _card(ed, eds, item) -> Card:
    from jobs.views_katalog import _firms
    st = item["st"]
    c = Card(name=item["name"], unit=item["unit"], region=item["region"], region_label=item["region_label"],
             currency=item["currency"], low=st["low"], mid=st["mid"], high=st["high"], firms_n=st["firms"],
             date=st["date"], growth=item["growth"])
    rows = _firms(ed, [item]).get((item["pk"], item["region"], item["currency"]), [])
    c.firms = [{"name": f["firm"], "net": f["net"]} for f in rows[:MAX_FIRMS]]
    stats, _meta = B._base(ed)
    regs = [(reg, s["mid"]) for (reg, cur), s in (stats.get(item["pk"]) or {}).items()
            if cur == item["currency"] and s["mid"] is not None]
    top = max((m for _r, m in regs), default=0) or 1
    c.regions = sorted(({"key": r, "label": REGION_LABELS.get(r, r), "mid": m, "pct": round(100 * m / top),
                         "on": r == item["region"]} for r, m in regs), key=lambda x: x["mid"])
    for e in reversed(eds[:6]):  # эскидан янгига
        s = (B._base(e)[0].get(item["pk"]) or {}).get((item["region"], item["currency"]))
        if s and s["mid"] is not None:
            c.trend.append({"label": e.period, "mid": s["mid"]})
    c.spark = _spark([t["mid"] for t in c.trend])
    if c.low is not None and c.high and c.mid is not None and c.high > c.low:
        c.mid_pct = round(100 * (c.mid - c.low) / (c.high - c.low))
    if c.growth is not None:
        c.g_pct = round(abs(c.growth) * 100)
    c.url = reverse("katalog_public") + "?" + urlencode({"q": item["name"][:100], "region": item["region"]})
    cur = "сўм" if item["currency"] == "UZS" else item["currency"]
    c.copy = f"{item['name']}\t{item['unit']}\t{_num(st['mid'])} {cur} (НДС'сиз, {item['region_label']}, {ed.period})"
    return c


def _num(v) -> str:
    if v is None:
        return "—"
    return f"{v:,.0f}".replace(",", " ") if abs(v) >= 100 else f"{v:,.2f}".replace(",", " ").replace(".", ",")


def _near(t: str, tok: str) -> bool:
    """Хато ёзилган сўз: бош ҳарфлари бир хил ва деярли ўхшаш («затради» ≈ «затраты», «страителий» ≈ «строителей»)."""
    if len(t) < 4 or len(tok) < 4 or t[:2] != tok[:2] or abs(len(t) - len(tok)) > 3 or t.isdigit():
        return False
    n = 0
    for a, b in zip(t, tok):
        if a != b:
            break
        n += 1
    return n >= min(5, len(t) - 1) or SequenceMatcher(None, t, tok).ratio() >= 0.78


def _nb_score(terms, s: str):
    """(топилмаган сўзлар сони, балл): номда бор — 2, хато ёзилгани ўхшаши бор — 1."""
    toks = s.split()
    miss = score = 0
    for t in terms:
        if t in s:
            score += 2
        elif any(_near(t, tok) for tok in toks):
            score += 1
        else:
            miss += 1
    return miss, score


def _narxbaza(terms, region, limit=4, year=None) -> list:
    """Нарх базасидан: номида ҳамма сўз (ёки хато ёзилгани) бор ресурслар; 3 ва ундан кўп сўзда биттаси бўлмаса ҳам.
    Йил: айтилгани (бўлмаса — энг янгиси); вилоят: айтилгани (бўлмаса — бор вилоят)."""
    from narxbaza.models import Item, Stat
    if not terms:
        return []
    allow = 1 if len(terms) >= 3 else 0
    found = []
    for pk, name in Item.objects.filter(stats__isnull=False).distinct().values_list("pk", "name").iterator(chunk_size=2000):
        s = K.search_text(name)
        miss, score = _nb_score(terms, s)
        if miss <= allow:
            found.append((miss, -score, len(s), pk))
    found.sort()
    out = []
    for *_k, pk in found[:30]:
        sts = list(Stat.objects.filter(item_id=pk).select_related("item").order_by("-year"))
        pick = [lambda s: s.region == region and s.year == year, lambda s: s.region == region,
                lambda s: s.year == year, lambda s: True] if year else [lambda s: s.region == region, lambda s: True]
        st = next((s for f in pick for s in sts if f(s)), None)
        if st is None:
            continue
        out.append(NbRow(name=st.item.name, unit=st.item.unit, low=float(st.low),
                         mid=float(st.mid) if st.mid is not None else None, high=float(st.high), n=st.n, year=st.year,
                         region_label=REGION_LABELS.get(st.region, st.region)))
        if len(out) >= limit:
            break
    return out


def _summary(res) -> list:
    c = res.cards[0] if res.cards else None
    out = []
    if c and c.mid is not None:
        cur = "сўм" if c.currency == "UZS" else c.currency
        out.append(f"{c.region_label}, {res.edition.period}: ўртача {_num(c.mid)} {cur} / {c.unit} (НДС'сиз).")
        if c.firms_n > 1:
            out.append(f"{c.firms_n} та завод: энг арзони {_num(c.low)}, энг қиммати {_num(c.high)}.")
        if c.growth is not None and abs(c.growth) >= 0.005:
            out.append(f"Олдинги чоракдан {'қимматлаган' if c.growth > 0 else 'арзонлаган'}: "
                       f"{'+' if c.growth > 0 else '−'}{abs(c.growth) * 100:.0f}%.")
        if len(c.regions) > 1:
            cheap = c.regions[0]
            if not cheap["on"]:
                out.append(f"Энг арзон вилоят — {cheap['label']}: {_num(cheap['mid'])}.")
    if res.nb and not c:  # фақат нарх базасидан: сўралган вилоят / йил бўлмаса — очиқ айтилади
        r = res.nb[0]
        if res.region_asked and r.region_label != res.region_label:
            out.append(f"{res.region_label} бўйича сметалардан нарх ҳали йўқ — {r.region_label}, {r.year} кўрсатилди.")
        elif res.year and r.year != res.year:
            out.append(f"{res.year} йил учун нарх ҳали йўқ — энг янгиси ({r.year}) кўрсатилди.")
    if c and c.mid is not None:
        rb = rebar_line(c.name, c.unit, c.mid, "сўм" if c.currency == "UZS" else c.currency, res.words)
        if rb:
            out.append(rb)
    units = list(dict.fromkeys(unit_key(x.unit) for x in res.cards if x.unit))
    if len(units) > 1:
        out.append(f"Карталарда бирлик ҳар хил ({', '.join(x.unit for x in res.cards[:3])}) — нархни бирлиги билан солиштиринг.")
    if c and res.nb and unit_key(res.nb[0].unit) != unit_key(c.unit):
        out.append(f"Диққат: каталог нархи «{c.unit}» учун, сметалардаги — «{res.nb[0].unit}» учун; "
                   f"бевосита солиштириб бўлмайди.")
    if res.region_from_chat and out:
        out.insert(0, f"Вилоят — суҳбатдан: {res.region_label} (бошқаси керак бўлса, номини ёзинг).")
    if res.elsewhere and c:
        out.insert(0, f"{res.region_label}да каталогда топилмади — бошқа вилоятлардан кўрсатяпман.")
    if res.weak:
        out = ["Каталогда айнан шу ном йўқ — фақат ўхшашлари бор."] + (["Сметалардаги нархлар — пастда."] if res.nb else [])
        return out
    if res.total > len(res.cards):
        out.append(f"Яна {res.total - len(res.cards)} та ўхшаш маҳсулот бор — каталогда ҳаммасини кўринг.")
    return out


def answer(user, text: str, region_hint: str = "") -> Result:
    """Асосий кириш нуқтаси (пулсиз). ``region_hint`` — суҳбатда аввал айтилган вилоят (``ai.kontekst``):
    саволда вилоят бўлмаса — шу ишлатилади ва хулосада «суҳбатдан» деб айтилади."""
    from jobs.views_katalog import public_editions
    region, asked, words = _region_and_words(text)
    from_chat = False
    if not asked and region_hint in REGION_LABELS:
        region, asked, from_chat = region_hint, True, True
    y = _YEAR.search(words)
    res = Result(query=" ".join((text or "").split())[:300], words=words, region=region,
                 region_label=REGION_LABELS.get(region, region), region_asked=asked, year=int(y.group(1)) if y else None,
                 region_from_chat=from_chat)
    terms = _terms(words)
    if not terms:
        res.note = "Қайси материал нархини билмоқчисиз? Номини ёзинг: масалан, «цемент М400 нархи»."
        return res
    eds = public_editions()
    if eds:
        res.edition = eds[0]
        items, res.loose, strong = _find(eds[0], terms, region, eds)
        if not strong:  # шу вилоятда аниқ йўқ — бошқа вилоятлардан (ҳар маҳсулот ўзининг энг кўп таклифли вилояти)
            alt, loose2, strong2 = _find(eds[0], terms, "", eds)
            if strong2 or (alt and not items):
                items, res.loose, res.elsewhere = alt, loose2, True
        res.weak = bool(items) and not strong and not (res.elsewhere and strong2)
        res.total = len(items)
        res.cards = [_card(eds[0], eds, i) for i in items[:MAX_CARDS]]
        res.more_url = reverse("katalog_public") + "?" + urlencode({"q": words[:100], "region": region if asked else "all"})
    if getattr(user, "is_authenticated", False):
        res.nb = _narxbaza(terms, region, year=res.year)
    if not res.cards and not res.nb:
        res.note = ("Бу ном билан нарх топилмади. Номини каталогдагидек ёзиб кўринг (масалан, «Цемент М400», "
                    "«ВВГнг 3х2,5», «Арматура А500С»).")
    res.summary = _summary(res)
    res.sug = _suggest(res, terms, eds)
    return res


def _short(name: str, n=4) -> str:
    out = " ".join(name.replace(",", " ").split()[:n])
    return out if len(out) <= 40 else out[:40].rsplit(" ", 1)[0].rstrip("-")


def _suggest(res, terms, eds) -> list:
    """Кейинги савол таклифлари: топилса — бошқа вилоятлардаги нархи; топилмаса — каталогдаги яқин номлар
    (ҳар сўз алоҳида қидирилади). Ҳаммаси алгоритмдан, пулсиз."""
    out = []
    if res.weak:  # фақат ўхшаши топилган — бошқа вилоятдаги нархини таклиф қилиш чалғитади
        return out
    if res.cards:
        c = res.cards[0]
        for r in [x for x in c.regions if not x["on"]][:2]:
            out.append(f"{_short(c.name)} нархи {r['label']}")
        if len(res.cards) > 1:
            out.append(f"{_short(res.cards[1].name)} нархи {res.region_label}")
    elif eds and not res.nb:
        seen = set()
        for t in terms[:3]:
            items = _find(eds[0], [t], "", eds)[0]
            for it in items[:2]:
                s = _short(it["name"])
                if s.lower() not in seen:
                    seen.add(s.lower())
                    out.append(f"{s} нархи")
    return out[:4]
