"""Ҳисоб-китоб кўникмаси: «10×3 м, 380 мм ғишт деворга нечта ғишт?» → аниқ ҳисоб. **Ҳисобни код қилади**, AI эмас.

Тамойил (фойдаланувчи қарори): алгоритм топади ва ҳисоблайди, AI фақат саволдан рақамларни ажратишга ёрдам беради.
1. ``parse`` — саволдан ҳисоб тури ва рақамлар (AI'сиз, пулсиз): ўлчамлар «10×3», «узунлиги 10», «12 м²», «380 мм»,
   «1,5 ғишт», «Ø12», «500 метр», «2 тонна», «М200», «1 200 000 сўм», «15%».
2. Етишмаган рақам — бир савол ва вариант тугмалари (масалан, девор қалинлиги: 250 / 380 / 510 мм).
3. Тур топилмаса ва йўналтирувчи «hisob» деса — ``extract``: арзон AI фақат JSON параметр қайтаради (ҳисобламайди).

Ҳисоблар (ҳаммаси «тахминан» — аниқ сарф расценка таркибида ёки лойиҳада):
* ``brick`` — ғишт девор: ҳажм, ғишт сони (1 м³ ≈ 394 дона), қоришма (≈ 0,24 м³/м³);
* ``block`` — газоблок: блок сони (600×200 юзали, 5% захира), ҳажм, елим (25–30 кг/м³);
* ``concrete`` — бетон ҳажми (Б×Э×Қ), М маркаси берилса — цемент (тахминий жадвал);
* ``rebar`` — пўлат арматура: метр ↔ кг/т (ГОСТ оғирлиги, ``narx.REBAR_KG_M``), 11,7 м стерженлар сони;
* ``room`` — хона: девор/пол юзаси, бўёқ (0,15 л/м² × 2 қават), сувоқ ҳажми (қалинлик берилса);
* ``nds`` — НДС билан ↔ НДС'сиз (ставка — ``settings.NDS_RATE``, саволда «%» берилса — шу)."""
import math
import re
from dataclasses import dataclass, field

from django.conf import settings

from . import router
from .narx import REBAR_KG_M

BRICK_PER_M3 = 394  # оддий ғишт 250×120×65, чок 10 мм (тахминан 390–400)
MORTAR_PER_M3 = 0.24  # м³ қоришма 1 м³ теримга (тахминан 0,23–0,25)
BRICK_MM = {0.5: 120, 1: 250, 1.5: 380, 2: 510, 2.5: 640}
BLOCK_FACE = 0.6 * 0.2  # газоблок 600×200 юзаси, м²
BLOCK_WASTE = 1.05
BLOCK_MM = (100, 150, 200, 250, 300, 375, 400, 500)
PAINT_L_M2 = 0.15  # бир қаватга, л/м² (сув асосли бўёқ, тахминан 0,1–0,2)
ROD_M = 11.7
# 1 м³ бетонга цемент М400, кг (тахминий; аниқ таркиб — лаборатория)
CEMENT_KG = {100: 170, 150: 215, 200: 250, 250: 290, 300: 340, 350: 380, 400: 420}

_N = r"(\d+(?:[.,]\d+)?)"
_X = r"\s*(?:м|метр)?\s*[xх×*]\s*"
_KIND = [
    ("nds", re.compile(r"\b(ндс|ндц|ккс|nds|vat|ндсиз|ндссиз)")),
    ("rebar", re.compile(r"арматур|\bарм\b|стержен|прут")),
    ("block", re.compile(r"газоблок|газобетон|пеноблок|\bблок")),
    ("brick", re.compile(r"гишт|кирпич|кладк")),
    ("room", re.compile(r"буек|буёк|краск|бояш|сувок|штукатур|шпакл|\bхона|комнат|потолок|шифт")),
    ("concrete", re.compile(r"бетон|\bкуб\b|фундамент|плита|ростверк|ленточн")),
]
TITLES = {"brick": "Ғишт девор", "block": "Газоблок девор", "concrete": "Бетон ҳажми", "rebar": "Арматура оғирлиги",
          "room": "Хона юзаси ва пардоз", "nds": "НДС ҳисоби"}


