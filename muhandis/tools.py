"""Муҳандис AI асбоблари (tools). Қоида: ҳисоб-китоб ва нархлаш — тизим алгоритмларида; AI фақат нима
кераклигини тушуниб, шу ердаги функцияни чақиради ва натижани одамга тушунтиради.

Ҳар асбоб ``Tool``: Claude учун номи, тушунтириши, JSON схемаси ва ``run(ctx, **input) -> (натижа, карточка)``.
Натижа — AI'га (қисқа JSON), карточка — фойдаланувчига (ҳавола, рақамлар).
Янги имконият қўшиш = бу ерга битта ``Tool`` қўшиш.
"""
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from django.urls import reverse

from . import calc

log = logging.getLogger(__name__)


class ToolError(Exception):
    """Фойдаланувчи тушунадиган хато — AI'га ``is_error`` бўлиб қайтади."""


@dataclass
class Ctx:
    user: object
    chat: object
    attachments: List  # шу суҳбатга юкланган, ҳали нархлашга берилмаган файллар (Attachment)


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    run: Callable[..., Tuple[dict, Optional[dict]]]

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.schema}


def _obj(props: dict, required=()) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


def _money(v) -> str:
    try:
        return f"{float(v):,.2f}".replace(",", " ").replace(".", ",")
    except (TypeError, ValueError):
        return "—"


def _comma(s) -> str:
    """Кўрсатиш учун ўнлик вергул: «0.888» → «0,888»."""
    return re.sub(r"(\d)\.(\d)", r"\1,\2", str(s))


def _num(v) -> str:
    """1234567.5 → «1 234 567,5» (кўрсатиш учун; AI'га асл сон боради)."""
    if isinstance(v, (int, float)):
        whole, _, frac = f"{v:,}".partition(".")
        return whole.replace(",", " ") + ("," + frac if frac else "")
    return _comma(v)


# ===================== ҳисоблар (calc.py) =====================
def _calc_tool(c: calc.Calc) -> Tool:
    props = {}
    for p in c.params:
        sch = {"type": "string" if p.kind == "string" else "number",
               "description": p.title + (f" ({p.unit})" if p.unit else "") + ("" if p.required else f"; сукут: {p.default}")}
        if p.choices:
            sch["enum"] = list(p.choices)
        props[p.key] = sch

    def run(ctx, **kw):
        try:
            out = calc.run(c.key, kw)
        except calc.CalcError as e:
            raise ToolError(str(e)) from e
        extra = [f"{k}: {_num(v)}" for k, v in (out.get("qoshimcha") or {}).items()]
        card = {"icon": "calculator", "title": c.title, "big": f"{_num(out['natija'])} {out['birlik']}".strip(),
                "lines": [*extra, *[_comma(x) for x in out["qadamlar"]]], "foot": _comma(out["formula"]),
                "url": reverse("calc"), "link": "Калькуляторда очиш"}
        return out, card

    return Tool(f"hisob_{c.key}", f"{c.title}: {c.hint} Ҳисобни тизим формуласи қилади — рақамни ўзинг ҳисоблама.",
                _obj(props, [p.key for p in c.params if p.required]), run)


# ===================== смета нархлаш =====================
def _price(ctx, fayllar=None):
    """Юкланган файлларни одатдаги «Смета нархлаш» йўлига беради (``jobs.services.create_batch``)."""
    from django.core.files import File
    from jobs.services import UploadError, check_quota, create_batch
    pick = ctx.attachments
    if fayllar:
        want = {str(x) for x in fayllar}
        pick = [a for a in ctx.attachments if str(a.id) in want or a.name in want]
    if not pick:
        raise ToolError("Нархлаш учун файл йўқ: фойдаланувчидан локал смета ва ресурс (нарх) файлини "
                        "📎 тугмаси билан юборишни сўра.")
    handles = []
    try:
        for a in pick:
            fh = open(a.abs, "rb")
            handles.append(fh)
        files = [File(fh, name=a.name) for fh, a in zip(handles, pick)]
        check_quota(ctx.user)
        batch = create_batch(ctx.user, files)
    except UploadError as e:
        raise ToolError(str(e)) from e
    finally:
        for fh in handles:
            fh.close()
    for a in pick:
        a.used = True
        a.save(update_fields=["used"])
    url = reverse("batch", args=[batch.id])
    pairs = len(batch.pairs or [])
    out = {"obyekt": batch.name, "havola": url, "juftliklar_soni": pairs, "fayllar": [a.name for a in pick],
           "keyingi_qadam": ("Объект саҳифасида тизим топган «локал смета ↔ ресурс» жуфтликларини текшириб, "
                             "«Ҳисоблаш»ни босиш керак." if pairs else
                             "Тизим локал смета ва ресурс жуфтлигини ўзи топа олмади — объект саҳифасида листларни белгилаш керак.")}
    card = {"icon": "upload", "title": "Нархлашга қўйилди", "big": batch.name,
            "lines": [f"Файллар: {', '.join(out['fayllar'])}", f"Топилган жуфтликлар: {pairs}", out["keyingi_qadam"]],
            "url": url, "link": "Объектни очиш"}
    return out, card


