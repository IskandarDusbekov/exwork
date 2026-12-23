"""Муҳандис AI: фойдаланувчининг ўз иши билан ишлайдиган кўникмалар — AI'сиз, тизим алгоритмлари бажаради.

* ``narxlash`` — суҳбатга бириктирилган Excel файллар одатдаги «Смета нархлаш» йўлига берилади
  (``jobs.services.create_batch``): объект яратилади, листлар ва жуфтликлар аниқланади;
* ``ishlar`` — сўнгги ишлар ва ҳолати («ишларим», «сметаларим ҳолати»);
* ``natija`` — битта смета / объект / папка натижаси (ҳавола ёки ID бўйича);
* ``oxirgi`` — охирги нархланган смета: ҚҚС, топилмаган қаторлар, иш ҳақи / машина / материал / кабель / ускуна;
* ``yoriqnoma`` — «сметани нархлаб бер» (файлсиз): файлни қандай юбориш;
* ``texnazor`` — офёрта объектлари: шартнома, бажарилган, қолдиқ.

Фақат кирган фойдаланувчига; жавоб — ``Ilova`` (``jobs/_ai_ilova.html`` кўрсатади). Саволлар ``router.norm`` дан
кейин текширилади: лотин → кирилл, «ў/қ/ғ/ҳ/ё» → «у/к/г/х/е» («smetamdan» = «сметамдан»)."""
import re
import uuid
from dataclasses import dataclass, field
from typing import List, Optional

from django.urls import reverse

from .router import norm

# «ишларим», «сметаларим», «менинг ишларим ҳолати», «мои сметы» — ўз иши ҳақида савол (нарх ёки расценка эмас)
_ISHLAR = re.compile(r"\bишлар(им|имни|имиз)\b|\bсметалар(им|имни)\b|\bменинг (иш|объект|папка)|"
                     r"\b(мои|моих) (смет|работ|объект)|\bобъектлар(им|имни)\b|\bпапкалар(им|имни)\b|"
                     r"\bохирги иш|\bсунгги иш|\bнархланмаган\b")
# битта (охирги) смета ҳақида: «сметамдан ндс қанча», «охирги нархлаган сметам», «последняя смета»
_OXIRGI = re.compile(r"\bсмета(м|мдан|мни|мнинг|ми|мда|мга)\b|\bменинг сметам|\b(охирги|сунгги|энг охирги) (нархла\w*|смета\w*)|"
                     r"\bпоследн\w* смет\w*|\bмоя смета")
# «сметани нархлаб бер», «нархлай оласанми» — файлсиз: нима юбориш кераклиги. «қандай» / «как» — тушунтириш (эски йўл)
_NARXLAB = re.compile(r"\bнархлаб бер|\bнархлай ол|\bнархлаб бераол|\bсмета(ни|мни|ларни|ларимни) нархла|"
                      r"\b(посчита|просчита|расцени)\w* смет")
_HOW = re.compile(r"\bкандай\b|\bкак\b|\bнима учун\b|\bнега\b|\bпочему\b")
_TEXNAZOR = re.compile(r"\bдалолатнома(лар)?(им|имни|имдан)\b|\bоферта(лар)?(им|имни|имдан)\b|"
                       r"\bтехназор\b|\bтехник назорат(им)?\b|\bколдик(им|ни)?\b|\bшартнома(м|мдан|мни)\b")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
ALLOWED = (".xls", ".xlsx", ".xlsm")


@dataclass
class Ilova:
    kind: str  # narxlash | ishlar | natija | texnazor
    title: str = ""
    lead: str = ""
    big: str = ""
    lines: List[str] = field(default_factory=list)
    table: List[list] = field(default_factory=list)  # [[ном, ҳавола|"", ...устунлар]]
    head: List[str] = field(default_factory=list)
    kv: List[list] = field(default_factory=list)  # [[номи, қиймат, ажратилсинми]] — сводка қаторлари
    url: str = ""
    link: str = ""
    error: str = ""
    sug: List[str] = field(default_factory=list)
    plan: dict = field(default_factory=dict)  # нархлаш режаси (``plan``): чатнинг ўзида бошлаш учун

    def log(self) -> dict:
        return {"source": "ilova", "kind": self.kind, "title": self.title, "rows": len(self.table), "error": self.error}


