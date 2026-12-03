# i18n: ok-file — тестлар
"""4-босқич: хизматлар бозори — ёпиқлик калити, эълон бериш, текшириш, алоқа фақат кирганларга, муддат."""
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from bozor import services as S
from bozor.models import Listing

FORM = {"kind": "offer", "category": "smeta", "title": "Локал смета тузаман — тез ва аниқ",
        "description": "5 йиллик тажриба, Smeta.uz ва Excel. Ф-2, Ф-3 ҳам тайёрлайман, муддат келишилади.",
        "region": "samarqand", "price": "1 лист — 50 000 сўм", "term": "2–3 кун", "phone": "90 123 45 67",
        "telegram": "https://t.me/smetachi_uz"}


def live(**kw):
    l = Listing(**{"kind": "offer", "category": "smeta", "title": "Смета тузаман тез", "description": "x" * 40,
                   "phone": "+998901234567", "author_name": "Алишер", **kw})
    l.approve()
    l.save()
    return l


class ValidateTests(TestCase):
    def test_clean(self):
        v, err = S.validate(FORM)
        self.assertEqual(err, [])
        self.assertEqual(v["phone"], "+998901234567")
        self.assertEqual(v["telegram"], "smetachi_uz")

    def test_errors(self):
        _v, err = S.validate({**FORM, "title": "қисқа", "phone": "", "telegram": "",
                              "description": "Батафсил: www.spam.uz сайтига киринг, арзон смета бор"})
        self.assertIn("title", err)
        self.assertIn("contact", err)
        self.assertIn("link", err)


class ClosedTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_hidden_by_default(self):
        self.assertEqual(self.client.get(reverse("bozor_list")).status_code, 404)
        self.assertNotContains(self.client.get(reverse("index")), reverse("bozor_list"))
        self.assertNotContains(self.client.get("/sitemap.xml"), "/xizmatlar/")

    def test_staff_sees(self):
        self.client.force_login(User.objects.create_user("st@x.uz", password="p", is_staff=True))
        self.assertContains(self.client.get(reverse("bozor_list")), "Сайтда ёпиқ")


