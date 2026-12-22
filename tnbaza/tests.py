"""TN Qurilish базаси: шифр калитлари, каталог импорти (SQLite ва ZIP), хато файл, Расценка билан боғланиш, панел."""
import os
import shutil
import sqlite3
import tempfile
import zipfile

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from katalog.services import search_text
from rassenka import harvest as h
from rassenka.tests import job, screed
from rassenka.tests_public import brick
from resbase.models import BookName

from . import codes, lookup
from .models import Import, Node
from .parts import BY_KEY, PARTS, ready
from .services import run_import

PASSWORD = "Kuchli-parol-2026"
# id, idparent, haschild, name, tipbook, koda, kodtab, srabot — TN'даги ish_katalogi кўриниши
ROWS = [
    (1, 0, 1, "КМК", None, None, None, None),
    (6, 0, 1, "ШНК", None, None, None, None),
    (2, 0, 1, "Материалы", None, None, None, None),
    (10, 6, 1, "ШНК 4.02.00-04 Общестроительные работы", "H", None, None, None),
    (11, 10, 1, "Е11-Полы", "H", "E11", None, None),
    (12, 11, 1, "01-Полы", "H", "E11", "01", None),
    (13, 12, 2, "E11-1-11 Устройство стяжек", "H", "E11", "E11-1-11", "01. Устройство стяжки.\n02. Уход за бетоном."),
    (14, 12, 2, "E11-1-2 Устройство подстилающих слоев", "H", "E11", "E11-1-2", ""),
    (20, 10, 1, "Е08-Конструкции из кирпича и блоков", "H", "E08", None, None),
    (21, 20, 1, "01-Конструкции из кирпича", "H", "E08", "01", None),
    (22, 21, 2, "E8-1-2 Кладка стен из кирпича", "H", "E08", "E8-1-2", "01. Кладка стен."),
    (30, 1, 1, "Общестроительные работы", "A", None, None, None),
    (31, 30, 2, "E11-1-11 Стяжки (эски)", "A", "E11", "E11-1-11", ""),
    (40, 2, 2, "382182-", "D", None, "382182", None),
    (99, 555, 2, "Отасиз тугун", "H", "E11", "E11-9-9", ""),  # отаси йўқ — ташланади
]


