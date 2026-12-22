"""Word'да сақланган ``.mht`` (веб-архив) ҳужжатни ўқиш: матн бандлари ва жадваллар — ҳужжатдаги тартибда.

Натижа — рўйхат: ``("P", "матн")`` ёки ``("T", [[ячейка, …], …])``. Ячейка — ``(матн, colspan)``.
Кодлаш: quoted-printable, ҳарфлар ``&#1062;`` кўринишида ёки cp1251. Ички жадвал ташқи жадвални бузмайди."""
import email
import quopri
import re
from html.parser import HTMLParser

_SPACE = re.compile(r"\s+")


def _clean(parts) -> str:
    return _SPACE.sub(" ", "".join(parts)).strip()


class _Reader(HTMLParser):
    BLOCK = {"p", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li"}
    SKIP = {"style", "script", "head", "title", "xml"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items, self.tables, self.cell, self.para, self.skip = [], [], None, [], 0

    def _flush_para(self):
        text = _clean(self.para)
        if text:
            self.items.append(("P", text))
        self.para = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if tag == "table":
            if self.cell is not None:  # жадвал ичидаги жадвал — матни ташқи ячейкага қўшилади
                self.tables.append(None)
                return
            self._flush_para()
            self.tables.append([])
        elif tag == "tr" and self.tables and self.tables[-1] is not None:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables and self.tables[-1] is not None and self.tables[-1]:
            a = dict(attrs)
            try:
                span = max(int(a.get("colspan") or 1), 1)
            except ValueError:
                span = 1
            self.cell, self.span = [], span
        elif tag in self.BLOCK:
            if self.cell is not None:
                self.cell.append(" ")
            elif not self.tables:
                self._flush_para()

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(self.skip - 1, 0)
            return
        if tag in ("td", "th") and self.cell is not None and self.tables and self.tables[-1]:
            self.tables[-1][-1].append((_clean(self.cell), self.span))
            self.cell = None
        elif tag == "table" and self.tables:
            t = self.tables.pop()
            if t is not None:
                self.items.append(("T", [r for r in t if r]))
        elif tag in self.BLOCK and not self.tables and self.cell is None:
            self._flush_para()

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell.append(data)
        elif not self.tables:
            self.para.append(data)

    def handle_comment(self, data):
        pass

    def close(self):
        super().close()
        self._flush_para()


def html_of(raw: bytes) -> str:
    """MHT (MIME) ичидан биринчи HTML қисм, матн кўринишида."""
    msg = email.message_from_bytes(raw)
    part = next((p for p in msg.walk() if p.get_content_type() == "text/html"), None)
    if part is None:  # MIME эмас — оддий HTML ёки quoted-printable матн
        body = quopri.decodestring(raw) if b"=3D" in raw[:20000] else raw
        charset = "cp1251"
    else:
        body = part.get_payload(decode=True) or b""
        charset = part.get_content_charset() or "cp1251"
        if charset.lower() in ("us-ascii", "ascii"):
            charset = "cp1251"  # ҳарфлар барибир &#…; кўринишида; ASCII'дан ташқариси бўлса — Word'нинг cp1251'и
    return body.decode(charset, "replace")


def read(raw: bytes) -> list:
    r = _Reader()
    r.feed(html_of(raw))
    r.close()
    return r.items
