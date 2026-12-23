# i18n: ok-file — тестлар
"""Натижа саҳифаси: битта асосий тугма, нарх «Цена» катагининг ўзида, сукут бўйича «Оддий» кўриниш."""
import json
import re
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Job

TMP_MEDIA = tempfile.mkdtemp(prefix="narxlash_result_")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class ResultPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("natija@test.uz", "Kuchli-parol-2026")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)
        self.client.post(reverse("sample_open"))
        self.job = Job.objects.get(owner=self.user)
        self.row = next(r["row"] for r in self.job.result["rows"] if r.get("status") == "NOT_FOUND")

    def page(self):
        return self.client.get(reverse("job", args=[self.job.id])).content.decode()

    def post(self, **body):
        return self.client.post(reverse("job_prices", args=[self.job.id]), json.dumps(body), content_type="application/json")

    def test_price_is_typed_in_the_cell(self):
        html = self.page()
        self.assertEqual(len(re.findall(r'<input type="text" class="nf2-in', html)), 1)
        self.assertIn('id="nf-left"', html)

    def test_secondary_actions_are_in_one_menu(self):
        html = self.page()
        menu = html[html.index('id="job-more"'):html.index('id="tabs"')]
        for x in ('id="reprice-form"', 'data-job-mode="simple"', "data-dl"):
            self.assertIn(x, menu)
        self.assertEqual(html.count('id="reprice-form"'), 1)
        self.assertIn('!== "full"', html)  # янги фойдаланувчи — «Оддий»

    def test_no_sheet_and_mode_settings_block(self):
        """Лист / режим / ўхшашлик блоки йўқ; нархланмаган сметада — ҳолати ёки битта тугма."""
        from django.utils import timezone

        from .models import Batch
        self.assertNotIn('type="range" name="fuzzy"', self.page())
        Job.objects.filter(pk=self.job.pk).update(status=Job.Status.UPLOADED)
        Batch.objects.filter(pk=self.job.batch_id).update(heartbeat=timezone.now())
        self.assertIn('id="job-running"', self.page())
        for status in (Job.Status.UPLOADED, Job.Status.FAILED):
            Job.objects.filter(pk=self.job.pk).update(status=status)
            Batch.objects.filter(pk=self.job.batch_id).update(heartbeat=None)
            html = self.page()
            self.assertNotIn('id="job-running"', html)
            self.assertNotIn('type="range" name="fuzzy"', html)
            self.assertIn(reverse("job_run", args=[self.job.id]), html)
        self.client.post(reverse("job_run", args=[self.job.id]))  # танловсиз ҳам ишлайди
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.DONE, self.job.error)

    def test_live_answer_has_new_totals(self):
        before = self.job.result["totals"]["s_nds"]
        r = self.post(action="set", rows=[self.row], prices={str(self.row): "26 800,5"}, live=True).json()
        self.assertTrue(r["ok"] and r["patched"], r)
        self.assertEqual(r["applied"], {str(self.row): 26800.5})
        self.assertEqual((r["summary"]["nf_pending"], r["summary"]["not_priced"]), (0, 0))
        self.job.refresh_from_db()
        self.assertGreater(self.job.result["totals"]["s_nds"], before)
        self.assertEqual(self.job.prices[str(self.row)], 26800.5)
        html = self.page()  # ҳаммаси нархланган: катак ва панел йўқ
        self.assertNotIn('class="nf2-in', html)
        self.assertNotIn('id="nf-bar"', html)
        r = self.post(action="clear", rows=[self.row], live=True).json()
        self.assertEqual(r["summary"]["nf_pending"], 1)

    def test_each_row_gets_its_own_price(self):
        rows = [r["row"] for r in self.job.result["rows"] if r.get("status") in ("EXACT", "NOT_FOUND") and r.get("unit")][:2]
        r = self.post(action="set", rows=rows, prices={str(rows[0]): "100", str(rows[1]): "200"})
        self.assertNotIn("summary", r.json())
        self.job.refresh_from_db()
        self.assertEqual([self.job.prices[str(x)] for x in rows], [100, 200])

    def test_bad_or_missing_price_saves_nothing(self):
        for prices in ({str(self.row): "abc"}, {"99999": "5"}, {str(self.row): "-5"}):
            self.assertEqual(self.post(action="set", rows=[self.row], prices=prices, live=True).status_code, 400)
        self.job.refresh_from_db()
        self.assertFalse(self.job.prices)
