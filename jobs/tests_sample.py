# i18n: ok-file — тестлар
"""«Намуна билан синаб кўриш» (jobs/sample.py), янги фойдаланувчининг содда иш столи ва тўхтаб қолган ишлар."""
import shutil
import tempfile

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from billing import lock
from billing.models import Entry, Unlock
from panel.models import Track

from . import sample
from .models import Batch, Job
from .services import remember_nf_auto, remember_price_source

TMP_MEDIA = tempfile.mkdtemp(prefix="narxlash_sample_")
INSIDE = {"HTTP_REFERER": "http://testserver/dashboard/"}


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class SampleTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("yangi@test.uz", "Kuchli-parol-2026", first_name="Я", last_name="Н")
        self.client.force_login(self.user)

    def _open(self):
        return self.client.post(reverse("sample_open"))

    def _own_empty(self):
        return Batch.objects.create(owner=self.user, name="Менинг файлим.xlsx")

    def test_one_click_gives_priced_result(self):
        r = self._open()
        job = Job.objects.get()
        self.assertRedirects(r, reverse("job", args=[job.id]), fetch_redirect_response=False)
        self.assertEqual((job.status, job.local_name), (Job.Status.DONE, "Намуна смета"))
        stats = job.result["stats"]
        self.assertEqual(stats["NOT_PRICED"], 1)  # атайлаб: «Топилмаганлар» қадами кўринсин
        self.assertEqual([x["name"] for x in job.result["rows"] if x["status"] == "NOT_FOUND"], [sample.MISSING])
        self.assertGreater(job.result["totals"]["s_nds"], 1e6)
        page = self.client.get(reverse("job", args=[job.id]))
        self.assertContains(page, "Бу — намуна смета.")
        self.assertEqual(self.client.get(reverse("job_download", args=[job.id])).status_code, 200)

    def test_second_click_reuses_and_deleted_is_made_again(self):
        self._open()
        first = Batch.objects.get()
        self._open()
        self.assertEqual(Batch.objects.get().pk, first.pk)
        self.client.post(reverse("work_delete", args=["object", first.id]))
        self._open()
        self.assertNotEqual(Batch.objects.get().pk, first.pk)

    def test_ignores_users_own_mode_and_price_source(self):
        remember_nf_auto(self.user, False)
        remember_price_source(self.user, "base")
        self._open()
        job = Job.objects.get()
        self.assertEqual((job.status, job.res_sheet, job.auto), (Job.Status.DONE, "RES", True))

    @override_settings(BILLING_ON=True, BILLING_UNOPENED_MAX=1)
    def test_open_and_free_but_not_for_bigger_content(self):
        self._open()
        job = Job.objects.get()
        self.assertFalse(lock.locked(self.user, job))
        self.assertEqual(lock.upload_block(self.user), "")  # очилмаган ишлар чегарасига кирмайди
        self.assertEqual(self.client.get(reverse("job_download", args=[job.id])).status_code, 200)
        self.assertTrue(Unlock.objects.get().free)
        self.assertFalse(Entry.objects.exists())
        job.rows_done += 1  # ичига каттароқ смета солинди — бепул эмас
        self.assertTrue(lock.locked(self.user, job))

    def test_only_post_only_logged_in_and_only_owner(self):
        self.assertEqual(self.client.get(reverse("sample_open")).status_code, 405)
        self._open()
        other = User.objects.create_user("boshqa@test.uz", "Kuchli-parol-2026", first_name="Б", last_name="Ш")
        self.client.force_login(other)
        self._open()
        self.assertEqual(Batch.objects.filter(owner=other).count(), 1)
        self.client.logout()
        self.assertEqual(self._open().status_code, 302)
        self.assertEqual(Batch.objects.count(), 2)

    def test_track_sample_is_not_in_funnel(self):
        r = self._open()
        self.client.get(r.url)
        self.assertEqual(list(Track.objects.filter(user=self.user).values_list("step", flat=True)), ["sample"])

    def test_new_user_dashboard_asks_one_question(self):
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "Сметангизни нархлаймизми?")
        self.assertContains(page, "quiet: true")  # йўриқнома ойнаси тугмаларни ёпмасин
        self.assertNotContains(page, 'id="ds-tabs"')
        self._open()  # намуна — ҳали ўз иши эмас
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "Намунани очиш")
        self.assertContains(self.client.get(reverse("index"), **INSIDE), "Тайёр файлингиз йўқми?")

    def test_landing_has_sample_button(self):
        """Бош саҳифа: кирганга — намунани очадиган форма, меҳмонга — рўйхатдан ўтиш."""
        form = f'action="{reverse("sample_open")}"'
        r = self.client.get(reverse("landing"))
        self.assertContains(r, form)
        self.client.logout()
        r = self.client.get(reverse("landing"))
        self.assertContains(r, "Намунада кўриш")
        self.assertNotContains(r, form)

    def test_stuck_upload_waits_for_user(self):
        """Тизим листни танимади: иш «Эътибор керак»да ва «Сизни кутяпти»да; намуна эса ҳисобга кирмайди."""
        self._open()
        self._own_empty()
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, 'id="ds-tabs"')
        self.assertEqual(page.context["attention_total"], 1)
        self.assertEqual(page.context["attention"][0]["name"], "Менинг файлим.xlsx")
        self.assertEqual((page.context["count_pending"], page.context["count_smetas"], page.context["rows_priced"]), (1, 1, 0))
        self.assertContains(page, "Смета топилмади — листни белгиланг")
        self.assertNotContains(page, "Ҳамма қатор нархланган")
        self.assertNotContains(self.client.get(reverse("index"), **INSIDE), "Тайёр файлингиз йўқми?")
