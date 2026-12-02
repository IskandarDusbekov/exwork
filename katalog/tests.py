"""Завод нархлари каталоги: листни ўқиш (завод, гуруҳ, ойлар, НДС), юклаш (архив, листлар, вилоят), қидирув."""
import io
import shutil
import tempfile
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from accounts.models import User

from . import reader as R
from . import services as K
from .models import Edition, Firm, Offer, Product, Sheet

PASSWORD = "Parol-12345!"
HEAD = [
    [None, None, None],
    ["№ п/п", "Наименование выпускаемой продукции", "Ед. изм"] + ["Отпускная текущая цена на единицу продукции"] * 6,
    ["№ п/п", "Наименование выпускаемой продукции", "Ед. изм", "с НДС", "с НДС", "с НДС", "без НДС", "без НДС", "без НДС"],
    ["№ п/п", "Наименование выпускаемой продукции", "Ед. изм", "01.05.2026", "01.06.2026", "01.07.2026",
     "01.05.2026", "01.06.2026", "01.07.2026"],
    [str(i) for i in range(1, 10)],
]


def firm_row(t):
    return [t] * 9


def sheet_rows(firm2_rate="15"):
    return HEAD + [
        firm_row('1. ООО "Нукус ТББЗ". (НДС 12%) Руководитель: Ибрагимов А.Б'),
        firm_row("Плиты перекрытий"),
        ["1", "Плиты 1 ПК 63.12-8", "шт", 1120, 1120, 1120, 1000, 1000, 1000],
        ["2", "Плиты 1 ПК 59.12-8", "шт", "-", "-", 2240, "-", "-", 2000],  # фақат охирги ойда
        ["3", "Плиты 1 ПК 48.12-8", "шт", "-", "-", "-", "-", "-", "-"],  # нархсиз
        ["4", "Кабель ВВГнг(А)-LS 3х2,5", "км", 22400, None, None, None, None, None],  # НДС'сизи ҳисобланади
        ["5", "Кабель ВВГнг(А)-LS 3х2,5", "км", 22400, None, None, 21000, None, None],  # такрор, бошқа нарх
        ["6", "Плиты 1 ПК 63.12-8", "шт", 1120, 1120, 1120, 1000, 1000, 1000],  # такрор, ўша нарх
        firm_row("Телефонный аппарат руководителя"),  # гуруҳ (завод эмас)
        firm_row(f'2. OOO "BETON" (НДС {firm2_rate}%) Руководитель: Каримов'),
        ["1", "Плиты 1 ПК 63.12-8", "шт", 1265, 1265, 1265, 1100, 1100, 1100],
        ["2", "Блок 20х20х40", "шт", 5000, 5000, 5000, 4000, 4000, 4000],  # НДС'га мос эмас
    ]


