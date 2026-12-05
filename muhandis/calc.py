"""Муҳандис AI ҳисоблари: ҳар бир ҳисоб — аниқ формула (AI рақам ўйлаб топмайди, фақат шу ерни чақиради).

Ҳар бир ҳисоб ``CALCS`` да: номи, тушунтириши, параметрлари ва функцияси. ``tools.py`` шулардан Claude учун
асбоблар (tools) тузади, жавобда формула ва қадамлар ҳам қайтади — смета­чи текшира олсин.
"""
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

STEEL = 7850  # пўлат зичлиги, кг/м³
# 1 м² деворга ғишт сони (250×120×65, чоки билан) — девор қалинлиги ғиштда
BRICKS_PER_M2 = {0.5: 51, 1.0: 102, 1.5: 153, 2.0: 204, 2.5: 255}


class CalcError(ValueError):
    """Нотўғри қиймат — AI'га хато бўлиб қайтади, у фойдаланувчидан қайта сўрайди."""


@dataclass
class Param:
    key: str
    title: str
    unit: str = ""
    default: Optional[float] = None  # None — мажбурий
    kind: str = "number"  # number | string
    choices: Tuple = ()

    @property
    def required(self) -> bool:
        return self.default is None


@dataclass
class Calc:
    key: str
    title: str
    hint: str
    params: List[Param]
    fn: Callable[..., dict]
    group: str = "Ҳисоб"
    examples: List[str] = field(default_factory=list)


def _r(v: float, nd: int = 3) -> float:
    v = round(float(v), nd)
    return int(v) if v == int(v) else v


def _pos(name: str, v, allow_zero=False) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise CalcError(f"«{name}» сон бўлиши керак")
    if v < 0 or (v == 0 and not allow_zero):
        raise CalcError(f"«{name}» мусбат сон бўлиши керак")
    return v


# ===================== ҳисоблар =====================
def concrete(uzunlik, kenglik, balandlik, soni=1, zaxira=0):
    a, b, h = _pos("узунлик", uzunlik), _pos("кенглик", kenglik), _pos("баландлик", balandlik)
    n, z = _pos("сони", soni), _pos("заҳира", zaxira, True)
    v1 = a * b * h
    total = v1 * n * (1 + z / 100)
    return {"natija": _r(total), "birlik": "м³", "formula": "V = a × b × h × n × (1 + заҳира%)",
            "qadamlar": [f"Битта элемент: {_r(a)} × {_r(b)} × {_r(h)} = {_r(v1)} м³",
                         f"{_r(n)} та: {_r(v1 * n)} м³", *( [f"+{_r(z)}% заҳира: {_r(total)} м³"] if z else [])]}


def rebar(diametr, uzunlik, soni=1):
    d, L, n = _pos("диаметр", diametr), _pos("узунлик", uzunlik), _pos("сони", soni)
    kg_m = 0.00617 * d * d  # = π·d²/4 · 7850 / 10⁶
    total = kg_m * L * n
    return {"natija": _r(total, 2), "birlik": "кг", "qoshimcha": {"тонна": _r(total / 1000, 4), "кг/м": _r(kg_m, 3)},
            "formula": "m = 0,00617 × d² × L × n (d — мм, L — м)",
            "qadamlar": [f"1 м: 0,00617 × {_r(d)}² = {_r(kg_m, 3)} кг/м",
                         f"Жами узунлик: {_r(L)} × {_r(n)} = {_r(L * n)} м",
                         f"Масса: {_r(kg_m, 3)} × {_r(L * n)} = {_r(total, 2)} кг"]}


def brick(maydon, qalinlik=1, zaxira=0):
    s, z = _pos("майдон", maydon), _pos("заҳира", zaxira, True)
    try:
        t = float(qalinlik)
    except (TypeError, ValueError):
        raise CalcError("«қалинлик» — 0,5; 1; 1,5; 2 ёки 2,5 ғишт")
    if t not in BRICKS_PER_M2:
        raise CalcError("«қалинлик» — 0,5; 1; 1,5; 2 ёки 2,5 ғишт")
    per = BRICKS_PER_M2[t]
    total = s * per * (1 + z / 100)
    return {"natija": int(round(total + 0.4999)), "birlik": "дона", "formula": "N = S × (1 м² даги ғишт) × (1 + заҳира%)",
            "qadamlar": [f"{_r(t)} ғишт қалинликда 1 м² га {per} дона (250×120×65, чоки билан)",
                         f"{_r(s)} м² × {per} = {_r(s * per, 1)} дона", *( [f"+{_r(z)}% заҳира"] if z else [])]}