def detect(q: str, files=None) -> str:
    """Кўникма тури ёки бўш. Файл бириктирилган бўлса — доим нархлаш."""
    if files:
        return "narxlash"
    if _UUID.search(q or ""):
        return "natija"
    t = norm(q)
    if _TEXNAZOR.search(t):
        return "texnazor"
    if _OXIRGI.search(t):
        return "oxirgi"
    if _NARXLAB.search(t) and not _HOW.search(t):
        return "yoriqnoma"
    if _ISHLAR.search(t):
        return "ishlar"
    return ""


def money(v) -> str:
    try:
        return f"{float(v):,.2f}".replace(",", " ").replace(".", ",")
    except (TypeError, ValueError):
        return "—"


# ===================== кўникмалар =====================
def narxlash(user, files, queue=True) -> Ilova:
    """``queue`` — LibreOffice навбатини шу ерда 180 с билан чеклаш (сўров ичида); фонда (``ai.yuklash``) — чақирувчи ўзи."""
    from jobs.services import UploadError, check_quota, create_batch
    bad = [f.name for f in files if not f.name.lower().endswith(ALLOWED)]
    if bad:
        return Ilova("narxlash", error=f"Фақат Excel (.xls, .xlsx, .xlsm) файллар нархланади: {', '.join(bad)}")
    from jobs import lo_queue
    try:
        check_quota(user)
        # .xls → .xlsx (LibreOffice) навбати: «Смета нархлаш» саҳифасидагидек кўпи билан 180 с — сўров узилиб қолмасин
        # (сукут 900 с сервер чегарасидан узун: файл «қабул қилинмади» бўлиб кўринарди)
        if queue:
            with lo_queue.notify(None, max_wait=180):
                batch = create_batch(user, list(files))
        else:
            batch = create_batch(user, list(files))
    except UploadError as e:
        return Ilova("narxlash", error=str(e))
    pl = plan(user, batch)
    n = len(pl["pairs"])
    if pl["ask"] == "base":
        lead = (f"Файлларни ўқидим: {n} та локал смета топилди, лекин ресурс (RES) нархлари файли ёки листи топилмади. "
                "Нарх базасидан нархлаймизми? Вилоят ва йилни текширинг.")
    elif pl["ask"] == "src":
        lead = (f"Файлларни ўқидим: {n} та локал смета ва ресурс нархлари топилди. Нарх қаердан олинсин — танланг ва "
                "«Ҳисоблашни бошлаш»ни босинг, жараённи шу ерда кўрсатаман.")
    elif pl["ready"]:
        lead = f"Файлларни ўқидим: {n} та локал смета ва ресурс нархлари топилди. «Ҳисоблашни бошлаш»ни босинг."
    elif pl["pairs"]:
        lead = ("Локал смета топилди, лекин ресурс (RES) нархлари йўқ ва нарх базаси ўчиқ: RES файлини ҳам бириктиринг "
                "(ёки битта файлда локал ва ресурс листлари бўлсин).")
    else:
        lead = ("Файлларда нархланадиган локал смета топилмади (аллақачон нархланган, сводка ёки бўш лист бўлиши мумкин). "
                "Объект саҳифасида листларни ўзингиз белгилашингиз мумкин.")
    return Ilova("narxlash", title=batch.name, lead=lead, lines=[f"Файллар: {', '.join(f.name for f in files)}"],
                 url=reverse("batch", args=[batch.id]), link="Объект саҳифаси", plan=pl)


# ===================== чатнинг ўзида нархлаш: режа → бошлаш → натижа =====================
def _sheet_ref(batch, key) -> dict:
    s = batch.sheet(key)
    return {"file": batch.files[s["file"]]["name"], "sheet": s["sheet"], "fi": s["file"]}