def workbook_bytes(sheets) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ReaderTests(TestCase):
    def test_parse_sheet(self):
        d = R.parse_sheet(sheet_rows(), "г. Ташкент, сум")
        self.assertEqual(d["dates"], ["2026-05-01", "2026-06-01", "2026-07-01"])
        self.assertEqual(d["currency"], "UZS")
        self.assertEqual([f["name"] for f in d["firms"]], ['ООО "Нукус ТББЗ"', 'OOO "BETON"'])
        self.assertEqual([f["nds"] for f in d["firms"]], [0.12, 0.15])
        self.assertEqual(d["firms"][0]["head"], "Ибрагимов А.Б")
        self.assertEqual(d["empty"], 1)
        by = {(o["row"]): o for o in d["offers"]}
        first = by[8]
        self.assertEqual(first["group"], "Плиты перекрытий")
        self.assertEqual(len(first["prices"]), 3)
        self.assertEqual((first["date"], first["gross"], first["net"]), ("2026-07-01", 1120, 1000))
        only_last = by[9]
        self.assertEqual([p[0] for p in only_last["prices"]], ["2026-07-01"])
        calc = by[11]
        self.assertTrue(calc["calc"])
        self.assertAlmostEqual(calc["net"], 20000)
        self.assertEqual(calc["date"], "2026-05-01")
        self.assertEqual(len(d["firms"]), 2)  # «… руководителя» — гуруҳ номи, завод эмас
        self.assertEqual((by[16]["firm"], by[16]["group"]), (1, ""))  # янги завод — гуруҳ бошидан
        self.assertIn("мос эмас", by[17]["warn"])
        self.assertEqual(by[16]["warn"], "")  # 1100 × 1,15 = 1265
        # Excel кўринишидаги ранглар учун тартиб (Excel рақамлари)
        lay = d["layout"]
        self.assertEqual((lay["name"], lay["unit"], lay["start"]), (2, 3, 6))  # 6 — биринчи завод қатори
        self.assertEqual(lay["cols"][0], [4, "gross", "2026-05-01"])
        self.assertEqual(lay["cols"][-1], [9, "net", "2026-07-01"])
        self.assertEqual((lay["firms"], lay["groups"], lay["empty"]), ([6, 15], [7, 14], [10]))

    def test_not_catalog(self):
        with self.assertRaises(R.NotCatalog):
            R.parse_sheet([["Наименование", "Ед. изм", "Цена"], ["Вода", "м3", 760]], "Лист1")

    def test_region_currency_period(self):
        self.assertEqual(R.region_of("Самаркандская о, сум")[0], "samarqand")
        self.assertEqual(R.region_of("Республика Кара, сум")[0], "qoraqalpogiston")
        self.assertEqual(R.region_of("Ташкентская обл, сум")[0], "toshkent_v")
        self.assertEqual(R.region_of("г. Ташкент, доллар США")[0], "toshkent_sh")
        self.assertEqual(R.region_of("Лист1", "Каталог/Андижон.xlsx")[0], "andijon")  # умумий лист — файл номидан
        self.assertEqual(R.region_of("Лист1", "каталог.xlsx")[0], "")
        self.assertEqual(R.currency_of("г. Ташкент, доллар США"), "USD")
        self.assertEqual(R.period_of("Каталог цен РУз 2026 2 квартал.xls"), (2026, 2))
        self.assertEqual(R.period_of("каталог.xls", ["2026-08-01", "2026-09-01"]), (2026, 3))
        self.assertEqual(R.per_base(19128571, "км"), ("м", 19128.571))
        self.assertEqual(R.number("-"), None)
        self.assertEqual(R.number("1 250,5"), 1250.5)