@dataclass
class Calc:
    kind: str = ""
    title: str = ""
    inputs: list = field(default_factory=list)  # [(номи, қиймат)] — нимани тушунди (одам текширади)
    results: list = field(default_factory=list)  # [{"t", "v", "u", "big"}]
    notes: list = field(default_factory=list)
    ask: str = ""
    options: list = field(default_factory=list)
    followups: list = field(default_factory=list)
    copy: str = ""
    by_ai: bool = False
    error: str = ""
    call_id: int = 0

    @property
    def ready(self) -> bool:
        return bool(self.results)

    def log(self) -> dict:
        return {"source": "hisob", "kind": self.kind, "inputs": [list(x) for x in self.inputs],
                "results": [[r["t"], r["v"], r["u"]] for r in self.results], "ask": self.ask, "ai": self.by_ai}


def fmt(v, nd=2) -> str:
    """1 234,5 — бутун бўлса касрсиз; 100 дан катта — бутунгача."""
    if v is None:
        return "—"
    if abs(v) >= 100 or abs(v - round(v)) < 1e-9:
        return f"{v:,.0f}".replace(",", " ")
    s = f"{v:,.{nd}f}".replace(",", " ").rstrip("0").rstrip(".")
    return s.replace(".", ",")


def _f(s) -> float:
    return float(str(s).replace(",", "."))


def _text(q: str) -> str:
    t = router.norm(q).replace("ё", "е")
    t = re.sub(r"(?<![a-zа-я])m(?=[\d²³]|\b)", "м", t)  # «m2», «m200» — лотин m
    t = t.replace("м²", "м2").replace("м³", "м3").replace("кв.м", "м2").replace("кв м", "м2").replace("квм", "м2")
    return re.sub(r"(?:ø|\bd|\bф)\s?(?=\d)", "ø", t)  # «Ø12», «d12», «ф12» — диаметр


def _kind(t: str) -> str:
    return next((k for k, rx in _KIND if rx.search(t)), "")


def _params(t: str) -> dict:
    """Саволдаги рақамлар (м, м², м³, мм, кг, т, %, М-марка, сўм)."""
    p = {}
    m = re.search(_N + _X + _N + r"(?:" + _X + _N + r")?", t)
    if m:
        p["dims"] = [_f(x) for x in m.groups() if x]
    for key, rx in (("L", r"(?:узунлиг|узун|длин|uzunlig)\w*\s*" + _N), ("H", r"(?:баландлиг|баланд|высот|бийиклиг)\w*\s*" + _N),
                    ("W", r"(?:кенглиг|эни\b|ширин)\w*\s*" + _N)):
        mm = re.search(rx, t)
        if mm:
            p[key] = _f(mm.group(1))
    mm = re.search(_N + r"\s*(?:м2\b|кв\b)", t)
    if mm:
        p["area"] = _f(mm.group(1))
    mm = re.search(_N + r"\s*(?:м3\b|куб\w*)", t)
    if mm:
        p["volume"] = _f(mm.group(1))
    mm = re.search(r"(?<![\d.,])" + _N + r"\s*мм\b", t)
    if mm:
        p["mm"] = _f(mm.group(1))
    mm = re.search(r"ø\s*" + _N, t)
    if mm:
        p["dia"] = _f(mm.group(1))
    # «12 арматура», «арматура 12», «12-лик арматура» — бирликсиз сон ҳам диаметр
    mm = re.search(r"(?<![\d.,])(\d{1,2})(?:-?лик)?\s+арматур|арматур\w*\s+(\d{1,2})(?![\d.,])(?!\s*(?:м\b|метр|кг|т\b|тонн|мм))", t)
    if mm and "dia" not in p:
        p["dia_bare"] = _f(mm.group(1) or mm.group(2))
    mm = re.search(_N + r"\s*(?:гишт|кирпич)", t)
    if mm and _f(mm.group(1)) in BRICK_MM:
        p["bricks_thick"] = _f(mm.group(1))
    mm = re.search(_N + r"\s*(?:метр\w*|п\.?м\b|м\b(?![23]))", t)
    if mm:
        p["length"] = _f(mm.group(1))
    mm = re.search(_N + r"\s*(?:тонн\w*|тн\b|т\b)", t)
    if mm:
        p["kg"] = _f(mm.group(1)) * 1000
    mm = re.search(_N + r"\s*(?:кг|килограм\w*)\b", t)
    if mm:
        p["kg"] = _f(mm.group(1))
    mm = re.search(_N + r"\s*%", t)
    if mm:
        p["pct"] = _f(mm.group(1))
    mm = re.search(r"\bм-?\s?(100|150|200|250|300|350|400)\b", t)
    if mm:
        p["grade"] = int(mm.group(1))
    money = re.sub(r"(?<=\d)[  ](?=\d{3}\b)", "", t)
    nums = [_f(x) for x in re.findall(r"\d+(?:[.,]\d+)?", money)]
    if nums:
        p["money"] = max(nums)
    return p