def plan(user, batch) -> dict:
    """Нархлашдан олдин: қайси локал (файл · лист) қайси ресурс (файл · лист) билан, ва алгоритм саволи:
    ``ask`` = ``"src"`` — RES ҳам, нарх базаси ҳам бор: «қаердан?»; ``"base"`` — RES топилмади, база ёқиқ:
    «нарх базасидан нархлаймизми?» (вилоят, йил, нарх даражаси шу ерда танланади); ``""`` — савол йўқ.
    ``ready`` — бошласа бўладими."""
    from django.utils import timezone
    from jobs.services import base_period_of, pair_ready, price_source_of, unpriced_res
    from resbase.regions import REGIONS
    from resbase.services import base_on, new_base_on, period_complete, period_label
    resources = [s for s in batch.sheets if s.get("role") == "resource" and not s.get("duplicate_of")]
    empty = unpriced_res(batch)
    pairs = []
    for p in batch.pairs or []:
        loc = _sheet_ref(batch, p["local"])
        res = _sheet_ref(batch, p["res"]) if p.get("res") else None
        pairs.append({"label": p.get("label", ""), "local": loc, "res": res, "same": bool(res) and res["fi"] == loc["fi"],
                      "warn": "RES листида нарх йўқ" if p.get("res") in empty else "", "has_res": bool(res),
                      "ready": pair_ready(p) and bool(res)})
    on = base_on()
    period = base_period_of(user) or {}
    has_res = any(x["has_res"] for x in pairs) and bool(resources)
    ask = "" if not pairs or not on else ("src" if has_res else "base")
    source = price_source_of(user)
    if not has_res:
        source = "base"
    elif not on:
        source = "res"
    out = {"batch": str(batch.id), "pairs": pairs, "source": source, "ask": ask, "base_on": on,
           "period": period, "period_label": period_label(period) if period_complete(period) else "",
           "ready": bool(pairs) and (has_res or on), "no_res": sum(1 for x in pairs if not x["has_res"])}
    if on:
        y = timezone.now().year
        out.update(regions=REGIONS, years=list(range(y + 1, 2017, -1)))
        if new_base_on():
            from narxbaza.models import LEVELS
            out["levels"] = LEVELS
            out["level"] = period.get("level") or "mid"
    return out


def start(user, batch, source: str, data=None) -> str:
    """Нархлашни фонда бошлайди (``jobs.pricing``, «Объект» саҳифасидаги «Ҳисоблаш» билан бир хил). Хато матни ёки «».
    ``data`` — чатда танланган вилоят / йил / нарх даражаси (нарх базасидан нархланса — шу эслаб қолинади)."""
    from jobs import pricing
    from jobs.services import (BASE_RES, base_period_of, batch_auto, pair_ready, remember_base_period,
                               remember_price_source, sync_source)
    from jobs.views import manual_left
    from resbase.services import parse_period, period_complete
    if source == "base" and data is not None and data.get("region"):
        period = parse_period(data)
        if not period_complete(period):
            return "Нарх базаси учун вилоят ва йилни танланг."
        remember_base_period(user, {**(base_period_of(user) or {}), **period})
    if source == "base" and not period_complete(base_period_of(user)):
        return "Нарх базаси учун вилоят ва йилни танланг."
    if source in ("res", "base"):
        remember_price_source(user, source)
        if sync_source(batch):
            batch.save(update_fields=["pairs"])
    if not batch_auto(batch) and manual_left(batch):
        return "«Қўлда» усули ёқилган: объект саҳифасида листлар турини белгиланг, кейин шу ерда бошлаймиз."
    if not any(pair_ready(p) for p in batch.pairs or []):
        return "Нархлаш учун тайёр жуфтлик йўқ: ресурс (RES) файлини бириктиринг ёки нарх базасини танланг."
    decisions = {n: {"include": bool(p.get("include")), "res": p.get("res") or (BASE_RES if p.get("base") else ""),
                     "label": p.get("label", "")} for n, p in enumerate(batch.pairs)}
    if pricing.queue(batch, decisions):
        pricing.start(batch.id)
    batch.refresh_from_db()
    return batch.price_error or ""


