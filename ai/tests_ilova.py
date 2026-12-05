"""Муҳандис AI — ўз иши (ai/ilova.py): файл → нархлаш, «ишларим», смета натижаси, техназор. AI чақирилмайди."""
from types import SimpleNamespace
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from ai import ilova, provider
from ai.models import Call
from rassenka.tests_ai import AI_ON

NO_AI = mock.patch.object(provider, "complete", side_effect=AssertionError("ўз иши — AI чақирилмасин"))


class DetectTests(TestCase):
    def test_kinds(self):
        cases = {
            "ишларим ҳолати": "ishlar",
            "ishlarim holati": "ishlar",
            "сметаларим": "ishlar",
            "нархланмаган сметалар": "ishlar",
            "мои сметы": "ishlar",
            "далолатномаларим": "texnazor",
            "техназор объектлари": "texnazor",
            "/job/7f6e1f1c-0000-4000-8000-000000000001/ натижаси": "natija",
            "бетон М200 нархи": "",  # нарх — эски кўникма
            "ғишт терим 380 мм": "",  # расценка
            "яширин ишлар акти намунаси": "",  # шаблон
        }
        for q, want in cases.items():
            with self.subTest(q=q):
                self.assertEqual(ilova.detect(q), want)
        self.assertEqual(ilova.detect("бетон нархи", files=["x"]), "narxlash")  # файл бор — доим нархлаш


@override_settings(**AI_ON)
class ViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("il@test.uz", "Kuchli-parol-2026", first_name="I", last_name="L")
        self.url = reverse("rassenka_ai")

    def test_works_list_without_ai(self):
        self.client.force_login(self.user)
        with NO_AI:
            r = self.client.post(self.url, {"q": "ишларим ҳолати", "chat": "c1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["il"].kind, "ishlar")
        self.assertContains(r, "Ҳали ишингиз йўқ")
        c = Call.objects.get()
        self.assertEqual((c.task, c.status, c.intent, c.chat), ("ilova", Call.Status.ALGO, "ilova", "c1"))

    def test_files_go_to_pricing(self):
        self.client.force_login(self.user)
        batch = SimpleNamespace(id="7f6e1f1c-0000-4000-8000-000000000001", name="Объект 1", pairs=[["a", "b"]])
        f1 = SimpleUploadedFile("local.xlsx", b"PK..")
        f2 = SimpleUploadedFile("res.xls", b"..")
        with NO_AI, mock.patch("jobs.services.create_batch", return_value=batch) as cb, \
                mock.patch("jobs.services.check_quota"):
            r = self.client.post(self.url, {"q": "", "files": [f1, f2]})
        self.assertEqual([f.name for f in cb.call_args[0][1]], ["local.xlsx", "res.xls"])
        il = r.context["il"]
        self.assertEqual((il.kind, il.big, il.error), ("narxlash", "Объект 1", ""))
        self.assertContains(r, reverse("batch", args=[batch.id]))
        self.assertContains(r, "Нархлашга қўйилди")

    def test_wrong_file_type(self):
        self.client.force_login(self.user)
        with NO_AI, mock.patch("jobs.services.create_batch") as cb:
            r = self.client.post(self.url, {"q": "нархла", "files": [SimpleUploadedFile("rasm.png", b"x")]})
        cb.assert_not_called()
        self.assertContains(r, "Фақат Excel")

    def test_guest_cannot_send_files(self):
        with NO_AI, mock.patch("jobs.services.create_batch") as cb:
            r = self.client.post(self.url, {"q": "нархла", "files": [SimpleUploadedFile("a.xlsx", b"x")]})
        cb.assert_not_called()
        self.assertContains(r, "тизимга киринг")

    def test_guest_works_question_is_not_personal(self):
        """Меҳмонда «ишларим» — ўз иши йўқ: одатдаги йўлга кетади (ҳеч кимнинг иши кўрсатилмайди)."""
        with mock.patch.object(provider, "complete", side_effect=provider.AIError("x")):
            r = self.client.post(self.url, {"q": "ишларим ҳолати"})
        self.assertNotIn("il", r.context or {})

    def test_other_users_job_hidden(self):
        from jobs.models import Job
        other = User.objects.create_user("o@test.uz", "Kuchli-parol-2026")
        job = Job.objects.create(owner=other, local_name="сир.xlsx", res_name="r.xlsx")
        self.client.force_login(self.user)
        with NO_AI:
            r = self.client.post(self.url, {"q": f"{job.id} натижаси"})
        self.assertContains(r, "Бундай иш топилмади")
        self.assertNotContains(r, "сир.xlsx")

    def test_skill_button_bypasses_personal(self):
        """«Бошқа йўл билан» тугмаси (skill) — одам турини ўзи танлаган: ўз иши тармоғига кирмайди."""
        self.client.force_login(self.user)
        with mock.patch.object(ilova, "answer") as ans, \
                mock.patch.object(provider, "complete", side_effect=provider.AIError("x")):
            self.client.post(self.url, {"q": "ишларим ҳолати", "skill": "rassenka"})
        ans.assert_not_called()

    def test_page_has_attach_for_members_only(self):
        page = reverse("rassenka_ai_page")
        self.assertNotContains(self.client.get(page), 'id="aifile"')
        self.client.force_login(self.user)
        self.assertContains(self.client.get(page), 'id="aifile"')

    def test_short_url_and_menu(self):
        q = "?q=%D0%B1%D0%B5%D1%82%D0%BE%D0%BD"  # «бетон» — браузер юборгандек
        self.assertRedirects(self.client.get("/ai/" + q), reverse("rassenka_ai_page") + q, fetch_redirect_response=False)
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("dashboard")), reverse("rassenka_ai_page"))