def _wall_area(p) -> float | None:
    if p.get("area"):
        return p["area"]
    d = p.get("dims") or []
    if len(d) >= 2:
        return d[0] * d[1]
    if p.get("L") and p.get("H"):
        return p["L"] * p["H"]
    return None


def _brick(c: Calc, p: dict):
    th = BRICK_MM.get(p.get("bricks_thick")) or (p.get("mm") if p.get("mm") in BRICK_MM.values() else None)
    vol = p.get("volume")
    area = _wall_area(p)
    if not vol and not th:
        c.ask = "Девор қалинлиги қанча?"
        c.options = ["120 мм (0,5 ғишт)", "250 мм (1 ғишт)", "380 мм (1,5 ғишт)", "510 мм (2 ғишт)"]
        return
    if not vol and not area:
        c.ask = "Девор ўлчами қанча? Узунлик × баландлик (м) ёки юзаси (м²)."
        c.options = ["10×3 м", "1 м²", "1 м³"]
        return
    if area:
        c.inputs.append(("Девор юзаси", f"{fmt(area)} м²"))
    if th:
        c.inputs.append(("Қалинлик", f"{fmt(th)} мм"))
    vol = vol or area * th / 1000
    if p.get("volume"):
        c.inputs.append(("Терим ҳажми", f"{fmt(vol)} м³"))
    n = vol * BRICK_PER_M3
    c.results = [{"t": "Ғишт", "v": fmt(math.ceil(n)), "u": "дона", "big": True},
                 {"t": "Терим ҳажми", "v": fmt(vol), "u": "м³"},
                 {"t": "Қоришма", "v": fmt(vol * MORTAR_PER_M3), "u": "м³"}]
    c.notes = [f"1 м³ теримга тахминан {BRICK_PER_M3} дона оддий ғишт (250×120×65) ва {fmt(MORTAR_PER_M3)} м³ қоришма.",
               "Эшик ва дераза ўринлари айрилмаган. Синиш учун 2–5% захира қўшинг.",
               "Аниқ сарф — терим расценкаси таркибида (ресурслар)."]
    c.followups = [f"ғишт терим {fmt(th)} мм расценкаси" if th else "ғишт терим расценкаси", "ғишт нархи", "қоришма нархи"]
    c.copy = f"Ғишт: {fmt(math.ceil(n))} дона; терим {fmt(vol)} м³; қоришма {fmt(vol * MORTAR_PER_M3)} м³"


def _block(c: Calc, p: dict):
    th = p.get("mm") if p.get("mm") in BLOCK_MM else None
    vol, area = p.get("volume"), _wall_area(p)
    if not th:
        c.ask = "Газоблок қалинлиги (девор қалинлиги) қанча?"
        c.options = ["200 мм", "250 мм", "300 мм", "400 мм"]
        return
    if not vol and not area:
        c.ask = "Девор ўлчами қанча? Узунлик × баландлик (м) ёки юзаси (м²)."
        c.options = ["10×3 м", "1 м²", "1 м³"]
        return
    if not area:
        area = vol / (th / 1000)
    vol = vol or area * th / 1000
    n = area / BLOCK_FACE * BLOCK_WASTE
    c.inputs = [("Девор юзаси", f"{fmt(area)} м²"), ("Қалинлик", f"{fmt(th)} мм"), ("Блок", f"600×200×{fmt(th)} мм")]
    c.results = [{"t": "Газоблок", "v": fmt(math.ceil(n)), "u": "дона", "big": True},
                 {"t": "Ҳажм", "v": fmt(vol), "u": "м³"},
                 {"t": "Елим", "v": f"{fmt(vol * 25)}–{fmt(vol * 30)}", "u": "кг"}]
    c.notes = ["Блок 600×200 мм юзали, 5% захира билан.", "Елим — тахминан 25–30 кг/м³ (2–3 мм чок); аниқ — пакетдаги сарф.",
               "Армопояс, U-блок ва арматура тўри алоҳида ҳисобланади."]
    c.followups = [f"газоблок терим {fmt(th)} мм расценкаси", "газоблок нархи", "армопояс қандай қилинади"]
    c.copy = f"Газоблок 600×200×{fmt(th)}: {fmt(math.ceil(n))} дона; {fmt(vol)} м³; елим {fmt(vol * 25)}–{fmt(vol * 30)} кг"


