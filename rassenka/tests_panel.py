"""Панел → «Расценка базаси»: рўйхат ва фильтрлар, расценка (манба сметалари), тўплам номлари, қайта йиғиш, рухсатлар."""
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from resbase.models import BookName

from . import harvest as h
from .tests import job, screed
from .tests_public import brick

PASSWORD = "Kuchli-parol-2026"


class PanelRassenkaTests(TestCase):
    def setUp(self):
        cache.clear()
        h.harvest_job(job(screed(), owner=1))
        h.harvest_job(job(screed(labor=47.412), owner=2))
        h.harvest_job(brick(owner=1))
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.staff = User.objects.create_user("staff@test.uz", PASSWORD, first_name="S", last_name="T", is_staff=True)
        self.user = User.objects.create_user("u@test.uz", PASSWORD, first_name="U", last_name="S")

    def tearDown(self):
        cache.clear()

    def test_hidden_from_plain_user(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("panel:rassenka")).status_code, 404)

    def test_list_shows_all_with_filters(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("panel:rassenka"))
        self.assertContains(r, "Е1101-011-01")
        self.assertContains(r, "Е0801-002-01")  # текширилмагани ҳам
        self.assertContains(r, "Расценка базаси")
        r = self.client.get(reverse("panel:rassenka"), {"t": "hidden"})
        self.assertContains(r, "Е0801-002-01")
        self.assertNotContains(r, "Е1101-011-01</a>")
        r = self.client.get(reverse("panel:rassenka"), {"t": "var"})
        self.assertContains(r, "Е1101-011-01")
        r = self.client.get(reverse("panel:rassenka"), {"q": "кладка"})
        self.assertContains(r, "Е0801-002-01")
        self.assertNotContains(r, "Е1101-011-01</a>")
        self.assertNotContains(r, 'action="/panel/rassenka/harvest/"')  # staff — фақат кўради

    def test_rate_page_shows_sources(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("panel:rassenka_rate", args=["Е1101-011-01"]))
        self.assertContains(r, "39.51")
        self.assertContains(r, "47.412")  # бошқа сметадаги норма
        self.assertContains(r, "Қайси сметалардан")
        self.assertContains(r, "Е1101-011-01 ДОП. 4")  # файлда қандай ёзилган

    def test_book_names_saved_by_superuser_only(self):
        self.client.force_login(self.staff)
        self.client.post(reverse("panel:rassenka_books"), {"name_Е11": "Полы"})
        self.assertFalse(BookName.objects.exists())
        self.client.force_login(self.admin)
        r = self.client.post(reverse("panel:rassenka_books"), {"name_Е11": "Полы", "name_ZZZ": "ёт"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(dict(BookName.objects.values_list("key", "name")), {"Е11": "Полы"})  # базада йўқ тўплам — йўқ
        self.assertContains(self.client.get(reverse("rassenka_public")), "Полы")  # сайт фильтрида

    def test_harvest_button_starts_thread(self):
        self.client.force_login(self.admin)
        with mock.patch("panel.views_rassenka.threading.Thread") as t:
            r = self.client.post(reverse("panel:rassenka_harvest"))
        self.assertEqual(r.status_code, 302)
        t.assert_called_once()
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(reverse("panel:rassenka_harvest")).status_code, 403)

    def test_menu_link(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("panel:rassenka")), 'href="/panel/rassenka/"')
