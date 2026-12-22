import html as _html
import re
from decimal import Decimal

from django import template
from django.conf import settings
from web.i18n import ui
from django.utils.translation import gettext as _, gettext_lazy as _l

register = template.Library()

# Rus Excel'da xatolar shunday ko'rinadi
_EXCEL_ERRORS_RU = {
    "#VALUE!": "#ЗНАЧ!",  # i18n: ok
    "#DIV/0!": "#ДЕЛ/0!",  # i18n: ok
    "#REF!": "#ССЫЛКА!",  # i18n: ok
    "#NAME?": "#ИМЯ?",  # i18n: ok
    "#NUM!": "#ЧИСЛО!",  # i18n: ok
    "#N/A": "#Н/Д",  # i18n: ok
    "#NULL!": "#ПУСТО!",  # i18n: ok
}


_CAPS_WORD = re.compile(r"[A-ZА-ЯЁЎҚҒҲ]{4,}")  # i18n: ok
_CAPS_SHORT = re.compile(r"\b(?:НА|В|И|ПО|С|К|ОТ|ДО|ИЗ|ЗА|ДЛЯ|ПРИ|БЕЗ)\b")  # i18n: ok


@register.filter
def readable(v) -> str:
    """«ПОДАЮЩИЙ  ТРУБОПРОВОД» -> «Подающий трубопровод»: бош ҳарфли узун сўзлар кичик, ортиқча бўшлиқ йўқ
    (қисқартмалар — ЭО, ЛВС — ўзича қолади)."""
    s = " ".join(str(v or "").split())
    if _CAPS_WORD.search(s):
        s = _CAPS_WORD.sub(lambda m: m.group(0).lower(), s)
        s = _CAPS_SHORT.sub(lambda m: m.group(0).lower(), s)  # «НА», «ДЛЯ» каби боғловчилар ҳам
    i = next((n for n, ch in enumerate(s) if ch.isalpha()), None)
    return s if i is None else s[:i] + s[i].upper() + s[i + 1:]


@register.filter
def file_title(name) -> str:
    """Файл номидан ўқиладиган ном: «104192_ALL_03-08_ПОДАЮЩИЙ ТРУБОПРОВОД.xls» -> «03-08 Подающий трубопровод»."""
    stem = re.sub(r"\.(xlsx|xlsm|xls)$", "", str(name or ""), flags=re.I)
    stem = re.sub(r"^\d{4,}_(?:[A-Za-z]{2,4}_)*", "", stem)  # дастур коди «104192_ALL_»
    return readable(stem.replace("_", " ").strip(" .")) or str(name or "")


@register.filter
def is_error(v) -> bool:
    return isinstance(v, str) and v in _EXCEL_ERRORS_RU


@register.filter
def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


@register.filter
def som(v):
    """Excel'dagi ``#,##0`` kabi: 1 234 567. Xato -> #ЗНАЧ!, matn o'zicha."""
    if v is None or v == "":
        return ""
    if isinstance(v, Decimal):  # ресурс базаси нархлари — фақат кўрсатиш учун
        v = float(v)
    if is_number(v):
        if round(v, 2) != round(v):  # 457,60 — Excel'даги #,##0.00 каби, бутун сон касрсиз
            return f"{v:,.2f}".replace(",", " ").replace(".", ",")
        return f"{round(v):,}".replace(",", " ")
    s = str(v)
    return _EXCEL_ERRORS_RU.get(s, s)


# Қатор фони — Excel'даги LOG ранглари билан бир хил маънода
_ROW_BG = {
    "FUZZY": "bg-amber-100",
    "AMBIGUOUS": "bg-orange-100",
    "NOT_FOUND": "bg-rose-100",
    "NO_PRICE": "bg-rose-100",
    "WORK_HEADER": "bg-slate-50",
    "MACHINIST": "bg-slate-50",
    "BASE": "bg-violet-50",
}


@register.filter
def row_bg(status) -> str:
    return _ROW_BG.get(status or "", "")


