"""Ботда қидирув (2-босқич): ботга ёзилган матн — расценка ва нархлар каталогидан; шифр ёзилса — таркиби.
Inline: исталган чатда ``@бот бетон`` — натижани фойдаланувчи ўзи чатга қўяди (бот гуруҳга ўзи ёзмайди).

Кўриниш: Telegram HTML (қалин сарлавҳа, ``<code>`` — шифр бир босишда нусхаланади, йиғиладиган блок —
алмашадиган материаллар), КАТТА ҲАРФЛИ номлар оддий ёзувга ўтади; «📊 Жадвал» — сайтдаги Excel каби жадвал
Telegram ичида (Mini App).

Кимга нима — сайтдагидек: Telegram ҳисобга боғланган бўлса — кирган фойдаланувчи (ҳамма расценка),
бўлмаса — меҳмон (панелдаги «Сайтда кўриниш» бўйича очиқлари)."""
import re
from html import escape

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
HTML = "HTML"
ICONS = {"I": "👷", "J": "🚜", "K": "🧱"}
VOWELS = set("аеёиоуыэюяіўaeiouy")
UNITS = {"ММ", "СМ", "ДМ", "М", "М2", "М3", "КМ", "КГ", "Г", "Т", "ТН", "ШТ", "Л", "ГА", "КВТ", "ЧАС", "КВ"}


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


# ===================== кўриниш =====================
def nice(s: str) -> str:
    """«УСТРОЙСТВО БЕТОННОЙ ПОДГОТОВКИ» → «Устройство бетонной подготовки». Рақамли сўзлар («В7,5», «М-100»,
    «ПФ-115») ва унлисиз қисқартмалар («ПВХ», «ВВГ») ўзгармайди; бирликлар («ММ», «Т») — кичик. Аралаш ёзилгани — тегилмайди."""
    s = " ".join((s or "").split())
    letters = [c for c in s if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) < 0.7 * len(letters):
        return s
    out, words = [], s.split(" ")
    for k, w in enumerate(words):
        core = re.sub(r"[\W_]", "", w)
        nxt = words[k + 1] if k + 1 < len(words) else ""
        if core.upper() in UNITS and not (len(core) == 1 and nxt[:1].isdigit()):
            out.append(w.lower())
        elif (any(c.isdigit() for c in w) or (2 <= len(core) <= 6 and not any(c.lower() in VOWELS for c in core))
              or (len(core) == 1 and nxt[:1].isdigit())):  # «класс В 15», «ВВГНГ»
            out.append(w)
        else:
            out.append(w.lower())
    t = " ".join(out)
    i = next((k for k, c in enumerate(t) if c.isalpha()), None)
    return t if i is None else t[:i] + t[i].upper() + t[i + 1:]


def unit(u: str) -> str:
    return " ".join((u or "").lower().split())


def e(s) -> str:
    return escape(str(s or ""), quote=False)


def join(lines, more="") -> str:
    """Қаторлар бутун ҳолда (тег ўртасидан кесилмайди) — 4096 белгидан ошмасин."""
    out, n = [], 0
    for ln in lines:
        if n + len(ln) + 1 > MAX_TEXT:
            out.append(more or "<i>… давоми жадвалда</i>")  # i18n: ok — бот
            break
        out.append(ln)
        n += len(ln) + 1
    return "\n".join(out)


def is_https(url: str) -> bool:
    return url.startswith("https://")


def app_btn(text, url):
    """Mini App тугмаси (Telegram ичида очилади) — фақат https манзилда; бўлмаса оддий ҳавола."""
    return (text, {"web_app": {"url": url}} if is_https(url) else {"url": url})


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


def excel_url(shifr) -> str:
    return S.site_url() + reverse("rassenka_excel", args=[shifr])


def rates_url(q) -> str:
    return S.site_url() + reverse("rassenka_public") + "?" + urlencode({"q": q})


def can_see(user, rate) -> bool:
    from rassenka import browse as B
    return user.is_authenticated or B.is_public(rate)


