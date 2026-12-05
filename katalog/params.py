"""Номдан параметрлар (2-босқич): смета ва каталогдаги бир хил маҳсулот турли ёзилади —
«КАБЕЛЬ ВВГНГ(А)-LS 3Х2,5» ва «Кабели силовые … ВВГнг(А)LS 3х2,5 на напряжение до 0,66 кв». Нарх номи бўйича
деярли топилмайди (0,7%), лекин тури + асосий параметрлари бир хил бўлса — бу бир маҳсулот.

Имзо (``signature``) фақат аниқ ўқилган параметрлардан: ``key`` — тури ва асосий ўлчами (қидириш учун),
``attrs`` — қўшимча белгилар (PN, SDR, девор қалинлиги, канализация, гофр, резьба …). Солиштириш (``compare``):

* ``attrs`` да иккала томонда бор ва фарқ қилса — **мос эмас** (масалан PN25 ≠ PN10, канализация ≠ сув);
* ҳаммаси бир хил — **аниқ**; бир томонда ёзилмагани бор — **қисман** (қайси белги номаълумлиги кўрсатилади).

Ҳеч бир параметр тахмин қилинмайди: ўқилмаса — имзо йўқ.
"""
import re

_TO_CYR = str.maketrans({"a": "а", "b": "в", "c": "с", "e": "е", "h": "н", "k": "к", "m": "м", "o": "о", "p": "р",
                         "t": "т", "x": "х", "y": "у", "ё": "е"})
_FIRE = re.compile(r"(frlsltx|frhf|frls|lsltx|ltx|hf|ls)$")


def _clean(name: str) -> str:
    t = str(name or "").lower().replace("ё", "е")
    t = t.replace("×", "х").replace("*", "х").replace("ø", " д ").replace("⌀", " д ")
    t = re.sub(r"(?<=\d),(?=\d)", ".", t)
    t = re.sub(r"(?<=\d)\s*[xх]\s*(?=\d)", "х", t)  # 3 x 2.5 → 3х2.5 (лотин x ҳам)
    return re.sub(r"\s+", " ", t).strip()


def _num(s) -> str:
    f = float(s)
    return str(int(f)) if f.is_integer() else f"{f:g}"


def _sig(kind, key, label, **attrs):
    return {"kind": kind, "key": f"{kind}|{key}", "label": label, "attrs": {k: v for k, v in attrs.items() if v not in (None, "")}}


# ===================== кабель ва сим =====================
# марка илдизлари (кириллда): шулардан бошланмаса — кабель маркаси эмас («КАНАЛ 12Х12», «ТРОЙНИК 25Х20»)
_ROOTS = ("аввг", "ввг", "кввг", "апвбшв", "пвбшв", "авббшв", "вббшв", "авбшв", "вбшв", "апвпу", "пвпу", "апвп", "пвп",
          "апвв", "пвв", "кпвв", "кпвбшв", "кпсв", "кпс", "ксвв", "ксвпв", "кспв", "кспэв", "ккпвэ", "пвс", "швввп",
          "шввп", "пугв", "пугнп", "пунп", "ппгнг", "ппг", "пв1", "пв3", "апв", "пув", "пв", "кг", "кгвв", "нум", "сип",
          "тппэп", "тпп", "впп", "ввп", "кввбшв", "квббшв", "асб", "сб", "аабл", "ааб", "пвкв", "кпвэв", "акввг", "аппв",
          "ппв", "пугп", "ппо")
_NOT_MARK = {"пвх", "пэ", "пп"}  # изоляция материали («ПВХ изоляцией»), марка эмас
_WIRE1 = ("пв1", "пв3", "пвз", "апв", "пв", "ппо", "пугв", "пугп")  # бир толали: «АПВ 185» = 1х185
_CABLE_WORD = re.compile(r"\bкабел[иья]?\b|\bкабель|\bпровод[аы]?\b|\bпроводник|\bшнур|\bсип\b")
_NOT_CABLE = re.compile(r"кабельн\w*\s+(канал|лоток|лотк|органайзер|короб|муфт|наконечн|стяжк|бирк|колодц|сооруж)|"
                        r"\b(наконечник|лоток|лотк\w*|профил\w*|бирк\w*|концев\w*|проволок\w*|муфт\w*|стяжк\w*|"
                        r"полк\w*|польк\w*|кабель-канал|органайзер|разъем|коннектор|hdmi|usb|vga|patch|патч)\b")
_CORES = re.compile(r"(?<![\d.])(\d{1,3})\s*х\s*(\d{1,3}(?:\.\d{1,2})?)(?:\s*х\s*(\d(?:\.\d{1,2})?))?"
                    r"(?:\s*\+\s*(\d{1,2})\s*х\s*(\d{1,3}(?:\.\d{1,2})?))?")


def _cable_mark(head: str) -> str:
    h = re.sub(r"\(\s*[аa]\s*\)", "а", head)
    h = re.sub(r"(?<=[а-яa-z])\s*-\s*(?=[а-яa-z])", "", h)
    for w in reversed(re.findall(r"[а-яa-z0-9]+", h)):
        if len(w) > 18 or w.isdigit():
            continue
        m = _FIRE.search(w) if re.search(r"[a-z]", w) else None
        fire = m.group(1) if m else ""
        core = (w[:-len(fire)] if fire else w).translate(_TO_CYR)
        if core in _NOT_MARK:
            continue
        if any(core.startswith(r) for r in _ROOTS) and re.fullmatch(r"[а-я0-9]+", core):
            return core.replace("пвз", "пв3") + fire
    return ""