_STATUS_LABELS = {
    "FUZZY": _l("ўхшаш"),
    "AMBIGUOUS": _l("ШАБҲАЛИ"),
    "UNIT_MISMATCH": _l("бирлик бошқа"),
    "NOT_FOUND": _l("ТОПИЛМАДИ"),
    "NO_PRICE": _l("нархсиз"),
    "BASE": _l("БАЗА"),
}


@register.filter
def zero_reason(row) -> dict:
    """Нарх 0 бўлган қатор нега 0: {"tag": қисқа ёрлиқ, "why": тушунтириш}; 0 бўлмаса — {}."""
    st, g = row.get("status"), row.get("g")
    if st == "WORK_HEADER":
        return {"tag": _("иш сарлавҳаси"), "why": _("Иш қатори: унинг нархи остидаги ресурслар (1.1, 1.2…) суммаси, ўзи 0 туради.")}
    zero = is_number(g) and float(g) == 0
    if st == "MACHINIST" or (zero and "МАШИНИСТ" in str(row.get("name") or "").upper()):  # i18n: ok
        return {"tag": _("машинист · 0"), "why": _("Машинист иш ҳақи машина-соат нархи ичида бор — алоҳида қўшилса, "
                                              "икки марта ҳисобланади. Шунинг учун 0 (RES'да ҳам 0).")}
    if zero and st == "EXACT":
        return {"tag": _("RES'да 0"), "why": _("RES файлида бу ресурснинг нархи 0 — шу олинди. Нотўғри бўлса, нархни қўлда ёзинг.")}
    if row.get("zero"):
        return {"tag": _("нол қоидаси"), "why": _("Эски дастур қоидаси бўйича 0.")}
    return {}


@register.filter
def status_label(status) -> str:
    return _STATUS_LABELS.get(status or "", status or "")


@register.filter
def qty(v):
    """Miqdor: 39,7 / 0,025 / 1 588 (Excel'dagi kabi vergul bilan, ortiqcha nollarsiz)."""
    from core.svodka import parse_text_number
    if v is None or v == "":
        return ""
    n = v if is_number(v) else parse_text_number(str(v))
    if n is None:
        return str(v)
    text = f"{n:,.6f}".rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",")


@register.filter
def pct(v):
    return f"{v * 100:.2f}%".replace(".", ",") if is_number(v) else ""


_CAT_CLASS = {
    "I": "bg-sky-100 text-sky-800",
    "J": "bg-violet-100 text-violet-800",
    "K": "bg-stone-200 text-stone-800",
    "L": "bg-cyan-100 text-cyan-800",
    "M": "bg-fuchsia-100 text-fuchsia-800",
}
_CAT_LABEL = {"I": _l("Иш ҳақи"), "J": _l("Машина"), "K": _l("Материал"), "L": _l("Кабель"), "M": _l("Ускуна")}


@register.filter
def cat_class(c) -> str:
    return _CAT_CLASS.get(c or "", "bg-slate-100 text-slate-700")


@register.filter
def cat_label(c) -> str:
    return _CAT_LABEL.get(c or "", "")


@register.filter
def pct_input(v):
    """0.1727 -> «17,27» (forma maydoni uchun)."""
    from core.svodka import percent_text
    return percent_text(v) if is_number(v) else ""


@register.filter
def score(v):
    return f"{v:.3f}" if is_number(v) and v != 1 else ""