def rate_head(rate) -> list:
    return [f"📘 <code>{e(rate.shifr)}</code>", f"<b>{e(nice(rate.name))}</b>",
            f"<i>Бирлиги: {e(unit(rate.unit) or '—')} · {rate.n_smeta} та сметада</i>"]  # i18n: ok — бот


def _res_line(row) -> str:
    r = row["r"]
    code = f"<code>{e(r.code)}</code> " if r.code else ""
    return f"{code}{e(nice(r.name))} — <b>{e(row['norma'] or '—')}</b> {e(unit(r.unit))}".rstrip()


def rate_text(user, rate) -> str:
    """Таркиби: гуруҳлар (меҳнат, машиналар, материаллар), ҳар ресурс — код, номи, нормаси 1 бирлик ишга."""
    from rassenka import browse as B
    lines = rate_head(rate)
    if not can_see(user, rate):
        lines += ["", "🔒 Таркиби рўйхатдан ўтганларга кўринади. Сайтда «Telegram орқали кириш»ни босинг — 1 дақиқа."]  # i18n: ok
        return "\n".join(lines)
    d = B.detail(rate)
    for g in d["groups"]:
        lines += ["", f"{ICONS.get(g['key'], '•')} <b>{e(g['label'])}</b>"]
        for row in g["rows"]:
            lines.append("• " + _res_line(row))
            alts = row.get("alts") or []
            if alts:
                body = "\n".join(_res_line(a) for a in alts[:8])
                if len(alts) > 8:
                    body += f"\n… яна {len(alts) - 8} та"  # i18n: ok
                lines.append(f"<blockquote expandable>ўрнига ({len(alts)} та):\n{body}</blockquote>")  # i18n: ok
    if d["n_extras"]:
        lines += ["", f"➕ <i>Иш ортидан қўшиладиган материаллар: {d['n_extras']} та — жадвалда</i>"]  # i18n: ok
    if not d["groups"]:
        lines += ["", "<i>Таркиби ҳали йиғилмаган.</i>"]  # i18n: ok
    return join(lines)


def rate_buttons(rate):
    from . import api
    return api.buttons([app_btn("📊 Жадвал", rate_url(rate.shifr)), ("⬇️ Excel", {"url": excel_url(rate.shifr)})])  # i18n: ok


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


def short(name: str, n=110) -> str:
    return name if len(name) <= n else name[:n - 2].rstrip(" ,.;") + "…"


def price_line(i) -> str:
    """Икки қатор: номи; нархи (оралиқ), вилоят, заводлар сони."""
    st, cur = i["st"], i["currency"]
    rng = f" <i>({money(st['low'], cur)} – {money(st['high'], cur)})</i>" if st["n"] > 1 and st["low"] != st["high"] else ""
    return (f"{e(short(i['name']))}\n"
            f"    <b>{money(st['mid'], cur)}</b> / {e(i['unit'])}{rng} · {e(i['region_label'])} · {st['firms']} та завод")  # i18n: ok


def prices_url(q) -> str:
    return S.site_url() + reverse("katalog_public") + "?" + urlencode({"q": q, "region": "all"})


def edition_label(ed) -> str:
    return f"{ed.year} йил {ed.quarter}-чорак" if ed and ed.year and ed.quarter else ""  # i18n: ok