def cable(name: str):
    t = _clean(name)
    if not _CABLE_WORD.search(t) or _NOT_CABLE.search(t):
        return None
    m = _CORES.search(t)
    if not m:
        return _single(t)
    mark = _cable_mark(t[:m.start()]) or _cable_mark(t[m.end():m.end() + 40])
    if not mark:
        return None
    spec = f"{int(m.group(1))}х{_num(m.group(2))}" + (f"х{_num(m.group(3))}" if m.group(3) else "")
    if m.group(4):
        spec += f"+{int(m.group(4))}х{_num(m.group(5))}"
    shown = mark.upper().replace("НГ", "нг")
    for f in ("FRLSLTX", "LSLTX", "FRLS", "FRHF", "LTX", "HF", "LS"):
        if shown.endswith(f):
            shown = shown[:-len(f)] + "-" + f
            break
    v = re.search(r"(?<!\d)(?<!\d\.)(0\.66|0\.4|0\.38|1|3|6|10|20|35)\s*-?\s*кв\b", t)
    kv = v.group(1) if v else ""
    return _sig("cable", f"{mark}|{spec}", f"кабель {shown} {spec.replace('.', ',')}" + (f" {kv.replace('.', ',')} кВ" if kv else ""),
                kv=kv)


_AS = re.compile(r"(?<![а-я])ас\s*-?\s*(\d{2,3})(?:\s*/\s*(\d{1,2}(?:\.\d{1,2})?))?(?![\d.])")


def _single(t):
    """Кесим белгисиз: бир толали сим («Провода установочные АПВ 185», «ПВ1 50») ёки пўлат-алюминий «АС-35/6,2»."""
    c = t.translate(_TO_CYR)
    if re.search(r"неизолир|не\s+изолир|сталеалюмин|\bпровод\w*\s+ас\b|(?<![а-я])ас\s*-\s*\d", c):
        m = _AS.search(c)
        if m and 10 <= int(m.group(1)) <= 800:
            st = _num(m.group(2)) if m.group(2) else ""
            return _sig("cable", f"ас|{int(m.group(1))}", f"сим АС-{m.group(1)}" + (f"/{st.replace('.', ',')}" if st else ""),
                        steel=st)
        return None
    for w in _WIRE1:
        m = re.search(rf"(?<![а-я0-9]){w}\s*-?\s*(\d{{1,3}}(?:\.\d{{1,2}})?)(?![\d.х])(?!\s*кв\b)", c)
        if m and 0.3 <= float(m.group(1)) <= 800:
            mark = w.replace("пвз", "пв3")
            sec = _num(m.group(1))
            return _sig("cable", f"{mark}|1х{sec}", f"сим {mark.upper()} 1х{sec.replace('.', ',')}")
    return None


# ===================== қувур, профиль, фитинг =====================
_PIPE = re.compile(r"^\s*(?:[а-я]+(?:ые|ая|ой|ый|ий)\s+){0,2}(?:труб(?:а|ы|о|ой)?|трубопровод\w*)\b")
_NOT_PIPE = re.compile(r"теплоизол|изоляц|термоусад|трубчат|\bтрубк|утеплит|скорлуп|хомут|опор|подвес|кронштейн")
_PROFILE = re.compile(r"прямоугольн|квадратн|профильн")
_FIT = [("муфт", "муфта"), ("тройник", "тройник"), ("отвод", "отвод"), ("угольник", "отвод"), ("колено", "отвод"),
        ("кран", "кран"), ("заглушк", "заглушка"), ("переход", "переход"), ("крестовин", "крестовина"),
        ("фланц", "фланец"), ("фланец", "фланец"), ("вентил", "вентиль"), ("задвижк", "задвижка"), ("клапан", "клапан"),
        ("п/п тройник", "тройник"), ("п/п муфт", "муфта"), ("п/п отвод", "отвод"), ("п/п кран", "кран"),
        ("п/п заглушк", "заглушка"), ("п/п переход", "переход")]
_MAT = [("пэкс", re.compile(r"\bpe-?x[abc]?\b|\bpex\b|\bпэкс\b|сшит\w*\s+полиэтилен")),
        ("пэрт", re.compile(r"\bpe-?rt\b|\bпэ-?рт\b")),
        ("пэ", re.compile(r"полиэтилен|\bпэ\s*-?\s*\d*\b|\bpe\s*-?\d*\b|\bпнд\b|\bpe-?rt\b")),
        ("пп", re.compile(r"полипропилен|\bпп\b|\bppr?[cs]?\b|\bппр\b|\bп/п\b")),
        ("пвх", re.compile(r"\bн?пвх\b|\bpvc\b|поливинилхлорид|винипласт")),
        ("пўлат", re.compile(r"стальн|\bсталь\b|электросварн|водогазопровод|бесшовн|\bвгп\b")),
        ("чўян", re.compile(r"чугун")),
        ("мис", re.compile(r"\bмедн"))]
