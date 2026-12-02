"""Сайтдаги очиқ «Нархлар каталоги» (/katalog/): фақат очиқ нашр, ички маълумот чиқмайди, чеклов, нусхалаш."""
import shutil
import tempfile

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User

from .models import Edition
from .templatetags.katalog_tags import copynum
from .tests import PASSWORD, sheet_rows, workbook_bytes


@override_settings(KATALOG_INLINE=True)
class PublicKatalogTests(TestCase):
    def setUp(self):
        cache.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.client.force_login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("panel:katalog_upload"), {"file": SimpleUploadedFile(
                "Каталог 2026 2 квартал.xlsx", workbook_bytes([("г. Ташкент, сум", sheet_rows())]))})
        self.ed = Edition.objects.get()
        self.client.logout()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)
        cache.clear()

    def _open(self, on=True):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("panel:katalog_public", args=[self.ed.pk]), {"on": "1" if on else "0"})
        self.assertEqual(r.status_code, 302)
        self.client.logout()
        self.ed.refresh_from_db()

    def test_closed_until_admin_opens(self):
        page = self.client.get(reverse("katalog_public"), {"q": "плиты"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "тез орада")
        self.assertNotContains(page, "Плиты 1 ПК 63.12-8")
        self.assertNotContains(self.client.get(reverse("index")), 'id="katalog"')
        self._open()
        self.assertTrue(self.ed.public)
        self.assertContains(self.client.get(reverse("index")), 'id="katalog"')

    def test_search_shows_price_period_region_and_copy(self):
        self._open()
        page = self.client.get(reverse("katalog_public"), {"q": "плиты 63.12", "region": "toshkent_sh"})
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn("Плиты 1 ПК 63.12-8", html)
        self.assertIn("Тошкент шаҳри", html)
        self.assertIn("2026 йил, 2-чорак", html)
        self.assertIn("01.07.2026 ҳолатига", html)
        self.assertIn('data-copy="1000"', html)  # паст нархни нусхалаш — бўшлиқсиз
        self.assertIn('data-copy="1050"', html)  # ўрта нарх
        self.assertIn('data-copy="Плиты 1 ПК 63.12-8"', html)  # ном
        self.assertNotIn("Excel қаторини", html)  # бутун қаторни нусхалаш олиб ташланган
        # ички маълумот чиқмайди: ким юклади, файл, панел ҳаволалари
        self.assertNotIn("admin@test.uz", html)
        self.assertNotIn("/panel/", html)
        self.assertNotIn("katalog/up_", html)

    def test_first_visit_shows_tashkent_prices_table(self):
        self._open()
        page = self.client.get(reverse("katalog_public"))
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn("Кўп сўраладиган нархлар", html)
        self.assertIn("Тошкент шаҳри · 2026 йил, 2-чорак", html)
        self.assertIn('class="krow"', html)
        self.assertIn('class="kcat on"', html)       # «Ҳаммаси» тури танланган
        self.assertIn("Нархлар санаси", html)
        self.assertIn("Плиты 1 ПК 63.12-8", html)
        # бош саҳифада ҳам — каталогга ҳавола ва Тошкент нархларидан намуна
        home = self.client.get(reverse("index")).content.decode()
        self.assertIn('class="kpill"', home)
        self.assertIn("Плиты 1 ПК 63.12-8", home)
        # «Ҳамма вилоятлар» танланса — вилоят ном остида кўрсатилади
        page = self.client.get(reverse("katalog_public"), {"q": "плиты", "region": "all"})
        self.assertContains(page, "ҳамма вилоятлар · 2026 йил, 2-чорак")

    def test_kind_filter_and_sort(self):
        self._open()
        page = self.client.get(reverse("katalog_public"), {"kind": "cable", "region": "all"})
        html = page.content.decode()
        self.assertIn("Кабель ва сим", html)
        self.assertIn("Кабель ВВГнг(А)-LS 3х2,5", html)
        self.assertNotIn("Плиты 1 ПК 63.12-8", html)
        page = self.client.get(reverse("katalog_public"), {"q": "плиты", "region": "all", "sort": "dear"})
        html = page.content.decode()
        self.assertLess(html.index("Плиты 1 ПК 59.12-8"), html.index("Плиты 1 ПК 63.12-8"))  # 2000 > 1050
        # тур ва саралаш ҳам чекловга ҳисобланади
        from jobs import views_katalog as V
        V.RATE_ANON, old = 0, V.RATE_ANON
        try:
            self.assertEqual(self.client.get(reverse("katalog_public"), {"kind": "cable"}).status_code, 429)
            self.assertEqual(self.client.get(reverse("katalog_public")).status_code, 200)  # бош ҳолат — чекланмайди
        finally:
            V.RATE_ANON = old

    def test_vat_switch(self):
        self._open()
        page = self.client.get(reverse("katalog_public"), {"q": "плиты 63.12", "region": "toshkent_sh", "nds": "1"})
        html = page.content.decode()
        self.assertIn("НДС билан, сўм", html)
        self.assertIn('data-copy="1120"', html)   # паст — НДС билан
        self.assertIn('data-copy="1265"', html)   # юқори — НДС билан
        self.assertNotIn('data-copy="1000"', html)
        # кешдаги статистика бузилмади: НДС'сиз яна 1000 дан
        again = self.client.get(reverse("katalog_public"), {"q": "плиты 63.12", "region": "toshkent_sh"})
        self.assertContains(again, 'data-copy="1000"')

    def test_live_search_part(self):
        self._open()
        r = self.client.get(reverse("katalog_public"), {"q": "плиты", "region": "toshkent_sh", "part": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Robots-Tag"], "noindex")
        html = r.content.decode()
        self.assertIn('class="krow"', html)
        self.assertNotIn("<html", html)          # фақат натижалар қисми
        self.assertNotIn('id="kform"', html)
        from jobs import views_katalog as V
        V.RATE_ANON, old = 1, V.RATE_ANON        # жонли сўров ҳам чекловга ҳисобланади
        try:
            r = self.client.get(reverse("katalog_public"), {"q": "плиты", "part": "1"})
        finally:
            V.RATE_ANON = old
        self.assertEqual(r.status_code, 429)
        self.assertContains(r, "Жуда кўп қидирув", status_code=429)

    def test_rate_limit(self):
        self._open()
        from jobs import views_katalog as V
        with self.settings():
            V.RATE_ANON, old = 2, V.RATE_ANON
            try:
                codes = [self.client.get(reverse("katalog_public"), {"q": "плиты"}).status_code for _ in range(3)]
            finally:
                V.RATE_ANON = old
        self.assertEqual(codes, [200, 200, 429])

    def test_only_superuser_toggles(self):
        staff = User.objects.create_user("st@test.uz", PASSWORD, first_name="S", last_name="T", is_staff=True)
        self.client.force_login(staff)
        r = self.client.post(reverse("panel:katalog_public", args=[self.ed.pk]), {"on": "1"})
        self.assertEqual(r.status_code, 403)
        self.ed.refresh_from_db()
        self.assertFalse(self.ed.public)

    def test_copynum(self):
        self.assertEqual(copynum(1234567.0), "1234567")
        self.assertEqual(copynum(0.147), "0,147")
        self.assertEqual(copynum(None), "")
