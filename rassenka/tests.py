"""Расценка базаси: сметадан ишлар ва нормаларни олиш, жамлаш (асосий норма, вариантлар), қайта йиғиш, ўчириш."""
import uuid
from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase

from . import harvest as h
from .models import Rate, RateJob, RateUse


def row(r, num, code, name, unit, qty_unit=None, status="EXACT", cat=""):
    return {"row": r, "num": num, "code": code, "name": name, "unit": unit, "qty_unit": qty_unit, "status": status,
            "category": cat}


def screed(r=10, labor=39.51, water=3.5, mortar=("12182", "РАСТВОР ЦЕМЕНТНО-ПЕСЧАНЫЙ М-150")):
    return [
        row(r, "1", "Е1101-011-01 ДОП. 4", "УСТРОЙСТВО СТЯЖЕК ЦЕМЕНТНЫХ ТОЛЩИНОЙ 20 ММ", "100М2", 0.5, "WORK_HEADER", "K"),
        row(r + 1, "1.1", "1", "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", labor, "MANUAL", "I"),
        row(r + 2, "1.2", "404", "ВИБРАТОРЫ ПОВЕРХНОСТНЫЕ", "МАШ.-Ч", 9.07, cat="J"),
        row(r + 3, "1.3", "9219", "ВОДА", "М3", water, cat="K"),
        row(r + 4, "1.4", mortar[0], mortar[1], "М3", 2.04, cat="K"),
    ]


def job(rows, owner=1, categories=None):
    return SimpleNamespace(id=uuid.uuid4(), owner_id=owner, status="done", categories=categories or {},
                           result={"rows": rows})


class JobWorksTests(TestCase):
    def test_work_and_resources(self):
        ws = h.job_works(job(screed()))
        self.assertEqual(len(ws), 1)
        w = ws[0]
        self.assertEqual((w["shifr"], w["book"], w["unit"]), ("Е1101-011-01", "Е11", "100М2"))
        self.assertEqual([x[1] for x in w["res"]], ["1", "404", "9219", "12182"])
        self.assertEqual(w["res"][0][5], "39.51")
        self.assertEqual(w["res"][0][4], "I")

    def test_extra_material_section_and_manual_category(self):
        rows = screed() + [
            row(15, "2", "12345", "ПЕСЧАНО-ГРАВИЙНАЯ СМЕСЬ", "М3", status="EXACT", cat="K"),  # иш ортидан — қўшимча
            row(16, "", "", "РАЗДЕЛ 2. КРОВЛЯ", ""),  # бўлим — иш тугайди
            row(17, "", "777", "ЧИМ", "М2", status="EXACT"),  # ишсиз — олинмайди
        ]
        w = h.job_works(job(rows, categories={"13": "L"}))[0]
        self.assertEqual([(x[1], x[6]) for x in w["res"]][-1], ("12345", True))
        self.assertEqual(next(x for x in w["res"] if x[1] == "9219")[4], "L")  # смета­чи танлови устун
        self.assertNotIn("777", [x[1] for x in w["res"]])

    def test_repeated_shifr_and_work_without_resources(self):
        rows = screed() + screed(20, labor=50) + [row(30, "3", "Е0101-001", "РАЗРАБОТКА ГРУНТА", "1000М3", 1, "WORK_HEADER")]
        ws = h.job_works(job(rows))
        self.assertEqual([w["shifr"] for w in ws], ["Е1101-011-01"])
        self.assertEqual(ws[0]["res"][0][5], "39.51")  # биринчиси


class HarvestTests(TestCase):
    def test_majority_norma_and_variants(self):
        for owner, labor in ((1, 39.51), (2, 39.51), (3, 47.412)):  # 47.412 = 39.51 × 1.2 — коэффициент
            h.harvest_job(job(screed(labor=labor), owner=owner))
        r = Rate.objects.get(shifr="Е1101-011-01")
        self.assertEqual((r.n_smeta, r.n_owners, r.n_variants, r.book), (3, 3, 1, "Е11"))
        labor = r.res.get(code="1")
        self.assertEqual(labor.norma, Decimal("39.51"))
        self.assertEqual((labor.n, labor.n_seen, labor.variants), (2, 3, [["47.412", 1]]))
        self.assertEqual([x.category for x in r.res.all()], ["I", "J", "K", "K"])

    def test_tie_goes_to_more_owners(self):
        h.harvest_job(job(screed(water=3.5), owner=1))
        h.harvest_job(job(screed(water=3.5), owner=1))
        h.harvest_job(job(screed(water=4.0), owner=2))
        h.harvest_job(job(screed(water=4.0), owner=3))
        self.assertEqual(Rate.objects.get().res.get(code="9219").norma, Decimal("4"))

    def test_unchanged_job_is_skipped_changed_replaced(self):
        j = job(screed())
        self.assertEqual(h.harvest_job(j)[0], 1)
        self.assertEqual(h.harvest_job(j), (None, set()))  # ўзгармаган
        j.result = {"rows": screed(water=5)}
        h.harvest_job(j)
        self.assertEqual(RateUse.objects.filter(job_id=j.id).count(), 1)
        self.assertEqual(Rate.objects.get().res.get(code="9219").norma, Decimal("5"))

    def test_dropped_job_removes_rate(self):
        a, b = job(screed()), job(screed(water=7), owner=2)
        h.harvest_job(a)
        h.harvest_job(b)
        h.drop_jobs([b.id])
        r = Rate.objects.get()
        self.assertEqual((r.n_smeta, r.res.get(code="9219").norma), (1, Decimal("3.5")))
        h.drop_jobs([a.id])
        self.assertFalse(Rate.objects.exists())
        self.assertFalse(RateJob.objects.exists())

    def test_harvest_safe_ignores_failed_and_never_raises(self):
        j = job(screed())
        j.status = "failed"
        h.harvest_safe(j)
        self.assertFalse(Rate.objects.exists())
        bad = SimpleNamespace(id="not-a-uuid", owner_id=1, status="done", categories={}, result={"rows": screed()})
        with self.assertLogs("rassenka.harvest", "ERROR"):
            h.harvest_safe(bad)