@override_settings(BOZOR_OPEN=True)
class FlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.u = User.objects.create_user("u@x.uz", password="p", first_name="Ботир")
        self.su = User.objects.create_user("su@x.uz", password="p", is_staff=True, is_superuser=True)

    def test_post_moderate_show(self):
        self.client.force_login(self.u)
        r = self.client.post(reverse("bozor_new"), FORM)
        self.assertRedirects(r, reverse("bozor_my"))
        l = Listing.objects.get()
        self.assertEqual((l.status, l.owner, l.telegram), (Listing.Status.PENDING, self.u, "smetachi_uz"))
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("bozor_list")), l.title)  # текширилмагани кўринмайди
        self.assertEqual(self.client.get(reverse("bozor_detail", args=[l.pk])).status_code, 404)
        # админ тасдиқлайди
        self.client.force_login(self.su)
        self.client.post(reverse("panel:bozor_act", args=[l.pk]), {"act": "approve"})
        l.refresh_from_db()
        self.assertTrue(l.live)
        self.client.logout()
        r = self.client.get(reverse("bozor_list"))
        self.assertContains(r, l.title)
        # алоқа — фақат кирганларга
        r = self.client.get(reverse("bozor_detail", args=[l.pk]))
        self.assertNotContains(r, "+998901234567")
        self.assertContains(r, "Телефонни кўриш")
        self.client.force_login(User.objects.create_user("v@x.uz", password="p"))
        self.assertContains(self.client.get(reverse("bozor_detail", args=[l.pk])), "tel:+998901234567")
        l.refresh_from_db()
        self.assertEqual((l.views, l.contact_views), (2, 1))

    def test_edit_goes_back_to_pending(self):
        l = live(owner=self.u)
        self.client.force_login(self.u)
        self.client.post(reverse("bozor_edit", args=[l.pk]), {**FORM, "title": "Янги сарлавҳа: смета тузаман"})
        l.refresh_from_db()
        self.assertEqual(l.status, Listing.Status.PENDING)

    def test_reject_reason_shown_to_owner(self):
        l = Listing.objects.create(owner=self.u, kind="need", category="hujjat", title="АКТ керак тезда",
                                   description="y" * 40, phone="+998901234567")
        self.client.force_login(self.su)
        r = self.client.post(reverse("panel:bozor_act", args=[l.pk]), {"act": "reject", "reason": ""})
        l.refresh_from_db()
        self.assertEqual(l.status, Listing.Status.PENDING)  # сабабсиз рад этилмайди
        self.client.post(reverse("panel:bozor_act", args=[l.pk]), {"act": "reject", "reason": "Нархини ёзинг"})
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("bozor_my")), "Нархини ёзинг")

    def test_limit_offer_one(self):
        """Битта одам — битта «Хизмат кўрсатаман»: иккинчиси қабул қилинмайди, борини таҳрирлашга ундайди."""
        first = live(owner=self.u)
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("bozor_new") + "?kind=offer"), "янгисини эмас, ўшани тўлдиринг")
        r = self.client.post(reverse("bozor_new"), FORM)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Сизда «Хизмат кўрсатаман» эълони бор")
        self.assertEqual(Listing.objects.filter(owner=self.u).count(), 1)
        # «Керак» — алоҳида чегара (2 та)
        need = {**FORM, "kind": "need", "category": "hujjat"}
        self.assertEqual(self.client.post(reverse("bozor_new"), need).status_code, 302)
        self.assertEqual(self.client.post(reverse("bozor_new"), {**need, "title": "Иккинчи буюртма АКТ керак"}).status_code, 302)
        r = self.client.post(reverse("bozor_new"), {**need, "title": "Учинчи буюртма АКТ керак"})
        self.assertContains(r, "кўпи билан 2 та")
        # турини ўзгартириб айланиб ўтиб бўлмайди
        n = Listing.objects.filter(owner=self.u, kind="need").first()
        r = self.client.post(reverse("bozor_edit", args=[n.pk]), {**FORM, "kind": "offer"})
        self.assertEqual(r.status_code, 200)
        n.refresh_from_db()
        self.assertEqual(n.kind, "need")
        # ёпилгандан кейин — яна бера олади
        first.status = Listing.Status.CLOSED
        first.save()
        self.assertEqual(self.client.post(reverse("bozor_new"), FORM).status_code, 302)

    def test_other_category(self):
        self.client.force_login(self.u)
        r = self.client.post(reverse("bozor_new"), {**FORM, "category": "boshqa"})
        self.assertContains(r, "қандай хизмат эканини ёзинг")
        self.client.post(reverse("bozor_new"), {**FORM, "category": "boshqa", "category_other": "Геодезия"})
        l = Listing.objects.get()
        self.assertEqual(l.category_other, "Геодезия")
        l.approve()
        l.save()
        self.client.logout()
        self.assertContains(self.client.get(reverse("bozor_list")), "Геодезия")  # карточкада ўзи ёзгани

    def test_expiry_and_renew(self):
        l = live(owner=self.u)
        Listing.objects.filter(pk=l.pk).update(expires=timezone.now() - timedelta(days=1))
        self.assertNotContains(self.client.get(reverse("bozor_list")), l.title)
        self.client.force_login(self.u)
        self.client.post(reverse("bozor_action", args=[l.pk]), {"act": "renew"})
        l.refresh_from_db()
        self.assertTrue(l.live)

    def test_owner_only(self):
        l = live(owner=self.su)
        self.client.force_login(self.u)
        self.assertEqual(self.client.get(reverse("bozor_edit", args=[l.pk])).status_code, 404)
        self.client.post(reverse("bozor_action", args=[l.pk]), {"act": "close"})
        l.refresh_from_db()
        self.assertTrue(l.live)

    def test_admin_adds_card_and_badge(self):
        self.client.force_login(self.su)
        r = self.client.post(reverse("panel:bozor_new"), {**FORM, "author_name": "Дилшод (смета­чи)"})
        l = Listing.objects.get()
        self.assertRedirects(r, reverse("panel:bozor_item", args=[l.pk]))
        self.assertTrue(l.live)  # админ қўшгани дарҳол тасдиқланади
        self.assertIsNone(l.owner)
        self.assertContains(self.client.get(reverse("panel:bozor_list") + "?status=live"), "1</b> / 20")
        from jobs.models import Job
        self.assertEqual(S.work_count(self.u.pk), 0)
        self.assertTrue(hasattr(Job.Status, "DONE"))

    def test_tg_text_for_owner(self):
        l = live(owner=self.u, region="buxoro", price="келишилади")
        self.client.force_login(self.u)
        r = self.client.get(reverse("bozor_detail", args=[l.pk]))
        self.assertContains(r, "🛠 Қилиб бераман")
        self.assertContains(r, "Бухоро")

    def test_staff_cannot_moderate(self):
        st = User.objects.create_user("st@x.uz", password="p", is_staff=True)
        l = Listing.objects.create(owner=self.u, kind="offer", category="smeta", title="Смета тузаман тез",
                                   description="z" * 40, phone="+998901234567")
        self.client.force_login(st)
        self.assertEqual(self.client.get(reverse("panel:bozor_list")).status_code, 200)
        self.client.post(reverse("panel:bozor_act", args=[l.pk]), {"act": "approve"})
        l.refresh_from_db()
        self.assertEqual(l.status, Listing.Status.PENDING)

    def test_nav_and_sitemap(self):
        l = live()
        body = self.client.get(reverse("index")).content.decode()
        self.assertIn(reverse("bozor_list"), body)
        sm = self.client.get("/sitemap.xml").content.decode()
        self.assertIn(reverse("bozor_detail", args=[l.pk]), sm)