def vat(summa, foiz=12, rejim="qoshish"):
    s, p = _pos("сумма", summa, True), _pos("фоиз", foiz, True)
    if rejim not in ("qoshish", "ajratish"):
        raise CalcError("«режим» — qoshish ёки ajratish")
    if rejim == "qoshish":
        tax = s * p / 100
        return {"natija": _r(s + tax, 2), "birlik": "сўм", "qoshimcha": {"ҚҚС": _r(tax, 2), "ҚҚСсиз": _r(s, 2)},
                "formula": "ҚҚС билан = S × (1 + p/100)", "qadamlar": [f"ҚҚС: {_r(s, 2)} × {_r(p)}% = {_r(tax, 2)}",
                                                                       f"Жами: {_r(s + tax, 2)}"]}
    net = s / (1 + p / 100)
    return {"natija": _r(net, 2), "birlik": "сўм", "qoshimcha": {"ҚҚС": _r(s - net, 2), "ҚҚС билан": _r(s, 2)},
            "formula": "ҚҚСсиз = S / (1 + p/100)", "qadamlar": [f"{_r(s, 2)} / {_r(1 + p / 100, 4)} = {_r(net, 2)}",
                                                                 f"ҚҚС: {_r(s - net, 2)}"]}


def percent(summa, foiz):
    s, p = _pos("сумма", summa, True), float(foiz)
    part = s * p / 100
    return {"natija": _r(s + part, 2), "birlik": "", "qoshimcha": {"фоиз қисми": _r(part, 2)},
            "formula": "S + S × p/100", "qadamlar": [f"{_r(s, 2)} × {_r(p)}% = {_r(part, 2)}", f"Жами: {_r(s + part, 2)}"]}


def sheet(qalinlik, uzunlik, kenglik, soni=1):
    t, L, w, n = _pos("қалинлик", qalinlik), _pos("узунлик", uzunlik), _pos("кенглик", kenglik), _pos("сони", soni)
    kg = STEEL * (t / 1000) * L * w * n
    return {"natija": _r(kg, 2), "birlik": "кг", "qoshimcha": {"тонна": _r(kg / 1000, 4)},
            "formula": "m = 7850 × t × L × B × n (t — мм → м)",
            "qadamlar": [f"1 м²: 7,85 × {_r(t)} = {_r(7.85 * t, 3)} кг", f"Майдон: {_r(L * w * n, 3)} м²", f"Масса: {_r(kg, 2)} кг"]}


def pipe(diametr, devor, uzunlik):
    D, t, L = _pos("ташқи диаметр", diametr), _pos("девор қалинлиги", devor), _pos("узунлик", uzunlik)
    if t * 2 >= D:
        raise CalcError("Девор қалинлиги диаметрнинг ярмидан кичик бўлиши керак")
    kg_m = 0.02466 * t * (D - t)
    return {"natija": _r(kg_m * L, 2), "birlik": "кг", "qoshimcha": {"кг/м": _r(kg_m, 3)},
            "formula": "m = 0,02466 × t × (D − t) × L (D, t — мм; L — м)",
            "qadamlar": [f"1 м: 0,02466 × {_r(t)} × ({_r(D)} − {_r(t)}) = {_r(kg_m, 3)} кг/м", f"× {_r(L)} м = {_r(kg_m * L, 2)} кг"]}


def paint(maydon, sarf=0.15, qatlam=2, zaxira=0):
    s, c, k, z = _pos("майдон", maydon), _pos("сарф", sarf), _pos("қатлам", qatlam), _pos("заҳира", zaxira, True)
    total = s * c * k * (1 + z / 100)
    return {"natija": _r(total, 2), "birlik": "кг (л)", "formula": "Q = S × сарф × қатлам × (1 + заҳира%)",
            "qadamlar": [f"{_r(s)} м² × {_r(c)} × {_r(k)} қатлам = {_r(s * c * k, 2)}", *( [f"+{_r(z)}% заҳира"] if z else [])]}


