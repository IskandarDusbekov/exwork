"""Бош саҳифа: функциялар калити (тендер жадваллари), кириш / чиқиш ва фаоллик блоклари."""
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User

from . import conf
from .models import Event, Track

PASSWORD = "Kuchli-parol-2026"


@override_settings(NARXLASH_STAFF_2FA=False)
class OverviewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.boss = User.objects.create_superuser("boss@test.uz", PASSWORD, first_name="B", last_name="A")
        self.viewer = User.objects.create_user("v@test.uz", PASSWORD, first_name="V", last_name="V", is_staff=True)
        Event.objects.create(kind=Event.Kind.LOGIN, actor=self.viewer)
        Event.objects.create(kind=Event.Kind.LOGIN_FAILED, actor=self.viewer)
        Track.objects.create(user=self.viewer, step="uploaded")

    def test_dashboard_shows_people_blocks(self):
        self.client.force_login(self.boss)
        r = self.client.get(reverse("panel:overview") + "?days=7")
        self.assertContains(r, "Кириш ва чиқиш")
        self.assertContains(r, "Қачон ишлашади")
        self.assertContains(r, "Энг фаол фойдаланувчилар")
        self.assertContains(r, reverse("panel:feature_toggle", args=["tender_tables"]))
        self.assertEqual(r.context["days"], 7)
        totals = {t["key"]: t["n"] for t in r.context["auth"]["totals"]}
        self.assertEqual((totals["login"], totals["login_failed"]), (2, 1))  # force_login ҳам «кирди» ёзади
        self.assertEqual(r.context["most"][0]["user"], self.viewer)

    def test_toggle_tender_tables_and_audit(self):
        self.client.force_login(self.boss)
        self.assertTrue(conf.get("tender_tables"))
        r = self.client.post(reverse("panel:feature_toggle", args=["tender_tables"]))
        self.assertEqual(r.status_code, 302)
        cache.clear()
        self.assertFalse(conf.get("tender_tables"))
        self.assertTrue(Event.objects.filter(kind=Event.Kind.ADMIN_SETTINGS, detail__contains="ўчирилди").exists())
        self.client.post(reverse("panel:feature_toggle", args=["tender_tables"]))
        cache.clear()
        self.assertTrue(conf.get("tender_tables"))

    def test_staff_cannot_toggle_and_unknown_key_404(self):
        self.client.force_login(self.viewer)
        r = self.client.post(reverse("panel:feature_toggle", args=["tender_tables"]))
        self.assertIn(r.status_code, (302, 403))
        cache.clear()
        self.assertTrue(conf.get("tender_tables"))
        self.client.force_login(self.boss)
        self.assertEqual(self.client.post(reverse("panel:feature_toggle", args=["billing_on"])).status_code, 404)