def _m(v: float) -> float:
    """Ўлчам: 100 дан катта — мм деб (400 → 0,4 м)."""
    return v / 1000 if v >= 100 else v


def _concrete(c: Calc, p: dict):
    d = p.get("dims") or []
    vol = p.get("volume")
    if len(d) == 3:
        a, b, h = (_m(x) for x in d)
        vol = a * b * h
        c.inputs.append(("Ўлчамлар", f"{fmt(a)} × {fmt(b)} × {fmt(h)} м"))
    elif not vol and p.get("area") and p.get("mm"):
        vol = p["area"] * p["mm"] / 1000
        c.inputs += [("Юза", f"{fmt(p['area'])} м²"), ("Қалинлик", f"{fmt(p['mm'])} мм")]
    if not vol:
        c.ask = "Ўлчамлари қанча? Узунлик × эн × баландлик (м), масалан «6×0,4×0,5»."
        c.options = ["10×0,4×0,6 м", "6×6×0,2 м", "1 м³"]
        return
    if p.get("volume"):
        c.inputs.append(("Ҳажм", f"{fmt(vol)} м³"))
    c.results = [{"t": "Бетон", "v": fmt(vol), "u": "м³", "big": True},
                 {"t": "3% захира билан", "v": fmt(vol * 1.03), "u": "м³"}]
    c.notes = ["Буюртмада 2–3% захира қўйилади (тўкилиш, қолип эгилиши)."]
    g = p.get("grade")
    if g in CEMENT_KG:
        kg = vol * CEMENT_KG[g]
        c.inputs.append(("Марка", f"М{g}"))
        c.results.append({"t": f"Цемент М400 (М{g} учун)", "v": fmt(kg), "u": f"кг ≈ {fmt(math.ceil(kg / 50))} қоп"})
        c.notes.append(f"Цемент — тахминан {CEMENT_KG[g]} кг/м³ (М{g}); аниқ таркиб лабораторияда танланади.")
    c.followups = [f"бетон М{g} нархи" if g else "бетон нархи", "бетон қуйиш расценкаси", "фундамент арматураси қанча кетади"]
    c.copy = f"Бетон: {fmt(vol)} м³ (захира билан {fmt(vol * 1.03)} м³)"


def _rebar(c: Calc, p: dict):
    d = p.get("dia") or (p.get("mm") if p.get("mm") in REBAR_KG_M else None) or p.get("dia_bare")
    d = int(d) if d and int(d) in REBAR_KG_M else None
    if not d:
        c.ask = "Арматура диаметри қанча?"
        c.options = ["Ø8", "Ø10", "Ø12", "Ø16"]
        return
    kg_m = REBAR_KG_M[d]
    c.inputs.append(("Диаметр", f"Ø{d} мм · {fmt(kg_m, 3)} кг/м"))
    if p.get("length"):
        L = p["length"]
        c.inputs.append(("Узунлик", f"{fmt(L)} м"))
        kg = L * kg_m
        c.results = [{"t": "Оғирлиги", "v": fmt(kg), "u": "кг", "big": True},
                     {"t": "Тоннада", "v": fmt(kg / 1000, 3), "u": "т"},
                     {"t": f"{fmt(ROD_M)} м стержень", "v": fmt(math.ceil(L / ROD_M)), "u": "дона"}]
        c.copy = f"Арматура Ø{d}: {fmt(L)} м = {fmt(kg)} кг ({fmt(kg / 1000, 3)} т)"
    elif p.get("kg"):
        kg = p["kg"]
        c.inputs.append(("Оғирлик", f"{fmt(kg)} кг"))
        L = kg / kg_m
        c.results = [{"t": "Узунлиги", "v": fmt(L), "u": "м", "big": True},
                     {"t": f"{fmt(ROD_M)} м стержень", "v": fmt(round(L / ROD_M)), "u": "дона (тахминан)"}]
        c.copy = f"Арматура Ø{d}: {fmt(kg)} кг = {fmt(L)} м"
    else:
        c.results = [{"t": "1 метр", "v": fmt(kg_m, 3), "u": "кг", "big": True},
                     {"t": "1 тоннада", "v": fmt(1000 / kg_m), "u": "м"}]
        c.copy = f"Арматура Ø{d}: 1 м = {fmt(kg_m, 3)} кг; 1 т = {fmt(1000 / kg_m)} м"
    c.notes = ["Пўлат арматура, ГОСТ бўйича номинал оғирлик. Композит арматура бошқа — у метрда сотилади."]
    c.followups = [f"арматура {d} мм нархи", "арматура боғлаш расценкаси"]