def make_db(folder, rows=ROWS) -> str:
    path = os.path.join(folder, "tnqurilish_baza.sqlite")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ish_katalogi (id INTEGER, idparent INTEGER, haschild INTEGER, olitem INTEGER, name TEXT,"
                " vlojen TEXT, tipbook TEXT, koda TEXT, kodraz TEXT, kodpraz TEXT, kodv TEXT, kodtab TEXT, srabot TEXT,"
                " kodtabindex TEXT)")
    con.executemany("INSERT INTO ish_katalogi (id, idparent, haschild, name, tipbook, koda, kodtab, srabot)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()
    return path


class TmpMixin:
    def setUp(self):
        super().setUp()
        cache.clear()
        self.tmp = tempfile.mkdtemp()
        self.db = make_db(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        cache.clear()
        super().tearDown()


class CodesTests(TestCase):
    def test_table_keys_match_between_tn_and_smeta(self):
        self.assertEqual(codes.table_key("E8-3-1"), "Е8-3-1")
        self.assertEqual(codes.rate_table_key("Е08-03-001-07"), "Е8-3-1")
        self.assertEqual(codes.rate_table_key("Е0803-001-07"), "Е8-3-1")
        self.assertEqual(codes.rate_table_key("Ц0802-472-1"), "Ц8-2-472")
        self.assertEqual(codes.rate_table_key("Е65-1-1"), "Е65-1")  # таъмирлаш: тўплам-жадвал-қатор
        self.assertEqual(codes.rate_table_key("Е310-1005"), "")  # юк ташиш — жадвалга етмайди
        self.assertEqual(codes.rate_table_key("матн"), "")
        self.assertEqual(codes.book_key("E8"), "Е08")
        self.assertEqual(codes.book_key("У1"), "У01")


class PartsTests(TestCase):
    def test_registry_is_consistent(self):
        self.assertEqual(len({p.key for p in PARTS}), len(PARTS))
        self.assertEqual([p.num for p in PARTS], sorted(p.num for p in PARTS))
        self.assertIn("katalog", [p.key for p in ready()])
        for p in ready():  # тайёр бўлимнинг модули ва run() функцияси бор
            import importlib
            self.assertTrue(callable(importlib.import_module(f"tnbaza.parts.{p.module}").run))


class KatalogImportTests(TmpMixin, TestCase):
    def test_import_builds_tree(self):
        imp, = run_import(self.db, ["katalog"])
        self.assertEqual(imp.status, Import.Status.OK, imp.error)
        self.assertEqual(imp.rows, len(ROWS) - 1)  # отасиз тугун ташланди
        self.assertFalse(Node.objects.filter(pk=99).exists())
        t = Node.objects.get(pk=13)
        self.assertEqual((t.kind, t.root, t.book, t.code, t.key, t.depth), ("table", "shnk", "Е11", "E11-1-11", "Е11-1-11", 4))
        self.assertEqual(t.name, "Устройство стяжек")  # код номдан олинди
        self.assertIn(search_text("уход за бетоном"), t.search)
        self.assertEqual(Node.objects.get(pk=31).root, "kmk")
        res = Node.objects.get(pk=40)
        self.assertEqual((res.root, res.key), ("res", ""))  # ресурс — расценкага уланмайди
        # бир ота остида рақам бўйича: E11-1-2 олдин, E11-1-11 кейин
        self.assertLess(Node.objects.get(pk=14).pos, Node.objects.get(pk=13).pos)
        self.assertEqual(imp.stats["shnk_tables"], 3)

    def test_reimport_replaces(self):
        run_import(self.db, ["katalog"])
        db2 = make_db(tempfile.mkdtemp(dir=self.tmp), ROWS[:4])
        imp, = run_import(db2, ["katalog"])
        self.assertEqual(imp.rows, 4)
        self.assertEqual(Node.objects.count(), 4)

    def test_zip_is_accepted(self):
        zpath = os.path.join(self.tmp, "TNQurilish_sqlite.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            z.write(self.db, "tnqurilish_baza.sqlite")
        imp, = run_import(zpath, ["katalog"])
        self.assertEqual(imp.status, Import.Status.OK, imp.error)

    def test_bad_files_give_clear_error(self):
        junk = os.path.join(self.tmp, "x.sqlite")
        with open(junk, "wb") as f:
            f.write(b"not a database")
        imp, = run_import(junk, ["katalog"])
        self.assertEqual(imp.status, Import.Status.FAILED)
        self.assertIn("SQLite база эмас", imp.error)
        empty = os.path.join(self.tmp, "empty.sqlite")
        sqlite3.connect(empty).execute("CREATE TABLE t (a)").connection.close()
        imp, = run_import(empty, ["katalog"])
        self.assertIn("ish_katalogi", imp.error)
        imp, = run_import(self.db, ["koeff"])  # ҳали қилинмаган бўлим
        self.assertIn("ҳали қилинмаган", imp.error)
        imp, = run_import(self.db, ["normalar"])  # базада нормалар жадвали йўқ
        self.assertIn("normalar_ish", imp.error)
        imp, = run_import(self.db, ["dopolnenie"])  # SQLite'да китоб йўқ
        self.assertIn("ДОПОЛНЕНИЕ китоблари", imp.error)
        self.assertFalse(Node.objects.exists())

    def test_lookup(self):
        self.assertIsNone(lookup.table_for("Е1101-011-01"))  # каталог йўқ — бузилмайди
        run_import(self.db, ["katalog"])
        t = lookup.table_for("Е1101-011-01")
        self.assertEqual(t["node"].pk, 13)  # ШНК олдин
        self.assertEqual([n.pk for n in t["others"]], [31])  # эски КМК — қўшимча
        self.assertEqual([p.pk for p in t["path"]], [6, 10, 11, 12])
        self.assertEqual(lookup.book_titles(), {"Е11": "Полы", "Е08": "Конструкции из кирпича и блоков"})


class PanelTests(TmpMixin, TestCase):
    def setUp(self):
        super().setUp()
        h.harvest_job(job(screed(), owner=1))  # Е1101-011-01
        h.harvest_job(brick(owner=1))  # Е0801-002-01
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.staff = User.objects.create_user("staff@test.uz", PASSWORD, first_name="S", last_name="T", is_staff=True)
        self.user = User.objects.create_user("u@test.uz", PASSWORD, first_name="U", last_name="S")

    def _upload(self):
        with open(self.db, "rb") as f:
            return self.client.post(reverse("panel:tnbaza_upload"), {
                "file": SimpleUploadedFile("tnqurilish_baza.sqlite", f.read()), "part": ["katalog"]}, follow=True)

    def test_hidden_from_plain_user(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("panel:tnbaza")).status_code, 404)
        self.assertEqual(self.client.get(reverse("panel:tnbaza_katalog")).status_code, 404)

    def test_staff_sees_parts_but_cannot_upload(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("panel:tnbaza"))
        for p in PARTS:
            self.assertContains(r, p.title)
        self.assertContains(r, "фақат суперфойдаланувчига")
        self._upload()
        self.assertFalse(Node.objects.exists())

    def test_upload_browse_and_rassenka_link(self):
        self.client.force_login(self.admin)
        r = self._upload()
        self.assertContains(r, "ёзув олинди")
        self.assertEqual(Node.objects.count(), len(ROWS) - 1)
        # каталог: илдиздан жадвалгача, қидирув — сўз ва код бўйича
        self.assertContains(self.client.get(reverse("panel:tnbaza_katalog")), "ШНК")
        r = self.client.get(reverse("panel:tnbaza_katalog"), {"n": 12})
        self.assertContains(r, "Устройство стяжек")
        self.assertContains(r, "1 та расценка")
        self.assertContains(self.client.get(reverse("panel:tnbaza_katalog"), {"q": "стяжек"}), "E11-1-11")
        self.assertContains(self.client.get(reverse("panel:tnbaza_katalog"), {"q": "Е1101-011-01"}), "Устройство стяжек")
        self.assertContains(self.client.get(reverse("panel:tnbaza_katalog"), {"q": "кладка"}), "E8-1-2")
        # расценка саҳифасида — жадвал номи ва иш таркиби
        r = self.client.get(reverse("panel:rassenka_rate", args=["Е1101-011-01"]))
        self.assertContains(r, "ШНК каталогида")
        self.assertContains(r, "Уход за бетоном")
        # расценкалар рўйхати: шу жадвалдагилар
        r = self.client.get(reverse("panel:rassenka"), {"tn": "E11-1-11"})
        self.assertContains(r, "Е1101-011-01")
        self.assertNotContains(r, "Е0801-002-01</a>")

    def test_fill_book_names_from_tn(self):
        BookName.objects.create(key="Е08", name="Ғишт (ўзим ёздим)")
        run_import(self.db, ["katalog"])
        self.client.force_login(self.admin)
        r = self.client.get(reverse("panel:rassenka_books"))
        self.assertContains(r, "TN каталогидан тўлдириш")
        self.client.post(reverse("panel:rassenka_books"), {"fill_tn": "1"})
        names = dict(BookName.objects.values_list("key", "name"))
        self.assertEqual(names["Е11"], "Полы")
        self.assertEqual(names["Е08"], "Ғишт (ўзим ёздим)")  # админ ёзгани ўзгармади


# ===================== 2-бўлим: ДОПОЛНЕНИЕ =====================
def dop_html() -> bytes:
    """Ҳақиқий ҳужжат тузилишидаги кичик намуна (Word HTML, cp1251)."""
    def table(rows):
        return "<table>" + "".join("<tr>" + "".join(
            f'<td colspan="{c[1]}">{c[0]}</td>' if isinstance(c, tuple) else f"<td>{c}</td>" for c in r) + "</tr>"
            for r in rows) + "</table>"
    head = ["Код ресурса", "Наименование элементов затрат", "Ед. измер."]
    body = "".join([
        "<p>ДОПОЛНЕНИЕ К НОРМАМ</p><p>ШНК 4.02.11-04</p><p>ПОЛЫ</p>",
        "<p>Таблица 11-01-011 Устройство стяжек</p>",
        "<p>Состав работ:</p><p>01. Устройство стяжки.</p><p>02. Уход за бетоном.</p>",
        "<p>Измеритель: 100 м</p><p>2</p><p>стяжки</p>",
        "<p>Устройство стяжек толщиной:</p>",
        table([["11-01-011-01", "20 мм"], ["11-01-011-02", "30 мм"]]),
        table([head + ["11-01-011-01", "11-01-011-02"],
               ["1", "Затраты труда рабочих-строителей", "чел.-ч", "39,51", "41,2"],
               ["2", "Затраты труда машинистов", "чел.-ч", "0,5", "0,6"],
               [("3 МАШИНЫ И МЕХАНИЗМЫ", 5)],
               ["02257", "Растворонасосы", "маш.-ч", "0,1", "-"],
               [("4 МАТЕРИАЛЫ", 5)],
               ["М 45049", "Раствор цементный", "м3", "2,04", "П"],
               # жадвал ичида янги сарлавҳа — бошқа нормалар
               head + ["11-01-011-03", ""],
               ["1", "Затраты труда рабочих-строителей", "чел.-ч", "50", ""]]),
        "<p>ШНК 4.17.08-07</p><p>Таблица 08-01-025</p><p>Подстанции комплектные</p><p>Измеритель: 1 шт</p>",
        table([head + ["08-01-025-01"], ["1", "Затраты труда рабочих-строителей", "чел.-ч", "10"]]),
        # тузатиш: эски вариант олинмайди, янгиси «fix»
        "<p>ШНК 4.02.11-04</p><p>Таблица 11-01-011</p><p>Устройство стяжек</p><p>Напечатано:</p>",
        table([head + ["11-01-011-01"], ["1", "Затраты труда рабочих-строителей", "чел.-ч", "99"]]),
        "<p>Следует читать:</p>",
        table([head + ["11-01-011-01"], ["1", "Затраты труда рабочих-строителей", "чел.-ч", "40"]]),
        "<p>Таблица 12-01-017</p><p>Устройство выравнивающих стяжек</p><p>Исключить:</p>",
        table([head + ["12-01-017-01"], [("4 МАТЕРИАЛЫ", 4)], ["М 45049", "Песок", "м3", "3,06"]]),
    ])
    return f"<html><body>{body}</body></html>".encode("cp1251")


def make_books(folder, with_db=None, name="TNQurilish_kitoblar.zip", dop_name="0001 ДОПОЛНЕНИЕ 01.mht") -> str:
    path = os.path.join(folder, name)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"kutubxona/{dop_name}", dop_html())
        z.writestr("kutubxona/0002 E1-1-156 Разработка.rtf", b"{\\rtf1}")  # бошқа китоб — олинмайди
        if with_db:
            z.write(with_db, "data/tnqurilish_baza.sqlite")
    return path


class DopReadTests(TestCase):
    def test_parse_document(self):
        from . import dopread, mht
        r = dopread.parse(mht.read(dop_html()), 1)
        by = {(n["code"], n["change"]): n for n in r["norms"]}
        n1 = by[("11-01-011-01", "")]
        self.assertEqual((n1["letter"], n1["table"], n1["unit"]), ("Е", "11-01-011", "100 м2 стяжки"))
        self.assertEqual(n1["name"], "Устройство стяжек толщиной: 20 мм")
        self.assertIn("Уход за бетоном", n1["works"])
        res = {x["name"]: x for x in n1["res"]}
        self.assertEqual(str(res["Затраты труда рабочих-строителей"]["norma"]), "39.51")
        self.assertEqual(res["Растворонасосы"]["cat"], "J")
        self.assertEqual(res["Раствор цементный"]["cat"], "K")
        n2 = {x["name"]: x for x in by[("11-01-011-02", "")]["res"]}
        self.assertNotIn("Растворонасосы", n2)  # «-» — шу нормада йўқ
        self.assertEqual((n2["Раствор цементный"]["norma"], n2["Раствор цементный"]["raw"]), (None, "П"))
        self.assertEqual(len(by[("11-01-011-03", "")]["res"]), 1)  # ички сарлавҳадан кейингиси — алоҳида норма
        self.assertEqual(by[("08-01-025-01", "")]["letter"], "Ц")  # «ШНК 4.17» — монтаж
        fix = by[("11-01-011-01", "fix")]
        self.assertEqual([str(x["norma"]) for x in fix["res"]], ["40"])  # «Напечатано» (99) олинмади
        self.assertEqual(r["skipped"], 1)
        self.assertEqual(by[("12-01-017-01", "excl")]["res"][0]["name"], "Песок")


class DopImportTests(TmpMixin, TestCase):
    def test_import_from_books_zip(self):
        path = make_books(self.tmp)
        imp, = run_import(path, ["dopolnenie"])
        self.assertEqual(imp.status, Import.Status.OK, imp.error)
        from .models import DopNorm
        n = DopNorm.objects.get(key="Е11-1-11-1", change="")
        self.assertEqual((n.shifr, n.book, n.table_key, n.dop, n.n_res), ("Е11-01-011-01", "Е11", "Е11-1-11", 1, 4))
        self.assertFalse(n.current)  # тузатилгани амалдаги
        self.assertTrue(DopNorm.objects.get(key="Е11-1-11-1", change="fix").current)
        self.assertEqual(imp.stats["fixed"], 1)
        self.assertEqual(imp.stats["partial"], 1)

    def test_cp437_zip_names(self):
        """Windows архиви: кирилл ном UTF-8 белгисиз — cp437 бўлиб ўқилади, тикланади."""
        from .source import zip_name
        info = zipfile.ZipInfo("x")
        info.filename, info.flag_bits = "kutubxona/0650 ДОПОЛНЕНИЕ 06.mht".encode("utf-8").decode("cp437"), 0
        self.assertEqual(zip_name(info), "kutubxona/0650 ДОПОЛНЕНИЕ 06.mht")

    def test_one_zip_for_both_parts(self):
        """tnqurilish-data.zip: база ва китоблар бир файлда — иккала бўлим ҳам шундан олинади."""
        path = make_books(self.tmp, with_db=self.db, name="tnqurilish-data.zip", dop_name="0650 ДОПОЛНЕНИЕ 06.mht")
        done = run_import(path, ["katalog", "dopolnenie"])
        self.assertEqual([i.status for i in done], [Import.Status.OK] * 2, [i.error for i in done])
        from .models import DopNorm
        self.assertEqual(set(DopNorm.objects.values_list("dop", flat=True)), {6})

    def test_compare_with_rate(self):
        h.harvest_job(job(screed(), owner=1))  # Е1101-011-01 — стяжка
        run_import(make_books(self.tmp), ["dopolnenie"])
        from rassenka.models import Rate
        d = lookup.dop_for("Е1101-011-01")
        self.assertEqual(d["norm"].change, "fix")
        cmp = lookup.compare(Rate.objects.get(shifr="Е1101-011-01"), d["norm"])
        self.assertEqual(sum(cmp[k] for k in ("same", "diff", "theirs", "ours")), len(cmp["rows"]))
        self.assertTrue(cmp["rows"])
        self.assertIsNone(lookup.dop_for("Е9999-1-1"))

    def test_res_key(self):
        self.assertEqual(codes.res_key("01940", "Экскаваторы"), codes.res_key("1940", "ЭКСКАВАТОРЫ"))
        self.assertEqual(codes.res_key("С 2263"), codes.res_key("2263"))
        self.assertEqual(codes.res_key("2", "Затраты труда машинистов", "I"), codes.res_key("3", "ЗАТРАТЫ ТРУДА МАШИНИСТОВ"))


class DopPanelTests(TmpMixin, TestCase):
    def setUp(self):
        super().setUp()
        h.harvest_job(job(screed(), owner=1))
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.user = User.objects.create_user("u@test.uz", PASSWORD, first_name="U", last_name="S")

    def test_upload_list_detail_and_rate_page(self):
        self.client.force_login(self.admin)
        with open(make_books(self.tmp), "rb") as f:
            r = self.client.post(reverse("panel:tnbaza_upload"), {
                "file": SimpleUploadedFile("TNQurilish_kitoblar.zip", f.read()), "part": ["dopolnenie"]}, follow=True)
        self.assertContains(r, "ёзув олинди")
        r = self.client.get(reverse("panel:tnbaza_dop"))
        self.assertContains(r, "Е11-01-011-01")
        self.assertContains(r, "Ц08-01-025-01")
        r = self.client.get(reverse("panel:tnbaza_dop"), {"rate": "no"})
        self.assertNotContains(r, "Е11-01-011-01</a>")
        r = self.client.get(reverse("panel:tnbaza_dop"), {"q": "Е11-01-011"})
        self.assertContains(r, "Е11-01-011-02")
        self.assertNotContains(r, "Ц08-01-025-01")
        from .models import DopNorm
        n = DopNorm.objects.get(key="Е11-1-11-1", current=True)
        r = self.client.get(reverse("panel:tnbaza_dop_norm", args=[n.pk]))
        self.assertContains(r, "Расценка базаси билан солиштириш")
        self.assertContains(r, "Тузатилган")
        r = self.client.get(reverse("panel:rassenka_rate", args=["Е1101-011-01"]))
        self.assertContains(r, "ДОПОЛНЕНИЕ 1 нормаси")

    def test_hidden_from_plain_user(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("panel:tnbaza_dop")).status_code, 404)


