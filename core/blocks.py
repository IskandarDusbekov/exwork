"""Бир варақдаги бир неча объект («АС БЛОК №1», «ОВ», «НВК» …) ва уларнинг RES'даги нарх рўйхатлари.

Смета­чи бутун объектни битта локал варақда ва битта ресурс варағида беради: ҳар қисм ўз номи ва қайтарилган
жадвал сарлавҳаси билан бошланади. Бир хил ресурс қисмларда ҳар хил нархда бўлиши мумкин («автомобиль до 5 т»:
АС БЛОК №1 да 107 615, ВЫГРЕБНОЙ ЯМА да 54 548) — қайси нарх кераклиги қисмидан маълум.

Тахмин қилинмайди. Нарх фақат иккала шарт бажарилса олинади: қисм номи иккала варақда айнан бир хил ва ягона,
ҳамда шу қисмдаги ресурс миқдорлари йиғиндиси RES'даги миқдорга тенг. Иккинчи шарт — локалда сарлавҳаси тушиб
қолган қисм олдингисига қўшилиб кетганда нотўғри нарх ёзилмаслиги учун.
"""
import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .classify import section_kind
from .normalize import norm_name, norm_unit

_LABEL = re.compile(r"^((основание|асос)\s*:?\s*|на\s+(?=\S))", re.I)  # «Основание: ОВ», «на ОВ» = «ОВ»
_NOT_WORD = re.compile(r"[^\w]+")


@dataclass(frozen=True)
class Block:
    start: int   # шу қатордан
    stop: int    # шу қаторгача (ўзи кирмайди)
    key: str     # солиштириш учун ном; "" — номи йўқ ёки варақда такрорланган
    title: str   # фойдаланувчига кўрсатиладиган асл ном


def _text(v) -> str:
    return str(v).strip() if isinstance(v, str) else ""


def _title_key(text: str) -> str:
    return _NOT_WORD.sub(" ", _LABEL.sub("", norm_name(text))).strip()


def _row_texts(ws, r: int, last_col: int) -> List[str]:
    return [t for t in (_text(ws.cell(row=r, column=c).value) for c in range(1, last_col + 1)) if t]


def _title_of(ws, r: int, last_col: int) -> str:
    """Қатордаги ягона ном («Основание:» ёзуви ҳисобга кирмайди); бир нечта матн бўлса — ном эмас."""
    names = [t for t in _row_texts(ws, r, last_col) if _title_key(t)]
    return names[0] if len(names) == 1 else ""


def find_blocks(ws, layout, known: Iterable[str] = ()) -> List[Block]:
    """Варақдаги қисмлар; битта қисм бўлса — бўш рўйхат.

    Қисм боши: қайтарилган жадвал сарлавҳаси ёки (RES'да) ресурс бўлими («ТРУДОВЫЕ РЕСУРСЫ») устидаги ягона ном.
    ``known`` — RES'даги қисм номлари (``Block.key``): локалда сарлавҳа такрорланмаса, шу номнинг ўзи ёзилган қатор
    ҳам қисм боши (ном бошқа жойда ҳам учраса — такрор деб ишлатилмайди).
    """
    known = {k for k in known if k}
    if layout is None or not layout.header_row:
        return []
    head, stop, ln, lu = layout.header_row, layout.data_stop, layout.name_col, layout.unit_col
    sig = (norm_name(ws.cell(row=head, column=ln).value), norm_unit(ws.cell(row=head, column=lu).value))
    if not sig[0]:
        return []
    starts: List[Tuple[int, str]] = []
    above = None  # охирги бўш бўлмаган қатор
    for r in range(1, stop):
        texts = _row_texts(ws, r, lu)
        if not texts and all(ws.cell(row=r, column=c).value is None for c in range(1, lu + 1)):
            continue
        is_head = (norm_name(ws.cell(row=r, column=ln).value), norm_unit(ws.cell(row=r, column=lu).value)) == sig
        if is_head and r >= head:
            title = _title_of(ws, above, lu) if above else ""
            starts.append((above if title else r, title))
        elif (r > head and above and above > head and len(texts) == 1 and section_kind(texts[0])):
            title = _title_of(ws, above, lu)
            # «ИТОГО …», ресурс бўлими ва рақамли қатор — ном эмас
            if (title and not section_kind(title) and not norm_name(title).startswith(("итого", "всего"))
                    and not any(isinstance(ws.cell(row=above, column=c).value, (int, float)) for c in range(1, lu + 1))):
                starts.append((above, title))
        if known and r > head and not is_head and len(texts) <= 2:
            title = _title_of(ws, r, lu)
            if title and _title_key(title) in known:
                starts.append((r, title))
        above = r
    # бир қатор икки марта (ўз номи + остидаги сарлавҳа) ёки кетма-кет бир хил ном («НБШ» → «НБШ») — битта қисм
    merged: List[Tuple[int, str]] = []
    for r, title in sorted(dict(starts).items()):
        if not (merged and title and _title_key(merged[-1][1]) == _title_key(title)):
            merged.append((r, title))
    starts = merged
    if len(starts) < 2:
        return []
    keys = [_title_key(t) for _r, t in starts]
    ends = [r for r, _t in starts[1:]] + [stop]
    return [Block(r, end, key if key and keys.count(key) == 1 else "", _LABEL.sub("", title.strip()))
            for (r, title), end, key in zip(starts, ends, keys)]


def block_at(blocks: List[Block], row: int) -> Optional[Block]:
    i = bisect_right([b.start for b in blocks], row) - 1
    return blocks[i] if i >= 0 and row < blocks[i].stop else None


def pick_by_block(rows: List[Tuple[int, float]], variants: List[tuple], local_blocks: List[Block],
                  res_blocks: List[Block]) -> Tuple[Dict[int, Tuple[object, str]], Set[int]]:
    """Бир ресурснинг локал қаторлари ``[(қатор, миқдор)]`` ва RES вариантлари ``[(нарх, миқдор, қатор)]`` →
    ``{локал қатор: (нарх, қисм номи)}`` ва ишлатилган RES қаторлари. Шарти бажарилмаган қисм натижада бўлмайди."""
    res_by_key = {b.key: b for b in res_blocks if b.key}
    grouped: Dict[Block, List[Tuple[int, float]]] = {}
    for r, q in rows:
        b = block_at(local_blocks, r)
        if b and b.key in res_by_key:
            grouped.setdefault(b, []).append((r, q))
    out: Dict[int, Tuple[object, str]] = {}
    used: Set[int] = set()
    for b, items in grouped.items():
        res = res_by_key[b.key]
        found = [v for v in variants if res.start <= v[2] < res.stop]
        if not found or len({v[0] for v in found}) != 1:
            continue
        goal, total = sum(v[1] for v in found), sum(q for _r, q in items)
        # миқдорлар 4 хонагача яхлитланган (``_split_by_quantity`` даги чегара билан бир хил)
        if abs(total - goal) > 6e-5 * (len(items) + len(found)) + 1e-6 * max(1.0, abs(goal)):
            continue
        for r, _q in items:
            out[r] = (found[0][0], b.title)
        used.update(v[2] for v in found)
    return out, used