def screed(maydon, qalinlik_mm, zaxira=0):
    s, t, z = _pos("майдон", maydon), _pos("қалинлик", qalinlik_mm), _pos("заҳира", zaxira, True)
    v = s * t / 1000 * (1 + z / 100)
    return {"natija": _r(v, 3), "birlik": "м³", "formula": "V = S × t × (1 + заҳира%)",
            "qadamlar": [f"{_r(s)} м² × {_r(t)} мм = {_r(s * t / 1000, 3)} м³", *( [f"+{_r(z)}% заҳира"] if z else [])]}


CALCS: Dict[str, Calc] = {c.key: c for c in (
    Calc("beton_hajmi", "Бетон ҳажми", "Пойдевор, плита, устун, тўсин — тўғри бурчакли элемент ҳажми (м³).",
         [Param("uzunlik", "Узунлик", "м"), Param("kenglik", "Кенглик", "м"), Param("balandlik", "Баландлик / қалинлик", "м"),
          Param("soni", "Элементлар сони", "дона", 1), Param("zaxira", "Заҳира", "%", 0)], concrete),
    Calc("armatura_massasi", "Арматура массаси", "Диаметр ва узунлик бўйича арматура оғирлиги.",
         [Param("diametr", "Диаметр", "мм"), Param("uzunlik", "Битта стержень узунлиги", "м"), Param("soni", "Сони", "дона", 1)], rebar),
    Calc("gisht_soni", "Ғишт сони", "Девор майдони ва қалинлиги бўйича ғишт сони.",
         [Param("maydon", "Девор майдони (тешиклар чиқарилган)", "м²"),
          Param("qalinlik", "Девор қалинлиги (ғиштда)", "ғишт", 1, choices=(0.5, 1, 1.5, 2, 2.5)),
          Param("zaxira", "Заҳира", "%", 0)], brick),
    Calc("qqs", "ҚҚС", "Суммага ҚҚС қўшиш ёки суммадан ҚҚСни ажратиш.",
         [Param("summa", "Сумма", "сўм"), Param("foiz", "ҚҚС фоизи", "%", 12),
          Param("rejim", "Режим", "", "qoshish", kind="string", choices=("qoshish", "ajratish"))], vat, group="Пул"),
    Calc("foiz_qoshish", "Фоиз қўшиш", "Суммага фоиз (устама, қўшимча харажат, инфляция) қўшиш. Камайтириш учун манфий фоиз.",
         [Param("summa", "Сумма", ""), Param("foiz", "Фоиз", "%")], percent, group="Пул"),
    Calc("metall_list", "Металл лист массаси", "Пўлат лист оғирлиги.",
         [Param("qalinlik", "Қалинлик", "мм"), Param("uzunlik", "Узунлик", "м"), Param("kenglik", "Кенглик", "м"),
          Param("soni", "Сони", "дона", 1)], sheet),
    Calc("truba_massasi", "Пўлат қувур массаси", "Думалоқ пўлат қувур оғирлиги.",
         [Param("diametr", "Ташқи диаметр", "мм"), Param("devor", "Девор қалинлиги", "мм"), Param("uzunlik", "Узунлик", "м")], pipe),
    Calc("boyoq_sarfi", "Бўёқ / грунт сарфи", "Майдон, сарф меъёри ва қатламлар бўйича.",
         [Param("maydon", "Майдон", "м²"), Param("sarf", "1 м² га сарф (бир қатлам)", "кг/м²", 0.15),
          Param("qatlam", "Қатламлар", "", 2), Param("zaxira", "Заҳира", "%", 0)], paint),
    Calc("styajka_hajmi", "Стяжка / сувоқ ҳажми", "Майдон ва қалинлик бўйича қоришма ҳажми.",
         [Param("maydon", "Майдон", "м²"), Param("qalinlik_mm", "Қалинлик", "мм"), Param("zaxira", "Заҳира", "%", 0)], screed),
)}


def run(key: str, values: dict) -> dict:
    """Ҳисоб: {"natija", "birlik", "formula", "qadamlar", ...}. Нотўғри қиймат — ``CalcError``."""
    c = CALCS.get(key)
    if not c:
        raise CalcError(f"«{key}» деган ҳисоб йўқ")
    kw = {}
    for p in c.params:
        v = values.get(p.key)
        if v is None or v == "":
            if p.required:
                raise CalcError(f"«{p.title}» берилмаган")
            v = p.default
        kw[p.key] = v
    out = c.fn(**kw)
    out["hisob"] = c.title
    out["kiritilgan"] = {p.title + (f", {p.unit}" if p.unit else ""): kw[p.key] for p in c.params}
    return out