# ===================== ишлар =====================
def _works(ctx, soni=10):
    from jobs.views import work_items
    n = max(1, min(int(soni or 10), 30))
    items = work_items(ctx.user, limit=n)
    rows = [{"nomi": it["name"], "turi": {"folder": "папка", "object": "объект", "smeta": "смета"}[it["kind"]],
             "holati": str(it["state_label"]), "jami_qqs_bilan": it.get("total") or 0,
             "narxlanmagan_qator": it.get("not_priced") or 0, "havola": it["url"],
             "sana": it["created"].strftime("%d.%m.%Y")} for it in items]
    card = {"icon": "list", "title": "Сўнгги ишлар",
            "table": [[r["nomi"], r["holati"], _money(r["jami_qqs_bilan"])] for r in rows] or [["Ҳали иш йўқ — смета юкланг", "", ""]],
            "links": [[r["nomi"], r["havola"]] for r in rows], "url": reverse("dashboard"), "link": "Иш столи"}
    return {"ishlar": rows, "soni": len(rows)}, card


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _job_info(j) -> dict:
    res = j.result or {}
    st = res.get("stats") or {}
    return {"smeta": j.local_name, "list": j.local_sheet, "holati": j.status, "havola": reverse("job", args=[j.id]),
            "jami_qqs_bilan": (res.get("totals") or {}).get("s_nds"),
            "aniq_topildi": st.get("EXACT", 0), "narxlanmagan": st.get("NOT_PRICED", 0),
            "qolda_narxlangan": st.get("MANUAL", 0), "bazadan": st.get("BASE", 0),
            "ogohlantirishlar": len(res.get("checks") or []), "muammolar": len(res.get("problems") or [])}


def _result(ctx, havola):
    """Смета / объект / папка натижаси — ҳавола ёки ID бўйича (фақат ўз иши)."""
    from jobs.models import Batch, Job, Project
    m = _UUID.search(str(havola or ""))
    if not m:
        raise ToolError("Смета ёки объект ҳаволасини (ёки ID) бер — «ishlarim» асбоби рўйхатни беради.")
    pk = uuid.UUID(m.group(0))
    jobs, title, url = [], "", ""
    j = Job.objects.filter(owner=ctx.user, pk=pk).first()
    if j:
        jobs, title, url = [j], j.local_name, reverse("job", args=[j.id])
    else:
        b = Batch.objects.filter(owner=ctx.user, pk=pk).first()
        if b:
            jobs, title, url = list(b.jobs.all()), b.name, reverse("batch", args=[b.id])
        else:
            p = Project.objects.filter(owner=ctx.user, pk=pk).first()
            if not p:
                raise ToolError("Бундай иш топилмади (ёки у бошқа фойдаланувчиники).")
            jobs, title, url = list(Job.objects.filter(batch__project=p)), p.name, reverse("project", args=[p.id])
    info = [_job_info(x) for x in jobs]
    total = sum(float(x["jami_qqs_bilan"] or 0) for x in info)
    out = {"nomi": title, "havola": url, "smetalar": info, "jami_qqs_bilan": total,
           "narxlanmagan_jami": sum(x["narxlanmagan"] for x in info)}
    card = {"icon": "sheet", "title": title, "big": _money(total) + " сўм",
            "table": [[x["smeta"], f"✓ {x['aniq_topildi']}", f"✗ {x['narxlanmagan']}", _money(x["jami_qqs_bilan"])] for x in info],
            "url": url, "link": "Очиш"}
    return out, card


# ===================== нарх базаси =====================
def _prices(ctx, soz, viloyat=""):
    from narxbaza import services as nb
    from narxbaza.models import Item
    if not nb.enabled():
        raise ToolError("Нарх базаси ҳозир ўчирилган (админ панелида ёқилмаган).")
    words = [w for w in re.split(r"\s+", str(soz or "").strip()) if len(w) >= 2][:5]
    if not words:
        raise ToolError("Қидириш учун ресурс номини ёз (масалан «цемент М400»).")
    qs = nb.live_items()
    for w in words:
        qs = qs.filter(name__icontains=w)
    items = list(qs.order_by("name")[:12])
    stats = nb.best_stat([i.pk for i in items], region=viloyat or "")
    rows = []
    for i in items:
        s = stats.get(i.pk)
        rows.append({"nomi": i.name, "birlik": i.unit, "past": float(s.low) if s else None,
                     "orta": float(s.mid) if s and s.mid is not None else None, "yuqori": float(s.high) if s else None,
                     "viloyat": s.region if s else "", "yil": s.year if s else None, "narxlar_soni": s.n if s else 0})
    card = {"icon": "database", "title": f"Нарх базаси: «{soz}»",
            "table": [[r["nomi"], r["birlik"], _money(r["past"]), _money(r["orta"]), _money(r["yuqori"])] for r in rows]
            or [["Топилмади", "", "", "", ""]]}
    return {"topildi": len(rows), "resurslar": rows,
            "izoh": "Нархлар — тизим базасидаги ҳақиқий сметалардан йиғилган паст/ўрта/юқори қийматлар."}, card


