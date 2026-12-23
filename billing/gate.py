"""Юклаб олиш дарвозаси: тайёр файл берилишидан олдин ``check(request, items, back)`` чақирилади.

* Пулли режим ўчиқ, ходим ёки аввал очилган — дарров (ҳеч нарса ечилмайди).
* Қолган ҳамма ҳолатда — аввал тасдиқлаш саҳифаси (402), тарифдан бўлса ҳам: смета­чи аниқ кўрсин — нечта қатор,
  тарифдан қанчаси ва кейин қанча қолади, балансдан неча сўм (қатор × нарх) ва баланс кейин қанча бўлади.
  «Тасдиқлаш» — POST форма (CSRF) ``billing:confirm`` га, имзоланган ``pay`` билан (ким, нима, қанча; 15 дақиқа):
  ечилгач шу манзилга қайтади ва файл берилади / смета очилади. GET ҳавола пул ечмайди.
* Балансда етмайди — «Балансни тўлдиринг» саҳифаси (402), қанча кераклиги билан.
* Email тасдиқланмаган — «Аввал email'ни тасдиқланг» (402): тарифдан ҳам, балансдан ҳам ечилмайди.
402 — техназордаги fetch юклаш шу кодни кўриб, саҳифанинг ўзини очади (файл ўрнига HTML сақланмасин)."""
from typing import Iterable, List, Optional, Tuple

from django.core import signing
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from . import services as bs
from .models import Unlock

Item = Tuple[str, str, str, int]  # (key, kind, title, rows)
SALT = "billing-pay"
MAX_AGE = 15 * 60


# ---------------- нима очилади ----------------
def job_items(jobs: Iterable) -> List[Item]:
    """Нархланган сметалар: калити — смета, қатори — ишлов берилган ресурс қаторлари."""
    out = []
    for j in jobs:
        if j.status == "done":
            out.append((bs.job_key(j.id), Unlock.Kind.ROWS, (j.batch_label or j.local_name or "")[:255],
                        int(j.rows_done or 0)))
    return out


def work_jobs(work):
    """Смета / объект (Batch) / папка (Project) — ичидаги нархланган сметалар."""
    from jobs.models import Batch, Job, Project
    if isinstance(work, Job):
        return [work]
    if isinstance(work, Batch):
        return list(work.jobs.filter(status=Job.Status.DONE).only("id", "status", "batch_label", "local_name", "rows_done"))
    if isinstance(work, Project):
        return list(Job.objects.filter(batch__project=work, status=Job.Status.DONE)
                    .only("id", "status", "batch_label", "local_name", "rows_done"))
    return []


def object_items(obj) -> List[Item]:
    """Техназор объекти — шу ой учун бир марта."""
    return [(bs.object_key(obj.pk), Unlock.Kind.OBJECT, obj.name[:255], 0)]


def items_for(work) -> List[Item]:
    from texnazor.models import SiteObject
    if isinstance(work, SiteObject):
        return object_items(work)
    return job_items(work_jobs(work))


# ---------------- дарвоза ----------------
def _token(user, items, amount: int, docs: int = 0) -> str:
    """Тасдиқлаш формасидаги имзоланган ёзув: ким, нима (файллар) ва қанча — ``billing:confirm`` шуни ечади."""
    its = [[i[0], i[1], (i[2] or "")[:80], int(i[3])] for i in items]
    return signing.dumps({"u": user.pk, "i": its, "a": amount, "d": docs}, salt=SALT, compress=True)