UNPRICED_LABELS = {"NOT_FOUND": "топилмади", "FUZZY": "ўхшаш — текширинг", "AMBIGUOUS": "шубҳали",
                   "UNIT_MISMATCH": "бирлиги бошқа", "NO_PRICE": "нархсиз ресурс"}
SHOW_ROWS = 6   # аввал шунча кўринади; қолгани «Яна N та» билан шу ернинг ўзида очилади
MAX_ROWS = 40   # чатда кўпи билан; ундан кўпи — сметанинг ўзида


def _unpriced(job) -> list:
    """Нархланмаган ресурслар (бўлим номлари ва тозалангани эмас) — энг яқин таклифи билан."""
    from jobs.views import _has_unit
    out = []
    for r in (job.result or {}).get("rows", []):
        if r.get("status") not in UNPRICED_LABELS or r.get("cleared") or not _has_unit(r) or str(r["row"]) in (job.prices or {}):
            continue
        near = r.get("near") or {}
        sug = None
        if near.get("name"):
            sug = {"name": near["name"], "unit": near.get("unit") or "", "price": money(near.get("price")),
                   "score": round(float(near.get("score") or 0) * 100), "same_unit": bool(near.get("same_unit"))}
        qty = r.get("qty")
        if isinstance(qty, (int, float)):
            qty = f"{qty:,.3f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")
        out.append({"row": r["row"], "name": r.get("name") or "", "unit": r.get("unit") or "", "qty": qty,
                    "status": UNPRICED_LABELS[r["status"]], "sug": sug,
                    "can": r.get("suggested_price") is not None, "marked": bool(r.get("marked"))})
    return out


PREVIEW_ROWS = 25
_OK = {"EXACT", "BASE", "MANUAL"}
_ZERO = {"WORK_HEADER", "MACHINIST", "ZERO_RULE", "CLEARED"}


def _preview(job) -> list:
    """Нархланган жадвалнинг бошидан ресурс қаторлари — чатда «жадвал тўлиб бориши» учун (ҳақиқий нархлар)."""
    from jobs.views import _has_unit
    out = []
    for r in (job.result or {}).get("rows", []):
        if not r.get("name") or not _has_unit(r):
            continue
        st = r.get("status") or ""
        if st in _ZERO:  # иш сарлавҳаси, машинист — нархи доим 0: жадвални оғирлаштирмасин
            continue
        g = r.get("g")
        price = money(g) if isinstance(g, (int, float)) and not isinstance(g, bool) else ""
        cls = "ok" if st in _OK or (price and st not in UNPRICED_LABELS and st not in _ZERO) else "zero" if st in _ZERO else "nf"
        qty = r.get("qty")
        if isinstance(qty, (int, float)):
            qty = f"{qty:,.3f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")
        out.append({"name": r["name"], "unit": r.get("unit") or "", "qty": qty if qty is not None else "",
                    "price": price if cls != "nf" else "топилмади", "cls": cls})
        if len(out) >= PREVIEW_ROWS:
            break
    return out


def _text_rows(job) -> list:
    """Ёзувли қаторлар: бирлиги йўқ (бўлим номи, изоҳ, сарлавҳа), лекин «ТОПИЛМАДИ» деб қизил турибди — ресурс эмас.
    Бир босишда «қизилни олиб ташлаш» (``job_not_found``, action=clear): G ва H бўшайди, суммага таъсир қилмайди."""
    from jobs.views import _has_unit
    return [{"row": r["row"], "name": r.get("name") or ""} for r in (job.result or {}).get("rows", [])
            if r.get("status") in UNPRICED_LABELS and not r.get("cleared") and not r.get("marked")
            and r.get("name") and not _has_unit(r)]