_DIAM = re.compile(r"(?:наружн\w*\s+)?(?:диаметр\w*|\b(?:ду|дн|dn|д|d|ф)(?![а-яa-z]))\s*[.=:]?\s*(?:до\s*)?"
                   r"(\d{2,4}(?:\.\d)?)((?:\s*[-х/]\s*\d{2,4})*)")
_PLAIN = re.compile(r"(?<![\d.х])(\d{2,4})\s*х\s*(\d{1,2}(?:\.\d{1,2})?)(?![\d.]*\s*х)")  # 110х6.6 — ташқи×девор
_MM = re.compile(r"(?<![\d.х])(\d{2,4})\s*мм")
_SDR = re.compile(r"\bsdr\s*-?\s*(\d{1,2}(?:\.\d)?)")
_PN = re.compile(r"\b(?:pn|рн|пн)\s*-?\s*(\d{1,2}(?:\.\d)?)\b")
_WALL = re.compile(r"толщ(?:\w*|\.)\s*(?:стенки)?\s*[:=]?\s*(\d{1,2}(?:\.\d{1,2})?)")


def _material(t):
    return next((code for code, rx in _MAT if rx.search(t)), "")


# белгилар уч ҳолатда: "ҳа" (ёзилган), "йўқ" (тескариси ёзилган: «гладкая», «ГВС»), "" (номаълум)
_FLAG_RX = {
    "kan": (r"канализ|\bканал\b|\bканал\.", r"\bгвс\b|\bхвс\b|водоснаб|отоплен|горяч|холодн|напорн|\bpn\s*\d|\bsdr\b"),
    "gofr": (r"гофр|гибк", r"гладк|жестк"),
    "arm": (r"армир|композит|стекловолок|алюмин\w*\s*(слоем|фольг)|\bfiber|\bglass", r"неармир|без\s+армир"),
    "rez": (r"резьб|комбинир|\bкомб\b|американ|\bвр\b|\bнр\b|\bвн\.\s*р|\bнар\.\s*р|\d\s*/\s*[248]\b",
            r"\bсоед|равнопроход|под\s+пайку|\bсварн"),
    # электр симлари учун қувур (IEK, «с зондом») — сув / канализация қувури эмас
    "elek": (r"\biek\b|generica|электротехн|для\s+(прокладки\s+)?(кабел|провод)|кабелепровод|с\s+зондом|электромонтаж",
             r"канализ|водопровод|водоснаб|\bгвс\b|\bхвс\b|отоплен|напорн|\bpn\s*\d|\bsdr\b"),
    # олдиндан изоляцияланган (ППУ, оболочкали) иссиқлик қувури — оддий пўлат қувур эмас
    "ppu": (r"\bппу\b|предизолир|пенополиуретан|в\s+(ппу|пэ)\s+изоляц|оболочк", r"без\s+изоляц"),
}
_ANGLE = re.compile(r"(?:\bгр\.?\s*|\bградус\w*\s*)(\d{2,3})\b|(?<![\d.])(\d{2,3})\s*(?:°|град|гр\b)")
_THREAD = re.compile(r"[хx]\s*(\d\s+\d\s*/\s*[248]|\d\s*/\s*[248]|1)(?![\d.])|(?<![\d.х])(\d\s*/\s*[248])\s*(?:\"|дюйм)")


def _flags(t):
    out = {}
    for k, (yes, no) in _FLAG_RX.items():
        out[k] = "ҳа" if re.search(yes, t) else "йўқ" if re.search(no, t) else ""
    return out


def _subtype(t, mat):
    if mat != "пўлат":
        return mat
    for k, rx in (("вгп", r"водогазопровод|\bвгп\b"), ("эс", r"электросварн"), ("бш", r"бесшовн")):
        if re.search(rx, t):
            return f"пўлат-{k}"
    return "пўлат"


_NOT_PROFILE = re.compile(r"оцинк|[пгсzlтш]\s*-?\s*образ|створк|направляющ|стоечн|потолоч|гипс|кнауф|\bп[пнсу]\s*\d|"
                          r"алюмин|пвх|пластик|мембран|профилирован|уплотнит|резин|декоратив|для\s+грани|монтажн|"
                          r"strut|iek|перфорир")
_PROF_DIMS = re.compile(r"(?<![\d.х])(\d{2,3})\s*х\s*(\d{2,3})\s*х\s*(\d{1,2}(?:\.\d{1,2})?)(?![\d.]*\s*х)")