# ===================== техназор =====================
def _objects(ctx):
    from jobs.views import _tn_recent
    rows = [{"nomi": getattr(r["o"], "name", "") or str(r["o"]), "dalolatnomalar": r["acts"], "yopilgan": r["closed"],
             "havola": r["url"]} for r in _tn_recent(ctx.user, limit=15)]
    card = {"icon": "building", "title": "Офёрта ва далолатномалар",
            "table": [[r["nomi"], f"{r['dalolatnomalar']} та", f"ёпилган {r['yopilgan']}"] for r in rows] or [["Объект йўқ", "", ""]],
            "url": reverse("texnazor:index"), "link": "Бўлимни очиш"}
    return {"obyektlar": rows}, card


def _nav(ctx, bolim):
    pages = {"narxlash": ("index", "Смета нархлаш"), "ish_stoli": ("dashboard", "Иш столи"),
             "texnazor": ("texnazor:index", "Офёрта ва далолатнома"), "kalkulyator": ("calc", "Калькулятор"),
             "yoriqnoma": ("help", "Йўриқнома"), "sozlamalar": ("user_settings", "Созламалар")}
    name, title = pages[bolim]
    url = reverse(name)
    return {"havola": url, "nomi": title}, {"icon": "arrow-right", "title": title, "url": url, "link": "Ўтиш"}


TOOLS: Dict[str, Tool] = {t.name: t for t in [
    Tool("smeta_narxlash",
         "Фойдаланувчи юборган Excel файлларни (локал смета + ресурс/нарх файли, ёки бир нечта) тизимнинг нархлаш "
         "алгоритмига беради: объект яратилади, листлар ва жуфтликлар аниқланади. Фойдаланувчи «нархла», «нарх қўй», "
         "«ҳисобла» деса ва файл юборган бўлса — шуни чақир. Нархни ўзинг ҳеч қачон қўйма.",
         _obj({"fayllar": {"type": "array", "items": {"type": "string"},
                           "description": "Файл ID лари ёки номлари; бўш — шу суҳбатда ҳали нархланмаган ҳамма файллар"}}),
         _price),
    Tool("ishlarim", "Фойдаланувчининг сўнгги ишлари (папка, объект, смета): ҳолати, ҚҚС билан жами, нархланмаган қаторлар, ҳаволаси.",
         _obj({"soni": {"type": "integer", "description": "Нечта (1–30), сукут 10"}}), _works),
    Tool("smeta_natijasi", "Битта смета, объект ёки папканинг натижаси: нечта ресурс топилди, нечтаси нархланмаган, жами сумма. "
         "Ҳавола ёки ID керак (ishlarim беради).",
         _obj({"havola": {"type": "string", "description": "Иш ҳаволаси ёки UUID"}}, ["havola"]), _result),
    Tool("narx_qidirish", "Тизимнинг нарх базасидан ресурс нархини қидиради (паст / ўрта / юқори, вилоят ва йил бўйича).",
         _obj({"soz": {"type": "string", "description": "Ресурс номи ёки унинг сўзлари"},
               "viloyat": {"type": "string", "description": "Вилоят коди (ихтиёрий)"}}, ["soz"]), _prices),
    Tool("texnazor_obyektlar", "Техник назорат: фойдаланувчининг офёрта объектлари ва далолатномалари сони.", _obj({}), _objects),
    Tool("bolimga_otish", "Фойдаланувчига тизимнинг керакли бўлимига ҳавола беради (у ўзи бажарадиган иш учун).",
         _obj({"bolim": {"type": "string", "enum": ["narxlash", "ish_stoli", "texnazor", "kalkulyator", "yoriqnoma", "sozlamalar"]}},
              ["bolim"]), _nav),
    *[_calc_tool(c) for c in calc.CALCS.values()],
]}


def specs() -> list:
    """Claude учун асбоблар рўйхати — доим бир хил тартибда (кеш бузилмасин)."""
    return [t.spec() for t in TOOLS.values()]


def call(ctx: Ctx, name: str, args: dict) -> Tuple[dict, Optional[dict], bool]:
    """(натижа, карточка, хатоми). Кутилмаган хато ҳам AI'га хато бўлиб қайтади — суҳбат узилмайди."""
    t = TOOLS.get(name)
    if not t:
        return {"xato": f"«{name}» деган асбоб йўқ"}, None, True
    try:
        out, card = t.run(ctx, **(args or {}))
        return out, card, False
    except ToolError as e:
        return {"xato": str(e)}, None, True
    except TypeError as e:
        return {"xato": f"Нотўғри параметрлар: {e}"}, None, True
    except Exception:  # noqa: BLE001
        log.exception("muhandis: %s асбоби хатоси", name)
        return {"xato": "Тизим хатоси — бу амални ҳозир бажариб бўлмади."}, None, True