def result(user, batch) -> dict:
    """Нархлаш натижаси чат учун: ҳар смета — сумма, сводка, топилмаганлар ва таклифлар (ҳисоб — тизимники)."""
    from core.svodka import DEFAULT_PERCENTS
    from jobs.models import Job
    out = []
    for j in batch.jobs.order_by("batch_order"):
        if j.status != Job.Status.DONE:
            out.append({"job": j, "error": j.error or "Нархлаб бўлмади", "url": reverse("job", args=[j.id])})
            continue
        res = j.result or {}
        st, totals = res.get("stats") or {}, res.get("totals") or {}
        rows = _unpriced(j)
        sug = [r for r in rows if r["sug"] and r["can"]]
        text = _text_rows(j)
        rate = float((j.percents or {}).get("s_nds", DEFAULT_PERCENTS["s_nds"]))
        url = reverse("job", args=[j.id])
        out.append({"job": j, "url": url, "nf_page": url + "#t-1", "download": reverse("job_download", args=[j.id]),
                    "prices_url": reverse("job_prices", args=[j.id]), "clear_url": reverse("job_not_found", args=[j.id]),
                    "total": money(totals.get("s_nds")),
                    "nds": money(float(totals.get("s_nds") or 0) - float(totals.get("bez_nds") or 0)),
                    "exact": st.get("EXACT", 0), "base": st.get("BASE", 0), "manual": st.get("MANUAL", 0),
                    # учта тугма — учта аниқ иш: топилмаганлар / таклифи борлар (бир босишда қабул) / ёзувли қаторлар (қизилни олиш)
                    "left": len(rows), "rows": rows[:MAX_ROWS], "more": max(len(rows) - MAX_ROWS, 0),
                    "sug": sug[:MAX_ROWS], "acceptable": [r["row"] for r in sug],
                    "text": text[:MAX_ROWS], "text_rows": [r["row"] for r in text], "kv": _job_kv(totals, rate),
                    "preview": _preview(j), "rows_total": sum(1 for r in res.get("rows", []) if r.get("unit"))})
    pending = any(getattr(x["job"], "recalc_pending", False) for x in out)  # қабул қилинган нарх — қайта ҳисоб фонда
    # нарх базасидан деярли ҳеч нарса топилмади, RES файли эса бор — шу ернинг ўзида RES билан қайта нархлашни таклиф қиламиз
    done = [x for x in out if "error" not in x]
    has_res = any(s.get("role") == "resource" for s in batch.sheets or [])
    rerun = bool(done) and has_res and all(not x["job"].res_path for x in done) and sum(x["exact"] for x in done) == 0
    return {"batch": batch, "jobs": out, "left": sum(x.get("left", 0) for x in out), "pending": pending, "rerun": rerun}


def ishlar(user, n=10) -> Ilova:
    from jobs.views import work_items
    items = work_items(user, limit=n)
    kinds = {"folder": "папка", "object": "объект", "smeta": "смета"}
    rows = [[it["name"], it["url"], kinds[it["kind"]], str(it["state_label"]), money(it.get("total") or 0)] for it in items]
    if not rows:
        return Ilova("ishlar", title="Сўнгги ишлар", lead="Ҳали ишингиз йўқ. Смета файлини шу ерга бириктиринг — нархлашга қўяман.",
                     url=reverse("index"), link="Смета юклаш")
    warn = sum(1 for it in items if it["state"] in ("warn", "review", "awaiting", "stopped", "failed"))
    lead = f"Сўнгги {len(rows)} та иш." + (f" {warn} тасида эътибор керак." if warn else " Ҳаммаси тайёр.")
    return Ilova("ishlar", title="Сўнгги ишлар", lead=lead, table=rows, head=["Номи", "Тури", "Ҳолати", "ҚҚС билан"],
                 url=reverse("dashboard"), link="Иш столи")