# ===================== SVG ikonkalar (chiziqli, 24×24, rang — matn rangi) =====================
_ICONS = {
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "bell": '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
    "gift": '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M12 8v13"/><path d="M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7"/><path d="M7.5 8a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8s1-5 4.5-5a2.5 2.5 0 0 1 0 5"/>',
    "megaphone": '<path d="m3 11 18-5v12L3 14v-3z"/><path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>',
    "upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>',
    "file": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M8 13h8M8 17h8"/>',
    "folder": '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "check-circle": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "alert": '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
    "alert-circle": '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
    "wallet": '<path d="M19 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0 0 4h14a2 2 0 0 1 2 2v3"/><path d="M3 5v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-3"/><path d="M21 12h-4a2 2 0 0 0 0 4h4z"/>',
    "tag": '<path d="M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8z"/><path d="M7 7h.01"/>',
    "thumbs-up": '<path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/>',
    "thumbs-down": '<path d="M17 14V2"/><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z"/>',
    "pencil": '<path d="M17 3a2.85 2.85 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/>',
    "copy": '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
    "columns": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18M15 3v18"/>',
    "sliders": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "chart": '<path d="M3 3v18h18"/><path d="M18 17V9M13 17V5M8 17v-3"/>',
    "calculator": '<rect x="4" y="2" width="16" height="20" rx="2"/><path d="M8 6h8M8 10h.01M12 10h.01M16 10h.01M8 14h.01M12 14h.01M16 14v4M8 18h.01M12 18h.01"/>',
    "table": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M9 3v18"/>',
    "arrow-left": '<path d="M19 12H5M12 19l-7-7 7-7"/>',
    "logout": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
    "arrow-right": '<path d="M5 12h14M12 5l7 7-7 7"/>',
    "arrow-up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
    "swap": '<path d="m8 3-4 4 4 4M4 7h16M16 21l4-4-4-4M20 17H4"/>',
    "x": '<path d="M18 6 6 18M6 6l12 12"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
    "globe": '<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>',
    "tree": '<rect x="9" y="2" width="6" height="6" rx="1"/><rect x="2" y="16" width="6" height="6" rx="1"/><rect x="16" y="16" width="6" height="6" rx="1"/><path d="M5 16v-3h14v3M12 8v5"/>',
    "layers": '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>',
    "book": '<path d="M2 4h6a4 4 0 0 1 4 4v13a3 3 0 0 0-3-3H2zM22 4h-6a4 4 0 0 0-4 4v13a3 3 0 0 1 3-3h7z"/>',
    "building": '<rect x="4" y="2" width="16" height="20" rx="2"/><path d="M9 22v-4h6v4M8 6h.01M12 6h.01M16 6h.01M8 10h.01M12 10h.01M16 10h.01M8 14h.01M12 14h.01M16 14h.01"/>',
    "undo": '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-15-6.7L3 13"/>',
    "filter": '<path d="M22 3H2l8 9.5V19l4 2v-8.5z"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "map-pin": '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0z"/><circle cx="12" cy="10" r="3"/>',
    "briefcase": '<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2M2 13h20"/>',
    "loader": '<path d="M21 12a9 9 0 1 1-6.2-8.6"/>',
    "folder-open": '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.2 10H20a2 2 0 0 1 1.9 2.5l-1.5 6A2 2 0 0 1 18.5 20H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.7.9l.8 1.2a2 2 0 0 0 1.7.9H18a2 2 0 0 1 2 2v2"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    "sheet": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M8 13h2M14 13h2M8 17h2M14 17h2"/>',
    "minus": '<path d="M5 12h14"/>',
    "external": '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    "x-circle": '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6M9 9l6 6"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    "play": '<path d="M7 5v14l11-7z"/>',
    "trash": '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    "help": '<circle cx="12" cy="12" r="10"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3M12 17h.01"/>',
    "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',
    "user": '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
    "activity": '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    "database": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.7 4 3 9 3s9-1.3 9-3V5"/><path d="M3 12c0 1.7 4 3 9 3s9-1.3 9-3"/>',
    "lock": '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "unlock": '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/>',
    "grid": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    "monitor": '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
    "phone": '<rect x="6" y="2" width="12" height="20" rx="2"/><path d="M11 18h2"/>',
    # mhisobot: «М», остида ҳисобот устунчалари
    "menu": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "sidebar": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
    "eye": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
    "message": '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    "paperclip": '<path d="m21 11-8.6 8.6a5 5 0 0 1-7-7l8.5-8.6a3.3 3.3 0 0 1 4.7 4.7l-8.6 8.6a1.7 1.7 0 0 1-2.3-2.4l7.9-7.9"/>',
    "send": '<path d="M22 2 11 13M22 2l-7 20-4-9-9-4 20-7z"/>',
    "sparkles": '<path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
    "arrow-up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
    "logo": '<path d="M5.5 15V9.25a2.5 2.5 0 0 1 5 0V15M10.5 9.25a2.5 2.5 0 0 1 5 0V15"/><path d="M4 20h16M4 18.5v3M20 18.5v3"/><circle cx="19" cy="5.5" r=".6"/>',
}
_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round" class="{cls}" aria-hidden="true">{body}</svg>')


