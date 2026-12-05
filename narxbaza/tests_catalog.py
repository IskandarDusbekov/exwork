"""Ишлаб чиқарувчилар нархлари каталоги («Каталог 2 кв.2025 года.xls» кўриниши) — нарх базасига ўқиш."""
import tempfile
from pathlib import Path

from django.test import SimpleTestCase
from openpyxl import Workbook

from narxbaza import services as S
from resbase.regions import guess_region

HEAD = [
    ["№ п/п", "Наименование выпускаемой продукции по маркам", "Ед. изм", *["Отпускная текущая цена на единицу продукции"] * 6],
    ["№ п/п", "Наименование выпускаемой продукции по маркам", "Ед. изм", "с НДС", "с НДС", "с НДС", "без НДС", "без НДС", "без НДС"],
    ["№ п/п", "Наименование выпускаемой продукции по маркам", "Ед. изм", "01.05.2025", "01.06.2025", "01.07.2025",
     "01.05.2025", "01.06.2025", "01.07.2025"],
    ["1", "2", "3", "4", "5", "6", "7", "8", "9"],
]


def _sheet(wb, title, rows):
    ws = wb.create_sheet(title)
    for r in [[], [], *HEAD, *rows]:
        ws.append(r)


class CatalogTests(SimpleTestCase):
    def read(self, build):
        wb = Workbook()
        wb.remove(wb.active)
        build(wb)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "k.xlsx"
            wb.save(path)
            return S.file_rows(path, "excel")

    def test_net_price_latest_date(self):
        """НДС'сиз нарх олинади (сводка НДС'ни ўзи қўшади), бир неча санадан — охирги тўлдирилгани."""
        rows = self.read(lambda wb: _sheet(wb, "Андижанская обл, сум", [
            ['1. ООО "BETON" (НДС 12%)'] * 9,
            ["1", "Товарный бетон М-150", "м3", 630000, 630000, "-", 562500, 562500, "-"],
            ["2", "Блоки 1,20х60х40", "шт", 200000, 224000, 224000, 178571, 200000, 200000],
            ["3", "Нархсиз маҳсулот", "шт", "-", "-", "-", "-", "-", "-"],
        ]))
        got = {r["name"]: r["price"] for r in rows}
        self.assertEqual(got, {"Товарный бетон М-150": 562500, "Блоки 1,20х60х40": 200000})
        self.assertTrue(all(r["category"] == "K" for r in rows))

    def test_numbering_firm_rows_and_dollar_sheet_skipped(self):
        """Устун рақамлари («1 2 3»), ишлаб чиқарувчи сарлавҳаси ва долларли варақ ресурс бўлмайди."""
        def build(wb):
            _sheet(wb, "г. Ташкент, сум", [['1. ООО "CERAMICS"'] * 9, ["1", "Раковина", "шт", 22400, "", "", 20000, "", ""]])
            _sheet(wb, "г. Ташкент, доллар США", [["1", "Раковина", "шт", 20, 20, 20, "-", "-", "-"]])
        rows = self.read(build)
        self.assertEqual([(r["sheet"], r["name"], r["price"]) for r in rows], [("г. Ташкент, сум", "Раковина", 20000)])

    def test_region_from_sheet_name(self):
        for title, region in [("Республика Кара, сум", "qoraqalpogiston"), ("г. Ташкент, сум", "toshkent_sh"),
                              ("Ташкентская обл, сум", "toshkent_v"), ("Сырдарьинская о, сум", "sirdaryo")]:
            self.assertEqual(guess_region([title])[0], region, title)
