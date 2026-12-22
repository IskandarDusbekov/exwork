"""Суҳбат контексти: «Самарқандда-чи?», «380 мм бўлса-чи», «нархи қанча?» — олдинги савол давоми. AI'сиз.

Браузер ҳар саволда суҳбат белгисини (``chat``) юборади; олдинги саволлар ``ai.Call`` да шу белги билан сақланган
(фақат шу одамники — кирган бўлса ``user``, меҳмон бўлса IP хеши). Шулардан:

* **вилоят** — суҳбатда бир марта айтилган вилоят кейинги нарх саволларида ҳам ишлатилади (``Ctx.region``);
* **давомли савол** (``followup``) — қисқа савол ўз мавзусиз келса, олдингиси билан бирлаштирилади:
  1. нарх → фақат вилоят ёки йил: «Фарғонада-чи?» → «<олдинги материал> Фарғонада»;
  2. ҳисоб → фақат рақам: «380 мм бўлса-чи» → «380 мм — <олдинги ҳисоб саволи>» (янги рақам олдинда — у устун);
  3. «нархи қанча?» / «расценкаси» ёлғиз → олдинги мавзу (ҳисоб тури, нарх сўзлари ёки савол сўзлари) билан;
  4. тушунтириш → «яна», «-чи», «унда», «а если» билан қисқа савол → «<олдинги савол> — <янги>».
Бирлаштирилгани жавобда кўрсатилади («Суҳбат давоми: …») — одам нима тушунилганини кўради."""
import re
from dataclasses import dataclass, field

from . import router

LOOKBACK = 12  # суҳбатдаги охирги нечта ёзув

_FOLLOW = re.compile(r"(^|\s)(яна|бошка(си|сини)?|унда|агар|булса|болса|чи|а если|а для|а в|а что|тогда|еще|ещё|хам-?чи)(\s|$|\?)|-?чи\s*\??\s*$")
_CHI = re.compile(r"-?\s?(чи|chi)\b\s*\??", re.I)
_PRICE_ONLY = re.compile(r"^(нарх\w*|цен\w*|стоимост\w*|почем\w*|канча\w*|туради|сколько|стоит|сум\w{0,3}|у|ва|хозир\w*|"
                         r"кандай|какая|какой|а|бу|шу|унинг|его|её|ее)$")
_RAS_ONLY = re.compile(r"^(расцен\w*|рассен\w*|ратсен\w*|шифр\w*|норма\w*|кайси|какая|какой|а|бу|шу|унинг|у|канака)$")
_FILL = re.compile(r"^(яна|бошка\w*|унда|агар|булса|болса|чи|а|если|для|в|что|тогда|еще|ещё|хам|хамчи|канча\w*|сколько|"
                   r"булади|болади|буладими|туради|нарх\w*|цен\w*|учун|йил\w*|год\w*|-?чи|\?)$")
# ҳисоб тури → нарх / расценка қидирадиган мавзу
TOPIC = {"brick": ("ғишт", "ғишт терим"), "block": ("газоблок", "газоблок терим"), "concrete": ("бетон", "бетон қуйиш"),
         "rebar": ("арматура", "арматура боғлаш"), "room": ("бўёқ", "девор бўяш"), "nds": ("", "")}


@dataclass
class Ctx:
    calls: list = field(default_factory=list)  # энг янгиси биринчи: [{"q", "intent", "answer"}]
    region: str = ""  # суҳбатда айтилган вилоят (нарх)

    @property
    def last(self) -> dict:
        return self.calls[0] if self.calls else {}


def load(user, guest: str, chat: str) -> Ctx:
    """Шу одамнинг шу суҳбатдаги охирги ёзувлари (бошқа одамники ҳеч қачон)."""
    from .models import Call
    if not chat:
        return Ctx()
    who = {"user": user} if getattr(user, "is_authenticated", False) else {"user": None, "guest": guest}
    if not who.get("user") and not guest:
        return Ctx()
    rows = (Call.objects.filter(chat=chat, **who).exclude(query="").exclude(status=Call.Status.LIMIT)
            .order_by("-pk").values("query", "intent", "answer")[:LOOKBACK])
    ctx = Ctx(calls=[{"q": r["query"], "intent": r["intent"], "answer": r["answer"] or {}} for r in rows])
    ctx.region = next((c["answer"].get("region") for c in ctx.calls
                       if c["answer"].get("source") == "narx" and c["answer"].get("asked") and c["answer"].get("region")), "")
    return ctx


def _words(t: str) -> list:
    return [w for w in re.split(r"[\s,.!?:;]+", t) if w]


