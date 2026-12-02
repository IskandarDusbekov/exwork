from django import template

from jobs.templatetags.narx import som

register = template.Library()


@register.filter
def kp(v):
    """Каталог нархи: катта сон — 1 234 567; кичиги (доллар: 0,147) — 3 хонагача, ортиқча нолсиз."""
    if v is None or v == "":
        return "—"
    if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 100:
        return f"{v:.3f}".rstrip("0").rstrip(".").replace(".", ",")
    return som(v)


@register.filter
def nds_pct(v):
    if v is None:
        return "—"
    return f"{v * 100:g}%"


@register.filter
def ddmm(v):
    """«2026-07-01» → «01.07»."""
    if not v:
        return "—"
    s = str(v)
    return f"{s[8:10]}.{s[5:7]}" if len(s) >= 10 else s


@register.filter
def signed_pct(v):
    if v is None:
        return ""
    return f"{'+' if v > 0 else ''}{v * 100:.1f}%".replace(".", ",")


@register.filter
def filesize_h(n):
    from narxbaza.storage import human
    return human(int(n or 0))


@register.filter
def copynum(v):
    """Нусхалаш учун сон: бўшлиқсиз, касри вергул билан (Excel'га тўғри тушади): 1234567 ёки 0,147."""
    if v is None or v == "":
        return ""
    v = float(v)
    if v == int(v):
        return str(int(v))
    return f"{v:.3f}".rstrip("0").rstrip(".").replace(".", ",")
