"""Сайтдаги каталог статистикаси (katalog/sitestats.py): кунлик жамланма, ботсиз, ходимсиз, сохта хабарсиз."""
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User

from . import sitestats as S
from .models import SiteDay, SiteQuery
from . import tests_public as TP  # модул — синфни импорт қилсак, унинг тестлари бу ерда ҳам ишлайди

UA = {"HTTP_USER_AGENT": "Mozilla/5.0 (Windows NT 10.0) Chrome/120"}


@override_settings(KATALOG_INLINE=True)
class SiteStatsTests(TestCase):
    """Каталог юкланган ва очилган ҳолатдан бошланади (tests_public тайёргарлиги)."""
    _open = TP.PublicKatalogTests._open

    def tearDown(self):
        TP.PublicKatalogTests.tearDown(self)

    def setUp(self):
        TP.PublicKatalogTests.setUp(self)
        S.flush()
        SiteDay.objects.all().delete()
        SiteQuery.objects.all().delete()
        self._open()

    def get(self, **params):
        return self.client.get(reverse("katalog_public"), params, **UA)

    def ping(self, **data):
        return self.client.post(reverse("katalog_ping"), data, **UA)

    def day(self) -> SiteDay:
        S.flush()
        return SiteDay.objects.get()

    def test_views_and_unique_visitors(self):
        self.get()
        self.get(region="all")
        self.client.get(reverse("katalog_public"), HTTP_USER_AGENT="Googlebot/2.1")  # бот
        self.client.get(reverse("katalog_public"))                                    # браузерсиз — бот
        d = self.day()
        self.assertEqual((d.views, d.visitors), (2, 1))
        self.assertEqual(d.extra["src"], {"direct": 2})
        self.assertEqual(d.extra["region"], {"toshkent_sh": 1, "all": 1})

    def test_staff_not_counted(self):
        staff = User.objects.create_user("st@test.uz", "x-Pass-12345", first_name="S", last_name="T", is_staff=True)
        self.client.force_login(staff)
        self.get(q="плиты")
        S.flush()
        self.assertFalse(SiteDay.objects.exists())

    def test_full_search_counted_once_and_empty(self):
        self.get(q="Плиты  63.12")
        self.get(q="плиты 63.12")       # янгилаш — қайта саналмайди
        self.get(q="йўқ нарса")
        d = self.day()
        self.assertEqual((d.searches, d.empty), (2, 1))
        top = {q.text: (q.n, q.empty) for q in SiteQuery.objects.all()}
        self.assertEqual(top, {"плиты 63.12": (1, 0), "йўқ нарса": (1, 1)})

    def test_live_search_counted_only_when_settled(self):
        for q in ("пли", "плит", "плиты"):
            self.get(q=q, part="1")
        self.ping(e="q", q="плиты")     # одам «плиты» натижасига қараб қолди
        self.ping(e="q", q="плиты")     # такрор — йўқ
        self.ping(e="q", q="цемент")    # сервер бермаган — сохта, қабул қилинмайди
        d = self.day()
        self.assertEqual((d.live, d.searches), (3, 1))
        self.assertEqual(list(SiteQuery.objects.values_list("text", flat=True)), ["плиты"])

    def test_time_on_page_once_per_open(self):
        self.ping(e="end", s="40", c="2", x="1")   # саҳифа очилмаган — рад
        self.get()
        self.ping(e="end", s="40", c="2", x="1")
        self.ping(e="end", s="40", c="2", x="1")   # иккинчи марта — рад
        d = self.day()
        self.assertEqual((d.dwell_sec, d.dwell_n, d.copies, d.expands), (40, 1, 2, 1))
        self.assertEqual(d.extra["dwell"], {"lt60": 1})

    def test_dwell_is_capped_and_source_from_telegram(self):
        self.client.get(reverse("katalog_public"), {"from": "tg"}, **UA)
        self.ping(e="end", s="99999")
        d = self.day()
        self.assertEqual(d.dwell_sec, S.DWELL_MAX)
        self.assertEqual(d.extra["src"], {"tg": 1})

    def test_panel_report(self):
        self.get(q="плиты")
        self.get(q="йўқ нарса")
        self.client.force_login(self.admin)
        page = self.client.get(reverse("panel:katalog_site"), {"d": "7"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Энг кўп қидирилган 10 та")
        self.assertContains(page, "плиты")
        self.assertContains(page, "йўқ нарса")
        r = S.report(7)
        self.assertEqual(r["tot"]["searches"], 2)
        self.assertEqual(r["empty_pct"], 50)


class FlushTests(TestCase):
    def test_flush_merges_into_one_row(self):
        cache.clear()
        S._add({"views": 2}, src="tg", query="цемент")
        S.flush()
        S._add({"views": 3}, src="tg", query="цемент", empty=True)
        S.flush()
        d = SiteDay.objects.get()
        self.assertEqual(d.views, 5)
        self.assertEqual(d.extra["src"], {"tg": 2})
        q = SiteQuery.objects.get()
        self.assertEqual((q.text, q.n, q.empty), ("цемент", 2, 1))
