# i18n: ok-file — тестлар
"""2-босқич: гуруҳланган меню, бош саҳифадаги «Маълумот маркази», умумий қидирув (/qidiruv/), кўприклар."""
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from rassenka import harvest as h
from rassenka.tests import job, screed
from shablon.models import Shablon


class HubTests(TestCase):
    def setUp(self):
        cache.clear()
        h.harvest_job(job(screed(), owner=1))
        h.harvest_job(job(screed(mortar=("12104", "РАСТВОР ГОТОВЫЙ КЛАДОЧНЫЙ ТЯЖЕЛЫЙ ЦЕМЕНТНЫЙ")), owner=2))

    def test_menu_grouped(self):
        r = self.client.get(reverse("landing"))
        body = r.content.decode()
        self.assertIn('class="dd-b"', body)
        for label in ("Расценкалар", "Нархлар", "Қўлланма", "Тизим ҳақида", "Нархлаш", "Техназор"):
            self.assertIn(label, body)  # маълумот бўлимлари менюда очиқ турибди (яширин рўйхатда эмас)
        self.assertIn(reverse("qidiruv"), body)
        self.assertNotIn(reverse("prochie"), body)  # прочие ҳозирча ёпиқ (панел → Функциялар)
        self.assertNotIn(reverse("shablon_list"), body)  # чоп этилган шаблон йўқ — ҳавола йўқ

    def test_landing_hub(self):
        r = self.client.get(reverse("index"))
        self.assertContains(r, 'id="malumot"')
        self.assertContains(r, 'action="%s"' % reverse("qidiruv"))
        self.assertContains(r, "Мен —")  # аудитория эшиклари (CSS)
        self.assertContains(r, "Смета­чи")
        Shablon.objects.create(title="Ф-2 намуна", slug="f2", status=Shablon.Status.PUBLISHED, audience=["pto"])
        cache.clear()
        r = self.client.get(reverse("index"))
        self.assertContains(r, reverse("shablon_list") + "?aud=pto")

    def test_search_page(self):
        self.assertEqual(self.client.get(reverse("qidiruv")).status_code, 200)
        Shablon.objects.create(title="Стяжка пола акти", slug="styazhka", status=Shablon.Status.PUBLISHED)
        Shablon.objects.create(title="Стяжка қоралама", slug="draft", status=Shablon.Status.DRAFT)
        r = self.client.get(reverse("qidiruv") + "?q=стяж")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Robots-Tag"], "noindex")
        body = r.content.decode()
        self.assertIn("Расценкалар", body)
        self.assertIn(reverse("shablon_detail", args=["styazhka"]), body)
        self.assertNotIn(reverse("shablon_detail", args=["draft"]), body)
        self.assertIn(reverse("rassenka_public") + "?q=", body)  # «Ҳаммаси →»

    def test_search_rate_limit(self):
        from jobs import views_search
        old = views_search.RATE_ANON
        views_search.RATE_ANON = 1
        try:
            self.client.get(reverse("qidiruv") + "?q=a")
            self.assertEqual(self.client.get(reverse("qidiruv") + "?q=b").status_code, 429)
        finally:
            views_search.RATE_ANON = old

    def test_bridges(self):
        r = self.client.get(reverse("rassenka_public"))
        self.assertContains(r, 'class="kbridge"')
        u = User.objects.create_user("u@test.uz", "Kuchli-parol-2026", first_name="U", last_name="S")
        self.client.force_login(u)
        r = self.client.get(reverse("rassenka_public"))
        self.assertContains(r, 'class="kbridge"')
