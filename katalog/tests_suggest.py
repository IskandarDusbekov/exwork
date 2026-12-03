"""Нархлашда каталогдан таклиф: фақат шу йил нашри, шу вилоят, ишончли мослик; энг янги чорак биринчи."""
import datetime

from django.test import TestCase

from core.normalize import name_unit_key

from . import params as P
from . import services as K
from .models import Edition, Firm, Offer, Product, Sheet
from .suggest import suggest

CABLE = "Кабели силовые ВВГнг(А)LS 3х2,5 на напряжение до 0,66 кв"
PERIOD = {"region": "toshkent_sh", "year": 2026}


def product(name, unit):
    sg = P.signature(name) or {}
    return Product.objects.create(key=name_unit_key(name, unit), name=name, unit=unit, search=K.search_text(name),
                                  sig_key=sg.get("key", ""), sig=sg)


def edition(year, quarter, prod, prices, region="toshkent_sh"):
    ed = Edition.objects.create(title=f"{year}/{quarter}", year=year, quarter=quarter, status=Edition.Status.READY)
    sh = Sheet.objects.create(edition=ed, order=0, file="a.xls", sheet="x", region=region)
    for n, price in enumerate(prices):
        f, _ = Firm.objects.get_or_create(key=str(n), defaults={"name": f"Завод {n}"})
        Offer.objects.create(edition=ed, sheet=sh, product=prod, firm=f, region=region, row=n + 1, name=prod.name,
                             net=price, gross=price * 1.12, date=datetime.date(year, 3 * quarter, 1))
    return ed


class SuggestTests(TestCase):
    def setUp(self):
        self.cable = product(CABLE, "км")
        self.rows = [{"row": 7, "name": "КАБЕЛЬ ВВГНГ(А)-LS 3Х2,5", "unit": "м"}]

    def test_median_of_selected_year_converted_to_row_unit(self):
        edition(2026, 2, self.cable, (10_000_000, 12_000_000, 20_000_000))
        edition(2025, 4, self.cable, (1_000_000,))  # бошқа йил — олинмайди
        got = suggest(self.rows, PERIOD)[7]
        self.assertEqual(got["price"], 12_000)  # 1 км → 1 м, медиана
        self.assertTrue(got["catalog"])
        self.assertIn("2026 · 2-чорак", got["src"])
        self.assertIn("3 завод", got["src"])

    def test_latest_quarter_first_then_older(self):
        edition(2026, 1, self.cable, (8_000_000,))
        edition(2026, 3, self.cable, (9_000_000,))
        self.assertEqual(suggest(self.rows, PERIOD)[7]["price"], 9_000)
        pipe = product("Труба ПНД 110х6,6 SDR17 питьевая", "м")
        edition(2026, 1, pipe, (50_000,))  # 3-чоракда йўқ — 1-чоракдан
        rows = self.rows + [{"row": 8, "name": "Труба ПНД 110х6,6 SDR17 питьевая", "unit": "м"}]
        got = suggest(rows, PERIOD)
        self.assertEqual((got[7]["price"], got[8]["price"]), (9_000, 50_000))
        self.assertIn("1-чорак", got[8]["src"])

    def test_no_year_region_or_edition(self):
        edition(2026, 2, self.cable, (10_000_000,), region="andijon")
        self.assertEqual(suggest(self.rows, PERIOD), {})  # бошқа вилоят
        self.assertEqual(suggest(self.rows, {"region": "andijon", "year": 2025}), {})  # бошқа йил
        self.assertEqual(suggest(self.rows, {"region": "andijon"}), {})  # йил танланмаган
        self.assertEqual(suggest(self.rows, {"region": "andijon", "year": 2026})[7]["price"], 10_000)

    def test_folder_list_rows_get_catalog_near(self):
        """Папкадаги «Нархи топилмаган ресурслар» рўйхати ҳам шу таклифни олади (RES таклифи бор қаторга — йўқ)."""
        from types import SimpleNamespace

        from jobs.bulk_price import _add_catalog
        edition(2026, 2, self.cable, (12_000_000,))
        job = SimpleNamespace(pk=1, owner_id=None, base_period={"region": "toshkent_sh", "year": 2026})
        rows = {7: dict(self.rows[0]), 9: {**self.rows[0], "row": 9, "near": {"name": "RES", "price": 1}}}
        _add_catalog(job, rows)
        self.assertEqual(rows[7]["near"]["price"], 12_000)
        self.assertEqual(rows[9]["near"]["name"], "RES")
