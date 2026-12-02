"""Ботда қидирув (2-босқич): ботга ёзилган матн — расценка ва нархлар каталогидан; шифр ёзилса — таркиби.
Inline: исталган чатда ``@бот бетон`` — натижани фойдаланувчи ўзи чатга қўяди (бот гуруҳга ўзи ёзмайди).

Кимга нима — сайтдагидек: Telegram ҳисобга боғланган бўлса — кирган фойдаланувчи (ҳамма расценка),
бўлмаса — меҳмон (панелдаги «Сайтда кўриниш» бўйича очиқлари)."""
import re

from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.urls import reverse
from django.utils.http import urlencode

from . import services as S
from .models import TgAccount

MAX_TEXT = 3900  # Telegram хабари 4096 белгигача
N_RATES, N_PRICES = 5, 5
LIMIT_GUEST, LIMIT_USER, WINDOW = 30, 150, 600  # 10 дақиқада нечта қидирув
SHIFR = re.compile(r"^\s*[ЕEеe]\s*\d{2}[\s.-]*\d{2}[\s.-]+\d{3}[\s.-]+\d{2}\s*$")


def user_of(tg_id):
    acc = TgAccount.objects.select_related("user").filter(tg_id=tg_id).first()
    return acc.user if acc and acc.user.is_active else AnonymousUser()


def limited(tg_id, user) -> bool:
    key = f"tg:search:{tg_id}"
    if cache.add(key, 1, WINDOW):
        return False
    return cache.incr(key) > (LIMIT_USER if user.is_authenticated else LIMIT_GUEST)


def clean(q: str) -> str:
    return " ".join((q or "").split())[:100]


# ===================== расценка =====================
def find_rate(user, q):
    """Шифр бўйича битта расценка (лотин / кирилл «Е», чизиқча ёки бўш жой — фарқи йўқ)."""
    from katalog.services import search_text
    from rassenka import browse as B
    if not SHIFR.match(q or ""):
        return None
    key = search_text(re.sub(r"[\s.]+", "-", q.strip()))
    for r in B.visible(user).filter(search__startswith=key)[:5]:
        if search_text(r.shifr) == key:
            return r
    # кўринмайдиган (ёпиқ) расценка: борлигини айтамиз, таркибини эмас
    from django.db.models import Q

    from rassenka.models import Rate
    qs = Rate.objects.filter(Q(n_smeta__gt=0) | Q(from_norm=True), search__startswith=key)
    return next((r for r in qs[:5] if search_text(r.shifr) == key), None)


def rates(user, q, limit=N_RATES):
    from rassenka import browse as B
    res = B.search(user, q, limit=limit)
    return res["items"], res["total"]


def rate_url(shifr) -> str:
    return S.site_url() + reverse("rassenka_rate", args=[shifr])


def rates_url(q) -> str:
    return S.site_url() + reverse("rassenka_public") + "?" + urlencode({"q": q})


def can_see(user, rate) -> bool:
    from rassenka import browse as B
    return user.is_authenticated or B.is_public(rate)


def rate_text(user, rate) -> str:
    """Таркиби — матн (меҳнат, машиналар, материаллар, нормаси 1 бирлик ишга)."""
    from rassenka import browse as B
    head = f"📘 {rate.shifr}\n{rate.name}\nБирлиги: {rate.unit or '—'} · {rate.n_smeta} та сметада"  # i18n: ok — бот
    if not can_see(user, rate):
        return head + "\n\n🔒 Бу расценка таркиби рўйхатдан ўтганларга кўринади. Сайтда «Telegram орқали кириш»ни босинг — 1 дақиқа."  # i18n: ok
    d = B.detail(rate)
    lines = [head]
    for g in d["groups"]:
        lines.append(f"\n{g['label']}:")
        for row in g["rows"]:
            r = row["r"]
            code = f"{r.code} " if r.code else ""
            lines.append(f"• {code}{r.name} — {row['norma'] or '—'} {r.unit}".rstrip())
            alts = row.get("alts") or []
            for alt in alts[:3]:
                lines.append(f"   ёки {alt['r'].name} — {alt['norma'] or '—'} {alt['r'].unit}".rstrip())  # i18n: ok
            if len(alts) > 3:
                lines.append(f"   … яна {len(alts) - 3} та алмашадиган (сайтда)")  # i18n: ok
    if d["n_extras"]:
        lines.append(f"\nҚўшимча материаллар: {d['n_extras']} та (сайтда)")  # i18n: ok
    if not d["groups"]:
        lines.append("\nТаркиби ҳали йиғилмаган.")  # i18n: ok
    return _cut("\n".join(lines))


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT].rsplit("\n", 1)[0] + "\n… (давоми сайтда)"  # i18n: ok


# ===================== нархлар каталоги =====================
def prices(q, limit=N_PRICES):
    """Охирги очиқ нашрдан (ҳамма вилоятлар): ([маҳсулот], жами, нашр)."""
    from jobs.views_katalog import _relevance, public_editions
    from katalog import browse as KB
    from katalog.services import search_text
    eds = public_editions()
    words = [w for w in search_text(q).split() if w][:8]
    if not eds or not words:
        return [], 0, None
    items = sorted(KB.browse(eds[0], q=q, eds=eds)["items"], key=_relevance(words))
    return items[:limit], len(items), eds[0]