# ===================== 3-бўлим: қисман ШНК нормалари =====================
def add_normalar(path):
    """TN экспортидаги каби: нормалар, ресурслар (фақат код), ресурс луғати, ишлар бирлиги."""
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE normalar_ish (kod INTEGER, kodeindex TEXT, tipbook TEXT, kode TEXT, namep TEXT, kodi TEXT);
        CREATE TABLE normalar_resurs (kod INTEGER, kodm TEXT, kodtm TEXT, normar REAL, kode TEXT, kodr TEXT);
        CREATE TABLE resurs_kodlari (kod INTEGER, kodm TEXT, tip TEXT, kodr TEXT);
        CREATE TABLE resurs_lugati (resurs_kodi TEXT, asos_kodi TEXT, nomi TEXT, birlik TEXT);
        CREATE TABLE ish_normalari (ish_kodi TEXT, ish_birligi TEXT);
    """)
    con.executemany("INSERT INTO normalar_ish VALUES (?, ?, ?, ?, ?, ?)", [
        (1, "E11-01-011-01", "H", "E11-1-11-1", "УСТРОЙСТВО СТЯЖЕК ЦЕМЕНТНЫХ ТОЛЩИНОЙ 20 ММ", "035"),
        (2, "E11-01-011-02", "H", "E11-1-11-2", "УСТРОЙСТВО СТЯЖЕК ЦЕМЕНТНЫХ ТОЛЩИНОЙ 30 ММ", "035"),  # бирлиги — kodi'дан
        (3, "С101-1", "D", "С101-1", "ЦЕМЕНТ", "006"),  # материал қатори, ресурси йўқ — олинмайди
    ])
    con.executemany("INSERT INTO normalar_resurs VALUES (?, ?, ?, ?, ?, ?)", [
        (1, None, None, 39.51, "E11-1-11-1", "000001"),
        (2, None, "С", 9.07, "E11-1-11-1", "000404"),
        (3, None, "С", 3.6, "E11-1-11-1", "009210"),  # сметада «9219 ВОДА» — номи бўйича жуфтланади
        (4, None, "С", 1.0, "E11-1-11-1", "077777"),  # луғатда йўқ
        (5, None, None, 41.2, "E11-1-11-2", "000001"),
    ])
    con.execute("INSERT INTO resurs_kodlari VALUES (1, 'С204-1', 'M', '000404')")
    con.executemany("INSERT INTO resurs_lugati VALUES (?, ?, ?, ?)", [
        ("000001", "", "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ-Ч"),
        ("000404", "С204-1", "ВИБРАТОРЫ ПОВЕРХНОСТНЫЕ", "МАШ-Ч"),
        ("009210", "", "ВОДА", "М3")])
    con.execute("INSERT INTO ish_normalari VALUES ('E11-01-011-01', '100М2')")
    con.commit()
    con.close()
    return path


class ShnkImportTests(TmpMixin, TestCase):
    def test_import_names_units_and_compare(self):
        imp, = run_import(add_normalar(self.db), ["normalar"])
        self.assertEqual(imp.status, Import.Status.OK, imp.error)
        from .models import ShnkNorm
        self.assertEqual(ShnkNorm.objects.count(), 2)
        n1, n2 = ShnkNorm.objects.order_by("pos")
        self.assertEqual((n1.shifr, n1.book, n1.table_key, n1.unit, n1.unit_guess), ("Е11-01-011-01", "Е11", "Е11-1-11", "100М2", False))
        self.assertEqual((n2.unit, n2.unit_guess), ("100М2", True))
        res = list(n1.res.all())
        self.assertEqual([r.category for r in res], ["I", "J", "K", "K"])
        self.assertEqual((res[1].alt, res[1].name), ("С204-1", "ВИБРАТОРЫ ПОВЕРХНОСТНЫЕ"))
        self.assertEqual(res[3].name, "")
        self.assertEqual((imp.stats["no_res"], imp.stats["res_named"], imp.stats["unit_guess"]), (1, 4, 1))

        h.harvest_job(job(screed(water=3.5), owner=1))
        from rassenka.models import Rate
        cmp = lookup.compare(Rate.objects.get(shifr="Е1101-011-01"), lookup.shnk_for("Е1101-011-01"))
        by = {r["name"]: r for r in cmp["rows"]}
        self.assertEqual(by["ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ"]["state"], "same")
        self.assertEqual(by["ВИБРАТОРЫ ПОВЕРХНОСТНЫЕ"]["state"], "same")  # «000404» = «404»
        self.assertTrue(by["ВОДА"]["by_name"])  # код бошқа (9210 / 9219), номи бир хил
        self.assertEqual(by["ВОДА"]["state"], "diff")  # 3.6 / 3.5
        self.assertEqual(by["(номи топилмади)"]["state"], "theirs")
        self.assertEqual(cmp["ours"], 1)  # раствор — фақат сметада

    def test_panel_pages(self):
        run_import(add_normalar(self.db), ["normalar"])
        h.harvest_job(job(screed(), owner=1))
        admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.client.force_login(admin)
        r = self.client.get(reverse("panel:tnbaza_shnk"))
        self.assertContains(r, "Е11-01-011-02")
        r = self.client.get(reverse("panel:tnbaza_shnk"), {"rate": "yes"})
        self.assertContains(r, "Е11-01-011-01")
        self.assertNotContains(r, "Е11-01-011-02")
        from .models import ShnkNorm
        r = self.client.get(reverse("panel:tnbaza_shnk_norm", args=[ShnkNorm.objects.get(key="Е11-1-11-1").pk]))
        self.assertContains(r, "Расценка базаси билан солиштириш")
        self.assertContains(r, "номи топилмади")
        r = self.client.get(reverse("panel:rassenka_rate", args=["Е1101-011-01"]))
        self.assertContains(r, "ШНК нормаси (TN базаси)")
        user = User.objects.create_user("u@test.uz", PASSWORD, first_name="U", last_name="S")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("panel:tnbaza_shnk")).status_code, 404)


# ===================== 4-бўлим: техник қисмлар =====================
TEX_E11 = "\ufeff" + "\n".join([
    "ШНК 4",
    " ШНК 4.02.11-04 Сборники элементных ресурсных сметных норм. Сборник 11 \"Полы\".",
    " Взамен",
    "  КМК 4.02.11-96",
    " Техническая часть",
    "   1. Общие указания",
    " 1.1. Настоящие нормы предназначены для определения потребности в ресурсах.",
    " 1.4. При устройстве стяжек (табл. 01-011 нормы 1, 3, 5) для учета агрессии грунта следует добавлять:",
    " – к затратам труда рабочих – 1,09 чел.-ч;",
    "    Внесены  ОАО",
    " «Узшахарсозлик ЛИТИ»",
    " 1.5. Нормы 1-100 табл. 99-999 не применяются.",  # 99-999 — каталогда йўқ, ҳавола олинмайди
    " 2. Правила исчисления объемов работ",
    " 2.1. Площадь полов определяется между внутренними гранями стен.",
    " 3. Коэффициенты к нормам",
    " Условия применения",
    " \t  Номер",
    " \t  1. Ремонт полов",
    " \t  К затратам труда",
    " \t  1,15",
    " \t  К эксплуатации машин",
    " \t  1,25",
    " 3.1. При производстве работ в зимнее время применять коэффициент 1,2.",
])


class TexReadTests(TestCase):
    def test_parse(self):
        from . import texread
        r = texread.parse(TEX_E11, "Е", "11")
        self.assertEqual((r["shnk"], r["replaces"], r["letter"]), ("ШНК 4.02.11-04", "КМК 4.02.11-96", "Е"))
        by = {b["num"]: b for b in r["blocks"] if b["num"]}
        self.assertEqual(by["1.4"]["refs"], ["Е11-1-11"])
        self.assertIn("1,09 чел.-ч", by["1.4"]["text"])
        self.assertNotIn("Узшахарсозлик", by["1.4"]["text"])  # саҳифа қолдиғи олиб ташланди
        self.assertEqual(by["1.4"]["section"], "1. Общие указания")
        self.assertEqual(by["2.1"]["section"], "2. Правила исчисления объемов работ")
        table = by["Жадвал"]  # «Таблица» сўзисиз жадвал, катаклари йиғилган
        self.assertEqual(table["kind"], "table")
        self.assertIn("Условия применения · Номер", table["text"])
        self.assertIn("1,15", table["text"])
        self.assertTrue(by["3.1"]["coef"])
        self.assertEqual(by["3.1"]["section"], "3. Коэффициенты к нормам")
        self.assertFalse(by["1.1"]["coef"])


def make_tex_zip(folder, db=None) -> str:
    path = os.path.join(folder, "tnqurilish-data.zip")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("data/kitoblar/texnik_qism/Е11-Полы.txt", TEX_E11.encode("utf-8"))
        z.writestr("data/kitoblar/texnik_qism/ШНК 4.02.00-04 Общестроительные работы.txt",
                   "ШНК 4.02.00-04\n 1.1. При реконструкции к нормам табл. 11-01-011 применять коэффициент 1,15.".encode("utf-8"))
        z.writestr("data/kitoblar/boshqa/Е12-Кровля.txt", b"1.1. bu texnik qism emas")  # бошқа папка — олинмайди
        if db:
            z.write(db, "data/tnqurilish_baza.sqlite")
    return path


class TexImportTests(TmpMixin, TestCase):
    def test_import_links_and_rate_page(self):
        path = make_tex_zip(self.tmp, db=self.db)
        done = run_import(path, ["katalog", "texqism"])
        self.assertEqual([i.status for i in done], [Import.Status.OK] * 2, [i.error for i in done])
        from .models import TexDoc, TexRef
        docs = list(TexDoc.objects.order_by("pos"))
        self.assertEqual([(d.kind, d.book) for d in docs], [("general", ""), ("book", "Е11")])
        self.assertEqual((docs[1].title, docs[1].shnk, docs[1].replaces), ("Полы", "ШНК 4.02.11-04", "КМК 4.02.11-96"))
        # ҳаволалар фақат каталогда бор жадвалларга: Е11-1-11 (ROWS'да бор), 99-999 эмас
        self.assertEqual(set(TexRef.objects.values_list("table_key", flat=True)), {"Е11-1-11"})
        self.assertEqual(TexRef.objects.count(), 2)  # Е11 1.4 ва умумий ШНК'даги «11-01-011»
        t = lookup.tex_for("Е1101-011-01")
        self.assertEqual(t["doc"].book, "Е11")
        self.assertEqual(len(t["points"]), 2)

        h.harvest_job(job(screed(), owner=1))
        admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.client.force_login(admin)
        r = self.client.get(reverse("panel:rassenka_rate", args=["Е1101-011-01"]))
        self.assertContains(r, "Техник қисмда")
        self.assertContains(r, "агрессии грунта")
        r = self.client.get(reverse("panel:tnbaza_tex"), {"d": docs[1].pk})
        self.assertContains(r, "Общие указания")
        self.assertContains(r, "Е11-1-11")
        r = self.client.get(reverse("panel:tnbaza_tex"), {"q": "зимнее"})
        self.assertContains(r, "1 та банд топилди")
        r = self.client.get(reverse("panel:tnbaza_tex"), {"q": "Е11-01-011"})
        self.assertContains(r, "2 та банд топилди")
        r = self.client.get(reverse("panel:tnbaza_tex"), {"d": docs[1].pk, "coef": "1"})
        self.assertContains(r, "зимнее время")
        self.assertNotContains(r, "Площадь полов")
        user = User.objects.create_user("u@test.uz", PASSWORD, first_name="U", last_name="S")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("panel:tnbaza_tex")).status_code, 404)

    def test_books_zip_without_tex_gives_clear_error(self):
        imp, = run_import(make_books(self.tmp), ["texqism"])
        self.assertIn("техник қисмлар", imp.error)


# ===================== TN → Муҳандис AI (tnbaza/aiseek.py) =====================
from unittest import mock  # noqa: E402

from django.test import override_settings  # noqa: E402

from ai import provider  # noqa: E402
from rassenka.tests_ai import AI_ON, rate, reply  # noqa: E402

PICK = {"pick": [{"shifr": "Е1101-011-01", "why": "Стяжка 20 мм."}], "ask": "", "options": [], "note": ""}
QUICK_TN = {"answer": "Агрессив грунтда стяжкага битум мастика ва қўшимча меҳнат қўшилади.", "points": [],
            "ask": "", "options": [], "followups": []}


@override_settings(**{**AI_ON, "AI_QUICK": "members", "AI_TN": "admin"})
class AiTnTests(TmpMixin, TestCase):
    def setUp(self):
        super().setUp()
        run_import(make_tex_zip(self.tmp, db=self.db), ["katalog", "texqism"])
        rate("Е1101-011-01", "УСТРОЙСТВО СТЯЖЕК ЦЕМЕНТНЫХ ТОЛЩИНОЙ 20 ММ", unit="100 М2", book="Е11")
        rate("Е1101-011-02", "УСТРОЙСТВО СТЯЖЕК ЦЕМЕНТНЫХ ТОЛЩИНОЙ 30 ММ", unit="100 М2", book="Е11")
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.user = User.objects.create_user("u@test.uz", PASSWORD, first_name="U", last_name="S")

    def ask(self, q, chat="t1"):
        with mock.patch.object(provider, "complete", return_value=reply(PICK if "тушунтир" not in q else QUICK_TN)) as m:
            r = self.client.post(reverse("rassenka_ai"), {"q": q, "chat": chat})
        return r, m

    def test_switch(self):
        from . import aiseek
        self.assertTrue(aiseek.allowed(self.admin))
        self.assertFalse(aiseek.allowed(self.user))
        with override_settings(AI_TN="members"):
            self.assertTrue(aiseek.allowed(self.user))
        with override_settings(AI_TN="off"):
            self.assertFalse(aiseek.allowed(self.admin))
        from django.contrib.auth.models import AnonymousUser
        self.assertFalse(aiseek.allowed(AnonymousUser()))

    def test_rate_pick_uses_works_and_shows_official_source(self):
        self.client.force_login(self.admin)
        r, m = self.ask("стяжка цементная")
        self.assertTrue(m.called)
        self.assertIn("иш: Устройство стяжки; Уход за бетоном", m.call_args.args[1])  # каталогдан иш таркиби
        self.assertContains(r, "Расмий манба — Е1101-011-01")
        self.assertContains(r, "агрессии грунта")  # Е11 техник қисмининг 1.4-банди шу жадвални тилга олади

    def test_plain_member_gets_no_tn_when_admin_only(self):
        self.client.force_login(self.user)
        r, m = self.ask("стяжка цементная")
        self.assertTrue(m.called)
        self.assertNotIn("иш:", m.call_args.args[1])
        self.assertNotContains(r, "Расмий манба")

    def test_general_question_grounded_on_tex_points(self):
        from . import aiseek
        hits = aiseek.find_points("стяжка агрессия грунта")
        self.assertEqual([(h.point.doc.book, h.point.num) for h in hits][:1], [("Е11", "1.4")])
        self.assertEqual(aiseek.find_points("бетон"), [])  # битта сўз — мавзу аниқ эмас
        self.assertIn("зимн", aiseek._translate("qishda qanday koeffitsient qo'llanadi"))
        # фақат умумий сўзлар («коэффициент», «условия») — мавзу йўқ: банд олинмайди
        self.assertEqual(aiseek.find_points("qanday koeffitsiyent qo'llanadi"), [])
        # мавзу сўзи («агрессия») бўлмаган банд — умумий сўзлар мос келса ҳам олинмайди
        self.assertEqual(aiseek.find_points("tor sharoitda koeffitsiyent"), [])
        from ai import router
        self.assertEqual(router.route("tor sharoitda ishlash koeffitsiyenti").intent, "savol")
        self.assertEqual(router.route("расценка коэффициент").intent, "rassenka")
        self.client.force_login(self.admin)
        r, m = self.ask("тушунтир: стяжка агрессия грунта")
        self.assertIn("ШНК техник қисми: Е11 Полы", m.call_args.args[1])
        self.assertContains(r, "ШНК техник қисми: Е11 Полы")  # жавоб остида манба
        from ai.models import Call
        self.assertTrue(Call.objects.filter(answer__tn__isnull=False).exclude(answer__tn=[]).exists())