def _topic(last: dict, which: int) -> str:
    """Олдинги жавобнинг мавзуси: 0 — нарх учун, 1 — расценка учун."""
    a = last.get("answer") or {}
    src = a.get("source")
    if src == "hisob" and a.get("kind") in TOPIC:
        base = TOPIC[a["kind"]][which]
        inp = dict((x[0], x[1]) for x in a.get("inputs") or [] if isinstance(x, (list, tuple)) and len(x) == 2)
        if a["kind"] == "rebar" and inp.get("Диаметр"):
            base += " " + inp["Диаметр"].split("·")[0].replace("Ø", "").strip()
        if a["kind"] == "concrete" and inp.get("Марка"):
            base += " " + inp["Марка"]
        if a["kind"] in ("brick", "block") and which == 1 and inp.get("Қалинлик"):
            base += " " + inp["Қалинлик"]
        return base
    if src == "narx" and a.get("words"):
        return a["words"]
    if src in ("tezkor", "tushuntir", "kitob"):
        return router.search_words(last.get("q", ""))
    return ""  # расценка, шаблон, топилмаган жавоб — мавзуни тахмин қилмаймиз


def followup(q: str, ctx: Ctx):
    """(янги савол, кўникма, изоҳ) ёки None — савол ўзи мустақил бўлса."""
    last = ctx.last
    if not last:
        return None
    t = router.norm(q).replace("ё", "е")
    words = _words(t)
    if not words or len(words) > 7:
        return None
    a = last.get("answer") or {}
    src = a.get("source")
    # 3. «нархи қанча?» / «расценкаси қайси?» — ёлғиз
    if all(_PRICE_ONLY.match(w) for w in words) and any(re.match(r"нарх|цен|стоим|почем", w) for w in words):
        topic = _topic(last, 0)
        if topic:
            return f"{topic} нархи", "narx", topic
    if all(_RAS_ONLY.match(w) for w in words) and any(re.match(r"расцен|рассен|ратсен|шифр", w) for w in words):
        topic = _topic(last, 1)
        if topic:
            return f"{topic} расценкаси", "rassenka", topic
    # 1. нарх → фақат вилоят ёки йил
    if src == "narx" and a.get("words"):
        from . import narx
        bare = _CHI.sub("", q)  # «Тошкентда-чи?» → «Тошкентда» (вилоят шундагина танилади)
        _reg, asked, rest = narx._region_and_words(bare)
        rest = [w for w in _words(router.norm(rest)) if not _FILL.match(w) and not narx._YEAR.fullmatch(w)]
        year = narx._YEAR.search(t)
        if (asked or year) and not rest:
            return f"{a['words']} {bare}".strip(), "narx", a["words"]
    # 2. ҳисоб → фақат рақам (мавзу йўқ)
    if src == "hisob" and a.get("kind"):
        from . import hisob
        if re.search(r"\d", t) and not hisob.parse(q).kind:
            return f"{q} — {last['q']}"[:300], "hisob", last["q"]
    # 4. тушунтириш давоми
    if src in ("tezkor", "tushuntir", "kitob") and _FOLLOW.search(t):
        return f"{last['q']} — {q}"[:300], "savol", last["q"]
    return None


# «бу», «шу», «у», «унинг», «юқоридаги», «это», «его» — олдинги жавобга ишора: суҳбат тарихи AI'га берилади
_REFER = re.compile(r"(^|\s)(бу|шу|ушбу|у|уни|унинг|униси|ундан|унга|улар|уларни|юкоридаги|айтганинг|айтган|кейин|"
                    r"хам|это|этот|эта|эти|его|её|ее|их|тот|та|там|выше|тогда|еще|ещё)(\s|$|[?,.!])")
HISTORY_TURNS = 3


def _said(answer: dict) -> str:
    """Олдинги жавобнинг қисқаси (журналдаги ``Call.answer``дан): матн, танланган расценка ёки нарх мавзуси."""
    a = answer or {}
    if a.get("answer"):
        return str(a["answer"])[:300]
    if a.get("picks"):
        return "; ".join(f"{x.get('shifr')} {x.get('name', '')[:80]}" for x in a["picks"][:2])
    if a.get("source") == "narx" and a.get("words"):
        return f"нарх: {a['words']}"
    return ""


def dialog(q: str, ctx: Ctx) -> list:
    """[(савол, жавоб қисқаси), …] — эскидан янгига; фақат янги савол олдингисига ишора қилса ёки жуда қисқа бўлса
    (мустақил савол — тарихсиз: кеш ишлайди, AI бошқа мавзуни аралаштирмайди)."""
    if not ctx.calls:
        return []
    t = router.norm(q).replace("ё", "е")
    if not (_REFER.search(t) or _FOLLOW.search(t) or len(_words(t)) <= 3):
        return []
    out, seen = [], {q}
    for c in ctx.calls:  # бир савол журналда икки марта бўлиши мумкин (расценка топилмай, кейин тушунтириш) — биринчиси
        if c["q"] in seen:
            continue
        seen.add(c["q"])
        out.append((c["q"][:200], _said(c["answer"])))
        if len(out) >= HISTORY_TURNS:
            break
    return out[::-1]
