"""Смета ↔ каталог: compare_job ҳисоби ва «Смета билан солиштириш» саҳифаси."""
import datetime

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from core.normalize import name_unit_key
from jobs.models import Job

from . import match as M
from . import params as P
from . import services as K
from .models import Edition, Firm, Offer, Product, Sheet


def product(name, unit):
    sg = P.signature(name)
    return Product.objects.create(key=name_unit_key(name, unit), name=name, unit=unit, search=K.search_text(name),
                                  sig_key=sg["key"] if sg else "", sig=sg)


class CompareTests(TestCase):
    def setUp(self):
        self.ed = Edition.objects.create(title="k", year=2026, quarter=3, status=Edition.Status.READY)
        sh = Sheet.objects.create(edition=self.ed, order=0, file="a.xls", sheet="Тошкент ш", region="toshkent_sh")
        sh2 = Sheet.objects.create(edition=self.ed, order=1, file="a.xls", sheet="Андижон", region="andijon")
        cable = product("Кабели силовые ВВГнг(А)LS 3х2,5 на напряжение до 0,66 кв", "км")
        pipe = product("Трубы напорные ПНД SDR 17 диаметром 32 мм, толщина стенки 2 мм", "м")
        plate = product("Плиты 1ПК 63.12-8", "шт")
        d = datetime.date(2026, 7, 1)
        n = 0
        for firm, price in (("А", 10_000_000), ("Б", 12_000_000), ("В", 14_000_000)):
            f = Firm.objects.create(key=firm, name=firm)
            n += 1
            Offer.objects.create(edition=self.ed, sheet=sh, product=cable, firm=f, region="toshkent_sh", row=n,
                                 name=cable.name, net=price, gross=price * 1.12, date=d)
        Offer.objects.create(edition=self.ed, sheet=sh, product=pipe, firm=f, region="toshkent_sh", row=10,
                             name=pipe.name, net=9000, gross=10080, date=d)
        Offer.objects.create(edition=self.ed, sheet=sh2, product=plate, firm=f, region="andijon", row=11,
                             name=plate.name, net=500_000, gross=560_000, date=d)
        self.user = User.objects.create_superuser("a@test.uz", "Parol-12345!", first_name="A", last_name="D")
        rows = [
            {"row": 5, "name": "КАБЕЛЬ ВВГНГ(А)-LS 3Х2,5", "unit": "м", "qty_total": 100, "g": 15_000, "kind": "cable"},
            {"row": 6, "name": "ТРУБА ПОЛИЭТИЛЕНОВАЯ 32Х2 ММ", "unit": "м", "qty_total": 10, "g": 8000, "kind": "other"},
            {"row": 7, "name": "ПЛИТЫ 1ПК 63.12-8", "unit": "шт", "qty_total": 2, "g": 400_000, "kind": "other"},
            {"row": 8, "name": "Краска белая", "unit": "кг", "qty_total": 3, "g": 100, "kind": "other"},
            {"row": 9, "name": "Монтаж", "unit": "шт", "qty_total": 1, "g": 100, "kind": "work"},
        ]
        self.job = Job.objects.create(owner=self.user, local_name="l.xlsx", res_name="r.xlsx", local_path="a", res_path="r",
                                      status="done", result={"rows": rows},
                                      base_period={"region": "toshkent_sh", "year": 2026, "quarter": 3})

    def test_compare_job(self):
        rep = M.compare_job(self.job)
        s = rep["summary"]
        by_row = {r["row"]: r for r in rep["rows"]}
        self.assertEqual(s["rows"], 4)  # иш қатори кирмайди
        cab = by_row[5]
        self.assertEqual(cab["match"]["quality"], "exact")
        self.assertEqual(cab["firms"], 3)
        self.assertAlmostEqual(cab["stat"]["mid"], 12_000)  # 1 км → 1 м
        self.assertEqual(cab["pos"], "high")
        self.assertAlmostEqual(cab["gap"], (15_000 - 12_000) * 100)
        self.assertEqual(by_row[6]["match"]["quality"], "partial")  # SDR сметада йўқ — жамига кирмайди
        self.assertEqual(by_row[7]["match"]["elsewhere"], ["Андижон вилояти"])
        self.assertIsNone(by_row[8]["match"])
        self.assertEqual(s["sure_rows"], 1)
        self.assertAlmostEqual(s["sure_gap"], 300_000)
        self.assertAlmostEqual(s["partial"]["rows"], 1)
        self.assertEqual(s["elsewhere"], 1)
        # бошқа вилоят танланса — Тошкент нархлари ишлатилмайди
        rep2 = M.compare_job(self.job, region="andijon")
        self.assertEqual({r["row"]: bool(r.get("stat")) for r in rep2["rows"]}[7], True)
        self.assertFalse(rep2["rows"][0].get("stat"))

    def test_pages(self):
        self.client.force_login(self.user)
        r = self.client.get(reverse("panel:katalog_smeta"))
        self.assertContains(r, "l.xlsx")
        r = self.client.get(reverse("panel:katalog_smeta"), {"job": str(self.job.pk)})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "КАБЕЛЬ ВВГНГ(А)-LS 3Х2,5")
        self.assertEqual(r.context["counts"]["dear"], 1)
        self.assertEqual(self.client.get(reverse("panel:katalog_smeta"), {"job": "x"}).status_code, 404)
        r = self.client.get(reverse("panel:katalog"))
        self.assertContains(r, "k-drop")
        self.assertEqual(r.context["tiles"]["regions"], 2)


class StatsCleanTests(CompareTests):
    def test_stats_page(self):
        from . import stats as S
        ov = S.overview(self.ed, "offers")
        tosh = next(r for r in ov["regions"] if r["code"] == "toshkent_sh")
        self.assertEqual((tosh["offers"], tosh["products"], tosh["firms"]), (4, 2, 3))
        self.assertEqual(ov["covered"], 2)
        self.client.force_login(self.user)
        for m in ("offers", "products", "firms", "index"):
            r = self.client.get(reverse("panel:katalog_stats"), {"m": m, "r": "toshkent_sh"})
            self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Тошкент шаҳри")
        self.assertContains(r, "<svg")

    def test_review_off_and_back(self):
        from . import stats as S
        cab = Product.objects.get(name__startswith="Кабели")
        f = Firm.objects.get(key="А")
        sh = Sheet.objects.get(region="toshkent_sh")
        bad = Offer.objects.create(edition=self.ed, sheet=sh, product=cab, firm=f, region="toshkent_sh", row=50,
                                   name=cab.name, net=90_000_000, gross=100_800_000)
        qs, extra = S.review_qs("out")
        self.assertEqual([o.pk for o in qs], [bad.pk])  # медиана 13 млн, 90 млн — 7×
        self.client.force_login(self.user)
        r = self.client.get(reverse("panel:katalog_clean"))
        self.assertContains(r, "Кўриб чиқиш")
        self.client.post(reverse("panel:katalog_clean_offers"), {"id": [bad.pk], "do": "off"})
        bad.refresh_from_db()
        self.assertTrue(bad.off)
        self.assertFalse(K.live_offers().filter(pk=bad.pk).exists())
        self.assertEqual(S.review_counts()["off"], 1)
        self.client.post(reverse("panel:katalog_clean_offers"), {"id": [bad.pk], "do": "on"})
        bad.refresh_from_db()
        self.assertFalse(bad.off)
