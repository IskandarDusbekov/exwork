"""Сайтдаги «Расценкалар»: ким нимани кўради, қидирув (ном, шифр — лотинча ҳам), таркиб, Excel, sitemap."""
from io import BytesIO

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from accounts.models import User

from . import harvest as h
from .tests import job, row, screed


def brick(owner):
    return job([
        row(10, "1", "Е0801-002-01", "КЛАДКА СТЕН КИРПИЧНЫХ НАРУЖНЫХ ПРОСТЫХ", "1М3", 1, "WORK_HEADER", "K"),
        row(11, "1.1", "1", "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", 5.4, "MANUAL", "I"),
        row(12, "1.2", "1234", "КИРПИЧ КЕРАМИЧЕСКИЙ", "1000ШТ", 0.394, cat="K"),
    ], owner=owner)


class PublicRassenkaTests(TestCase):
    def setUp(self):
        cache.clear()
        # стяжка — 2 та смета­чида (очиқ), ғишт — 1 та (текширилмаган)
        h.harvest_job(job(screed(), owner=1))
        h.harvest_job(job(screed(mortar=("12104", "РАСТВОР ГОТОВЫЙ КЛАДОЧНЫЙ ТЯЖЕЛЫЙ ЦЕМЕНТНЫЙ")), owner=2))
        h.harvest_job(brick(owner=1))
        self.user = User.objects.create_user("u@test.uz", "Kuchli-parol-2026", first_name="U", last_name="S")

    def tearDown(self):
        cache.clear()

    def test_anon_sees_only_trusted(self):
        r = self.client.get(reverse("rassenka_public"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Е1101-011-01")
        self.assertNotContains(r, "Е0801-002-01")
        self.client.force_login(self.user)
        r = self.client.get(reverse("rassenka_public"))
        self.assertContains(r, "Е0801-002-01")
        self.assertContains(r, "текширилмаган")

    def test_search_name_lowercase_and_latin_shifr(self):
        r = self.client.get(reverse("rassenka_public"), {"q": "стяжек цементных"})
        self.assertContains(r, "Е1101-011-01")
        r = self.client.get(reverse("rassenka_public"), {"q": "E1101-011", "part": "1"})  # лотинча «E»
        self.assertContains(r, "Е1101-011-01")
        self.assertEqual(r["X-Robots-Tag"], "noindex")
        r = self.client.get(reverse("rassenka_public"), {"q": "кровля"})
        self.assertContains(r, "Топилмади")

    def test_book_filter(self):
        self.client.force_login(self.user)
        r = self.client.get(reverse("rassenka_public"), {"book": "Е08"})
        self.assertContains(r, "Е0801-002-01")
        self.assertNotContains(r, "Е1101-011-01")

    def test_rate_page_groups_and_interchangeable_mortar(self):
        r = self.client.get(reverse("rassenka_rate", args=["Е1101-011-01"]))
        self.assertEqual(r.status_code, 200)
        for text in ("Меҳнат", "Машина ва механизмлар", "Материаллар", "39.51", "9.07", "ВОДА"):
            self.assertContains(r, text)
        # иккита сметада икки хил раствор, нормаси бир хил — бир қаторда «ёки»
        self.assertContains(r, "Смета­чилар алмаштиради")
        self.assertContains(r, "РАСТВОР ГОТОВЫЙ КЛАДОЧНЫЙ ТЯЖЕЛЫЙ ЦЕМЕНТНЫЙ")
        self.assertNotIn("X-Robots-Tag", r)

    def test_untrusted_rate_locked_for_anon(self):
        url = reverse("rassenka_rate", args=["Е0801-002-01"])
        r = self.client.get(url)
        self.assertContains(r, "ҳали текширилмаган")
        self.assertNotContains(r, "КИРПИЧ КЕРАМИЧЕСКИЙ")
        self.assertEqual(r["X-Robots-Tag"], "noindex")
        self.client.force_login(self.user)
        self.assertContains(self.client.get(url), "КИРПИЧ КЕРАМИЧЕСКИЙ")

    def test_unknown_rate_404(self):
        self.assertEqual(self.client.get(reverse("rassenka_rate", args=["Е9999-1"])).status_code, 404)

    def test_excel_only_for_logged_in(self):
        url = reverse("rassenka_excel", args=["Е1101-011-01"])
        r = self.client.get(url)
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("login"), r["Location"])
        self.client.force_login(self.user)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(BytesIO(r.content)).active
        values = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
        self.assertIn("Е1101-011-01", values)
        self.assertIn(39.51, values)

    def test_sitemap_lists_trusted_rates_only(self):
        from panel.views_seo import public_pages
        paths = [p for p, *_ in public_pages()]
        self.assertIn(reverse("rassenka_rate", args=["Е1101-011-01"]), paths)
        self.assertNotIn(reverse("rassenka_rate", args=["Е0801-002-01"]), paths)
        self.assertIn(reverse("rassenka_public"), paths)

    def test_rate_limit(self):
        from jobs import views_rassenka as V
        for _ in range(V.RATE_ANON):
            self.client.get(reverse("rassenka_public"), {"q": "стяжк"})
        self.assertEqual(self.client.get(reverse("rassenka_public"), {"q": "стяжк"}).status_code, 429)

    def test_rate_table_copy_and_back(self):
        r = self.client.get(reverse("rassenka_rate", args=["Е1101-011-01"]))
        self.assertContains(r, 'id="xt"')
        self.assertContains(r, "Ҳаммасини нусхалаш")
        self.assertContains(r, 'data-c="1" data-n="ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ" data-u="ЧЕЛ.-Ч" data-v="39.51"')
        self.assertContains(r, "data-back")
        # смета варағи каби: устун рақамлари, алмашадиган раствор — алоҳида «ёки» қатори (йиғиқ), телефонда яшириладиганлар
        self.assertContains(r, '<tr class="xnum">')
        self.assertContains(r, 'data-alt-toggle')
        self.assertContains(r, 'data-alt data-c="12104"')
        self.assertContains(r, '<td class="s" data-m>')

    def test_app_menu_has_bases(self):
        self.client.force_login(self.user)
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, 'title="Расценкалар"')
        self.assertContains(r, 'title="Нархлар каталоги"')
        self.assertContains(r, '<div class="side-cap">Базалар</div>')


class OldUrlTests(TestCase):
    """Эски (хато ёзилган) /rassenka/… манзили /rastsenka/… га доимий йўналтирилади — улашилган ҳаволалар ишлайди."""

    def test_new_path(self):
        self.assertEqual(reverse("rassenka_public"), "/rastsenka/")

    def test_old_list_and_query_redirect(self):
        r = self.client.get("/rassenka/?q=%D0%B1%D0%B5%D1%82%D0%BE%D0%BD&book=E06")
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r["Location"], "/rastsenka/?q=%D0%B1%D0%B5%D1%82%D0%BE%D0%BD&book=E06")

    def test_old_rate_and_excel_redirect(self):
        self.assertEqual(self.client.get("/rassenka/E0601-001-01/")["Location"], "/rastsenka/E0601-001-01/")
        self.assertEqual(self.client.get("/rassenka/E0601-001-01/excel/")["Location"], "/rastsenka/E0601-001-01/excel/")