@override_settings(KATALOG_INLINE=True)
class UploadTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.client.force_login(self.admin)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def _upload(self, name, data, status=302):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("panel:katalog_upload"), {"file": SimpleUploadedFile(name, data)})
        self.assertEqual(r.status_code, status, r.content[:500])
        return r

    def test_archive_sheets_regions(self):
        book = workbook_bytes([("г. Ташкент, сум", sheet_rows()), ("Лист1", sheet_rows()),
                               ("Изоҳ", [["Бу каталог эмас"]])])
        usd = workbook_bytes([("Самаркандская о, доллар США", sheet_rows())])
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("usd/samarqand.xlsx", usd)
        arc = io.BytesIO()
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr("Каталог 2026 2 квартал/asosiy.xlsx", book)
            z.writestr("Каталог 2026 2 квартал/ichki.zip", inner.getvalue())
            z.writestr("Каталог 2026 2 квартал/readme.pdf", b"%PDF")
        self._upload("Каталог 2026 2 квартал.zip", arc.getvalue())
        ed = Edition.objects.get()
        self.assertEqual((ed.year, ed.quarter), (2026, 2))
        self.assertEqual(ed.status, Edition.Status.REVIEW)  # «Лист1» — вилоят аниқланмади
        sheets = {s.sheet: s for s in ed.sheets.all()}
        self.assertEqual(set(sheets), {"г. Ташкент, сум", "Лист1", "Изоҳ", "Самаркандская о, доллар США"})
        self.assertEqual(sheets["г. Ташкент, сум"].region, "toshkent_sh")
        self.assertEqual(sheets["г. Ташкент, сум"].region_src, "auto")
        self.assertEqual(sheets["Лист1"].region, "")
        self.assertEqual(sheets["Изоҳ"].n_offers, 0)
        self.assertIn("сарлавҳа", sheets["Изоҳ"].note)
        usd_sh = sheets["Самаркандская о, доллар США"]
        self.assertEqual((usd_sh.region, usd_sh.currency), ("samarqand", "USD"))
        self.assertIn("ichki", usd_sh.file)
        self.assertEqual(Firm.objects.count(), 2)  # бир хил заводлар бир марта
        t = sheets["г. Ташкент, сум"]
        self.assertEqual(t.n_offers, 7)  # нархсиз қатор — n_empty
        self.assertEqual(t.offers.filter(dup=True).count(), 2)

        # вилоятсиз лист қидирувга кирмайди
        self.assertFalse(K.live_offers().filter(sheet=sheets["Лист1"]).exists())
        page = self.client.get(reverse("panel:katalog_edition", args=[ed.pk]))
        self.assertContains(page, "вилоят аниқланмади")
        r = self.client.post(reverse("panel:katalog_region", args=[ed.pk]), {f"region_{sheets['Лист1'].pk}": "buxoro"})
        self.assertEqual(r.status_code, 302)
        ed.refresh_from_db()
        self.assertEqual(ed.status, Edition.Status.READY)
        self.assertEqual(set(Offer.objects.filter(sheet=sheets["Лист1"]).values_list("region", flat=True)), {"buxoro"})
        self.assertEqual(Sheet.objects.get(pk=sheets["Лист1"].pk).region_src, "user")

        # бир хил файл қайта юкланса — янги нашр очилмайди
        self._upload("Каталог 2026 2 квартал.zip", arc.getvalue())
        self.assertEqual(Edition.objects.count(), 1)

        # саҳифалар
        for v in ("xl", "rows"):
            self.assertEqual(self.client.get(reverse("panel:katalog_edition", args=[ed.pk]),
                                             {"s": t.pk, "v": v, "f": "warn"}).status_code, 200)
        xl = self.client.get(reverse("panel:katalog_sheet_xl", args=[t.pk])).json()
        self.assertIn("Нукус", xl["html"])
        self.assertEqual(self.client.get(reverse("panel:katalog")).status_code, 200)

        # қидирув: бир неча завод → паст / медиана / юқори, такрор (ўша нарх) кирмайди
        groups = K.search("плиты 63.12", region="toshkent_sh")
        self.assertEqual(len(groups), 1)
        st = groups[0]["stat"]
        self.assertEqual((st["n"], st["firms"], st["low"], st["high"]), (2, 2, 1000, 1100))
        cab = K.search("ввгнг 3x2.5", region="toshkent_sh")  # лотин «x», нуқта — каталогда «х», вергул
        self.assertEqual(len(cab), 1)
        self.assertEqual(cab[0]["stat"]["n"], 2)  # бошқа нархли такрор — статистикада, белги билан
        self.assertTrue(cab[0]["stat"]["warn"])
        self.assertEqual(cab[0]["base"][0], "м")
        self.assertEqual(len(K.search("плиты 63.12", currency="USD")), 1)
        page = self.client.get(reverse("panel:katalog_search"), {"q": "плиты 63.12"})
        self.assertContains(page, "медиана")

    def test_growth_between_quarters_and_delete(self):
        self._upload("Каталог 2026 1 квартал.xlsx", workbook_bytes([("г. Ташкент, сум", [
            *HEAD[:3], ["№", "Наименование", "Ед. изм", "01.02.2026", "01.03.2026", "01.04.2026",
                        "01.02.2026", "01.03.2026", "01.04.2026"],
            firm_row('1. ООО "Нукус ТББЗ". (НДС 12%) Руководитель: Ибрагимов А.Б'),
            ["1", "Плиты 1 ПК 63.12-8", "шт", 1008, 1008, 1008, 900, 900, 900]])]))
        self._upload("Каталог 2026 2 квартал.xlsx", workbook_bytes([("г. Ташкент, сум", sheet_rows())]))
        q2 = Edition.objects.get(quarter=2)
        g = [x for x in K.search("плиты 63.12") if x["edition"].pk == q2.pk][0]
        self.assertAlmostEqual(g["growth"], 1050 / 900 - 1)
        # «Нархлар»: энг янги нашр, олдингисига нисбатан ўзгариш; паспортда ҳар ой ва ҳар завод
        from katalog import browse as B
        res = B.browse(q2, q="плиты 63.12", region="toshkent_sh")
        it = res["items"][0]
        self.assertEqual(res["prev"].pk, Edition.objects.get(quarter=1).pk)
        self.assertEqual((it["st"]["low"], it["st"]["high"], it["st"]["firms"]), (1000, 1100, 2))
        self.assertAlmostEqual(it["growth"], 1050 / 900 - 1)
        self.assertEqual(len(B.browse(q2, q="плиты 63.12", flag="changed")["items"]), 1)
        page = self.client.get(reverse("panel:katalog_narx"), {"q": "плиты 63.12"})
        self.assertContains(page, "медиана")
        self.assertContains(page, "1-чоракга")
        pas = self.client.get(reverse("panel:katalog_product", args=[it["pk"]]))
        self.assertContains(pas, "Маҳсулот паспорти")
        self.assertContains(pas, "-қатор")
        q1 = Edition.objects.get(quarter=1)
        self.client.post(reverse("panel:katalog_delete", args=[q1.pk]))
        self.assertFalse(Edition.objects.filter(pk=q1.pk).exists())
        self.assertTrue(Product.objects.filter(offers__isnull=False).exists())

    def test_bad_file_fails_with_reason(self):
        self._upload("bosh.xlsx", workbook_bytes([("Лист1", [["Вода", "м3", 760]])]))
        ed = Edition.objects.get()
        self.assertEqual(ed.status, Edition.Status.FAILED)
        self.assertIn("«Каталог цен РУз» нархлари йўқ", ed.progress["error"])
        self.assertIn("«bosh.xlsx» — нарх сарлавҳаси йўқ", ed.progress["error"])

    def test_wage_file_named_and_logged_without_traceback(self):
        """Иш ҳақи жадвали каталог эмас: хабарда номи ва тури, логда — огоҳлантириш (traceback'сиз)."""
        with self.assertLogs("katalog.services", "WARNING") as logs:
            self._upload("Иш хаки 1-квартал 2026й.xlsx", workbook_bytes([("2026 1 кв", [["Разряд", "Ставка"], [1, 1000]])]))
        ed = Edition.objects.get()
        self.assertEqual(ed.status, Edition.Status.FAILED)
        self.assertIn("«Иш хаки 1-квартал 2026й.xlsx» — иш ҳақи жадвали", ed.progress["error"])
        self.assertTrue(all(r.levelname == "WARNING" and not r.exc_info for r in logs.records))

    def test_staff_cannot_change(self):
        staff = User.objects.create_user("st@test.uz", PASSWORD, first_name="S", last_name="T", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse("panel:katalog")).status_code, 200)
        r = self.client.post(reverse("panel:katalog_upload"), {"file": SimpleUploadedFile("a.xlsx", b"x")})
        self.assertEqual(r.status_code, 403)


