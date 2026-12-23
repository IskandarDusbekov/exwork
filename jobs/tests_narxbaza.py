"""Сайтдаги «Нарх базаси» (/narx-baza/): рухсат, менюда кўриниши, икки манбадан қидирув, жонли қисм."""
import shutil
import tempfile
from datetime import date
from decimal import Decimal as D

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from katalog.models import Edition
from katalog.tests import PASSWORD, sheet_rows, workbook_bytes
from narxbaza import qidiruv as Q
from narxbaza import services as NS
from panel.models import NarxQuery

URL = reverse("narxbaza_page")


class QidiruvTests(TestCase):
    def test_parse_latin_stems_and_synonyms(self):
        self.assertIn("kиpпич", Q.parse("g'isht").groups[0])  # ўзбекча → базадаги сўз (search_text шаклида)
        q = Q.parse("kabel vvg 3x2,5")
        self.assertEqual(len(q.groups), 3)
        self.assertIn("3x2.5", q.groups[2])
        self.assertTrue(any("kaбeл" == a for a in q.groups[0]))  # лотинча → кирилл
        self.assertEqual(Q.parse("цемент нархи").groups, Q.parse("цемент").groups)  # «нархи» — ортиқча сўз
        self.assertFalse(Q.parse("  "))

    def test_score_prefers_start_and_whole_word(self):
        q = Q.parse("цемент")
        from katalog.services import search_text as st
        a, b = Q.score(q, st("Цемент М400")), Q.score(q, st("Цементная штукатурка"))
        c = Q.score(q, st("Портландцемент"))
        self.assertGreater(a, b)
        self.assertGreater(b, c)
        self.assertIsNone(Q.score(Q.parse("цемент щебень"), st("Цемент М400")))

    def test_highlight_keeps_original_text(self):
        parts = Q.highlight("Кабель ВВГнг(А)-LS 3х2,5", Q.parse("кабель ввг 3х2,5"))
        self.assertEqual("".join(t for t, _ in parts), "Кабель ВВГнг(А)-LS 3х2,5")
        self.assertEqual([t for t, on in parts if on], ["Кабель", "ВВГнг", "3х2,5"])  # сўз охиригача


