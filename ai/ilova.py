"""Муҳандис AI: фойдаланувчининг ўз иши билан ишлайдиган кўникмалар — AI'сиз, тизим алгоритмлари бажаради.

* ``narxlash`` — суҳбатга бириктирилган Excel файллар одатдаги «Смета нархлаш» йўлига берилади
  (``jobs.services.create_batch``): объект яратилади, листлар ва жуфтликлар аниқланади;
* ``ishlar`` — сўнгги ишлар ва ҳолати («ишларим», «сметаларим ҳолати»);
* ``natija`` — битта смета / объект / папка натижаси (ҳавола ёки ID бўйича);
* ``texnazor`` — офёрта объектлари ва далолатномалар.

Фақат кирган фойдаланувчига; жавоб — ``Ilova`` (``jobs/_ai_ilova.html`` кўрсатади)."""
import re
import uuid
from dataclasses import dataclass, field
from typing import List, Optional

from django.urls import reverse

from .router import norm

# «ишларим», «сметаларим», «менинг ишларим ҳолати», «мои сметы» — ўз иши ҳақида савол (нарх ёки расценка эмас)
_ISHLAR = re.compile(r"\bишлар(им|имни|имиз)\b|\bсметалар(им|имни)\b|\bменинг (иш|смета|объект|папка)|"
                     r"\b(мои|моих) (смет|работ|объект)|\bобъектлар(им|имни)\b|\bпапкалар(им|имни)\b|"
                     r"\bохирги (иш|смета)|\bсунгги (иш|смета)|\bнархланмаган\b")
_TEXNAZOR = re.compile(r"\bдалолатномалар(им|имни)\b|\bоферта(лар)?(им|имни)\b|\bофёрта(лар)?(им|имни)\b|"
                       r"\bтехназор\b|\bтехник назорат(им)?\b")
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
    url: str = ""
    link: str = ""
    error: str = ""
    sug: List[str] = field(default_factory=list)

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
    if _ISHLAR.search(t):
        return "ishlar"
    return ""


def money(v) -> str:
    try:
        return f"{float(v):,.2f}".replace(",", " ").replace(".", ",")
    except (TypeError, ValueError):
        return "—"


# ===================== кўникмалар =====================
def narxlash(user, files) -> Ilova:
    from jobs.services import UploadError, check_quota, create_batch
    bad = [f.name for f in files if not f.name.lower().endswith(ALLOWED)]
    if bad:
        return Ilova("narxlash", error=f"Фақат Excel (.xls, .xlsx, .xlsm) файллар нархланади: {', '.join(bad)}")
    try:
        check_quota(user)
        batch = create_batch(user, list(files))
    except UploadError as e:
        return Ilova("narxlash", error=str(e))
    pairs = len(batch.pairs or [])
    url = reverse("batch", args=[batch.id])
    lead = ("Файллар нархлашга қўйилди. Тизим локал смета ва ресурс файлини жуфтлади — текшириб, «Ҳисоблаш»ни босинг."
            if pairs else "Файллар юкланди, лекин тизим локал смета ↔ ресурс жуфтлигини ўзи топа олмади — объект саҳифасида "
                          "листларни белгиланг.")
    return Ilova("narxlash", title="Нархлашга қўйилди", lead=lead, big=batch.name,
                 lines=[f"Файллар: {', '.join(f.name for f in files)}", f"Топилган жуфтликлар: {pairs}"],
                 url=url, link="Объектни очиш", sug=["ишларим ҳолати"])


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
    rows = [_job_row(x) for x in jobs]
    total = sum(float((x.result or {}).get("totals", {}).get("s_nds") or 0) for x in jobs)
    left = sum(int(r[3]) for r in rows)
    lead = f"{len(rows)} та смета." + (f" {left} та қатор нархланмаган — қўлда нарх ёзинг." if left else " Ҳамма қаторлар нархланган.")
    return Ilova("natija", title=title, lead=lead, big=f"{money(total)} сўм", table=rows,
                 head=["Смета", "Аниқ топилди", "Нархланмаган", "ҚҚС билан"], url=url, link="Очиш")


def texnazor(user) -> Ilova:
    from jobs.views import _tn_recent
    rows = [[getattr(r["o"], "name", "") or str(r["o"]), r["url"], f"{r['acts']} та", f"{r['closed']} та"]
            for r in _tn_recent(user, limit=15)]
    return Ilova("texnazor", title="Офёрта ва далолатномалар",
                 lead=f"{len(rows)} та объект." if rows else "Ҳали офёрта объекти йўқ.", table=rows,
                 head=["Объект", "Далолатнома", "Ёпилган"], url=reverse("texnazor:index"), link="Бўлимни очиш")


def answer(user, kind: str, q: str, files=None) -> Optional[Ilova]:
    if kind == "narxlash":
        return narxlash(user, files or [])
    if kind == "ishlar":
        return ishlar(user)
    if kind == "natija":
        return natija(user, q)
    if kind == "texnazor":
        return texnazor(user)
    return None