# ===================== жавоблар =====================
def answer_text(user, q):
    """Ботга ёзилган матнга жавоб: (HTML матн, тугмалар)."""
    from . import api
    rate = find_rate(user, q)
    if rate is not None:
        return rate_text(user, rate), rate_buttons(rate)
    rs, rn = rates(user, q)
    ps, pn, ed = prices(q)
    if not rs and not ps:
        return (f"«{e(q)}» бўйича ҳеч нарса топилмади.\n"  # i18n: ok
                "Бошқача ёзиб кўринг: <code>бетон подготовка</code>, <code>Е0601-001-01</code>, <code>цемент</code>.",  # i18n: ok
                None)
    lines, rows = [f"🔎 <b>{e(q)}</b>"], []
    if rs:
        lines += ["", f"📘 <b>Расценкалар</b> · {rn} та"]  # i18n: ok
        for n, r in enumerate(rs, 1):
            lines.append(f"<b>{n}.</b> <code>{e(r.shifr)}</code> · <i>{e(unit(r.unit))}</i>\n    {e(short(nice(r.name), 160))}")
        # тугмада фақат рақам (рўйхатдаги рақам билан бир хил) — тор экранда шифр қирқилиб қолмасин
        rows.append([(f"📘 {n}", {"callback_data": f"r:{r.shifr}"}) for n, r in enumerate(rs, 1)])
    if ps:
        lines += ["", f"🏷 <b>Завод нархлари</b> · {e(edition_label(ed))} · {pn} та"]  # i18n: ok
        lines += [f"<b>{n}.</b> {price_line(i)}" for n, i in enumerate(ps, 1)]
    if rs:
        lines += ["", "<i>Таркиби — пастдаги 📘 рақамни босинг. Шифрни босса — нусхаланади.</i>"]  # i18n: ok
    if not user.is_authenticated:
        lines.append("<i>Рўйхатдан ўтсангиз — расценкалар тўлиқ кўринади.</i>")  # i18n: ok
    links = []
    if rs:
        links.append(app_btn("📊 Расценкалар жадвали", rates_url(q)))  # i18n: ok
    if ps:
        links.append(app_btn("🏷 Нархлар жадвали", prices_url(q)))  # i18n: ok
    rows.append(links)
    return join(lines), api.buttons(*[r for r in rows if r])


# ===================== гуруҳда улашиш (inline) =====================
# Гуруҳда кимдир «цемент нархи қанча?» ёки «бетон тайёрлаш расценкаси?» деб сўраса — жавоб ``@бот сўз`` билан
# юборилади. Хабар — фойдали жавобнинг ўзи: маълумот, манба ва тўлиқ жадвалга тугма. Шиор, «бизнинг сайт» каби
# реклама гаплари йўқ; бот номи Telegram'нинг ўзи кўрсатадиган «via @бот» да, сайт — тугмада.
SHARE_UTM = {"utm_source": "telegram", "utm_medium": "share"}


def tracked(url: str) -> str:
    """Сайтга улашилган хабардан келганлар статистикада кўринсин (utm)."""
    return url + ("&" if "?" in url else "?") + urlencode(SHARE_UTM)


def bot_url(start: str = "") -> str:
    from django.conf import settings
    arg = re.sub(r"[^A-Za-z0-9_-]", "", start)[:64]
    return f"https://t.me/{settings.TELEGRAM_BOT_NAME}" + (f"?start={arg}" if arg else "")


def latin_shifr(shifr: str) -> str:
    return (shifr or "").replace("Е", "E").replace("е", "e")


def _markup(*buttons):
    return {"inline_keyboard": [[{"text": t, "url": u} for t, u in buttons if u and not u.endswith("t.me/")]]}


def cap(q: str) -> str:
    return q[:1].upper() + q[1:]


def _article(id_, title, description, text, markup):
    return {"type": "article", "id": id_[:64], "title": title[:120], "description": description[:200],
            "input_message_content": {"message_text": text, "parse_mode": HTML, "link_preview_options": {"is_disabled": True}},
            "reply_markup": markup}


def share_rate(user, r) -> dict:
    """Битта расценка: таркиби (кўринса) ва манба; тугмалар — тўлиқ жадвал ва ботда очиш."""
    if can_see(user, r):
        text = rate_text(user, r) + f"\n\n<i>{r.n_smeta} та смета бўйича йиғилган норма. Расмий норматив (ШНК) билан солиштиринг.</i>"  # i18n: ok
    else:
        text = "\n".join(rate_head(r))
    markup = _markup(("📊 Тўлиқ жадвал", tracked(rate_url(r.shifr))),  # i18n: ok
                     ("🤖 Ботда очиш", bot_url("r_" + latin_shifr(r.shifr))))  # i18n: ok
    return _article(f"r{r.pk}", f"📘 {r.shifr} · {unit(r.unit)}", nice(r.name), text, markup)


