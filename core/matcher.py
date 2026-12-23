"""Resurs indeksi va moslashtirish: EXACT / FUZZY / AMBIGUOUS / NOT_FOUND (reja §2.3–2.4).

Moslik rejimida faqat ``difflib.SequenceMatcher`` ishlatiladi.
"""
import hashlib
import re
from dataclasses import asdict, dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from openpyxl.utils import column_index_from_string
from rapidfuzz.distance.LCSseq import similarity as _lcs

from .classify import section_kind
from .normalize import fold_name, loose_key, norm_cipher, norm_name, norm_unit

EXACT = "EXACT"
FUZZY = "FUZZY"
AMBIGUOUS = "AMBIGUOUS"
NOT_FOUND = "NOT_FOUND"
NEAR_MIN_SCORE = 0.5  # bundan past o'xshashlik — taklif ham qilinmaydi (tasodifiy nom)
# saqlangan moslashtirish natijalari shu kod bilan olingan: fayl o'zgarsa (yangi versiya) — eskilari ishlatilmaydi
_CODE_VERSION = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _is_item_number(v) -> bool:
    """RES qatori tartib raqami («444», 444, «12.3») — bo'lim sarlavhasida bo'lmaydi."""
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return v > 0
    return bool(re.fullmatch(r"\d+(\.\d+)*", str(v or "").strip()))