def _job_row(j) -> list:
    res = j.result or {}
    st = res.get("stats") or {}
    return [j.local_name, reverse("job", args=[j.id]), str(st.get("EXACT", 0)), str(st.get("NOT_PRICED", 0)),
            money((res.get("totals") or {}).get("s_nds"))]


def natija(user, q) -> Ilova:
    from jobs.models import Batch, Job, Project
    m = _UUID.search(q or "")
    if not m:
        return Ilova("natija", error="Смета ёки объект ҳаволасини юборинг.")
    pk = uuid.UUID(m.group(0))
    j = Job.objects.filter(owner=user, pk=pk).first()
    if j:
        jobs, title, url = [j], j.local_name, reverse("job", args=[j.id])
    else:
        b = Batch.objects.filter(owner=user, pk=pk).first()
        p = None if b else Project.objects.filter(owner=user, pk=pk).first()
        if b:
            jobs, title, url = list(b.jobs.all()), b.name, reverse("batch", args=[b.id])
        elif p:
            jobs, title, url = list(Job.objects.filter(batch__project=p)), p.name, reverse("project", args=[p.id])
        else:
            return Ilova("natija", error="Бундай иш топилмади (ёки у бошқа фойдаланувчиники).")
    if len(jobs) == 1 and jobs[0].status == Job.Status.DONE:
        return _one_job(jobs[0], "natija")
    rows = [_job_row(x) for x in jobs]
    total = sum(float((x.result or {}).get("totals", {}).get("s_nds") or 0) for x in jobs)
    left = sum(int(r[3]) for r in rows)
    lead = f"{len(rows)} та смета." + (f" {left} та қатор нархланмаган — қўлда нарх ёзинг." if left else " Ҳамма қаторлар нархланган.")
    return Ilova("natija", title=title, lead=lead, big=f"{money(total)} сўм", table=rows,
                 head=["Смета", "Аниқ топилди", "Нархланмаган", "ҚҚС билан"], url=url, link="Очиш")


# сводка қаторлари (core.svodka.SVODKA_ROWS) — одам тилида; транспорт бир қаторга йиғилади
_KV = [("zarplata", "Иш ҳақи (ишчилар)"), ("mashina", "Машина ва механизмлар"), ("materialy", "Материаллар"),
       ("kabel", "Кабель маҳсулотлари"), ("oborudovanie", "Ускуналар"), ("transport", "Транспорт хизматлари"),
       ("pryamye", "Тўғри харажатлар жами"), ("prochie", "Пудратчининг бошқа харажатлари"), ("strahovanie", "Суғурта")]


def _job_kv(totals: dict, nds_rate: float) -> list:
    """Сводка: [[номи, сумма, ажратилсинми]]. Ҳисоб тизимники (``result.totals``) — бу ер фақат йиғади ва айиради."""
    t = {k: float(v or 0) for k, v in (totals or {}).items() if isinstance(v, (int, float))}
    t["transport"] = t.get("transport_mat", 0) + t.get("transport_kabel", 0) + t.get("transport_obor", 0)
    rows = [[label, money(t[k]), k == "pryamye"] for k, label in _KV if t.get(k)]
    if "bez_nds" in t:
        rows.append(["ҚҚСсиз жами", money(t["bez_nds"]), True])
    if "s_nds" in t and "bez_nds" in t:
        rows.append([f"ҚҚС ({round(nds_rate * 100, 2):g}%)", money(t["s_nds"] - t["bez_nds"]), False])
        rows.append(["ҚҚС билан жами", money(t["s_nds"]), True])
    return rows