def money(v, cur="UZS") -> str:
    if v is None:
        return "—"
    s = f"{v:,.0f}".replace(",", " ")
    return f"{s} сўм" if cur == "UZS" else f"{s} {cur}"  # i18n: ok


def price_line(i) -> str:
    st = i["st"]
    rng = f" ({money(st['low'], i['currency'])} – {money(st['high'], i['currency'])})" if st["n"] > 1 and st["low"] != st["high"] else ""
    name = i["name"] if len(i["name"]) <= 110 else i["name"][:108].rstrip(" ,.;") + "…"
    return (f"{name} — {money(st['mid'], i['currency'])}/{i['unit']}{rng}\n"
            f"   {i['region_label']} · {st['firms']} та завод")  # i18n: ok


def prices_url(q) -> str:
    return S.site_url() + reverse("katalog_public") + "?" + urlencode({"q": q, "region": "all"})


def edition_label(ed) -> str:
    return f"{ed.year} йил {ed.quarter}-чорак" if ed and ed.year and ed.quarter else ""  # i18n: ok


# ===================== жавоблар =====================
def answer_text(user, q):
    """Ботга ёзилган матнга жавоб: (матн, тугмалар)."""
    from . import api
    rate = find_rate(user, q)
    if rate is not None:
        return rate_text(user, rate), api.buttons([("Сайтда очиш · Excel", {"url": rate_url(rate.shifr)})])  # i18n: ok
    rs, rn = rates(user, q)
    ps, pn, ed = prices(q)
    if not rs and not ps:
        return (f"«{q}» бўйича ҳеч нарса топилмади.\nБошқача ёзиб кўринг: «бетон тайёрлаш», «Е0601-001-01», «цемент М400».",  # i18n: ok
                None)
    lines, rows = [f"🔎 «{q}»"], []
    if rs:
        lines.append(f"\n📘 Расценкалар — {rn} та:")  # i18n: ok
        for n, r in enumerate(rs, 1):
            lines.append(f"{n}. {r.shifr} — {r.name[:140]} ({r.unit})")
        rows.append([(f"{n}. {r.shifr}", {"callback_data": f"r:{r.shifr}"}) for n, r in enumerate(rs[:3], 1)])
        if len(rs) > 3:
            rows.append([(f"{n}. {r.shifr}", {"callback_data": f"r:{r.shifr}"}) for n, r in enumerate(rs[3:], 4)])
    if ps:
        lines.append(f"\n🏷 Нархлар каталоги ({edition_label(ed)}) — {pn} та:")  # i18n: ok
        lines += [f"{n}. {price_line(i)}" for n, i in enumerate(ps, 1)]
    if rs:
        lines.append("\nРасценка таркиби — тугмани босинг.")  # i18n: ok
    links = []
    if rn > len(rs):
        links.append(("Ҳамма расценкалар", {"url": rates_url(q)}))  # i18n: ok
    if ps:
        links.append(("Нархлар сайтда", {"url": prices_url(q)}))  # i18n: ok
    if links:
        rows.append(links)
    if not user.is_authenticated:
        lines.append("\nРўйхатдан ўтсангиз — расценкалар тўлиқ кўринади.")  # i18n: ok
    return _cut("\n".join(lines)), (api.buttons(*rows) if rows else None)


def inline_results(user, q) -> list:
    """Inline (``@бот сўз``) натижалари: расценкалар ва нархлар, ҳар бири чатга қўйиладиган хабар."""
    out = []
    rate = find_rate(user, q)
    rs = [rate] if rate is not None else rates(user, q, limit=10)[0]
    for r in rs:
        out.append({"type": "article", "id": f"r{r.pk}", "title": f"📘 {r.shifr} · {r.unit}",
                    "description": r.name[:200],
                    "input_message_content": {"message_text": rate_text(user, r) if can_see(user, r) else
                                              f"📘 {r.shifr}\n{r.name}\nБирлиги: {r.unit}",  # i18n: ok
                                              "link_preview_options": {"is_disabled": True}},
                    "reply_markup": {"inline_keyboard": [[{"text": "Сайтда очиш", "url": rate_url(r.shifr)}]]}})  # i18n: ok
    ps, _n, ed = prices(q, limit=10) if rate is None else ([], 0, None)
    for k, i in enumerate(ps):
        st = i["st"]
        out.append({"type": "article", "id": f"p{i['pk']}-{k}", "title": f"🏷 {i['name'][:90]}",
                    "description": f"{money(st['mid'], i['currency'])}/{i['unit']} · {i['region_label']} · {st['firms']} та завод",  # i18n: ok
                    "input_message_content": {"message_text": f"🏷 {price_line(i)}\nКаталог: {edition_label(ed)}",  # i18n: ok
                                              "link_preview_options": {"is_disabled": True}},
                    "reply_markup": {"inline_keyboard": [[{"text": "Нархлар сайтда", "url": prices_url(i["name"][:60])}]]}})  # i18n: ok
    return out[:20]