def _price_key(v):
    """Narxlarni solishtirish uchun: 90000 va «90000.0» bir xil; matn narx — matn."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return round(float(v), 6)
    return str(v).strip() if v is not None else None


@dataclass
class Match:
    status: str
    unit: str = ""
    name: str = ""
    price: Any = None
    score: Optional[float] = None
    second_name: Optional[str] = None
    second_score: Optional[float] = None
    second_price: Any = None
    # NOT_FOUND: o'xshashlik chegarasidan past bo'lsa ham eng yaqin resurs (faqat taklif uchun)
    near_name: Optional[str] = None
    near_unit: Optional[str] = None
    near_price: Any = None
    near_score: Optional[float] = None


def best_two_matches(key: str, candidates: List[str]):
    best = None
    second = None
    best_score = 0.0
    second_score = 0.0
    for c in candidates:
        score = SequenceMatcher(None, key, c).ratio()
        if score > best_score:
            second, second_score = best, best_score
            best, best_score = c, score
        elif score > second_score:
            second, second_score = c, score
    return best, best_score, second, second_score


def _best_two_prepared(key: str, matchers, floor: float = 0.0) -> tuple:
    """``best_two_matches`` bilan aynan bir xil natija, lekin tez (katta RES: 5 000 resurs × 15 000 qator):

    * har bir resurs uchun ``SequenceMatcher`` bir marta tayyorlanadi (``seq2`` = resurs nomi — uning indeksi
      qayta hisoblanmaydi), har bir qatorda faqat ``seq1`` (qidirilayotgan nom) almashadi;
    * ``ratio`` ning yuqori chegaralari: avval uzunliklardan, keyin eng uzun umumiy qism-ketma-ketlik (LCS,
      rapidfuzz — C'da tez): ``ratio = 2·M/T``, M — mos bloklar yig'indisi, ular doim umumiy qism-ketma-ketlik,
      demak M ≤ LCS. Chegara joriy 2-o'rindan oshmasa, nomzod hech narsani o'zgartira olmaydi (qat'iy ``>``
      taqqoslash) — aniq hisob o'tkazib yuboriladi. Natija ``difflib`` bilan aynan bir xil (u o'zgarmagan).
    """
    # Asl tartibdagi natija = ball bo'yicha eng yaxshi ikkitasi, teng ballda ro'yxatda oldin kelgani
    # (``best_two_matches`` dagi qat'iy «>» shuni beradi). Shu qoida saqlanib, nomzodlar uzunligi yaqinlari
    # birinchi ko'riladi: 2-o'rin tez ko'tariladi va qolganlarining yuqori chegarasi undan past — to'xtaymiz.
    la = len(key)
    bounds = sorted(((2.0 * min(la, len(c)) / (la + len(c)) if la + len(c) else 1.0, i)
                     for i, (c, _sm) in enumerate(matchers)), key=lambda t: (-t[0], t[1]))
    # ``floor`` — bundan past ball qiziq emas (aniq hisoblanmaydi va qaytarilmaydi)
    best, second = None, ((floor, float("inf")) if floor > 0 else None)  # (ball, indeks)

    def beats(score, i, rival):
        return rival is None or score > rival[0] or (score == rival[0] and i < rival[1])

    for bound, i in bounds:
        if bound <= 0 or not beats(bound, i, second):
            if second is not None and bound < second[0]:
                break  # tartiblangan: qolganlarining chegarasi bundan ham past
            continue
        c, sm = matchers[i]
        if second is not None and not beats(2.0 * _lcs(key, c) / (la + len(c)), i, second):
            continue
        sm.set_seq1(key)
        score = sm.ratio()
        if score <= 0:
            continue
        if beats(score, i, best):
            best, second = (score, i), best
        elif beats(score, i, second):
            second = (score, i)
    if second is not None and second[1] == float("inf"):
        second = None  # «floor» belgisi — haqiqiy nomzod emas
    name = lambda t: matchers[t[1]][0] if t else None  # noqa: E731
    return name(best), best[0] if best else 0.0, name(second), second[0] if second else 0.0


def _col(c: Union[str, int]) -> int:
    return c if isinstance(c, int) else column_index_from_string(c)


class ResourceIndex:
    """``by_unit[birlik][nom] = narx``; takrorlangan nomdan birinchisi olinadi."""

    def __init__(self, by_unit: Dict[str, Dict[str, Any]], sections: Optional[Dict[tuple, tuple]] = None,
                 section_list: Optional[List[tuple]] = None, positions: Optional[Dict[tuple, tuple]] = None):
        self.by_unit = by_unit
        self.units = list(by_unit.keys())
        self._names = {u: list(d.keys()) for u, d in by_unit.items()}
        self.sections = sections or {}  # (birlik, nom) -> (kategoriya, bo'lim sarlavhasi)
        self.section_list = section_list or []  # RES dagi tartibda: [(kategoriya, sarlavha), ...]
        self.positions = positions or {}  # (birlik, nom) -> (bo'lim tartib raqami yoki -1, RES qatori)
        self.raw = {}  # (birlik, nom) -> (RES dagi asl nom, asl birlik) — smetachiga ko'rsatish uchun
        # birligi yozilmagan, lekin raqamli va narxli resurs (masalan «ВРУ1-21-10УХЛ4 | — | 1 | 9 811 607»):
        # faqat AYNAN nom bilan va lokalda ham birlik bo'lmasa olinadi — o'xshashlik/taklifga kirmaydi
        self.unitless: Dict[str, Any] = {}
        self._matchers = {}  # birlik -> [(nom, SequenceMatcher(seq2=nom))] — birinchi kerak bo'lganda
        self._cache = {}  # (nom, birlik, chegara, delta) -> Match: smetada bir xil nom ko'p takrorlanadi
        # smart: ko'rinishi bir xil harflar farqi (lotin/kirill «ВОLIХ» = «BOLIX», «±» = «=») ham aniq moslik
        self.fold = False
        self._cache_fold = False
        self._folded = {}  # birlik -> {fold_name(nom): nom}, birinchi kerak bo'lganda
        self._loose = {}  # birlik -> {loose_key(nom): nom}; bitta kalitga har xil resurs tushsa — None
        # RES'da bir xil nom va birlik bir necha marta, HAR XIL narxda: (birlik, nom) -> [(narx, miqdor, qator), …]
        # (by_unit'da birinchisi turadi; qaysi biri — lokal miqdor bo'yicha pipeline tanlaydi)
        self.alts: Dict[tuple, List[tuple]] = {}
        # шифр (ресурс коди) + бирлик -> RES'даги ном: ном бошқача ёзилган бўлса ҳам топиш учун (фақат таклиф).
        # Битта шифрда бир неча хил ном бўлса — киритилмайди (қайсиниси эканини айтиб бўлмайди)
        self.codes: Dict[tuple, str] = {}

    def by_code(self, code: str, unit: str) -> Optional[str]:
        return self.codes.get((code, unit)) if code else None

    def _folded_of(self, unit: str) -> Dict[str, str]:
        f = self._folded.get(unit)
        if f is None:
            names = self.unitless if unit == "" else self.by_unit.get(unit, {})
            f = self._folded[unit] = {}
            for n in names:
                f.setdefault(fold_name(n), n)
        return f

    def _loose_of(self, unit: str) -> Dict[str, Optional[str]]:
        """Тиниш ва ўлчам белгилари фарқ қилмайдиган калит («60*20» = «60/20» = «60х20», «/КЛИПСЫ/» = «(КЛИПСЫ)»).
        Битта калитга нархи ҳар хил ресурслар тушса — ҳеч бири олинмайди (None): смета­чи танлайди."""
        f = self._loose.get(unit)
        if f is None:
            f = self._loose[unit] = {}
            d = self.by_unit.get(unit, {})
            for n, price in d.items():
                k = loose_key(n)
                if k in f and (f[k] is None or _price_key(d[f[k]]) != _price_key(price)):
                    f[k] = None
                else:
                    f.setdefault(k, n)
        return f

    def _prepared(self, unit: str):
        m = self._matchers.get(unit)
        if m is None:
            m = self._matchers[unit] = [(c, SequenceMatcher(None, "", c)) for c in self._names[unit]]
        return m

    def raw_of(self, unit: str, name: str) -> tuple:
        return self.raw.get((unit, name), (name, unit))

    def alts_of(self, unit: str, name: str) -> Optional[List[tuple]]:
        return self.alts.get((unit, name))

    def section_of(self, unit: str, name: str) -> Optional[tuple]:
        return self.sections.get((unit, name))

    def position_of(self, unit: str, name: str) -> Optional[tuple]:
        """Resurs RES da qayerda: ``(bo'lim raqami (section_list da) yoki -1, RES qatori)``."""
        return self.positions.get((unit, name))

    @classmethod
    def from_sheet(cls, ws, name_col: Union[str, int] = "D", price_col: Union[str, int] = "G",
                   unit_col: Union[str, int, None] = None, start_row: int = 1,
                   stop_row: Optional[int] = None, code_col: Union[str, int, None] = None) -> "ResourceIndex":
        """Ustunlar harf yoki raqam; ``unit_col`` berilmasa — nomdan keyingi ustun (eski dastur kabi).
        ``code_col`` — шифр устуни (берилса, ``by_code`` ишлайди)."""
        rc = _col(code_col) if code_col is not None else None
        codes: Dict[tuple, set] = {}
        rn = _col(name_col)
        ru = _col(unit_col) if unit_col is not None else rn + 1
        rp = _col(price_col)
        by_unit: Dict[str, Dict[str, Any]] = {}
        sections: Dict[tuple, tuple] = {}
        section_list: List[tuple] = []
        positions: Dict[tuple, tuple] = {}
        raw: Dict[tuple, tuple] = {}
        unitless: Dict[str, Any] = {}
        seen: Dict[tuple, List[tuple]] = {}  # (birlik, nom) -> [(narx, miqdor, qator), …]
        current = None  # oxirgi ko'rilgan bo'lim: (kategoriya, sarlavha)
        for r in range(start_row, min(stop_row or ws.max_row + 1, ws.max_row + 1)):
            unit = norm_unit(ws.cell(row=r, column=ru).value)
            name = norm_name(ws.cell(row=r, column=rn).value)
            if not unit:
                price = ws.cell(row=r, column=rp).value
                if (name and rn > 1 and _is_item_number(ws.cell(row=r, column=1).value)
                        and isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0):
                    if name not in unitless:
                        unitless[name] = price
                        positions[("", name)] = (len(section_list) - 1, r)
                        raw[("", name)] = (str(ws.cell(row=r, column=rn).value).strip(), "")
                        if current:
                            sections[("", name)] = current
                    continue
                # birliksiz qator — bo'lim sarlavhasi bo'lishi mumkin («ОБОРУДОВАНИЕ», «ТРУДОВЫЕ РЕСУРСЫ»)
                for c in range(1, rn + 1):
                    text = ws.cell(row=r, column=c).value
                    kind = section_kind(text)
                    if kind:
                        current = (kind, str(text).strip())
                        section_list.append(current)
                        break
                continue
            if not name:
                continue
            d = by_unit.setdefault(unit, {})
            # miqdor — birlik bilan narx orasidagi oxirgi raqam (RES: «№ | nom | birlik | miqdor | narx | summa»)
            qty = next((v for v in (ws.cell(row=r, column=c).value for c in range(rp - 1, ru, -1))
                        if isinstance(v, (int, float)) and not isinstance(v, bool)), None)
            seen.setdefault((unit, name), []).append((ws.cell(row=r, column=rp).value, qty, r))
            if rc:
                code = norm_cipher(ws.cell(row=r, column=rc).value)
                if code:
                    codes.setdefault((code, unit), set()).add(name)
            if name not in d:
                d[name] = ws.cell(row=r, column=rp).value
                positions[(unit, name)] = (len(section_list) - 1, r)
                raw[(unit, name)] = (str(ws.cell(row=r, column=rn).value).strip(), str(ws.cell(row=r, column=ru).value).strip())
                if current:
                    sections[(unit, name)] = current
        index = cls(by_unit, sections, section_list, positions)
        index.alts = {k: v for k, v in seen.items() if len({_price_key(p) for p, _q, _r in v}) > 1}
        index.raw = raw
        index.unitless = unitless
        index.codes = {k: next(iter(v)) for k, v in codes.items() if len(v) == 1}
        return index

    # ---------- moslashtirish natijalarini saqlash (smeta qayta hisoblanganda solishtirish takrorlanmaydi) ----------
    def fingerprint(self) -> str:
        """Natija faqat shularga bog'liq: RES nomlari, narxlari va tartibi (teng ballda oldingisi) hamda shu fayl
        kodi. Ulardan biri o'zgarsa — boshqa barmoq izi, saqlangan natija ishlatilmaydi."""
        h = hashlib.sha256(_CODE_VERSION.encode())
        h.update(repr([(u, list(d.items())) for u, d in self.by_unit.items()]).encode("utf-8", "surrogatepass"))
        h.update(repr(list(self.unitless.items())).encode("utf-8", "surrogatepass"))
        h.update(b"fold" if self.fold else b"")
        return h.hexdigest()

    def export_cache(self) -> dict:
        """JSON'ga yoziladigan ko'rinish. Narxi JSON turi bo'lmagan (masalan, sana) natija yozilmaydi."""
        items = []
        for key, m in self._cache.items():
            d = asdict(m)
            if all(v is None or isinstance(v, (str, int, float, bool)) for v in d.values()):
                items.append([*key, d])
        return {"fingerprint": self.fingerprint(), "items": items}

    def import_cache(self, data) -> int:
        """Barmoq izi mos kelsa — saqlangan natijalar olinadi (nechtasi); mos kelmasa yoki buzuq — 0."""
        if not isinstance(data, dict) or data.get("fingerprint") != self.fingerprint():
            return 0
        n = 0
        for item in data.get("items") or []:
            try:
                name, unit, threshold, delta, d = item
                self._cache_fold = self.fold
                self._cache[(name, unit, threshold, delta)] = Match(**d)
                n += 1
            except (TypeError, ValueError):
                continue
        return n

    def top(self, local_name: str, k: int = 3, floor: float = NEAR_MIN_SCORE) -> List[tuple]:
        """Eng o'xshash ``k`` ta resurs (barcha birliklarda): ``[(ball, birlik, nom), …]`` — ball (difflib)
        kamayishi bo'yicha, teng ballda RES'da oldin kelgani. Smetachiga bir nechta taklif ko'rsatish uchun.
        LCS chegarasi (C'da) bilan nomzodlar saralanadi: chegarasi k-o'rindan past nomzod hisoblanmaydi."""
        cands = []
        for u in self.units:
            for i, (c, sm) in enumerate(self._prepared(u)):
                t = len(local_name) + len(c)
                if t:
                    cands.append((2.0 * _lcs(local_name, c) / t, u, i, c, sm))
        cands.sort(key=lambda x: -x[0])
        best: List[tuple] = []
        for bound, u, i, c, sm in cands:
            if bound < floor or (len(best) == k and bound < best[-1][0]):
                break
            sm.set_seq1(local_name)
            score = sm.ratio()
            if score >= floor:
                best.append((score, u, c))
                best.sort(key=lambda x: -x[0])
                del best[k:]
        return best

    def match(self, local_name: str, local_unit: str, threshold: float, ambiguity_delta: float = 0.01) -> Match:
        """``local_name``/``local_unit`` allaqachon normallashtirilgan bo'lishi kerak."""
        key = (local_name, local_unit, threshold, ambiguity_delta)
        if self._cache_fold != self.fold:  # fold yoqilsa/o'chirilsa — oldingi natijalar eskirgan
            self._cache, self._cache_fold = {}, self.fold
        hit = self._cache.get(key)
        if hit is None:
            hit = self._cache[key] = self._match(local_name, local_unit, threshold, ambiguity_delta)
        return replace(hit)  # nusxa: chaqiruvchi o'zgartirsa ham kesh buzilmaydi

    def _match(self, local_name: str, local_unit: str, threshold: float, ambiguity_delta: float) -> Match:
        if not local_unit and local_name in self.unitless:
            return Match(EXACT, "", local_name, self.unitless[local_name], 1.0)
        if not local_unit and self.fold and fold_name(local_name) in self._folded_of(""):
            name = self._folded_of("")[fold_name(local_name)]
            return Match(EXACT, "", name, self.unitless[name], 1.0)
        best_fuzzy = None
        best_ambig = None
        near_same = near_any = None  # (o'xshashlik, birlik, nom): birligi bir xili ustun

        search_units = []
        if local_unit and local_unit in self.by_unit:
            search_units.append(local_unit)
        search_units.extend(u for u in self.units if u != local_unit)

        for u in search_units:
            udict = self.by_unit[u]
            if not udict:
                continue
            if local_name in udict:
                return Match(EXACT, u, local_name, udict[local_name], 1.0)
            if self.fold:
                name = self._folded_of(u).get(fold_name(local_name))
                if name is None and local_unit and u == local_unit:
                    name = self._loose_of(u).get(loose_key(local_name))
                if name is not None:
                    return Match(EXACT, u, name, udict[name], 1.0)

            # NEAR_MIN_SCORE dan past o'xshashlik natijaga ta'sir qilmaydi (taklif ham qilinmaydi) — hisoblanmaydi;
            # faqat chegaradan o'tgan (FUZZY/ШАБҲАЛИ) bo'lsa, 2-nomzod har qanday ball bilan aniq kerak
            # boshqa birlikda: avval topilgan eng yaqindan (near_any) past o'xshashlik ham ta'sir qilmaydi —
            # lekin chegaradan (threshold) o'tganlari doim aniq ko'riladi (FUZZY bo'lishi mumkin)
            floor = min(NEAR_MIN_SCORE, threshold)
            if near_any is not None:
                floor = min(max(floor, near_any[0]), threshold)
            b, bs, s, ss = _best_two_prepared(local_name, self._prepared(u), floor)
            if b and bs >= threshold and (s is None or ss < floor):
                b, bs, s, ss = _best_two_prepared(local_name, self._prepared(u))
            if not b:
                continue
            if local_unit and u == local_unit:
                near_same = (bs, u, b)
            if near_any is None or bs > near_any[0]:
                near_any = (bs, u, b)
            if bs >= threshold:
                if s and (bs - ss) < ambiguity_delta:
                    if best_ambig is None or bs > best_ambig.score:
                        # narx G ga yozilmaydi (compat); smart rejim ikkala narxni solishtiradi
                        best_ambig = Match(AMBIGUOUS, u, b, udict[b], bs, s, ss, udict[s])
                elif best_fuzzy is None or bs > best_fuzzy.score:
                    best_fuzzy = Match(FUZZY, u, b, udict[b], bs, s, ss)

        if best_fuzzy is not None:
            return best_fuzzy
        if best_ambig is not None:
            return best_ambig
        m = Match(NOT_FOUND)
        near = near_same if near_same and near_same[0] >= NEAR_MIN_SCORE else near_any
        if near and near[0] >= NEAR_MIN_SCORE:
            m.near_score, m.near_unit, m.near_name = near[0], near[1], near[2]
            m.near_price = self.by_unit[near[1]][near[2]]
        return m
