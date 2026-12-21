"""Икки ўгирувчининг (LibreOffice ва Gnumeric) .xlsx натижасини солиштириш — қийматлар, формулалар, бирлашган
катаклар, услублар (шрифт, тўлдириш, чегара, сон формати, текислаш), устун эни ва қатор баландлиги.

``manage.py compare_converters`` шуни ишлатади: Gnumeric'ни ёқишдан олдин ҳақиқий сметаларда натижа Excel
LibreOffice'никидан фарқ қилмаслигини кўриш учун. Django'сиз."""
import datetime as dt
from collections import Counter
from pathlib import Path

from openpyxl import load_workbook

KINDS = ("value", "formula", "merge", "font", "fill", "border", "numfmt", "align", "width", "height")


def _num(v):
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return v


def _value(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        return v or None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return _num(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    return str(v)


def _formula(v):
    if isinstance(v, str) and v.startswith("="):
        return v.replace(" ", "").replace("$", "").upper()
    return None


def _color(c):
    if c is None:
        return None
    t = getattr(c, "type", None)
    if t == "rgb":
        rgb = str(c.rgb or "").upper()
        return None if rgb in ("", "00000000", "FF000000") else rgb[-6:]
    if t == "theme":
        return f"theme{c.theme}"
    if t == "indexed":
        return None if c.indexed in (64, 8) else f"idx{c.indexed}"  # 64 — автоматик, 8 — қора
    return None


def _style(c) -> dict:
    f, fill, b, a = c.font, c.fill, c.border, c.alignment
    sz = f.sz if f is not None and f.sz is not None else 0
    return {
        "font": ((f.name or "").lower() if f else "", round(float(sz), 1), bool(f and f.b), bool(f and f.i),
                 _color(f.color) if f else None),
        "fill": _color(fill.fgColor) if fill is not None and fill.fill_type == "solid" else None,
        "border": tuple(((getattr(b, s).style if b is not None and getattr(b, s) is not None else None) or None)
                        for s in ("left", "right", "top", "bottom")),
        "numfmt": (c.number_format or "General").replace("\\", "").lower(),
        "align": ((a.horizontal or "general") if a else "general", (a.vertical or "bottom") if a else "bottom",
                  bool(a and a.wrap_text)),
    }


def _important(c) -> bool:
    if c.value not in (None, ""):
        return True
    b = c.border
    return b is not None and any(getattr(b, s) is not None and getattr(b, s).style for s in ("left", "right", "top", "bottom"))


def compare(a_path: Path, b_path: Path, samples: int = 3) -> dict:
    """``{"sheets": (A листлари, B листлари), "diff": Counter(тур: сони), "cells": текширилган катаклар,
    "samples": {тур: [(лист, катак, A, B)]}}``. A — асос (LibreOffice), B — синалаётган."""
    fa, fb = load_workbook(a_path), load_workbook(b_path)
    va, vb = load_workbook(a_path, data_only=True), load_workbook(b_path, data_only=True)
    out = {"sheets": (fa.sheetnames, fb.sheetnames), "diff": Counter(), "cells": 0,
           "samples": {k: [] for k in KINDS}}

    def note(kind, sheet, ref, x, y):
        out["diff"][kind] += 1
        if len(out["samples"][kind]) < samples:
            out["samples"][kind].append((sheet, ref, x, y))

    for name in fa.sheetnames:
        if name not in fb.sheetnames:
            note("value", name, "—", "лист бор", "лист йўқ")
            continue
        wa, wb_, xa, xb = fa[name], fb[name], va[name], vb[name]
        coords = {k for k, c in wa._cells.items() if _important(c)} | {k for k, c in wb_._cells.items() if _important(c)}
        for r, col in sorted(coords):
            ca, cb = wa.cell(r, col), wb_.cell(r, col)
            ref = ca.coordinate
            out["cells"] += 1
            x, y = _value(xa.cell(r, col).value), _value(xb.cell(r, col).value)
            if x != y:
                note("value", name, ref, x, y)
            fx, fy = _formula(ca.value), _formula(cb.value)
            if fx != fy:
                note("formula", name, ref, ca.value, cb.value)
            sa, sb = _style(ca), _style(cb)
            for k in ("font", "fill", "border", "numfmt", "align"):
                if sa[k] != sb[k]:
                    note(k, name, ref, sa[k], sb[k])
        ma, mb = {str(m) for m in wa.merged_cells.ranges}, {str(m) for m in wb_.merged_cells.ranges}
        for m in sorted(ma ^ mb):
            note("merge", name, m, m in ma, m in mb)
        for key, dim in wa.column_dimensions.items():
            if dim.width and abs((wb_.column_dimensions[key].width or 0) - dim.width) > 1.0:
                note("width", name, key, round(dim.width, 1), round(wb_.column_dimensions[key].width or 0, 1))
        for key, dim in wa.row_dimensions.items():
            if dim.height and wb_.row_dimensions[key].height and abs(wb_.row_dimensions[key].height - dim.height) > 1.5:
                note("height", name, key, dim.height, wb_.row_dimensions[key].height)
    for w in (fa, fb, va, vb):
        w.close()
    return out