def read_token(token: str, user):
    """``(items, amount, docs)`` ёки ``None`` (бузилган, бошқа одамники ёки 15 дақиқадан эски)."""
    try:
        d = signing.loads(token or "", salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:
        return None
    if d.get("u") != user.pk or not isinstance(d.get("i"), list):
        return None
    return [tuple(i) for i in d["i"]], d.get("a"), d.get("d", 0)


# нима учун тўланяпти: (сарлавҳа, тасдиқлаш тугмаси, белги)
ACTIONS = {
    "download": (_l("Юклаб олиш"), _l("Тасдиқлаш ва юклаб олиш"), "download"),
    "open": (_l("Сметани очиш"), _l("Тасдиқлаш ва очиш"), "unlock"),
    "tender": (_l("Объект таҳлилини очиш"), _l("Тасдиқлаш ва очиш"), "unlock"),
    "ofyorta": (_l("Офёрта учун сметаларни очиш"), _l("Тасдиқлаш ва очиш"), "unlock"),
}


def _page(request, tpl: str, q, items, back: str, action: str = "download", **kw):
    user = request.user
    p = bs.plan(user)
    items = bs.expand(user, items)
    done = set(Unlock.objects.filter(user=user, key__in=[i[0] for i in items]).values_list("key", flat=True))
    files = [{"title": i[2] or "—", "rows": i[3], "object": i[1] == Unlock.Kind.OBJECT, "done": i[0] in done}
             for i in items]
    objs = sum(1 for f in files if f["object"] and not f["done"])
    paid_objs = objs - q.quota_objs - q.doc_objs
    paid_rows = max(0, q.rows - q.quota_rows - q.doc_rows)
    title, button, ic = ACTIONS.get(action, ACTIONS["download"])
    return render(request, tpl, {
        "q": q, "n": len(items), "back": back, "row_price": bs.row_price(), "object_price": bs.object_price(),
        "plan": p, "files": files, "new_files": sum(1 for f in files if not f["done"]),
        "done_files": sum(1 for f in files if f["done"]),
        "need": max(0, q.amount - q.balance), "paid_rows": paid_rows, "rows_cost": paid_rows * bs.row_price(),
        "docs_after": q.docs_left - q.docs, "packs_on": bs.packs_on(),
        "rows_after": p.rows_left - q.quota_rows,  # тарифда кейин қоладиган қатор
        "objs": objs, "quota_objs": q.quota_objs, "paid_objs": paid_objs, "objs_after": p.objects_left - q.quota_objs,
        "left": q.balance - q.amount, "action": action, "title": title, "button": button, "ic": ic,
        "is_download": action == "download", **kw}, status=402)


def check(request, items: List[Item], back: str, action: str = "download") -> Optional[object]:
    """``None`` — давом этинг (файлни беринг / сметани очинг): аввал очилган ёки бепул (режим ўчиқ, ходим);
    акс ҳолда — кўрсатиладиган саҳифа (402): тасдиқлаш (тарифдан бўлса ҳам) ёки «пул етмайди».
    ``action`` — download | open | tender: саҳифа сарлавҳаси ва тугмаси шунга қараб."""
    if not items:
        return None
    user = request.user
    q = bs.quote_items(user, items)
    if q.paid:
        return None
    if q.free:
        bs.charge_items(user, items)
        return None
    if not bs.verified(user):  # тарифдан бўлса ҳам — аввал email
        title = ACTIONS.get(action, ACTIONS["download"])[0]
        return render(request, "billing/verify.html", {"title": title, "back": back}, status=402)
    if not q.ok:
        return _page(request, "billing/blocked.html", q, items, back, action)
    # «Тасдиқлаш» — POST (CSRF) ``billing:confirm`` га: пул GET ҳаволадан ечилмайди (тарих, Referer, олдиндан
    # юкловчи браузер ёки бегона саҳифадаги ҳавола орқали ҳам)
    params = request.GET.copy()
    params.pop("pay", None)
    nxt = request.path + (f"?{params.urlencode()}" if params else "")
    return _page(request, "billing/confirm.html", q, items, back, action, pay_url=reverse("billing:confirm"),
                 pay_token=_token(user, items, q.amount, q.docs), next=nxt)


def hint(user, work) -> dict:
    """Юклаб олиш тугмаси ёнидаги ёзув учун: {"kind": free|paid|quota|docs|cost|short, "amount": …}."""
    items = items_for(work)
    if not items:
        return {"kind": "free"}
    q = bs.quote_items(user, items)
    if q.free:
        return {"kind": "free"}
    if q.paid:
        return {"kind": "paid"}
    # папка карточкаси учун: аввал тўланган қатор, ҳозир тарифдан, балансдан ва тарифда қоладигани
    items = bs.expand(user, items)
    done = set(Unlock.objects.filter(user=user, key__in=[i[0] for i in items]).values_list("key", flat=True))
    info = {"rows": q.rows, "quota_rows": q.quota_rows, "paid_rows": q.rows - q.quota_rows - q.doc_rows,
            "docs": q.docs, "docs_after": q.docs_left - q.docs,
            "done_rows": sum(i[3] for i in items if i[0] in done), "left_after": bs.plan(user).rows_left - q.quota_rows}
    if q.amount == 0:
        return {"kind": "docs" if q.docs else "quota", **info}
    return {"kind": "cost" if q.ok else "short", "amount": q.amount, "need": max(0, q.amount - q.balance), **info}


def label(h: dict) -> str:
    k = h.get("kind")
    if k == "paid":
        return _("тўланган")
    from jobs.templatetags.narx import som
    if k == "quota":
        return _("{0} қатор · тарифдан").format(som(h["rows"])) if h.get("rows") else _("тарифдан")
    if k == "docs":
        return _("{0} дона · пакетдан").format(h["docs"])
    if k == "cost":
        return _("{0} сўм").format(som(h["amount"]))
    if k == "short":
        return _("пул етмайди")
    return ""