def share_rates(q, rs, rn) -> dict:
    """Расценкалар рўйхати битта хабарда («қайси расценка?» деган саволга)."""
    lines = [f"📘 <b>{e(cap(q))}</b> — расценкалар"]  # i18n: ok
    for n, r in enumerate(rs[:N_RATES], 1):
        lines.append(f"<b>{n}.</b> <code>{e(r.shifr)}</code> · <i>{e(unit(r.unit))}</i>\n    {e(short(nice(r.name), 150))}")
    more = f" · жами {rn} та" if rn > N_RATES else ""  # i18n: ok
    lines += ["", f"<i>Таркиби ва нормалари — жадвалда{more}. Шифрни босса — нусхаланади.</i>"]  # i18n: ok
    markup = _markup(("📊 Расценкалар жадвали", tracked(rates_url(q))), ("🤖 Ботда очиш", bot_url()))  # i18n: ok
    first = rs[0]
    return _article("rl" + str(first.pk), f"📋 «{q}» — {min(len(rs), N_RATES)} та расценка битта хабарда",  # i18n: ok
                    "; ".join(r.shifr for r in rs[:N_RATES]), join(lines), markup)


def _source(ed) -> str:
    label = edition_label(ed)
    return f"<i>Каталог цен РУз{' · ' + e(label) if label else ''} · ҚҚС'сиз, завод нархи</i>"  # i18n: ok


def share_prices(q, ps, pn, ed) -> dict:
    """Нархлар рўйхати битта хабарда («нархи қанча?» деган саволга)."""
    lines = [f"🏷 <b>{e(cap(q))}</b> — завод нархлари"]  # i18n: ok
    lines += [f"<b>{n}.</b> {price_line(i)}" for n, i in enumerate(ps[:N_PRICES], 1)]
    more = f" · жами {pn} та маҳсулот" if pn > N_PRICES else ""  # i18n: ok
    lines += ["", _source(ed)[:-4] + f"{more}</i>"]
    markup = _markup(("🏷 Ҳамма нархлар", tracked(prices_url(q))), ("🤖 Ботда қидириш", bot_url()))  # i18n: ok
    cheapest = min((i["st"]["mid"] for i in ps if i["st"]["mid"] is not None), default=None)
    desc = f"{min(len(ps), N_PRICES)} та маҳсулот" + (f", {money(cheapest)} дан" if cheapest is not None else "")  # i18n: ok
    return _article("pl" + str(ps[0]["pk"]), f"📋 «{q}» — нархлар битта хабарда", desc, join(lines), markup)  # i18n: ok


def share_price(i, ed, k) -> dict:
    st = i["st"]
    text = f"🏷 {price_line(i)}\n\n{_source(ed)}"
    markup = _markup(("🏷 Бошқа заводлар", tracked(prices_url(i["name"][:60]))), ("🤖 Ботда қидириш", bot_url()))  # i18n: ok
    return _article(f"p{i['pk']}-{k}", f"🏷 {short(i['name'], 90)}",
                    f"{money(st['mid'], i['currency'])} / {i['unit']} · {i['region_label']} · {st['firms']} та завод",  # i18n: ok
                    text, markup)


def inline_results(user, q) -> list:
    """Inline (``@бот сўз``): аввал «битта хабарда» рўйхатлар (гуруҳдаги саволга энг қулай жавоб), кейин алоҳидалари.
    Бу хабарларда Mini App тугмаси ишламайди — оддий ҳавола."""
    rate = find_rate(user, q)
    if rate is not None:
        return [share_rate(user, rate)]
    rs, rn = rates(user, q, limit=10)
    ps, pn, ed = prices(q, limit=10)
    out = []
    if ps:
        out.append(share_prices(q, ps, pn, ed))
    if rs:
        out.append(share_rates(q, rs, rn))
    out += [share_rate(user, r) for r in rs[:6]]
    out += [share_price(i, ed, k) for k, i in enumerate(ps[:8])]
    return out[:20]