def _one_job(j, kind) -> Ilova:
    from core.svodka import DEFAULT_PERCENTS
    res = j.result or {}
    st = res.get("stats") or {}
    totals = res.get("totals") or {}
    rate = float((j.percents or {}).get("s_nds", DEFAULT_PERCENTS["s_nds"]))
    left = int(st.get("NOT_PRICED", 0) or 0)
    nds = float(totals.get("s_nds") or 0) - float(totals.get("bez_nds") or 0)
    lead = (f"«{j.local_name}» ({j.created:%d.%m.%Y}): ҚҚС — {money(nds)} сўм, "
            + (f"{left} та қатор топилмаган (нархланмаган) — уларга қўлда нарх ёзинг." if left else "ҳамма қаторлар нархланган."))
    lines = [f"Аниқ топилди: {st.get('EXACT', 0)} та", f"Нархланмаган: {left} та"]
    if st.get("MANUAL"):
        lines.append(f"Қўлда нархланган: {st['MANUAL']} та")
    if st.get("BASE"):
        lines.append(f"Ресурс базасидан: {st['BASE']} та")
    return Ilova(kind, title=j.local_name, lead=lead, big=f"{money(totals.get('s_nds'))} сўм (ҚҚС билан)", lines=lines,
                 kv=_job_kv(totals, rate), url=reverse("job", args=[j.id]), link="Сметани очиш",
                 sug=["ишларим ҳолати"] + (["нархланмаган қаторларни қандай тўлдираман"] if left else []))


def oxirgi(user) -> Ilova:
    from jobs.models import Job
    j = Job.objects.filter(owner=user, status=Job.Status.DONE).order_by("-created").first()
    if not j:
        return Ilova("oxirgi", title="Охирги смета", lead="Ҳали нархланган сметангиз йўқ. Смета файлини 📎 билан бириктиринг — "
                     "нархлашга қўяман.", url=reverse("index"), link="Смета юклаш")
    return _one_job(j, "oxirgi")


def yoriqnoma(user) -> Ilova:
    return Ilova("yoriqnoma", title="Сметани нархлаш", lead="Ҳа, нархлаб бераман. Пастдаги 📎 тугмаси билан файлларни бириктиринг "
                 "(ёки суриб ташланг) ва юборинг — тизим ўзи нархлайди.",
                 lines=["Локал смета файли (.xls, .xlsx) ва ресурс нархлари файли (RES) — иккаласини бирга",
                        "Ёки битта файл: ичида локал смета ва ресурс листлари бўлса",
                        "Бутун объект папкаси (ZIP/RAR) — «Смета нархлаш» саҳифасидан",
                        "Нарх фақат номи аниқ ва бирлиги бир хил бўлганда ёзилади; топилмаганини алоҳида кўрсатаман"],
                 url=reverse("index"), link="Смета нархлаш саҳифаси")


def texnazor(user) -> Ilova:
    from texnazor.services import object_cards
    cards = object_cards(user)
    rows = [[getattr(c["o"], "name", "") or str(c["o"]), reverse("texnazor:object", args=[c["o"].pk]), money(c["contract"]),
             money(c["done"]), money(c["left"]), f"{c['pct']:.1f}%".replace(".", ",")] for c in cards[:15]]
    contract = sum(c["contract"] for c in cards)
    done = sum(c["done"] for c in cards)
    lead = (f"{len(cards)} та объект: шартнома {money(contract)}, бажарилган {money(done)}, қолдиқ {money(contract - done)} сўм."
            if cards else "Ҳали офёрта объекти йўқ. «Офёрта ва далолатнома» бўлимида шартнома офёртасини юкланг.")
    return Ilova("texnazor", title="Офёрта ва далолатномалар", lead=lead, table=rows,
                 head=["Объект", "Шартнома", "Бажарилган", "Қолдиқ", "%"], url=reverse("texnazor:index"), link="Бўлимни очиш")


def answer(user, kind: str, q: str, files=None) -> Optional[Ilova]:
    if kind == "narxlash":
        return narxlash(user, files or [])
    if kind == "ishlar":
        return ishlar(user)
    if kind == "natija":
        return natija(user, q)
    if kind == "texnazor":
        return texnazor(user)
    if kind == "oxirgi":
        return oxirgi(user)
    if kind == "yoriqnoma":
        return yoriqnoma(user)
    return None
