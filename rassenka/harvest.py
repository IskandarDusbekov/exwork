"""Расценка базасини нархланган сметалардан йиғиш.

Ҳар смета қайта ҳисобланганда (``harvest_safe``) шу сметанинг ишлари алмаштирилади; ишлари ва нормалари
ўзгармаган бўлса (нархи, L/M ўзгарган — кўп ҳолат) ҳеч нарса қилинмайди (``RateJob.fp``). Сметадан олинади:
иш қатори (WORK_HEADER, коди — норма шифри) ва остидаги «1.1», «1.2» ресурслари — 1 бирликка нормаси
(``qty_unit``). Иш ортидаги рақамли қатор («3 ПЕСЧАНО-ГРАВИЙНАЯ СМЕСЬ») — нормада йўқ, қўшимча материал.

Жамлаш (``recount``): номи ва бирлиги — энг кўп учрагани; ҳар ресурс нормаси — энг кўп сметада учраган
қиймат, тенг бўлса — кўпроқ смета­чида учрагани; бошқалари ``variants``да."""
import hashlib
import json
import logging
import uuid
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from django.db import transaction

from core.normalize import norm_code, unit_key
from katalog.services import search_text
from resbase import normbook
from resbase.resfile import name_key

from .models import Rate, RateJob, RateRes, RateUse

log = logging.getLogger(__name__)

CAT_ORDER = {"I": 0, "J": 1, "K": 2, "L": 3, "M": 4}
CHUNK = 400  # SQLite: битта сўровда «IN (…)» чегараси


def _norma(v):
    """Норма — матн («0.52»): бир хил қиймат бир хил ёзилсин (вариантлар шундан саналади)."""
    if v is None or v == "":
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not d.is_finite():
        return None
    d = round(d, 6).normalize()
    return format(d, "f") if d else "0"


def job_works(job) -> list:
    """Сметадаги ишлар: [{shifr, book, raw, name, unit, res: [[калит, код, ном, бирлик, тур, норма, extra]]}].
    Бир шифр бир неча марта бўлса — биринчиси."""
    cats = {str(k): v for k, v in (getattr(job, "categories", None) or {}).items()}
    out, seen, work = [], set(), None
    for r in (job.result or {}).get("rows") or []:
        code, name, unit = r.get("code"), str(r.get("name") or "").strip(), str(r.get("unit") or "").strip()
        if r.get("status") == "WORK_HEADER":
            work = None
            p = normbook.parse(code)
            if p and name and p[0] not in seen:
                seen.add(p[0])
                work = {"shifr": p[0][:40], "book": p[1], "raw": str(code)[:120], "name": " ".join(name.split())[:500],
                        "unit": unit[:60], "res": [], "_keys": set()}
                out.append(work)
            continue
        if work is None or not name or not unit:
            if not unit:
                work = None  # бўлим сарлавҳаси
            continue
        sub = "." in str(r.get("num") or "")
        rc = norm_code(code)
        key = rc or name_key(name, unit)
        if (key, not sub) in work["_keys"]:
            continue
        work["_keys"].add((key, not sub))
        cat = (cats.get(str(r.get("row"))) or r.get("category") or r.get("default_category") or "")[:1]
        work["res"].append([key, rc, " ".join(name.split())[:500], unit[:40], cat if cat in CAT_ORDER else "",
                            _norma(r.get("qty_unit")) if sub else None, not sub])
    for w in out:
        w.pop("_keys")
    return [w for w in out if any(not x[6] for x in w["res"])]  # таркиби йўқ иш — норма эмас