@override_settings(KATALOG_INLINE=True)
class StorageTests(UploadTests):
    """Тозалаш: асл файллар ўчади, Excel кўриниши ва нархлар қолади."""
    test_archive_sheets_regions = test_growth_between_quarters_and_delete = None
    test_bad_file_fails_with_reason = test_staff_cannot_change = None

    def test_cleanup_keeps_views(self):
        from . import storage
        arc = io.BytesIO()
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr("k/asosiy.xlsx", workbook_bytes([("г. Ташкент, сум", sheet_rows())]))
            z.writestr("k/readme.pdf", b"%PDF" * 1000)
        self._upload("k.zip", arc.getvalue())
        ed = Edition.objects.get()
        n = ed.offers.count()
        src = next(r for r in storage.plan()["rows"] if r["key"] == "src")
        self.assertGreater(src["size"], 4000)
        freed = storage.cleanup(["src", "preview", "orphans"])
        self.assertGreater(freed, 4000)
        views = [K.media() / p for p in ed.sheets.exclude(view_path="").values_list("view_path", flat=True)]
        self.assertTrue(views and all(p.is_file() for p in views))
        self.assertEqual(ed.offers.count(), n)
        self.assertEqual(next(r for r in storage.plan()["rows"] if r["key"] == "src")["size"], 0)