@override_settings(BOZOR_OPEN=True, BOZOR_BUMP_DAYS=3)
class BumpTests(TestCase):
    """Бепул кўтариш: эгаси N кунда бир марта, рўйхат бошига чиқади; админ — исталган пайт."""
    def setUp(self):
        cache.clear()
        self.u = User.objects.create_user("u@x.uz", password="p")

    def _order(self):
        return [l.pk for l in Listing.objects.filter(status="approved")]

    def test_bump_moves_to_top_with_cooldown(self):
        old = live(owner=self.u, title="Эски эълон смета тузаман")
        Listing.objects.filter(pk=old.pk).update(raised=timezone.now() - timedelta(days=4))
        new = live(title="Янги эълон Ф-2 тузаман")
        self.assertEqual(self._order(), [new.pk, old.pk])
        body = self.client.get(reverse("bozor_list")).content.decode()
        self.assertLess(body.index(new.title), body.index(old.title))
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("bozor_my")), "Кўтариш")
        self.client.post(reverse("bozor_action", args=[old.pk]), {"act": "bump"})
        self.assertEqual(self._order(), [old.pk, new.pk])
        # иккинчи марта дарров — бўлмайди
        old.refresh_from_db()
        t = old.raised
        r = self.client.post(reverse("bozor_action", args=[old.pk]), {"act": "bump"}, follow=True)
        old.refresh_from_db()
        self.assertEqual(old.raised, t)
        self.assertContains(r, "Кўтариш:")

    def test_not_live_cannot_bump(self):
        l = Listing.objects.create(owner=self.u, kind="offer", category="smeta", title="Текширишдаги эълон",
                                   description="x" * 40, phone="+998901234567")
        self.client.force_login(self.u)
        self.client.post(reverse("bozor_action", args=[l.pk]), {"act": "bump"})
        l.refresh_from_db()
        self.assertIsNone(l.raised)

    def test_panel_setting_and_admin_bump(self):
        from panel import conf
        su = User.objects.create_user("su@x.uz", password="p", is_staff=True, is_superuser=True)
        l = live(owner=self.u)
        conf.put("bozor_bump_days", 1, su)
        Listing.objects.filter(pk=l.pk).update(raised=timezone.now() - timedelta(hours=25))
        l.refresh_from_db()
        self.assertTrue(l.can_bump())
        self.client.force_login(su)
        t = timezone.now()
        self.client.post(reverse("panel:bozor_act", args=[l.pk]), {"act": "bump"})
        l.refresh_from_db()
        self.assertGreaterEqual(l.raised, t)



@override_settings(BOZOR_OPEN=True)
class ListLayoutTests(TestCase):
    """Икки бўлим, аниқ фильтр, энг янгиси юқорида."""
    def setUp(self):
        cache.clear()

    def test_two_sections_and_filters(self):
        n = live(kind="need", category="hujjat", title="АКТлар керак мактабга", region="buxoro")
        o = live(kind="offer", category="smeta", title="Смета тузаман тез ва аниқ", region="samarqand")
        r = self.client.get(reverse("bozor_list"))
        body = r.content.decode()
        self.assertIn('class="bz-box need"', body)  # икки бўлим — алоҳида қутиларда
        self.assertIn('class="bz-box offer"', body)
        self.assertLess(body.index('name="reg"'), body.index('name="cat"'))  # фильтрда вилоят тепада
        self.assertLess(body.index(n.title), body.index(o.title))  # буюртмалар бўлими олдин
        self.assertContains(r, "Менга мутахассис керак")
        r = self.client.get(reverse("bozor_list") + "?kind=offer")
        self.assertContains(r, o.title)
        self.assertNotContains(r, n.title)
        r = self.client.get(reverse("bozor_list") + "?cat=hujjat&reg=buxoro")
        self.assertContains(r, n.title)
        self.assertNotContains(r, o.title)
        self.assertContains(r, "?reg=buxoro")  # «АКТ ✕» фақат ўзини олиб ташлайди
        r = self.client.get(reverse("bozor_list") + "?remote=1")
        self.assertNotContains(r, n.title)

    def test_detail_similar(self):
        a = live(kind="offer", category="smeta", title="Биринчи смета эълони")
        b = live(kind="offer", category="smeta", title="Иккинчи смета эълони")
        r = self.client.get(reverse("bozor_detail", args=[a.pk]))
        self.assertContains(r, "Ўхшаш эълонлар")
        self.assertContains(r, b.title)
        self.assertContains(r, "бугун")