@register.simple_tag
def icon(name, cls="h-4 w-4 shrink-0", width="2"):
    """``{% icon "download" "h-5 w-5" %}`` — чизиқли SVG белги (emoji ўрнига). Шаклнинг ўзи саҳифада бир марта
    (``icon_sprite``), бу ерда фақат ҳавола: папкада юзлаб белги бўлса ҳам саҳифа енгил қолади."""
    from django.utils.safestring import mark_safe
    if name not in _ICONS:
        raise KeyError(name)
    return mark_safe(_SVG.format(w=width, cls=cls, body=f'<use href="#i-{name}"/>'))


@register.simple_tag
def icon_sprite():
    """Ҳамма белгиларнинг шакли — ``<body>`` бошида бир марта (base.html, landing.html)."""
    from django.utils.safestring import mark_safe
    symbols = "".join(f'<symbol id="i-{k}" viewBox="0 0 24 24">{v}</symbol>' for k, v in _ICONS.items())
    return mark_safe(f'<svg xmlns="http://www.w3.org/2000/svg" style="position:absolute;width:0;height:0;overflow:hidden" '
                     f'aria-hidden="true"><defs>{symbols}</defs></svg>')


@register.filter
def get_item(d, key):
    return d.get(key) if hasattr(d, "get") else None


@register.filter
def hsize(n):
    """Файл ҳажми: 1 536 → «1,5 КБ»."""
    if n is None or n == "":
        return "—"
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ"):  # i18n: ok
        if n < 1024 or unit == "ГБ":  # i18n: ok
            return (f"{n:.0f} {_(unit)}" if unit == "Б" or n >= 100 else f"{n:.1f} {_(unit)}").replace(".", ",")  # i18n: ok
        n /= 1024


@register.filter
def dur(sec):
    """Давомийлик: 45 → «45 с», 200 → «3 дақ 20 с», 4000 → «1 соат 6 дақ»."""
    if sec is None or sec == "":
        return "—"
    if float(sec) < 10:  # қисқа вақт — ўндан бир аниқликда («0,4 с»)
        return _("{0:.1f} с").format(float(sec)).replace(".", ",")
    sec = int(round(float(sec)))
    if sec < 60:
        return _("{0} с").format(sec)
    m, s = divmod(sec, 60)
    if m < 60:
        return _("{0} дақ {1} с").format(m, s) if s and m < 10 else _("{0} дақ").format(m)
    h, m = divmod(m, 60)
    return _("{0} соат {1} дақ").format(h, m) if m else _("{0} соат").format(h)


@register.simple_tag
def help(key, cls=""):
    """``{% help "warn" %}`` — огоҳлантириш ёнидаги «?»: босилса нимани билдиради ва нима қилиш кераклиги чиқади."""
    from django.utils.html import format_html

    from jobs.guide import ALIASES, help_texts
    HELP = help_texts()
    key = ALIASES.get(key, key)
    if key not in HELP:
        return ""
    # матнлар саҳифада бир марта (help_data) — жадвалнинг ҳар бир қаторида такрорланмайди
    return format_html(_('<button type="button" class="help-q {}" data-help="{}" title="{}: бу нима дегани?" '
                       'aria-label="{}: бу нима дегани?">?</button>'), cls, key, HELP[key][0], HELP[key][0])


