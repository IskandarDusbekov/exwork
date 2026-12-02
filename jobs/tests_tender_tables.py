# i18n: ok-file — тестлар
"""«Тендер жадваллари · 3 та»: нархланган сметадан ZIP (учта Excel), жами смета сводкаси билан бир хил;
пулли режимда — сметани юклаб олиш шарти билан."""
import shutil
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from accounts.models import User
from billing.models import Tariff
from core.tests.conftest import build_local, build_res

from . import tender_tables
from .models import Job

TMP_MEDIA = tempfile.mkdtemp(prefix="narxlash_tt_")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class TenderTablesTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = Path(tempfile.mkdtemp(prefix="narxlash_tt_src_"))
        cls.local = build_local(cls.src / "Локал.xlsx")
        cls.res = build_res(cls.src / "Ресурс.xlsx")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.src, ignore_errors=True)
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("tt@test.uz", "Kuchli-parol-2026", first_name="Ali", last_name="V",
                                             email_verified=True)
        self.client.force_login(self.user)

    def _priced(self):
        files = {k: SimpleUploadedFile(p.name, p.read_bytes()) for k, p in (("local", self.local), ("res", self.res))}
        self.client.post(reverse("index"), files)
        job = Job.objects.latest("created")
        self.client.post(reverse("job_run", args=[job.id]), {"local_sheet": job.local_sheet, "res_sheet": job.res_sheet,
                                                              "fuzzy": "95", "mode": "smart"})
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.DONE)
        return job

    def test_zip_has_three_tables_and_totals_match_smeta(self):
        job = self._priced()
        page = self.client.get(reverse("job", args=[job.id]))
        self.assertContains(page, reverse("job_tender_tables", args=[job.id]))
        r = self.client.get(reverse("job_tender_tables", args=[job.id]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/zip")
        self.assertIn("attachment", r["Content-Disposition"])
        z = zipfile.ZipFile(BytesIO(b"".join(r.streaming_content)))
        self.assertEqual(sorted(z.namelist()), sorted(["Ведомость объемов работ.xlsx", "Ведомость компонентов.xlsx",
                                                       "Сводная таблица.xlsx"]))
        for name in z.namelist():
            load_workbook(BytesIO(z.read(name)))  # очилади
        t = tender_tables.tables_for(job)
        self.assertEqual(t.warnings, [])
        self.assertAlmostEqual(t.costs["pryamye"], job.result["totals"]["pryamye"], places=2)
        self.assertAlmostEqual(sum(i.total for i in t.items), job.result["totals"]["pryamye"], places=2)
        self.assertTrue(any(not i.heading for i in t.items))

    def test_other_users_job_is_hidden(self):
        job = self._priced()
        other = User.objects.create_user("tt2@test.uz", "Kuchli-parol-2026", first_name="B", last_name="V",
                                         email_verified=True)
        self.client.force_login(other)
        r = self.client.get(reverse("job_tender_tables", args=[job.id]))
        self.assertEqual(r.status_code, 404)

    @override_settings(BILLING_ON=True, BILLING_ROW_PRICE=4, BILLING_PREVIEW_PCT=25, BILLING_UNOPENED_MAX=0)
    def test_paid_mode_needs_same_gate_as_download(self):
        Tariff.objects.all().delete()
        Tariff.objects.create(name="Бепул", price=0, rows=0, objects_limit=1, order=0)
        job = self._priced()
        r = self.client.get(reverse("job_tender_tables", args=[job.id]))
        self.assertEqual(r.status_code, 402)


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class FolderTenderTablesTests(TestCase):
    """Папка: ҳамма сметалар офёрта тартибида, сариқ сарлавҳалари билан; фоизлари ҳар хил бўлса ҳам жами тўғри."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = Path(tempfile.mkdtemp(prefix="narxlash_tt_src_"))
        cls.local = build_local(cls.src / "Локал.xlsx")
        cls.res = build_res(cls.src / "Ресурс.xlsx")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.src, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        from .models import Batch, Project
        from .services import recompute
        self.user = User.objects.create_user("ttf@test.uz", "Kuchli-parol-2026", first_name="O", last_name="F")
        self.client.force_login(self.user)
        self.project = Project.objects.create(owner=self.user, name="Мактаб 5", status=Project.Status.DONE)
        self.jobs = []
        for folder, percents in (("1. Блок-А", {}), ("2. Благоустройство", {"prochie": 0.1})):
            batch = Batch.objects.create(owner=self.user, name=folder, project=self.project, folder=folder)
            job = Job.objects.create(owner=self.user, batch=batch, batch_label=folder, local_name=f"{folder}.xlsx",
                                     res_name="r.xlsx", local_path="in/local.xlsx", res_path="in/res.xlsx",
                                     percents=percents, local_sheet="202611450_БВ", res_sheet="202611450_БР")
            job.abs("in").mkdir(parents=True, exist_ok=True)
            shutil.copy(self.local, job.abs(job.local_path))
            shutil.copy(self.res, job.abs(job.res_path))
            recompute(job)
            job.status = Job.Status.DONE
            job.save()
            self.jobs.append(job)

    def _zip(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        return zipfile.ZipFile(BytesIO(b"".join(r.streaming_content)))

    def test_folder_zip_has_every_smeta_in_order(self):
        z = self._zip(reverse("project_tender_tables", args=[self.project.id]))
        vor = load_workbook(BytesIO(z.read("Ведомость объемов работ.xlsx"))).active
        blocks = [vor.cell(r, 1).value for r in range(7, vor.max_row + 1)
                  if vor.cell(r, 1).fill.fgColor.rgb == "FFFFFF00"]
        self.assertEqual(len(blocks), 2)
        self.assertTrue(blocks[0].startswith("1.") and blocks[1].startswith("2."), blocks)
        tables, jobs = tender_tables.work_tables(self.project)
        from core.tender_tables import totals_of
        expected = sum(j.result["totals"]["s_nds"] for j in self.jobs)
        self.assertAlmostEqual(totals_of(tables)["s_nds"], expected, places=2)
        self.assertIsNotNone(tables.fixed)  # фоизлар ҳар хил

    def test_job_page_points_to_combined_and_ofyorta_button(self):
        page = self.client.get(reverse("job", args=[self.jobs[0].id]))
        self.assertContains(page, reverse("project_tender_tables", args=[self.project.id]))
        self.assertNotContains(page, reverse("job_tender_tables", args=[self.jobs[0].id]))
        folder = self.client.get(reverse("project", args=[self.project.id]))
        self.assertContains(folder, reverse("project_tender_tables", args=[self.project.id]))

    def test_ofyorta_order_and_inclusion_are_used(self):
        from . import ofyorta
        doc = ofyorta.for_project(self.project)
        parts = [dict(p, include=(i == 1), title=f"Қисм {i}") for i, p in enumerate(reversed(doc.parts))]
        r = self.client.post(reverse("project_ofyorta_save", args=[self.project.id]),
                             {"parts": __import__("json").dumps(parts), "name": "Мактаб 5", "action": "tender"})
        self.assertRedirects(r, reverse("project_tender_tables", args=[self.project.id]), fetch_redirect_response=False)
        tables, jobs = tender_tables.work_tables(self.project)
        self.assertEqual([i.name for i in tables.items if i.block], ["Қисм 1"])
        self.assertEqual(len(jobs), 1)

    def test_button_has_progress_and_fetch_errors_are_json(self):
        page = self.client.get(reverse("project", args=[self.project.id]))
        self.assertContains(page, "data-dl")
        self.assertContains(page, "dl-spin")
        from . import ofyorta
        doc = ofyorta.for_project(self.project)
        parts = [dict(p, include=False) for p in doc.parts]
        r = self.client.post(reverse("project_ofyorta_save", args=[self.project.id]),
                             {"parts": __import__("json").dumps(parts), "name": "Мактаб 5", "action": "tender"},
                             HTTP_X_DOWNLOAD="1")
        self.assertEqual(r.status_code, 400)
        self.assertIn("error", r.json())
        r = self.client.get(reverse("project_tender_tables", args=[self.project.id]), HTTP_X_DOWNLOAD="1")
        self.assertEqual(r.status_code, 400)  # офёртада биронтаси белгиланмаган
        r = self.client.get(reverse("project_tender_tables", args=[self.project.id]))
        self.assertEqual(r.status_code, 302)  # оддий ҳавола — аввалгидек хабар билан қайтади

    def test_switched_off_in_panel_hides_buttons(self):
        from panel.models import SiteSetting
        SiteSetting.objects.create(key="tender_tables", value=False)
        cache.clear()
        self.assertNotContains(self.client.get(reverse("project", args=[self.project.id])),
                               reverse("project_tender_tables", args=[self.project.id]))
        self.assertNotContains(self.client.get(reverse("job", args=[self.jobs[0].id])), "tender-tables")
        self.assertEqual(self.client.get(reverse("project_tender_tables", args=[self.project.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse("job_tender_tables", args=[self.jobs[0].id])).status_code, 404)
