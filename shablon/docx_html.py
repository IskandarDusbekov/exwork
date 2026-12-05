# i18n: ok-file — ички (HTML кўриниш)
"""Word (.docx) → HTML: сайтда ҳужжат **Word'да очилгандек** кўринсин (оддий матн эмас).

Нима қайта чизилади: саҳифа ҳошиялари (A4 нисбатида), юқори колонтитул, хат боши текислаши ва чегиниши,
оралиқлар, қалин/курсив/таги чизилган ва ҳарф ўлчами, **таб тўхташлари ва уларнинг чизиқлари** (бланклардаги
«Ф.И.О. ________» каби), сатр кўчиши, оддий жадваллар.

Ўлчамлар ``cqw`` да (саҳифа кенглигига нисбатан): битта HTML ҳам катта кўринишда, ҳам карточка муқовасида тўғри
масштабланади. Ҳамма матн ``html.escape`` дан ўтади; стилда фақат шу ерда ҳисобланган рақамлар бор.
Тушунилмаган элементлар — оддий матн бўлиб қолади (ҳужжат «бузилмайди»)."""
import html
import posixpath
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
LEADERS = {"underscore", "dot", "hyphen", "heavy", "middleDot"}
A4_W, A4_L, A4_R = 11906, 1701, 850  # твип: sectPr бўлмаса