def _fp(works) -> str:
    return hashlib.sha1(json.dumps(works, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _rates(works) -> dict:
    """{шифр: Rate} — янгилари яратилади (номи кейин recount'да)."""
    shifrs = {w["shifr"] for w in works}
    have = {}
    for part in _chunks(sorted(shifrs)):
        have.update({r.shifr: r for r in Rate.objects.filter(shifr__in=part)})
    new = [Rate(shifr=w["shifr"], book=w["book"], name=w["name"], unit=w["unit"]) for w in works if w["shifr"] not in have]
    if new:
        Rate.objects.bulk_create(new, ignore_conflicts=True)
        for part in _chunks([n.shifr for n in new]):
            have.update({r.shifr: r for r in Rate.objects.filter(shifr__in=part)})
    return have


def _chunks(items, n=CHUNK):
    items = list(items)
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _store(job, works) -> set:
    """Сметанинг кузатувларини алмаштиради. Тегилган расценкалар (эски ва янги) id'лари."""
    old = set(RateUse.objects.filter(job_id=job.id).values_list("rate_id", flat=True))
    RateUse.objects.filter(job_id=job.id).delete()
    rates = _rates(works) if works else {}
    owner = getattr(job, "owner_id", None)
    RateUse.objects.bulk_create([RateUse(job_id=job.id, owner_id=owner, rate=rates[w["shifr"]], raw=w["raw"],
                                         name=w["name"], unit=w["unit"], res=w["res"]) for w in works], batch_size=500)
    return old | {r.id for r in rates.values()}


def _skip(job, fp) -> bool:
    return RateJob.objects.filter(job_id=job.id, fp=fp).exists()


def _mark(job, fp, n):
    RateJob.objects.update_or_create(job_id=job.id, defaults={"owner_id": getattr(job, "owner_id", None), "fp": fp,
                                                              "works": n})


@transaction.atomic
def harvest_job(job, *, recount_now=True):
    """Сметанинг ишларини базага ёзади (аввалгиларининг ўрнига). (ишлар сони, тегилган расценка id'лари);
    ўзгармаган бўлса — (None, set())."""
    works = job_works(job)
    fp = _fp(works)
    if _skip(job, fp):
        return None, set()
    touched = _store(job, works)
    _mark(job, fp, len(works))
    if recount_now:
        recount(touched)
    return len(works), touched


def harvest_safe(job) -> None:
    """Нархлашдан кейин: база хатоси нархлашни бузмасин."""
    try:
        if job.status == "done":
            harvest_job(job)
    except Exception:  # noqa: BLE001
        log.exception("расценка базаси: %s сметадан йиғиб бўлмади", job.id)  # i18n: ok — лог


@transaction.atomic
def drop_jobs(job_ids) -> int:
    """Ўчирилган сметалар кузатувлари олиб ташланади."""
    job_ids = list(job_ids)
    touched = set()
    for part in _chunks(job_ids):
        touched |= set(RateUse.objects.filter(job_id__in=part).values_list("rate_id", flat=True))
        RateUse.objects.filter(job_id__in=part).delete()
        RateJob.objects.filter(job_id__in=part).delete()
    recount(touched)
    return len(job_ids)


def harvest_all(progress=None, *, force=False) -> dict:
    """Ҳамма нархланган сметалардан (ўчирилганлариники олиб ташланади). ``force`` — ўзгармаганини ҳам қайта."""
    from jobs.models import Job
    qs = Job.objects.filter(status="done")
    alive = set(qs.values_list("id", flat=True))
    uploads = set(RateJob.objects.filter(source="upload").values_list("job_id", flat=True))
    known = set(RateJob.objects.filter(source="smeta").values_list("job_id", flat=True))
    known |= set(RateUse.objects.values_list("job_id", flat=True).distinct()) - uploads
    stale = known - alive
    drop_jobs(stale)
    if force:
        RateJob.objects.filter(source="smeta").update(fp="")
    n = changed = works = 0
    touched = set()
    for job in qs.only("id", "owner_id", "status", "categories", "result").iterator(chunk_size=20):
        k, t = harvest_job(job, recount_now=False)
        n += 1
        if k is not None:
            changed += 1
            works += k
            touched |= t
        if progress:
            progress(n, len(alive))
    recount(touched)
    return {"jobs": n, "changed": changed, "works": works, "rates": Rate.objects.count(), "dropped": len(stale)}


def _pick(counter_jobs: Counter, counter_owners: dict):
    """Энг кўп сметада учраган қиймат; тенг бўлса — кўпроқ смета­чида, кейин кичиги (барқарор бўлсин)."""
    return sorted(counter_jobs, key=lambda v: (-counter_jobs[v], -len(counter_owners[v]), str(v)))


def _aggregate(rate, uses) -> list:
    names, units, owners = Counter(), Counter(), set()
    n_files = 0  # юкланган файллар (эгаси йўқ) — ҳар бири алоҳида манба
    comp = defaultdict(lambda: {"norma": Counter(), "owners": defaultdict(set), "names": Counter(), "units": Counter(),
                                "cat": Counter(), "code": "", "pos": [], "jobs": 0, "uses": set()})
    for u, (owner, name, unit, res) in enumerate(uses):
        names[name] += 1
        units[unit] += 1
        if owner is None:
            n_files += 1
        else:
            owners.add(owner)
        owner = owner if owner is not None else f"u{u}"
        for i, (key, code, rname, runit, cat, norma, extra) in enumerate(res):
            c = comp[(key, bool(extra))]
            c["jobs"] += 1
            c["uses"].add(u)
            c["norma"][norma] += 1
            c["owners"][norma].add(owner)
            c["names"][rname] += 1
            c["units"][runit] += 1
            if cat:
                c["cat"][cat] += 1
            c["code"] = c["code"] or code
            c["pos"].append(i)
    rows, uses_of = [], {}
    n_var = 0
    for (key, extra), c in comp.items():
        order = _pick(c["norma"], c["owners"]) if not extra else [None]
        main = order[0]
        others = [[v, c["norma"][v]] for v in order[1:] if v is not None]
        n_var += bool(others)
        cat = c["cat"].most_common(1)[0][0] if c["cat"] else ""
        rows.append(RateRes(rate=rate, key=key[:40], code=c["code"][:12], name=c["names"].most_common(1)[0][0],
                            unit=c["units"].most_common(1)[0][0], category=cat,
                            norma=Decimal(main) if main is not None else None, n=c["norma"][main] if not extra else 0,
                            n_seen=c["jobs"], variants=others, extra=extra,
                            order=min(sorted(c["pos"])[len(c["pos"]) // 2], 32000)))
        uses_of[id(rows[-1])] = c["uses"]
    rows.sort(key=lambda r: (r.extra, CAT_ORDER.get(r.category, 9), r.order))
    for i, r in enumerate(rows):
        r.order = i
    _slots(rows, uses_of)
    rate.name = names.most_common(1)[0][0]
    rate.names = [n for n, _ in names.most_common(6)[1:]]
    rate.unit = units.most_common(1)[0][0]
    rate.n_smeta = len(uses)
    rate.n_owners = len(owners) + n_files
    rate.n_variants = n_var
    rate.search = search_text(" ".join([rate.shifr, rate.name, *rate.names]))
    return rows


def _slots(rows, uses_of) -> None:
    """Алмашадиган материаллар: бирлиги ва асосий нормаси бир хил, бирорта сметада бирга учрамаган — бир гуруҳ
    (смета­чи норма­даги «раствор»ни ўзи ишлатадиган маркага алмаштиради). Гуруҳ рақами — биринчисининг тартиби."""
    groups = defaultdict(list)
    for r in rows:
        if not r.extra and r.category in ("K", "L", "M") and r.norma is not None:
            groups[(unit_key(r.unit), r.norma)].append(r)
    for same in groups.values():
        if len(same) < 2:
            continue
        slots = []  # [[қаторлар, сметалар бирлашмаси]]
        for r in sorted(same, key=lambda x: -x.n_seen):
            mine = uses_of[id(r)]
            for slot in slots:
                if not (slot[1] & mine):
                    slot[0].append(r)
                    slot[1] |= mine
                    break
            else:
                slots.append([[r], set(mine)])
        for members, _u in slots:
            if len(members) > 1:
                first = min(m.order for m in members) + 1
                for m in members:
                    m.slot = first


@transaction.atomic
def recount(rate_ids) -> None:
    """Расценкаларни кузатувларидан қайта жамлайди. Кузатуви қолмаган (ва норматив базада йўқ) — ўчирилади."""
    for part in _chunks(sorted(set(rate_ids))):
        rates = {r.id: r for r in Rate.objects.filter(id__in=part)}
        uses = defaultdict(list)
        for rid, owner, name, unit, res in RateUse.objects.filter(rate_id__in=part).values_list(
                "rate_id", "owner_id", "name", "unit", "res"):
            uses[rid].append((owner, name, unit, res))
        RateRes.objects.filter(rate_id__in=part, from_norm=False).delete()
        new, upd, gone = [], [], []
        for rid, rate in rates.items():
            if not uses[rid]:
                if rate.from_norm:
                    rate.n_smeta = rate.n_owners = rate.n_variants = 0
                    upd.append(rate)
                else:
                    gone.append(rid)
                continue
            new += _aggregate(rate, uses[rid])
            upd.append(rate)
        Rate.objects.filter(id__in=gone).delete()
        Rate.objects.bulk_update(upd, ["name", "names", "search", "unit", "n_smeta", "n_owners", "n_variants"],
                                 batch_size=500)
        RateRes.objects.bulk_create(new, batch_size=1000)


def store_upload(uf) -> set:
    """Юкланган файлнинг ишлари базага (эгаси йўқ — ҳар файл бир манба). Манба калити — ишлар изидан: бир хил
    файл қайта юкланса, ўрнини алмаштиради, иккинчи марта саналмайди. Тегилган расценкалар."""
    jid = upload_job_id(uf.fp)
    RateJob.objects.update_or_create(job_id=jid, defaults={"owner_id": None, "fp": uf.fp, "works": uf.n_works,
                                                           "source": "upload", "upload_file": uf})
    return _store(SimpleNamespace(id=jid, owner_id=None), uf.works)


def upload_job_id(fp: str):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"rassenka:upload:{fp}")


def stats() -> dict:
    from django.db.models import Count
    return {"rates": Rate.objects.count(), "res": RateRes.objects.count(), "jobs": RateJob.objects.count(),
            "books": Rate.objects.values("book").annotate(n=Count("id")).count(),
            "trusted": Rate.objects.filter(n_owners__gte=2).count()}