def profile(name):
    """Профиль (тўғри бурчакли / квадрат) қувур: «Трубы профильные 40х20х2», сметада «ПРОФИЛЬ 60Х40Х3» (т)."""
    t = _clean(name)
    head = re.match(r"^\s*(?:профил\w*(?:\s+(?:труб\w*|кв\.?|стальн\w*))?|труб\w*\s+(?:стальн\w*\s+)?профил\w*)\b", t)
    if not ((_PIPE.match(t) and _PROFILE.search(t)) or head) or _NOT_PROFILE.search(t):
        return None
    m = re.search(r"(?<![\d.])(\d{2,3})\s*х\s*(\d{2,3})(?![\d.])", t)
    if not m:
        return None
    a, b = sorted((int(m.group(1)), int(m.group(2))), reverse=True)
    w = _WALL.search(t)
    wall = _num(w.group(1)) if w else ""
    if not wall:
        m2 = re.search(rf"{m.group(0)}\s*х\s*(\d{{1,2}}(?:\.\d{{1,2}})?)", t)
        wall = _num(m2.group(1)) if m2 else ""
    if head and not _PROFILE.search(t) and not (wall and float(wall) <= 12 and b >= 10):
        return None  # «ПРОФИЛЬ 60Х40Х3» — девори ёзилгандагина профиль қувур деб олинади
    s = _sig("prof", f"{a}х{b}", f"профиль қувур {a}×{b}" + (f"×{wall.replace('.', ',')}" if wall else ""), wall=wall)
    if wall:  # ГОСТ 30245: 1 м массаси ≈ 0,0157·s·(A+B−2,86·s), кг
        s["mass"] = {"м": round(0.0157 * float(wall) * (a + b - 2.86 * float(wall)), 4)}
    return s


# ===================== гипсокартон профиллари (ПН, ПП, ПС) =====================
_GKL_TYPES = [("пн", r"\bпн\b|направляющ"), ("пс", r"\bпс\b|стоечн"), ("ппн", r"\bппн\b"), ("пп", r"\bпп\b|потолоч"),
              ("пу", r"\bпу\b|углов")]


def gkl(name):
    t = _clean(name)
    if not re.search(r"^\s*(?:кнауф\s*-?\s*)?профил", t) or not re.search(r"гипс|кнауф|гкл|\bп[пнсу]н?\s*\d|направляющ|"
                                                                             r"стоечн|потолоч", t):
        return None
    if re.search(r"\bua\b|\bуа\b|удлинит|соедини|подвес|клипс|комплект|крепеж|штукатур|маячк|угол\w*\s+защит", t):
        return None
    m = re.search(r"\bп[пнсу]н?\s*-?\s*(\d{2,3})\s*[/х]\s*(\d{2,3})\b", t) or \
        re.search(r"(?:\d{4}\s*х\s*)?(?<![\d.])(\d{2,3})\s*х\s*(\d{2,3})(?:\s*х\s*\d(?:\.\d{1,2})?)?(?![\d.])", t)
    typ = next((k for k, rx in _GKL_TYPES if re.search(rx, t)), "")
    if not m or not typ:
        return None
    a, b = int(m.group(1)), int(m.group(2))
    th = re.search(r"(?:х|толщ\w*\.?|б\s*-|δ)\s*(0\.\d{1,2})\s*(?:мм)?\b", t)
    return _sig("gkl", f"{typ}|{a}/{b}", f"профиль {typ.upper()} {a}/{b}", thick=_num(th.group(1)) if th else "")


def _dims(t):
    """Диаметр(лар): ("20", "", "") ёки тройникда ("32-20-32"); девор — «110х6.6» дан."""
    m = _DIAM.search(t)
    wall = ""
    if m:
        rest = [x for x in re.findall(r"\d{2,4}", m.group(2) or "")]
        d = _num(m.group(1))
        dims = "-".join([d] + [_num(x) for x in rest])
    else:
        p = _PLAIN.search(t)
        if p and float(p.group(2)) <= 0.3 * float(p.group(1)):
            d, wall, dims = _num(p.group(1)), _num(p.group(2)), _num(p.group(1))
        else:
            mm = _MM.search(t)
            if not mm:
                return None, "", ""
            d = dims = _num(mm.group(1))
    if not 10 <= float(d) <= 2000:
        return None, "", ""
    if not wall:
        p = _PLAIN.search(t)
        if p and _num(p.group(1)) == d and float(p.group(2)) <= 0.3 * float(d):
            wall = _num(p.group(2))
    return d, dims, wall


def pipe(name: str):
    t = _clean(name)
    fit = next((v for k, v in _FIT if t.startswith(k)), None)
    if not fit and (not _PIPE.match(t) or _NOT_PIPE.search(t)):
        return None
    if not fit and _PROFILE.search(t):
        return None  # профиль қувур — алоҳида (``profile``)
    mat = _material(t)
    d, dims, wall = _dims(t)
    if fit and not d:  # «Тройник переходной 25х20х20» — диаметрлар белгисиз
        m = re.search(r"(?<![\d.])(\d{2,3})\s*х\s*(\d{2,3})(?:\s*х\s*(\d{2,3}))?(?![\d.])", t)
        if m:
            d = m.group(1)
            dims = "-".join(x for x in m.groups() if x)
    if not mat or not d:
        return None
    sub = _subtype(t, mat)
    fl = _flags(t)
    pn = _PN.search(t)
    sdr = _SDR.search(t)
    if fit:
        if fit == "тройник" and dims and len(set(dims.split("-"))) == 1:
            dims = d  # 25-25-25 = 25
        a = _ANGLE.search(t)
        angle = (a.group(1) or a.group(2)) if a and fit in ("отвод", "тройник") else ""
        th = _THREAD.search(t) if fl["rez"] == "ҳа" else None
        thread = re.sub(r"\s+", " ", th.group(1) or th.group(2)).strip() if th else ""
        return _sig("fit", f"{fit}|{sub}|{dims}", f"{fit} {sub.upper()} д{dims}" + (f" {angle}°" if angle else "")
                    + (f' {thread}"' if thread else ""), kan=fl["kan"], rez=fl["rez"], elek=fl["elek"], angle=angle,
                    thread=thread)
    w = _WALL.search(t)
    wall = wall or (_num(w.group(1)) if w else "")
    return _sig("pipe", f"{sub}|{d}", f"қувур {sub.upper()} д{d}" + (f"×{wall.replace('.', ',')}" if wall else ""),
                pn=_num(pn.group(1)) if pn else "", sdr=_num(sdr.group(1)) if sdr else "", wall=wall,
                kan=fl["kan"], gofr=fl["gofr"], arm=fl["arm"], elek=fl["elek"], ppu=fl["ppu"])