@override_settings(BOZOR_OPEN=True, BOZOR_MAX_DAYS=5)
class DaysTests(TestCase):
    """Эълон муддати: эгаси 2…5 кун танлайди; тасдиқда шу муддат; эгаси ўчира олади; админ муддатни ўзгартиради."""
    def setUp(self):
        cache.clear()
        self.u = User.objects.create_user("d@x.uz", password="p")
        self.su = User.objects.create_user("dsu@x.uz", password="p", is_staff=True, is_superuser=True)

    def test_choose_days(self):
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("bozor_new")), 'name="days" value="2"')
        self.client.post(reverse("bozor_new"), {**FORM, "days": "3"})
        l = Listing.objects.get()
        self.assertEqual(l.days, 3)
        l.approve()
        self.assertEqual(l.days_left, 3)

    def test_bad_days_falls_back(self):
        v, _e = S.validate({**FORM, "days": "30"})
        self.assertEqual(v["days"], 5)

    def test_owner_deletes(self):
        l = live(owner=self.u)
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("bozor_my")), 'value="delete"')
        self.client.post(reverse("bozor_action", args=[l.pk]), {"act": "delete"})
        self.assertFalse(Listing.objects.exists())

    def test_other_cannot_delete(self):
        l = live(owner=self.su)
        self.client.force_login(self.u)
        self.assertEqual(self.client.post(reverse("bozor_action", args=[l.pk]), {"act": "delete"}).status_code, 404)
        self.assertTrue(Listing.objects.exists())

    def test_admin_sets_expiry(self):
        l = live(days=5)
        self.client.force_login(self.su)
        self.client.post(reverse("panel:bozor_act", args=[l.pk]), {"act": "expires", "days": "14"})
        l.refresh_from_db()
        self.assertEqual(l.days_left, 14)
        self.client.post(reverse("panel:bozor_act", args=[l.pk]), {"act": "expires", "days": "0"})
        l.refresh_from_db()
        self.assertFalse(l.live)


@override_settings(BOZOR_OPEN=True)
class StatsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.u = User.objects.create_user("s@x.uz", password="p", first_name="Нодир")
        self.su = User.objects.create_user("ssu@x.uz", password="p", is_staff=True, is_superuser=True)

    def test_hits_logged(self):
        from bozor.models import Hit
        l = live()
        self.client.force_login(self.u)
        self.client.get(reverse("bozor_list") + "?q=геодезия")
        self.client.get(reverse("bozor_list") + "?q=геодезия")  # кунига бир марта
        self.client.get(reverse("bozor_list") + "?q=смета")
        self.client.get(reverse("bozor_detail", args=[l.pk]))
        kinds = sorted(Hit.objects.values_list("kind", flat=True))
        self.assertEqual(kinds, ["contact", "list", "search", "search", "view"])
        self.assertEqual(Hit.objects.get(q="геодезия").results, 0)
        self.assertEqual(Hit.objects.get(q="смета").results, 1)

    def test_staff_not_logged(self):
        from bozor.models import Hit
        self.client.force_login(self.su)
        self.client.get(reverse("bozor_list") + "?q=x")
        self.assertFalse(Hit.objects.exists())

    def test_stats_page(self):
        from bozor.models import Hit
        Hit.objects.create(kind="search", q="геодезия", results=0, user=self.u)
        Hit.objects.create(kind="list", user=self.u)
        self.client.force_login(self.su)
        r = self.client.get(reverse("panel:bozor_stats") + "?p=7")
        self.assertContains(r, "геодезия")
        self.assertContains(r, "Қидирилди, лекин топилмади")
        self.assertContains(r, "Нодир")

    def test_toggle(self):
        from panel import conf
        self.client.force_login(self.su)
        self.client.post(reverse("panel:bozor_toggle"), {"open": "0"})
        self.assertFalse(conf.get("bozor_open"))
        self.client.post(reverse("panel:bozor_toggle"), {"open": "1"})
        self.assertTrue(conf.get("bozor_open"))
        staff = User.objects.create_user("st2@x.uz", password="p", is_staff=True)
        self.client.force_login(staff)
        self.client.post(reverse("panel:bozor_toggle"), {"open": "0"})
        self.assertTrue(conf.get("bozor_open"))  # оддий ходим ўзгартира олмайди

    def test_side_menu_link(self):
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("dashboard")), 'href="/xizmatlar/"')