def _room(c: Calc, p: dict):
    d = p.get("dims") or []
    L, W = (d[0], d[1]) if len(d) >= 2 else (p.get("L"), p.get("W"))
    H = d[2] if len(d) >= 3 else p.get("H")
    walls = p.get("area")
    if not walls and L and W and H:
        walls = 2 * (L + W) * H
        c.inputs = [("Хона", f"{fmt(L)} × {fmt(W)} м, баландлиги {fmt(H)} м")]
    if not walls:
        c.ask = "Хона ўлчами қанча? Узунлик × эн × баландлик (м) ёки девор юзаси (м²)."
        c.options = ["4×5×3 м", "3×4×2,8 м", "40 м²"]
        return
    if p.get("area"):
        c.inputs = [("Юза", f"{fmt(walls)} м²")]
    c.results = [{"t": "Девор юзаси", "v": fmt(walls), "u": "м²", "big": True}]
    if L and W and not p.get("area"):
        c.results.append({"t": "Пол (шифт) юзаси", "v": fmt(L * W), "u": "м²"})
    c.results.append({"t": "Бўёқ, 2 қават", "v": fmt(walls * PAINT_L_M2 * 2, 1), "u": "л"})
    if p.get("mm") and p["mm"] <= 60:
        c.results.append({"t": f"Сувоқ {fmt(p['mm'])} мм", "v": fmt(walls * p["mm"] / 1000), "u": "м³ қоришма"})
    c.notes = [f"Бўёқ — тахминан {fmt(PAINT_L_M2)} л/м² бир қаватга; аниқ — банкадаги сарф.",
               "Эшик ва дераза ўринлари айрилмаган."]
    c.followups = ["девор бўяш расценкаси", "сувоқ расценкаси", "бўёқ нархи"]
    c.copy = f"Девор юзаси {fmt(walls)} м²; бўёқ {fmt(walls * PAINT_L_M2 * 2, 1)} л (2 қават)"


def _nds(c: Calc, p: dict, t: str):
    x = p.get("money")
    if not x or x < 10:
        c.ask = "Қайси сумма? Масалан: «1 200 000 сўм НДС'сиз қанча»."
        return
    rate = p.get("pct") if p.get("pct") and p["pct"] < 50 else float(getattr(settings, "NDS_RATE", 12))
    r = rate / 100
    c.inputs = [("Сумма", f"{fmt(x)} сўм"), ("Ставка", f"{fmt(rate)}%")]
    without = bool(re.search(r"сиз|без|чикар|ажрат|ичида|ндсиз|ндссиз", t))
    plus = bool(re.search(r"билан|куш|с ндс|с ндц|устига|кушиб", t)) and not without
    if plus:
        c.results = [{"t": "НДС билан", "v": fmt(x * (1 + r)), "u": "сўм", "big": True},
                     {"t": "НДС", "v": fmt(x * r), "u": "сўм"}]
        c.copy = f"{fmt(x)} + НДС {fmt(rate)}% = {fmt(x * (1 + r))} сўм"
    else:
        c.results = [{"t": "НДС'сиз", "v": fmt(x / (1 + r)), "u": "сўм", "big": True},
                     {"t": "Ичидаги НДС", "v": fmt(x - x / (1 + r)), "u": "сўм"}]
        if not without:
            c.results.append({"t": "Агар сумма НДС'сиз бўлса — НДС билан", "v": fmt(x * (1 + r)), "u": "сўм"})
        c.copy = f"{fmt(x)} сўм (НДС {fmt(rate)}% билан) → НДС'сиз {fmt(x / (1 + r))} сўм"
    c.notes = [f"Ставка {fmt(rate)}% — амалдаги Солиқ кодекси билан текширинг. Сметада ресурс нархлари НДС'сиз ёзилади."]
    c.followups = ["НДС сметада қаерда қўшилади"]