# ===================== маркали буюм (темир-бетон ва б.) =====================
_CODE = re.compile(r"(?<![а-яa-z0-9])(\d?\s*[а-яa-z]{1,4})\s*-?\s*(\d{1,3}(?:\.\d{1,3}){1,3})(?:\s*-\s*(\d{1,2}[а-яa-z]?))?"
                   r"(?![\d.])")
_CODE_WORDS = re.compile(r"^\s*(плит|блок|фбс|фундамент|балк|ригел|колонн|свай|перемыч|стойк|опор|лотк|кольц|"
                         r"панел|марш|площадк|бордюр|камен|стакан|ферм|прогон|ограждени|столб)")


_NOT_MARKED = re.compile(r"питани|клавиат|управлен|розет|выключ|аккумул|контрол|модул|прибор|труб|светил|электр|"
                         r"сигнал|датчик|замок|дверн|оконн|мебел|стол|шкаф")


def marked(name: str):
    t = _clean(name)
    if not _CODE_WORDS.search(t) or _NOT_MARKED.search(t):
        return None
    m = _CODE.search(t)
    if not m:
        return None
    letters = re.sub(r"\s+", "", m.group(1)).translate(_TO_CYR)
    if letters.lstrip("0123456789") in ("мм", "м", "кг", "т", "шт", "д", "х", "гр", "сер", "серии", "вып", "р", "ду"):
        return None
    code = f"{letters}{m.group(2)}" + (f"-{m.group(3).translate(_TO_CYR)}" if m.group(3) else "")
    return _sig("mark", code, f"марка {code.upper()}")


# ===================== ускуна: тури + модел коди =====================
# тури (номнинг исталган жойида: «Напольный фанкойл … FIT1-P18SE», «JTW-ZCD-G3N … извещатель»)
_EQ_TYPES = [("насос", r"насос"), ("фанкойл", r"фанкойл"), ("чиллер", r"чиллер"), ("кондиционер", r"кондиционер|сплит"),
             ("вентилятор", r"вентилятор"), ("котел", r"\bкот(?:ел|лы|ла|лов)\b"), ("радиатор", r"радиатор"),
             ("подстанция", r"подстанц|\b2?г?ктп"), ("трансформатор", r"трансформатор"), ("генератор", r"генератор"),
             ("водонагреватель", r"водонагрев|бойлер"), ("светильник", r"светильник|прожектор"),
             ("извещатель", r"извещател"), ("оповещатель", r"оповещател|громкоговор|сирен"),
             ("камера", r"видеокамер|камер\w*\s+видео"), ("коммутатор", r"коммутатор"), ("щит", r"\bщит|\bшкаф\w*\s+управл"),
             ("счетчик", r"счетчик|счётчик"), ("ибп", r"бесперебойн|\bups\b|\bибп\b"), ("инвертор", r"инвертор"),
             ("панель", r"солнечн\w*\s+(панел|батаре|модул)"), ("теплообменник", r"теплообменник"),
             ("автомат", r"выключател\w*\s+автомат|автомат\w*\s+выключат"), ("узо", r"\bузо\b|дифференц"),
             ("датчик", r"датчик"), ("лифт", r"\bлифт|подъемник")]
# модел кодига ўхшаб кетадиган, лекин код бўлмаган бўлаклар: бирликлар, IP, хладагент, ГОСТ, ўлчамлар
_NOT_CODE = re.compile(r"^\d+(?:\.\d+)?[а-яa-z]{1,3}\d?/|^(?:\d+(?:\.\d+)?[а-яa-z]{1,3}|ip\d+|r-?\d+а?|гост\S*|ту\S*|снип\S*|ухл\d*|у\d|"
                       r"[\d.]+х[\d.]+(?:х[\d.]+)?|х\d+|\d+-?х|ф\d|(?:ду|dn|ду|дн|pn|рn)-?\d+|м\d+|[a-zа-я]\d|lеd\d*|"
                       r"\d+[а-яa-z]х\d+)$|"
                       r"(?:квт|вт|ква|гц|мм|ватт|об/мин)$|^[а-я]{3,}\.|hz|\d[vв](?:-|$)|град|квт|/мин")  # 535вт, IP65