def _int(v, default=0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _on(el, tag) -> bool:
    """``<w:b/>`` ёки ``<w:b w:val="true|1|on"/>`` — ёқиқ; ``w:val="0|false|off"`` — ўчиқ."""
    x = el.find(W + tag) if el is not None else None
    if x is None:
        return False
    return x.get(W + "val", "true") not in ("0", "false", "off", "none")


class _Doc:
    def __init__(self, z: zipfile.ZipFile):
        self.z = z
        self.size = 22  # ярим пунктлар (11 pt)
        self.jc = ""
        self._styles()
        root = ET.fromstring(z.read("word/document.xml"))
        self.body = root.find(W + "body")
        sect = self.body.find(W + "sectPr") if self.body is not None else None
        pg = sect.find(W + "pgSz") if sect is not None else None
        mar = sect.find(W + "pgMar") if sect is not None else None
        self.pg_w = _int(pg.get(W + "w"), A4_W) if pg is not None else A4_W
        self.m_l = _int(mar.get(W + "left"), A4_L) if mar is not None else A4_L
        self.m_r = _int(mar.get(W + "right"), A4_R) if mar is not None else A4_R
        self.text_w = max(self.pg_w - self.m_l - self.m_r, 1000)
        self.header = self._header(sect)

    def _styles(self):
        try:
            st = ET.fromstring(self.z.read("word/styles.xml"))
        except (KeyError, ET.ParseError):
            return
        d = st.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr/{W}sz")
        if d is not None:
            self.size = _int(d.get(W + "val"), self.size)
        for s in st.findall(W + "style"):
            if s.get(W + "styleId") == "Normal":
                sz = s.find(f"{W}rPr/{W}sz")
                if sz is not None:
                    self.size = _int(sz.get(W + "val"), self.size)
                jc = s.find(f"{W}pPr/{W}jc")
                if jc is not None:
                    self.jc = jc.get(W + "val", "")

    def _header(self, sect):
        if sect is None:
            return None
        ref = next((h for h in sect.findall(W + "headerReference") if h.get(W + "type", "default") == "default"), None)
        if ref is None:
            return None
        try:
            rels = ET.fromstring(self.z.read("word/_rels/document.xml.rels"))
            target = next(r.get("Target") for r in rels.findall(PR + "Relationship") if r.get("Id") == ref.get(R + "id"))
            return ET.fromstring(self.z.read(posixpath.normpath(posixpath.join("word", target))))
        except (KeyError, StopIteration, ET.ParseError, TypeError):
            return None

    # -------------------------------------------------------------------- ўлчамлар
    def cqw_pt(self, pt: float) -> str:
        """Пункт → саҳифа кенглигига нисбатан (A4 = 595.3 pt)."""
        return f"{pt / (self.pg_w / 20) * 100:.3f}cqw"

    def pct(self, twips: int) -> str:
        return f"{max(0.0, min(100.0, twips / self.text_w * 100)):.2f}%"

    # -------------------------------------------------------------------- матн
    def runs(self, p) -> list:
        """Хат боши → [("t", html) | ("tab",) | ("br",)]."""
        out = []
        for r in p.iter(W + "r"):
            rpr = r.find(W + "rPr")
            css = []
            if _on(rpr, "b"):
                css.append("font-weight:700")
            if _on(rpr, "i"):
                css.append("font-style:italic")
            u = rpr.find(W + "u") if rpr is not None else None
            if u is not None and u.get(W + "val", "single") != "none":
                css.append("text-decoration:underline")
            sz = rpr.find(W + "sz") if rpr is not None else None
            if sz is not None and _int(sz.get(W + "val")) and _int(sz.get(W + "val")) != self.size:
                css.append(f"font-size:{self.cqw_pt(_int(sz.get(W + 'val')) / 2)}")
            for ch in r:
                if ch.tag == W + "t" and ch.text:
                    t = html.escape(ch.text)
                    out.append(("t", f'<span style="{";".join(css)}">{t}</span>' if css else t))
                elif ch.tag == W + "tab":
                    out.append(("tab",))
                elif ch.tag in (W + "br", W + "cr"):
                    out.append(("br",))
        return out

    def para(self, p) -> str:
        ppr = p.find(W + "pPr")
        css = []
        jc = (ppr.find(W + "jc").get(W + "val", "") if ppr is not None and ppr.find(W + "jc") is not None
              else self.jc)
        align = {"center": "center", "right": "right", "end": "right", "both": "justify", "distribute": "justify"}
        if jc in align:
            css.append(f"text-align:{align[jc]}")
        tabs = []
        if ppr is not None:
            ind = ppr.find(W + "ind")
            if ind is not None:
                left = _int(ind.get(W + "left") or ind.get(W + "start"))
                if left:
                    css.append(f"padding-left:{self.pct(left)}")
                first = _int(ind.get(W + "firstLine")) - _int(ind.get(W + "hanging"))
                if first:
                    css.append(f"text-indent:{self.pct(first)}")
            sp = ppr.find(W + "spacing")
            if sp is not None:
                if _int(sp.get(W + "before")):
                    css.append(f"margin-top:{self.cqw_pt(_int(sp.get(W + 'before')) / 20)}")
                if _int(sp.get(W + "after")):
                    css.append(f"margin-bottom:{self.cqw_pt(_int(sp.get(W + 'after')) / 20)}")
            for t in ppr.findall(f"{W}tabs/{W}tab"):
                if t.get(W + "val") != "clear":
                    tabs.append((_int(t.get(W + "pos")), t.get(W + "leader", "none")))
            tabs.sort()
        rpr_p = ppr.find(W + "rPr") if ppr is not None else None  # хат боши белгиси (бўш хат боши баландлиги)
        items = self.runs(p)
        style = f' style="{";".join(css)}"' if css else ""
        if not any(i[0] == "t" for i in items) and not any(i[0] == "tab" for i in items):
            sz = rpr_p.find(W + "sz") if rpr_p is not None else None
            fs = f' style="font-size:{self.cqw_pt(_int(sz.get(W + "val")) / 2)}"' if sz is not None else ""
            return f'<p class="e"{style}><span{fs}>&nbsp;</span></p>'
        return f"<p{style}>{self._line(items, tabs)}</p>"

    def _line(self, items, tabs) -> str:
        """Табли сатр: биринчи табгача бўлган қисм + чизиқ таб тўхташигача, қолгани ундан кейин."""
        cells, cur = [], []
        for it in items:
            if it[0] == "tab":
                cells.append(cur)
                cur = []
            elif it[0] == "br":
                cur.append("<br>")
            else:
                cur.append(it[1])
        cells.append(cur)
        if len(cells) == 1:
            return "".join(cells[0])
        parts = ['<span class="tl">']
        for i, cell in enumerate(cells):
            txt = "".join(cell)
            if i == len(cells) - 1:
                parts.append(f'<span class="tx">{txt}</span>' if txt else "")
                break
            pos, leader = tabs[i] if i < len(tabs) else (None, "none")
            cls = "ld" if leader in LEADERS else "sp"
            if pos is not None and len(cells) == 2:
                # ягона таб: «матн ____» блоки таб тўхташигача, ундан кейинги матн ёнида
                parts.append(f'<span class="tg" style="width:{self.pct(pos)}">'
                             f'{f"<span class=tx>{txt}</span>" if txt else ""}<span class="{cls}"></span></span>')
            else:
                parts.append((f'<span class="tx">{txt}</span>' if txt else "") + f'<span class="{cls} fl"></span>')
        parts.append("</span>")
        return "".join(parts)

    def table(self, tbl) -> str:
        bordered = tbl.find(f"{W}tblPr/{W}tblBorders") is not None
        rows = []
        for tr in tbl.findall(W + "tr"):
            cells = []
            for tc in tr.findall(W + "tc"):
                span = tc.find(f"{W}tcPr/{W}gridSpan")
                cs = f' colspan="{_int(span.get(W + "val"), 1)}"' if span is not None else ""
                cells.append(f"<td{cs}>{''.join(self.block(b) for b in tc)}</td>")
            rows.append(f"<tr>{''.join(cells)}</tr>")
        return f'<table class="{"b" if bordered else ""}">{"".join(rows)}</table>'

    def block(self, el) -> str:
        if el.tag == W + "p":
            return self.para(el)
        if el.tag == W + "tbl":
            return self.table(el)
        return ""


def render(path: Path, *, limit: int = 0) -> str:
    """``<div class="wd">…</div>`` (саҳифа) ёки бўш сатр (ўқиб бўлмаса). ``limit`` — нечта блок (муқова учун)."""
    try:
        with zipfile.ZipFile(path) as z:
            d = _Doc(z)
            if d.body is None:
                return ""
            blocks = [b for b in d.body if b.tag in (W + "p", W + "tbl")]
            if limit:
                blocks = blocks[:limit]
            head = ""
            if d.header is not None and not limit:
                head = '<div class="wd-h">' + "".join(d.block(b) for b in d.header if b.tag in (W + "p", W + "tbl")) + "</div>"
            body = "".join(d.block(b) for b in blocks)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError):
        return ""
    # .wd — ўлчов контейнери (container-type), ҳарф ўлчами ичидаги .wd-p да (cqw контейнернинг ўзида ишламайди)
    pad = f"padding-left:{d.m_l / d.pg_w * 100:.2f}%;padding-right:{d.m_r / d.pg_w * 100:.2f}%"
    return (f'<div class="wd"><div class="wd-p" style="font-size:{d.cqw_pt(d.size / 2)};{pad}">'
            f"{head}{body}</div></div>")