@override_settings(KATALOG_INLINE=True, NARXBAZA_PAGE="granted")
class PageTests(TestCase):
    def setUp(self):
        cache.clear()
        Q._INDEX.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.user = User.objects.create_user("partner@test.uz", PASSWORD, first_name="P", last_name="S")
        self.client.force_login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("panel:katalog_upload"), {"file": SimpleUploadedFile(
                "Каталог 2026 2 квартал.xlsx", workbook_bytes([("г. Ташкент, сум", sheet_rows())]))})
        NS.add_manual(name="Кабель ВВГнг 3х2,5", unit="м", category="L", price=D(14_000), region="toshkent_sh",
                      day=date(2026, 3, 1))
        NS.add_manual(name="Кабель ВВГнг 3х2,5", unit="м", category="L", price=D(16_000), region="toshkent_sh",
                      day=date(2026, 4, 1))
        NS.add_manual(name="Цемент М400", unit="т", category="K", price=D(1_200_000), region="buxoro", day=date(2026, 3, 1))
        self.client.logout()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)
        cache.clear()

    def grant(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("panel:user_narxbaza", args=[self.user.pk]))
        self.assertEqual(r.status_code, 302)
        self.client.force_login(self.user)

    def test_hidden_without_grant(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(URL).status_code, 404)
        self.assertNotContains(self.client.get(reverse("calc")), URL)  # менюда йўқ
        self.client.logout()
        self.assertNotEqual(self.client.get(URL).status_code, 200)  # кирмаган — кириш саҳифасига

    def test_grant_shows_menu_and_searches_both(self):
        self.grant()
        self.assertContains(self.client.get(reverse("calc")), URL)
        r = self.client.get(URL, {"q": "kabel vvg 3x2,5"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Robots-Tag"], "noindex")
        self.assertEqual(r.context["narx"]["total"], 1)
        self.assertEqual(r.context["zavod"]["total"], 1)
        self.assertContains(r, "<mark>Кабель</mark>", html=False)
        html = r.content.decode()
        for label, v in (("Паст", r"14\s000"), ("Ўрта", r"14\s000"), ("Юқори", r"16\s000")):  # som — бўлинмас бўшлиқ
            self.assertRegex(html, "<small>" + label + "</small><(b|span) class=.num.>" + v + "<")
        self.assertContains(r, "Завод нархлари")

    def test_source_region_and_live_part(self):
        self.grant()
        r = self.client.get(URL, {"q": "кабель", "src": "narx", "part": "1"})
        self.assertIsNone(r.context["zavod"])
        self.assertNotContains(r, "<form")  # фақат натижалар қисми
        r = self.client.get(URL, {"q": "цемент", "src": "narx", "region": "toshkent_sh"})
        self.assertEqual(r.context["narx"]["total"], 0)
        r = self.client.get(URL, {"q": "цемент", "src": "narx", "region": "buxoro"})
        self.assertEqual(r.context["narx"]["total"], 1)
        r = self.client.get(URL, {"q": "плиты 63.12 бетон", "src": "zavod"})  # «бетон» номда йўқ — қисман
        self.assertTrue(r.context["zavod"]["partial"])
        self.assertEqual(self.client.get(URL).context["searched"], False)

    def test_year_and_quarter(self):
        self.grant()
        NS.add_manual(name="Кабель ВВГнг 3х2,5", unit="м", category="L", price=D(9_000), region="toshkent_sh",
                      day=date(2025, 3, 1))
        new = Edition.objects.get()
        old = Edition.objects.create(title="Каталог 2025 1 квартал", year=2025, quarter=1, status="ready")
        r = self.client.get(URL, {"q": "кабель ввг"})
        self.assertContains(r, 'name="year"')
        self.assertContains(r, "2025 йил, 1-чорак")
        self.assertEqual(r.context["zavod"]["ed"], new)  # сукут — энг янгиси
        self.assertEqual(r.context["narx"]["items"][0]["st"].year, 2026)
        r = self.client.get(URL, {"q": "кабель ввг", "year": "2025", "ed": old.pk})
        self.assertEqual(r.context["narx"]["items"][0]["st"].low, D(9_000))
        self.assertEqual((r.context["zavod"]["ed"], r.context["zavod"]["total"]), (old, 0))
        r = self.client.get(URL, {"q": "цемент", "src": "narx", "year": "2025"})  # цемент фақат 2026 да
        self.assertEqual(r.context["narx"]["total"], 0)
        self.assertEqual(self.client.get(URL, {"q": "цемент", "year": "x", "ed": "99999"}).status_code, 200)

    def test_searches_are_logged_for_panel(self):
        self.grant()
        seen, panel = reverse("narxbaza_seen"), reverse("panel:narx_queries")
        r = self.client.get(URL, {"q": "Цемент М400", "src": "narx", "region": "buxoro", "part": "1"})
        self.assertEqual(NarxQuery.objects.count(), 0)  # ёзиш пайтида сақланмайди
        for _i in range(2):  # қайтарилса — битта ёзув
            self.assertEqual(self.client.post(seen, {"t": r.context["seen"]}).status_code, 204)
        x = NarxQuery.objects.get()
        self.assertEqual((x.user, x.text, x.src, x.region, x.n_narx, x.n_zavod),
                         (self.user, "Цемент М400", "narx", "buxoro", 1, None))
        self.client.post(seen, {"t": self.client.get(URL, {"q": "йўқнарса"}).context["seen"]})
        self.client.post(seen, {"t": r.context["seen"] + "x"})  # бузилган белги
        self.assertEqual(NarxQuery.objects.count(), 2)
        self.assertEqual(self.client.get(URL, {"q": "ц"}).context["seen"], "")
        self.assertNotEqual(self.client.get(panel).status_code, 200)  # оддий фойдаланувчига ёпиқ
        self.client.force_login(self.admin)
        self.client.post(seen, {"t": r.context["seen"]})  # бировнинг белгиси
        self.assertEqual(NarxQuery.objects.count(), 2)
        page = self.client.get(panel)
        self.assertContains(page, "Цемент М400")
        self.assertContains(page, "топилмади")
        self.assertEqual([t["norm"] for t in page.context["r"]["missed"]], ["йўқнарса"])
        page = self.client.get(panel, {"empty": "1", "u": self.user.pk, "q": "ЙЎҚ"})
        self.assertEqual([i.text for i in page.context["page"]], ["йўқнарса"])
        self.assertEqual(self.client.get(panel, {"u": self.admin.pk}).context["r"]["total"], 0)

    def test_switch_off_and_members(self):
        self.grant()
        with override_settings(NARXBAZA_PAGE="off"):
            self.assertEqual(self.client.get(URL).status_code, 404)
        other = User.objects.create_user("o@test.uz", PASSWORD, first_name="O", last_name="S")
        self.client.force_login(other)
        self.assertEqual(self.client.get(URL).status_code, 404)
        with override_settings(NARXBAZA_PAGE="members"):
            self.assertEqual(self.client.get(URL).status_code, 200)

    def test_revoke(self):
        self.grant()
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("panel:user", args=[self.user.pk]) + "?tab=access"),
                            "Нарх базаси рухсатини олиш")
        self.client.post(reverse("panel:user_narxbaza", args=[self.user.pk]))
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(URL).status_code, 404)