_RUN = {"brick": _brick, "block": _block, "concrete": _concrete, "rebar": _rebar, "room": _room}


def compute(kind: str, p: dict, t: str = "") -> Calc:
    c = Calc(kind=kind, title=TITLES.get(kind, "Ҳисоб"))
    if kind == "nds":
        _nds(c, p, t)
    elif kind in _RUN:
        _RUN[kind](c, p)
    return c


def parse(q: str) -> Calc:
    """AI'сиз: тур ва рақамлар. Тур топилмаса — бўш ``Calc`` (kind="")."""
    t = _text(q)
    kind = _kind(t)
    if not kind:
        return Calc()
    return compute(kind, _params(t), t)


def strong(q: str, c: Calc) -> bool:
    """Йўналтирувчи «hisob» демаса ҳам ҳисоб жавоби берилсинми: тайёр натижа бор ва савол нарх эмас
    («арматура 12 мм нархи» — нарх; «12 мм арматура 500 метр неча кг» — ҳисоб)."""
    if not c.ready:
        return False
    t = _text(q)
    if c.kind == "nds":
        return True
    return not re.search(r"нарх|цена|стоим|почем|сум\b|сўм", t)


EXTRACT = """Сен фақат саволдан ҳисоб параметрларини ажратасан, ҳисобламайсан.
kind: brick (ғишт девор), block (газоблок), concrete (бетон ҳажми), rebar (арматура оғирлиги/узунлиги),
room (хона юзаси, бўёқ, сувоқ), nds (НДС), "" (ҳисоб эмас).
Сонлар — саволда айтилгани, бирлиги: L, W, H — метр; area — м²; volume — м³; mm — қалинлик ёки диаметр, мм;
length — метр (арматура); kg — килограмм; grade — бетон маркаси (200); money — сўм; pct — фоиз.
Саволда йўқ сонни ЁЗМА (null). Фақат JSON:
{"kind":"","L":null,"W":null,"H":null,"area":null,"volume":null,"mm":null,"length":null,"kg":null,"grade":null,"money":null,"pct":null}"""


def _clean_extract(d) -> dict:
    if not isinstance(d, dict) or d.get("kind") not in TITLES:
        return {}
    out = {"kind": d["kind"]}
    for k in ("L", "W", "H", "area", "volume", "mm", "length", "kg", "grade", "money", "pct"):
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1e12:
            out[k] = float(v)
    return out


def extract(user, q: str, *, guest="", chat="") -> Calc:
    """Тур AI'сиз топилмаса: арзон AI фақат параметрларни ажратади (JSON), ҳисобни шу модул қилади."""
    from . import service as AI
    model = AI.provider.model_name()
    key = AI.make_key("hisob", "h1", model, router.norm(q).strip("?.! "))
    try:
        d = AI.run("hisob", user=user, key=key, query=q[:300], system=EXTRACT, prompt=f"САВОЛ: {q[:300]}",
                   check=_clean_extract, guest=guest, chat=chat, max_tokens=150, model=model)
    except AI.Refused as e:
        return Calc(error=str(e))
    kind = d.get("kind", "")
    if not kind:
        return Calc(call_id=d.get("_call") or 0)
    p = {k: v for k, v in d.items() if k not in ("kind", "_cached", "_call")}
    if p.get("L") and p.get("W") and p.get("H"):
        p["dims"] = [p["L"], p["W"], p["H"]]
    if kind == "rebar" and p.get("mm"):
        p["dia"] = p["mm"]
    if kind == "concrete" and p.get("grade"):
        p["grade"] = int(p["grade"])
    c = compute(kind, p, _text(q))
    c.by_ai, c.call_id = True, d.get("_call") or 0
    return c
