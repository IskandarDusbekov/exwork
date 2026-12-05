# i18n: ok-file — тестлар
"""3-босқич: «Прочие затраты» — ВМҚ № 583 маълумоти, очиқ саҳифа, панел таҳрири."""
import datetime as dt
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from panel.views_prochie import parse_articles
from prochie.models import Norm, current


class SeedTests(TestCase):
    def test_pkm583_seed(self):
        n = Norm.objects.get(number="583")
        self.assertEqual((n.prochie, n.profit, n.new_org), (Decimal("20"), Decimal("7"), Decimal("10")))
        self.assertEqual((n.prod, n.prod_hard, n.wage_mrzp), (Decimal("2.5"), Decimal("5"), Decimal("5")))
        self.assertEqual(n.total, Decimal("27"))
        self.assertEqual(len(n.articles), 11)
        self.assertEqual(n.articles_sum(), 20.0)  # 2-илова: моддалар йиғиндиси = 20%
        self.assertEqual(n.effective, dt.date(2027, 1, 1))

    def test_current_prefers_in_force(self):
        today = timezone.localdate()
        old = Norm.objects.create(title="Эски", effective=today - dt.timedelta(days=400), prochie=19, profit=8)
        self.assertEqual(current(), old)  # 583 ҳали кучга кирмаган (2027) бўлса ҳам кучдагиси кўрсатилади
        Norm.objects.filter(pk=old.pk).update(published=False)
        self.assertEqual(current().number, "583")  # кучдагиси йўқ — энг яқин келажакдагиси


@override_settings(PROCHIE_OPEN=True)
class PageTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_public_page(self):
        r = self.client.get(reverse("prochie"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "27%")
        self.assertContains(r, 'id="pz-calc"')
        self.assertContains(r, 'data-prochie="20"')
        self.assertContains(r, 'data-prod="2.5"')
        self.assertContains(r, "2,5%")  # сайтда вергул
        self.assertContains(r, "Шаффоф қурилиш")
        self.assertContains(r, '<td class="v">9,9</td>')  # float узун каср бўлиб чиқмайди
        self.assertNotContains(r, "00000")
        if Norm.objects.get(number="583").effective > timezone.localdate():
            self.assertContains(r, "01.01.2027 дан кучга киради")

    def test_empty(self):
        Norm.objects.all().delete()
        r = self.client.get(reverse("prochie"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "киритилмоқда")

    def test_hub_card_and_sitemap(self):
        r = self.client.get(reverse("index"))
        self.assertContains(r, reverse("prochie"))
        self.assertContains(r, "20% + 7%")
        self.assertContains(self.client.get("/sitemap.xml"), reverse("prochie"))


class PanelTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_user("su@x.uz", password="p", is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user("st@x.uz", password="p", is_staff=True)

    def _post(self, **kw):
        data = {"title": "Янги қарор", "number": "9", "effective": "2028-01-01", "prochie": "18,5", "profit": "7",
                "articles": "Иш ҳақи | 10\nСолиқ | 8,5", "published": "1", **kw}
        return self.client.post(reverse("panel:prochie_new"), data)

    def test_staff_sees_cannot_save(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("panel:prochie_list")).status_code, 200)
        self.assertEqual(self._post().status_code, 404)
        self.assertFalse(Norm.objects.filter(number="9").exists())

    def test_superuser_creates_version(self):
        self.client.force_login(self.su)
        n0 = Norm.objects.get(number="583")
        self.assertContains(self.client.get(reverse("panel:prochie_new") + f"?from={n0.pk}"), "Шаффоф")
        r = self._post()
        self.assertRedirects(r, reverse("panel:prochie_list"))
        n = Norm.objects.get(number="9")
        self.assertEqual(n.prochie, Decimal("18.5"))
        self.assertEqual(n.articles_sum(), 18.5)
        self.assertEqual(Norm.objects.count(), 2)  # эскиси ўчмади

    def test_validation(self):
        self.client.force_login(self.su)
        r = self._post(prochie="150", articles="фоизсиз қатор")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "0 дан 100 гача")
        self.assertContains(r, "Номи | фоиз")
        self.assertFalse(Norm.objects.filter(number="9").exists())

    def test_parse_articles(self):
        self.assertEqual(parse_articles("A | 9,9\n\nB|0.05"),
                         [{"n": 1, "name": "A", "pct": 9.9}, {"n": 2, "name": "B", "pct": 0.05}])


class ClosedTests(TestCase):
    """Бошида ёпиқ: менюда, бош саҳифада, sitemap'да йўқ; оддий фойдаланувчига 404, админ кўради."""
    def setUp(self):
        cache.clear()

    def test_hidden_everywhere(self):
        self.assertEqual(self.client.get(reverse("prochie")).status_code, 404)
        self.assertNotContains(self.client.get(reverse("index")), reverse("prochie"))
        self.assertNotContains(self.client.get("/sitemap.xml"), reverse("prochie"))

    def test_staff_preview(self):
        self.client.force_login(User.objects.create_user("st@x.uz", password="p", is_staff=True))
        r = self.client.get(reverse("prochie"))
        self.assertContains(r, "фақат админ кўряпти")

    def test_panel_switch(self):
        from panel import conf
        su = User.objects.create_user("su@x.uz", password="p", is_staff=True, is_superuser=True)
        conf.put("prochie_open", True, su)
        self.assertEqual(self.client.get(reverse("prochie")).status_code, 200)