def _codes(t):
    out = []
    for raw in re.findall(r"[a-zа-я0-9]+(?:[-/.][a-zа-я0-9]+)*", t):
        raw = re.sub(r"^\d{1,2}[хx](?=[a-zа-я]{2})", "", raw.strip("-/."))  # «2хCDL12-10» — сони × модел
        if re.match(r"^(?:\d+[хx]\d+(?:-|[а-яa-z]{0,3}$)|ду-|dn-|дн-)", raw):  # «40х20-4Е20», «ДУ-150-6000» — ўлчам, модел эмас
            continue
        if _NOT_CODE.search(raw):  # лотин ҳарфлари билан текширилади (IP65, R410A)
            continue
        w = raw.translate(_TO_CYR)
        if len(w) < 4 or not re.search(r"\d", w) or not re.search(r"[a-zа-я]", w) or _NOT_CODE.search(w):
            continue
        if sum(ch.isalpha() for ch in w) < 2:
            continue
        out.append(w)
    return out


def model(name):
    t = _clean(name)
    typ = next((k for k, rx in _EQ_TYPES if re.search(rx, t)), "")
    if not typ:
        return None
    codes = _codes(t)
    if not codes:
        return None
    code = max(codes, key=lambda w: (len(re.sub(r"[-/.]", "", w)), w))  # энг узуни — энг аниқ модел
    # бир модел — турли ўлчам ва қувватда («АК-411 DN15 / DN20», «ВОД-063 2,2 / 3 кВт»): иккаласида ёзилса — солиштирилади
    dn = re.search(r"(?<![а-яa-z])(?:ду|дн|dn)\s*-?\s*(\d{2,4})\b", t)
    kw = re.search(r"электродвигател\w*\s*(?:мощностью\s*)?(\d{1,3}(?:\.\d{1,2})?)\s*квт", t)
    s = _sig("model", f"{typ}|{code}", f"{typ} {code.upper()}", dn=dn.group(1) if dn else "",
             motor=_num(kw.group(1)) if kw else "")
    s["kit"] = True  # «шт» = «компл» (битта ускуна)
    return s


# ===================== арматура =====================
# ГОСТ 5781-82: 1 м арматуранинг номинал массаси, кг (т ↔ п.м ўгириш учун)
REBAR_KGM = {6: 0.222, 8: 0.395, 10: 0.617, 12: 0.888, 14: 1.21, 16: 1.58, 18: 2.0, 20: 2.47, 22: 2.98, 25: 3.85,
             28: 4.83, 32: 6.31, 36: 7.99, 40: 9.87, 45: 12.48, 50: 15.41}
_REBAR = re.compile(r"арматур|^\s*пруток\b|^\s*стержн")
_NOT_REBAR = re.compile(r"^\s*(плит|блок|кольц|сетк|фундамент|панел|балк|свай|колонн|ригел|перемыч|изделия|закладн|"
                        r"анкер|шпильк|хомут|фиксатор|стул|каркас\w*\s+пространств)|композит|абк\b|стеклоп|базальт|"
                        r"\bвязальн|резьбов|оцинк|нержав|арматура\s+(запорн|трубопровод|санитар|для\s+смывн)|"
                        r"вентил|кран|задвиж|клапан")
# синфлар: эски (А-I…) ва янги (А240…) номи — бир синф
_REBAR_CLS = [("а240", r"\bа\s*-?\s*(?:i|1|240)(?![\d.iv])"), ("а300", r"\bа\s*-?\s*(?:ii|2|300)(?![\d.iv])"),
              ("а400", r"\bа\s*-?\s*(?:iii|3|400)(?![\d.iv])"), ("а500с", r"\bа\s*-?\s*500\s*с?"),
              ("а550", r"\bа\s*-?\s*550"), ("а600", r"\bа\s*-?\s*600"), ("ат800", r"\bат\s*-?\s*(?:v|800)"),
              ("вр1", r"\bвр\s*-?\s*(?:i|1)\b")]
_REBAR_D = re.compile(r"(?:диаметр\w*|диам\.?|\bд\.?|\b\d?ф\.?|\bø)\s*[-=:]?\s*(\d{1,2})(?:\s*мм)?(?![\d.])")
_REBAR_DL = re.compile(r"(?<![\d.])(\d{1,2})\s*х\s*\d{4,5}\b")  # 22х11700 — диаметр × узунлик


def rebar(name):
    t = _clean(name).translate(str.maketrans({"a": "а", "c": "с", "b": "в", "p": "р"}))
    if not _REBAR.search(t) or _NOT_REBAR.search(t):
        return None
    cls = "|".join(c for c, rx in _REBAR_CLS if re.search(rx, t))  # «А-III, марка А500С» — икки ном
    m = _REBAR_D.search(t) or _REBAR_DL.search(t)
    if not m or not cls:
        return None
    d = int(m.group(1))
    if d not in REBAR_KGM and not (cls == "вр1" and 3 <= d <= 5):
        return None
    kgm = REBAR_KGM.get(d) or round(0.00617 * d * d, 4)
    s = _sig("rebar", str(d), f"арматура ø{d} {cls.replace('|', '/').upper()}", cls=cls)
    s["mass"] = {"м": kgm}
    return s