@register.inclusion_tag("jobs/_video_btn.html", takes_context=True)
def page_videos(context):
    """Тепадаги «▶ Видео»: шу саҳифага панелда видео қўшилган бўлсагина кўринади (7-босқич)."""
    from jobs.guide import VIDEO_ROUTES, videos
    match = getattr(context.get("request"), "resolver_match", None)
    page = VIDEO_ROUTES.get(match.view_name if match else "", "")
    return {"vids": videos(page) if page else []}


@register.simple_tag
def help_data():
    """«?» изоҳлари учун матнлар: {калит: [номи, нимани билдиради, нима қилиш керак]} (_guide.html)."""
    from django.utils.html import json_script

    from jobs.guide import help_texts
    return json_script(help_texts(), "help-data")


FLOW_STEPS = [
    (1, _l("Юклаш"), _l("Папка, архив ёки файлларни юклаш")),
    (2, _l("Текшириш"), _l("Қайси локал қайси ресурс билан ҳисобланишини кўриш")),
    (3, _l("Тўғирлаш"), _l("Ҳисоблангач: нархланмаган қаторлар, кабель/ускуна, сводка фоизлари")),
    (4, _l("Юклаб олиш"), _l("Тайёр Excel ёки ZIP")),
]


@register.inclusion_tag("jobs/_flow.html")
def flow(at, finished=False):
    """``{% flow 2 %}`` — умумий йўл (ҳамма саҳифада бир хил): 1 Юклаш → 2 Текшириш → 3 Тўғирлаш → 4 Юклаб олиш."""
    return {"flow_steps": FLOW_STEPS, "at": at, "finished": finished}


# ===================== смета жадвали қаторлари =====================
_MISSING = object()


def _esc(v) -> str:
    """Шаблондаги ``{{ v }}`` каби (рақам — локал кўринишда, матн — экранланган). Матн ва бутун сон учун тез йўл:
    Django ``escape`` билан бир хил (stdlib ҳам ``'`` ни ``&#x27;`` қилади)."""
    if type(v) is str:
        return _html.escape(v)
    if type(v) is int and not settings.USE_THOUSAND_SEPARATOR:
        return str(v)
    from django.utils.formats import localize
    from django.utils.html import conditional_escape
    return str(conditional_escape(localize(v)))


def _out(row, key) -> str:
    """``{{ row.key }}`` каби: йўқ калит — бўш, None — «None», қолгани — экранланган матн."""
    v = row.get(key, _MISSING)
    return "" if v is _MISSING else _esc(v)


def _tag(status_cls: str, text, title=None) -> str:
    t = f' title="{_esc(title)}"' if title is not None else ""
    return f'<span class="xl-tag {status_cls}"{t}>{_esc(text)}</span>'


