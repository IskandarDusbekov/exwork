# i18n: ok-file — тестлар
"""Дона пакет ва картага ўтказма."""
import shutil
import tempfile
from datetime import timedelta
from io import StringIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from billing import card, lock
from billing import services as bs
from billing.models import Entry, Pack, PackBuy, Payment, Subscription, Unlock
from billing.tests import BaseCase, User

TMP = tempfile.mkdtemp(prefix="narxlash_chek_")
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
SET = override_settings(BILLING_ON=True, BILLING_ROW_PRICE=4, BILLING_OBJECT_PRICE=5000, BILLING_PACKS_ON=True,
                        BILLING_DOC_ROWS=2000, BILLING_CARD_ON=True, BILLING_CARD_NUMBER="0000 0000 0000 0000",
                        BILLING_CARD_HOLDER="TEST", BILLING_CARD_NOTE="", MEDIA_ROOT=TMP)


class Base(BaseCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        Pack.objects.all().delete()
        self.pack = Pack.objects.create(name="5 та", docs=5, price=15000)
        self.client.force_login(self.u)

    def give(self, docs=5, **kw):
        return PackBuy.objects.create(user=self.u, name="x", docs=docs, **kw)


@SET
class PackTests(Base):
    def test_quota_first_then_docs_then_balance(self):
        b = self.give(3)
        items = [("job:1", "rows", "A", 1500), ("job:2", "rows", "B", 900), ("job:3", "rows", "C", 400), ("job:4", "rows", "D", 4500)]
        bs.post(self.u, 50000, Entry.Kind.TOPUP)
        q = bs.quote_items(self.u, items)
        # A тарифдан, B сиғмади — 1 дона, C тарифда қолган 500 га сиғди, D га 3 дона керак, 2 та бор — тарифдан 100, қолгани пулга
        self.assertEqual((q.quota_rows, q.docs, q.doc_rows, q.amount), (2000, 1, 900, 4400 * 4))
        self.assertEqual(bs.charge_items(self.u, items), q.amount)
        b.refresh_from_db()
        self.assertEqual(b.used, 1)
        self.assertEqual([(u.quota_rows, u.docs, u.amount) for u in Unlock.objects.order_by("key")],
                         [(1500, 0, 0), (0, 1, 0), (400, 0, 0), (100, 0, 17600)])
        self.assertTrue(bs.quote_items(self.u, items).paid)

    def test_big_smeta_takes_more_docs(self):
        self.give(3)
        self.assertEqual([bs.docs_for(n) for n in (1, 2000, 2001, 4500)], [1, 1, 2, 3])
        self.assertEqual(bs.charge(self.u, "job:1", "rows", "A", 4500).docs, 3)
        self.assertEqual(bs.docs_left(self.u), 0)

    def test_small_growth_free_big_growth_pays(self):
        self.free.rows = 0
        self.free.save()
        self.give(5)
        bs.charge_items(self.u, [("job:1", "rows", "A", 1000)])
        self.assertTrue(bs.quote_items(self.u, [("job:1", "rows", "A", 1200)]).paid)
        self.assertTrue(lock.opened(bs.paid_rows(self.u), type("J", (), {"id": 1, "rows_done": 1200})))
        self.assertEqual(bs.quote_items(self.u, [("job:1", "rows", "A", 1900)]).docs, 1)

    def test_expired_not_used_and_soonest_first(self):
        now = timezone.now()
        self.give(5, end=now - timedelta(days=1))
        late, soon = self.give(1), self.give(1, end=now + timedelta(days=2))
        self.assertEqual(bs.docs_left(self.u), 2)
        bs.charge(self.u, bs.object_key(1), "object", "O")  # тарифдаги битта объект
        self.assertEqual(bs.charge(self.u, bs.object_key(2), "object", "O").docs, 1)
        late.refresh_from_db(), soon.refresh_from_db()
        self.assertEqual((late.used, soon.used), (0, 1))

    def test_not_enough_money_spends_no_docs(self):
        b = self.give(1)
        with self.assertRaises(bs.NotEnough):
            bs.charge_items(self.u, [("job:1", "rows", "A", 2500), ("job:2", "rows", "B", 1900), ("job:3", "rows", "C", 1900)])
        b.refresh_from_db()
        self.assertEqual((b.used, Unlock.objects.count()), (0, 0))

    def test_buy_from_balance(self):
        url = reverse("billing:buy_pack", args=[self.pack.pk])
        self.client.post(url)
        self.assertFalse(PackBuy.objects.exists())
        bs.post(self.u, 20000, Entry.Kind.TOPUP)
        self.client.post(url)
        self.assertEqual((bs.docs_left(self.u), self.bal()), (5, 5000))
        r = self.client.get(reverse("billing:profile"))
        self.assertContains(r, "Дона пакетлар")
        self.assertContains(r, "Пакетда қолган")
        with override_settings(BILLING_PACKS_ON=False):
            bs.post(self.u, 20000, Entry.Kind.TOPUP)
            self.client.post(url)
            self.assertEqual(PackBuy.objects.count(), 1)
            self.assertNotContains(self.client.get(reverse("billing:profile")), 'id="packs"')
            self.assertEqual(bs.quote(self.u, "job:7", "rows", 2500).docs, 2)  # олингани ишлайверади

    def test_credit_on_month_end_start(self):
        """31-санада бошланган 3 ойлик: биринчи ойда қолгани 2 бутун ой, 3 эмас."""
        s = timezone.make_aware(timezone.datetime(2026, 1, 31, 12))
        Subscription.objects.create(user=self.u, tariff=self.start, price=300000, months=3, rows=30000,
                                    start=s, end=bs.add_month(s, 3))
        c = bs.credit(self.u, s + timedelta(days=20))
        self.assertTrue(200000 < c < 250000, c)


@SET
class CardTests(Base):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("admin@mail.uz", "x-pass-123", first_name="A", last_name="B")

    def begin(self, **data):
        r = self.client.post(reverse("billing:topup"), {"method": "card", **data})
        p = Payment.objects.latest("pk")
        self.assertRedirects(r, reverse("billing:card_pay", args=[p.pk]))
        return p

    def send(self, p, data=PNG, name="chek.png"):
        self.client.post(reverse("billing:card_pay", args=[p.pk]), {"receipt": SimpleUploadedFile(name, data)})
        p.refresh_from_db()
        return p

    def review(self, p, who=None, **data):
        self.client.force_login(who or self.admin)
        r = self.client.post(reverse("panel:pay_review", args=[p.pk]), data)
        p.refresh_from_db()
        return r

    def test_topup_flow_money_only_after_approve_once(self):
        p = self.begin(amount="50 000")
        self.assertContains(self.client.get(reverse("billing:card_pay", args=[p.pk])), "0000 0000 0000 0000")
        self.assertEqual(self.send(p).status, "review")
        self.assertEqual(bs.account(self.u).total, 0)
        self.assertContains(self.client.get(reverse("billing:profile")), "текширилмоқда")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("panel:billing") + "?tab=payments"), "Тасдиқ кутмоқда — 1 та")
        self.review(p, action="approve", amount="50000")
        self.review(p, action="approve", amount="50000")  # иккинчи босиш — ҳеч нарса
        self.assertEqual((p.status, p.reviewed_by, self.bal(), Entry.objects.count()), ("paid", self.admin, 50000, 1))

    def test_pack_paid_by_card_turns_on_at_sent_price(self):
        bs.post(self.u, 2000, Entry.Kind.TOPUP)
        p = self.send(self.begin(pack=self.pack.pk))
        self.assertEqual(p.amount, 13000)  # балансда 2 000 бор
        Pack.objects.filter(pk=self.pack.pk).update(price=99000, active=False)
        self.review(p, action="approve", amount="13000")
        self.assertEqual((bs.docs_left(self.u), self.bal()), (5, 0))

    def test_less_money_stays_on_balance(self):
        p = self.send(self.begin(pack=self.pack.pk))
        self.review(p, action="approve", amount="9000")
        self.assertEqual((bs.docs_left(self.u), self.bal(), p.raw["asked"]), (0, 9000, 15000))

    def test_reject_needs_reason(self):
        p = self.send(self.begin(amount="20000"))
        self.review(p, action="reject")
        self.assertEqual(p.status, "review")
        self.review(p, action="reject", reason="пул келмаган")
        self.assertEqual((p.status, self.u.ledger.count()), ("cancelled", 0))
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("billing:card_pay", args=[p.pk])), "пул келмаган")

    def test_only_superuser_approves(self):
        p = self.send(self.begin(amount="20000"))
        staff = User.objects.create_user("st@mail.uz", "x-pass-123", is_staff=True)
        for who in (self.u, staff):
            self.review(p, who, action="approve", amount="20000")
            self.assertEqual(p.status, "review")

    def test_receipt_checked_and_private(self):
        p = self.begin(amount="20000")
        self.assertEqual(self.send(p, b"<html>", "chek.png").status, "created")
        self.assertEqual(self.send(p, PNG, "chek.exe").status, "created")
        self.send(p)
        url = reverse("billing:receipt", args=[p.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(User.objects.create_user("b@mail.uz", "x-pass-123", email_verified=True))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(reverse("billing:card_pay", args=[p.pk])).status_code, 404)

    def test_result_is_shown_to_both_sides(self):
        """Хато чек ҳам, админ амали ҳам шу саҳифанинг ўзида кўринади (бошқа саҳифага кўчиб қолмайди)."""
        p = self.begin(amount="20000")
        r = self.client.post(reverse("billing:card_pay", args=[p.pk]),
                             {"receipt": SimpleUploadedFile("chek.png", b"<html>")}, follow=True)
        self.assertContains(r, 'role="alert"')
        self.send(p)
        self.client.force_login(self.admin)
        url = reverse("panel:pay_review", args=[p.pk])
        self.assertContains(self.client.post(url, {"action": "reject", "reason": ""}, follow=True), 'role="alert"')
        self.assertContains(self.client.post(url, {"action": "approve", "amount": "20000"}, follow=True), "border-emerald-200 bg-emerald-50 text-emerald-800\" role=\"status")

    def test_same_receipt_flagged_and_review_limit(self):
        for n in range(4):
            p = self.send(self.begin(amount=str(20000 + n)))
        self.assertEqual((p.status, card.waiting()), ("created", 3))
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("panel:billing") + "?tab=payments"), "Худди шу чек аввал ҳам")

    def test_billing_check_knows_card_payments(self):
        """Карта тўлови дафтарда ``card:<id>`` билан — текширув уни «ёзилмаган» демасин; Click калитисиз ҳам хато эмас."""
        self.review(self.send(self.begin(amount="20000")), action="approve", amount="20000")
        out = StringIO()
        call_command("billing_check", stdout=out)
        self.assertIn("ҳаммаси балансга ёзилган", out.getvalue())
        self.assertIn("картага ўтказма ёқиқ", out.getvalue())

    def test_off_or_bad_number_hides_card(self):
        for kw in ({"BILLING_CARD_ON": False}, {"BILLING_CARD_NUMBER": "0000"}):
            with override_settings(**kw):
                self.client.post(reverse("billing:topup"), {"amount": "20000", "method": "card"})
                self.assertFalse(Payment.objects.exists())

    def test_panel_packs(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("panel:pack_add"), {"name": "Янги", "docs": "10", "price": "25 000", "active": "1"})
        k = Pack.objects.get(name="Янги")
        self.assertContains(self.client.get(reverse("panel:billing") + "?tab=packs"), "Янги")
        self.client.post(reverse("panel:user_pack", args=[self.u.pk]), {"pack": k.pk})
        self.assertEqual((bs.docs_left(self.u), self.u.ledger.count()), (10, 0))
        self.assertContains(self.client.get(reverse("panel:user", args=[self.u.pk]) + "?tab=billing"), "совға")
        self.client.post(reverse("panel:pack_delete", args=[k.pk]))
        self.assertEqual(bs.docs_left(self.u), 10)