# ===================== бетон ва қоришма =====================
# ГОСТ 26633: синф (B) ↔ марка (М) мувофиқлиги — фақат марка ёзилмаганда
B_TO_M = {"3.5": 50, "5": 75, "7.5": 100, "10": 150, "12.5": 150, "15": 200, "20": 250, "22.5": 300, "25": 350,
          "27.5": 350, "30": 400, "35": 450, "40": 550, "45": 600}
_CONC = re.compile(r"^\s*(?:товарн\w*\s+|тяжел\w*\s+|мелкозернист\w*\s+)?(бетон(?:н\w*\s+смес\w*)?|смес\w*\s+бетонн|"
                   r"раствор|смес\w*\s+растворн)\b|^\s*(?:готов\w*\s+)?(?:кладочн\w*\s+)?раствор\b")
_NOT_CONC = re.compile(r"растворит|сух|пескобетон|полимер|легк|ячеист|пено|газо|керамзит|жаро|кислото|асфальт|"
                       r"\bщебеночн|гидроизол|ремонт|клей|штукатур\w*\s+смес|затирк|грунт|краск|эмал|лак")
_M = re.compile(r"(?:\bм|марк\w*\s*:?)\s*-?\s*(\d{2,3})\b")
_B = re.compile(r"(?<![а-я])в\s*-?\s*(\d{1,2}(?:\.5)?)(?![\d.])")
_F = re.compile(r"(?<![а-я])f\s*-?\s*(\d{2,3})\b")
_W = re.compile(r"(?<![а-я])w\s*-?\s*(\d{1,2})\b")


def concrete(name):
    t = _clean(name)
    if not _CONC.search(t) or _NOT_CONC.search(t):
        return None
    kind = "rast" if "раствор" in t[:40] else "beton"
    tc = t.translate(str.maketrans({"b": "в", "m": "м"}))
    mm, bb = _M.search(tc), _B.search(tc)
    b = _num(bb.group(1)) if bb and bb.group(1) in B_TO_M else ""
    mark = int(mm.group(1)) if mm else (B_TO_M.get(b) if b else None)
    if not mark or not 25 <= mark <= 800:
        return None
    f, w = _F.search(t), _W.search(t)
    sspc = "ҳа" if re.search(r"сульфатост|\bсспц\b|\bссп?ц\b", t) else ""
    label = ("бетон" if kind == "beton" else "қоришма") + f" М{mark}" + (f" (B{b})" if b else "")
    return _sig(kind, str(mark), label, b=b, f=f.group(1) if f else "", w=w.group(1) if w else "", sspc=sspc)


# ===================== пўлат лист =====================
_SHEET = re.compile(r"^\s*-?\s*(?:лист\w*\s+(?:стальн\w*\s+)?|сталь\s+листов\w*|листов\w*\s+сталь)|^\s*лист\b")
_NOT_SHEET = re.compile(r"гипс|гкл|гвл|профилир|оцинк|рифлен|перфор|асбест|шифер|поликарбон|фанер|\bосп\b|\bдсп\b|"
                        r"пенопл|пенополи|стекл|алюмин|медн|нерж|кровел|металлочерепиц|профнастил|минерал|"
                        r"цементно|хризотил|plexi|пвх|полимер|бумаг|картон|каучук|резин|свинц|титан|латун")


def sheet(name):
    t = _clean(name)
    if not _SHEET.search(t) or _NOT_SHEET.search(t):
        return None
    sizes = re.search(r"(?<![\d.])(\d{1,2}(?:\.\d{1,2})?)\s*х\s*(\d{3,4})\s*х\s*(\d{3,5})(?![\d.])", t)
    th = re.search(r"(?:толщ\w*\.?|тол\s*-|δ\s*=?)\s*-?\s*(\d{1,2}(?:\.\d{1,2})?)\s*мм", t)
    small = re.search(r"^\s*-?\s*лист\s+(\d{1,2}(?:\.\d{1,2})?)\s*х\s*\d{2,4}\s*х\s*\d{2,4}", t)
    v = sizes.group(1) if sizes else (th.group(1) if th else (small.group(1) if small else ""))
    if not v or not 0.3 <= float(v) <= 60:
        return None
    sub = "хк" if "холоднокат" in t else "гк"
    th = _num(v)
    size = f"{sizes.group(2)}х{sizes.group(3)}" if sizes else ""
    s = _sig("sheet", f"{sub}|{th}", f"пўлат лист {th.replace('.', ',')} мм", size=size)
    s["mass"] = {"м2": round(7.85 * float(th), 3)}
    return s


def signature(name: str):
    """Аниқ ўқилган имзо ёки None. Тартиб: кабель → профиль → ГКЛ профиль → қувур/фитинг → арматура → бетон → лист → маркали буюм → ускуна."""
    for f in (cable, profile, gkl, pipe, rebar, concrete, sheet, marked, model):
        s = f(name)
        if s:
            return s
    return None


ATTR_LABELS = {"pn": "PN", "sdr": "SDR", "wall": "девор қалинлиги", "kan": "канализация", "gofr": "гофр",
               "arm": "армирланган", "rez": "резьбали", "elek": "электр симлари учун", "angle": "бурчак",
               "thread": "резьба ўлчами", "cls": "синфи", "b": "синфи (B)", "f": "совуққа чидамлилик (F)",
               "w": "сув ўтказмаслик (W)", "sspc": "сульфатга чидамли", "size": "ўлчами", "steel": "пўлат кесими",
               "kv": "кучланиш (кВ)", "ppu": "ППУ изоляцияли", "thick": "металл қалинлиги", "dn": "DN", "motor": "двигатель қуввати"}