def _xl_row(row: dict, group, smart: bool, grid_columns) -> str:
    """Битта қатор — илгариги ``_row.html`` билан бир хил HTML. 16 минг қаторли сметада шаблон
    ``include``и сониялаб вақт оларди (қатор бошига ~0,6 мс), бу ерда — ўн баробар тез."""
    e = lambda v: "" if v is None else _esc(v)  # noqa: E731 — {{ v|default_if_none:"" }}
    st, g, name, note = row.get("status"), row.get("g"), row.get("name"), row.get("note")
    sugg = row.get("suggested_price")
    sugg_cat, lm, cat = row.get("suggested_category"), row.get("lm_target"), row.get("category")
    g_num = is_number(g)
    flags = f"CAT_{_out(row, 'category')}"
    if row.get("override"):
        flags += " OVERRIDE"
    if sugg_cat:
        flags += f" SUGG_{_out(row, 'suggested_category')}"
    if row.get("zero"):
        flags += " ZERO_RULE"
    if isinstance(note, str) and "UNIT_MISMATCH" in note:
        flags += " UNIT_MISMATCH"
    if name and not g_num and st != "CLEARED":
        flags += " NON_NUMERIC NOT_PRICED"
    if row.get("cleared"):
        flags += " CLEARED"
    if lm:
        flags += f" LM_{_out(row, 'lm_target')}"
    if row.get("manual"):
        flags += " MANUAL"
    elif sugg is not None:
        flags += " HAS_SUGG"
    if sugg_cat:
        flags += " SUGG_ANY"
    if st == "CLEARED":
        cls = "xl-zero"
    elif name and not g_num:
        cls = "xl-red"
    elif row.get("zero"):
        cls = "xl-zero"
    elif st in ("FUZZY", "AMBIGUOUS"):
        cls = "xl-yellow"
    else:
        cls = ""
    if not name:
        cls += " xl-blank"
    if row.get("_lk"):
        cls += " xl-lk"  # очилмаган смета: нарх ва суммалар сохта (billing/lock.py), хира
    out = [f'<tr data-row="{_out(row, "row")}" data-status="{_out(row, "status")}"']
    if group:
        out.append(f' data-group="{e(group.get("id") if hasattr(group, "get") else group.id)}"')
    if smart and name:
        out.append(' data-selectable="1"')
    out.append(f' data-flags="{flags}" class="{cls}">')
    out.append(f'<td class="xl-gutter">{_out(row, "row")}</td><td class="xl-name">{e(name)}')
    if st in ("FUZZY", "AMBIGUOUS"):
        out.append(_("<div class=\"xl-sub\">ресурсда: {0} ({1})</div>").format(_out(row, "picked_name"), e(score(row.get("score", "")))))
    if note:
        out.append(f'<div class="xl-sub text-amber-700">{_esc(ui(row["note"]))}</div>')  # ядродан — асосий тилда сақланган
    else:
        zr = zero_reason(row)
        if zr.get("tag") == _("RES'да 0"):
            out.append(f'<div class="xl-sub text-slate-500">{e(zr["why"])}</div>')
    out.append(f'</td><td class="text-center">{e(row.get("unit"))}</td>'
               f'<td class="num text-right">{e(qty(row.get("qty")))}</td>')
    g_cls = "num text-right xl-g" + (" xl-red-text" if g and not g_num else "") + (" xl-manual" if row.get("manual") else "")
    out.append(f'<td class="{g_cls}">')
    if smart and name and not g_num and st != "CLEARED":
        ph = e(som(sugg)) if sugg is not None else _("нарх")
        out.append(_("<div class=\"flex items-center justify-end gap-1\"><input type=\"text\" inputmode=\"decimal\" class=\"g-input\" data-row=\"{0}\" autocomplete=\"off\" placeholder=\"{1}\" title=\"Нарх ёзинг ва Enter · Ctrl+Enter — белгиланган ҳамма қаторларга\">").format(_out(row, "row"), ph))
        if sugg is not None:
            out.append(_("<button type=\"button\" class=\"g-accept\" data-row=\"{0}\" title=\"Таклифни қабул қилиш: {1}\">{2}</button>").format(_out(row, "row"), e(som(sugg)), icon("check", "h-3 w-3", "3")))
        out.append(f'</div><div class="xl-sub xl-red-text">{e(g)}')
        if sugg is not None:
            out.append(_(" · таклиф {0}").format(e(som(sugg))))
        out.append("</div>")
    elif row.get("manual"):
        out.append(_("<span>{0}</span><button type=\"button\" class=\"g-clear\" data-row=\"{1}\" title=\"Қўлда нархни бекор қилиш\">×</button><div class=\"xl-sub text-sky-700\">қўлда").format(e(som(g)), _out(row, "row")))
        if sugg is not None:
            out.append(_(" · таклиф {0}").format(e(som(sugg))))
        out.append("</div>")
    else:
        out.append(e(som(g)))
        if sugg is not None:
            out.append(_("<div class=\"xl-sub\">таклиф {0}</div>").format(e(som(sugg))))
    h = row.get("h")
    out.append(f'</td><td class="num text-right font-medium{" xl-red-text" if is_error(h) else ""}">{e(som(h))}</td>')
    h_som = e(som(h))
    for c, _label in grid_columns:
        on = name and cat == c
        out.append(f'<td class="num text-right xl-cat{" xl-cat-on " + cat_class(c) if on else ""}">')
        if on:
            out.append(h_som)
            if row.get("override"):
                out.append(_("<span class=\"xl-mark\" title=\"Қўлда ўзгартирилган (асли {0})\">{1}</span>").format(_out(row, "default_category"), icon("swap", "inline h-3 w-3")))
        if sugg_cat == c or lm == c:
            reason = ui(row.get("suggest_reason")) or _("ресурс файлида шу бўлимда")
            out.append(_("<span class=\"xl-sugg\" title=\"Таклиф: {0}\">{1}?</span>").format(e(reason), e(c)))
        out.append("</td>")
    out.append('<td class="xl-extra">')
    zr = zero_reason(row)
    if st == "MANUAL":
        out.append(_tag("bg-sky-600 text-white", _("қўлда"), _("асли: {0}").format(status_label(row.get('orig_status')))))
    elif st == "BASE":
        out.append(_tag("bg-violet-100 text-violet-800", _("БАЗА"), localize_out(note) if "note" in row else ""))
    elif st == "WORK_HEADER":
        out.append(_tag("bg-slate-200 text-slate-700", _("иш сарлавҳаси"), zr.get("why")))
    elif st == "CLEARED":
        out.append(_tag("bg-slate-100 text-slate-600", _("тозаланди")))
    elif zr:
        out.append(_tag("bg-slate-200 text-slate-700", zr["tag"], zr["why"]))
    elif st == "NO_PRICE":
        out.append(_tag("bg-rose-200 text-rose-800", _("нархсиз")))
    elif row.get("zero"):
        out.append(_tag("bg-slate-100 text-slate-600", _("нол қоидаси")))
    elif name and not g_num:
        out.append(_tag("bg-rose-600 text-white", _("{0} · қўлда").format(status_label(st))))
    elif st == "EXACT":
        out.append(_tag("bg-emerald-100 text-emerald-800", _("аниқ")))
    elif st == "FUZZY":
        out.append(_tag("bg-amber-300 text-amber-900", "FUZZY"))
    elif st == "AMBIGUOUS":
        out.append(_tag("bg-orange-300 text-orange-900", _("ШАБҲАЛИ")))
    elif st == "NOT_FOUND":
        out.append(_tag("bg-rose-300 text-rose-900", _("ТОПИЛМАДИ")))
    out.append("</td></tr>")
    return "".join(out)


def localize_out(v) -> str:
    from django.utils.formats import localize
    return "None" if v is None else str(localize(v))


@register.simple_tag
def xl_rows(rows, group, result_mode, grid_columns):
    """Смета жадвалининг қаторлари (``job.html``, «Жадвал»)."""
    from django.utils.safestring import mark_safe
    smart = result_mode == "smart"
    return mark_safe("".join(_xl_row(r, group, smart, grid_columns) for r in rows))


@register.simple_tag(takes_context=True)
def tender_on(context):
    """«Объект таҳлили» тугмаси кўринсинми: фақат панелда ёқилган бўлса (ўчирилганда админга ҳам кўринмайди)."""
    from jobs import tender
    return tender.enabled()


@register.filter
def som0(v):
    """Катта суммалар (объект таҳлили): тийинсиз, 1 234 567."""
    return som(round(v)) if isinstance(v, (int, float)) and not isinstance(v, bool) else som(v)


@register.simple_tag
def feature(key):
    """``{% feature "tender_tables" as on %}`` — панелдаги ёқиш/ўчириш калити (``panel.conf``, bool майдон)."""
    from panel import conf
    return bool(conf.get(key))