FLAG_ATTRS = ("kan", "gofr", "arm", "rez", "elek", "sspc", "ppu")  # белги: бирида бор, бирида йўқ — фарқ (йўқлиги ҳам маълумот)
# иккала томонда ёзилгандагина солиштирилади (бирида йўқлиги — номаълум эмас): «Бетон М200» = «Бетон М200 F50 W2»
SOFT_ATTRS = ("b", "f", "w", "size", "kv", "thick", "dn", "motor")


def _same(x, y) -> bool:
    """«а400|а500с» — бир синфнинг икки номи: бирортаси мос келса — бир хил."""
    return bool(set(x.split("|")) & set(y.split("|")))


def compare(a: dict, b: dict):
    """Иккала имзо: ("exact", []) | ("partial", [номаълум белгилар]) | (None, [фарқ қилгани])."""
    if a["key"] != b["key"]:
        return None, ["тури ёки ўлчами"]
    unknown, differ = [], []
    for k in sorted(set(a["attrs"]) | set(b["attrs"])):
        x, y = a["attrs"].get(k), b["attrs"].get(k)
        if k in FLAG_ATTRS:
            if x and y and x != y:
                differ.append(f"{ATTR_LABELS.get(k, k)}: {x} ≠ {y}")
            elif bool(x) != bool(y) and "ҳа" in (x, y):
                unknown.append(ATTR_LABELS.get(k, k))
            continue
        if x and y and not _same(x, y):
            differ.append(f"{ATTR_LABELS.get(k, k)} {x.replace('|', '/')} ≠ {y.replace('|', '/')}")
        elif not (x and y) and k not in SOFT_ATTRS:
            unknown.append(ATTR_LABELS.get(k, k))
    if differ:
        return None, differ
    return ("partial", unknown) if unknown else ("exact", [])


# ===================== бирликлар =====================
_UNIT = {"км": ("м", 1000), "тыс.м": ("м", 1000), "1000м": ("м", 1000), "100м": ("м", 100), "10м": ("м", 10),
         "т": ("кг", 1000), "тн": ("кг", 1000), "тонна": ("кг", 1000), "м": ("м", 1), "пм": ("м", 1),
         "погм": ("м", 1), "метр": ("м", 1), "кг": ("кг", 1), "шт": ("шт", 1), "м2": ("м2", 1), "квм": ("м2", 1),
         "100м2": ("м2", 100), "м3": ("м3", 1), "кубм": ("м3", 1), "компл": ("компл", 1), "комплект": ("компл", 1), "комп": ("компл", 1),
         "100шт": ("шт", 100), "10шт": ("шт", 10), "1000шт": ("шт", 1000), "пара": ("пара", 1)}


def base_unit(unit: str):
    """(асосий бирлик, коэффициент): «км» → («м», 1000), «100 м» → («м», 100). Номаълум — (ўзи, 1)."""
    u = str(unit or "").lower().replace("ё", "е").replace("²", "2").replace("³", "3")
    u = re.sub(r"[\s.]", "", u)
    return _UNIT.get(u, (u, 1))


def convert(price, from_unit, to_unit, mass=None, kit=False):
    """1 ``from_unit`` нархи → 1 ``to_unit`` нархи (1 км → 1 м). Бирликлар бир турда бўлмаса — None.
    ``mass`` — {"м": кг/м} ёки {"м2": кг/м²} (арматура, пўлат лист — стандарт масса): т ↔ п.м / м² ўгирилади."""
    if price is None:
        return None
    a, ka = base_unit(from_unit)
    b, kb = base_unit(to_unit)
    if not a:
        return None
    if kit:  # ускуна: «шт» ва «компл» — битта буюм
        a, b = ("шт" if a == "компл" else a), ("шт" if b == "компл" else b)
    per = price / ka  # 1 асосий бирлик нархи
    if a != b:
        if a in (mass or {}) and b == "кг":
            per = per / mass[a]
        elif a == "кг" and b in (mass or {}):
            per = per * mass[b]
        else:
            return None
    return per * kb


def refresh_signatures(Product=None) -> int:
    """Ҳамма маҳсулот имзосини қайта ҳисоблайди (қоидалар ўзгарганда; миграция ва ``katalog_resign`` буйруғи)."""
    if Product is None:
        from .models import Product
    batch, changed = [], 0
    for p in Product.objects.only("id", "name", "sig", "sig_key").iterator(chunk_size=2000):
        sg = signature(p.name) or {}
        key = sg.get("key", "")[:200]
        if sg != (p.sig or {}) or key != p.sig_key:
            p.sig, p.sig_key = sg, key
            batch.append(p)
            changed += 1
        if len(batch) >= 2000:
            Product.objects.bulk_update(batch, ["sig", "sig_key"])
            batch = []
    Product.objects.bulk_update(batch, ["sig", "sig_key"])
    return changed
