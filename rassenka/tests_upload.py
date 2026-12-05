"""Панелдан юклаш (файл, архив, папка) → ажратиш → тасдиқлаб йиғиш; сайтда кўриниш созламаси; сайт статистикаси."""
import io
import shutil
import tempfile
import zipfile

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from accounts.models import User

from . import browse as B
from . import harvest as h
from . import sitestats as SS
from .models import Config, Rate, RateJob, SiteDay, SiteQuery, Upload, UploadFile
from .tests import job, screed

PASSWORD = "Kuchli-parol-2026"


def lrv_bytes(labor=5.86, extra_work=False) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "_ЛРВ"
    ws.append([None, None, "ЛОКАЛЬНАЯ РЕСУРСНАЯ ВЕДОМОСТЬ №"])
    ws.append(["N п.п.", "Шифр номера нормативов и коды ресурсов", "Наименование работ и затрат",
               "Единица измерения", "Количество"])
    ws.append([None, None, None, None, "на. ед. измерения", "по проектным данным"])
    ws.append([1, 2, 3, 4, 5, 6])
    ws.append([1, "Е0101-197-02", "РАЗРАБОТКА ГРУНТА БУЛЬДОЗЕРАМИ", "1000 М3 ГРУНТА", 1.5549])
    ws.append([1.1, 1, "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", labor, 9.1117])
    ws.append([1.2, "258", "БУЛЬДОЗЕРЫ 79 КВТ", "МАШ.-Ч", 3.92, 6.0952])
    ws.append([1.3, "3", "ЗАТРАТЫ ТРУДА МАШИНИСТОВ", "ЧЕЛ.-Ч", 3.92, 6.0952])
    if extra_work:
        ws.append([2, "Е2701-005-01", "УСТРОЙСТВО ОСНОВАНИЯ ПЕСЧАНОГО", "1000М2", 0.882])
        ws.append([2.1, 1, "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", 34.7, 30.6054])
        ws.append([2.2, "4110", "ПЕСОК ДЛЯ СТРОИТЕЛЬНЫХ РАБОТ", "М3", 122, 107.6])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def other_bytes() -> bytes:
    wb = Workbook()
    wb.active.append(["Акт выполненных работ", "сумма"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


@override_settings(RASSENKA_INLINE=True)
class UploadTests(TestCase):
    def setUp(self):
        cache.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.staff = User.objects.create_user("staff@test.uz", PASSWORD, first_name="S", last_name="T", is_staff=True)
        self.client.force_login(self.admin)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)
        cache.clear()

    def _upload(self, files, **extra):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("panel:rassenka_upload"), {"file": files, **extra})
        self.assertEqual(r.status_code, 302, r.content[:400])
        return r

    def _act(self, up, act, **data):
        r = self.client.post(reverse("panel:rassenka_upload_act", args=[up.pk]), {"act": act, **data})
        self.assertEqual(r.status_code, 302)
        up.refresh_from_db()
        return r

    def test_archive_separates_review_commit_withdraw(self):
        arc = io.BytesIO()
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr("Объект/смета1.xlsx", lrv_bytes(extra_work=True))
            z.writestr("Объект/смета1 копия.xlsx", lrv_bytes(extra_work=True))  # худди шу — такрор
            z.writestr("Объект/акт.xlsx", other_bytes())  # расценка йўқ
            z.writestr("Объект/readme.pdf", b"%PDF")
        self._upload([SimpleUploadedFile("Объект.zip", arc.getvalue())])
        up = Upload.objects.get()
        self.assertEqual(up.status, Upload.Status.REVIEW)
        files = {f.name.split("/")[-1]: f for f in up.files.all()}
        self.assertEqual(set(files), {"смета1.xlsx", "смета1 копия.xlsx", "акт.xlsx"})
        first, copy = sorted([files["смета1.xlsx"], files["смета1 копия.xlsx"]], key=lambda f: f.pk)
        self.assertEqual((first.n_works, first.n_new, first.state), (2, 2, UploadFile.State.OK))
        self.assertEqual(copy.state, UploadFile.State.SKIP)
        self.assertIn("шу юклашда бор", copy.dup)
        self.assertEqual((files["акт.xlsx"].n_works, files["акт.xlsx"].state), (0, UploadFile.State.SKIP))
        self.assertFalse(Rate.objects.exists())  # тасдиқсиз базага кирмайди

        page = self.client.get(reverse("panel:rassenka_upload_view", args=[up.pk]))
        self.assertContains(page, "Базага йиғиш (1 файл)")
        self.assertContains(page, "шу юклашда бор")
        fpage = self.client.get(reverse("panel:rassenka_upload_file", args=[up.pk, first.pk]))
        self.assertContains(fpage, "Е2701-005-01")
        self.assertContains(fpage, "базада йўқ")
        self.assertContains(fpage, "ПЕСОК ДЛЯ СТРОИТЕЛЬНЫХ РАБОТ")

        self.staff_cannot(up)
        self._act(up, "commit")
        self.assertEqual(up.status, Upload.Status.DONE)
        rate = Rate.objects.get(shifr="Е0101-197-02")
        self.assertEqual((rate.n_smeta, rate.n_owners), (1, 1))
        cats = dict(rate.res.values_list("code", "category"))
        self.assertEqual(cats, {"1": "I", "258": "J", "3": "J"})  # машинистлар — машина қисми
        self.assertEqual(RateJob.objects.get(source="upload").upload_file, first)

        # нусхани ҳам олсак (ўзгартириш учун аввал базадан олинади)
        self._act(up, "ok", ids=[copy.pk])
        self.assertEqual(UploadFile.objects.get(pk=copy.pk).state, UploadFile.State.SKIP)  # DONE — ўзгармайди
        self._act(up, "withdraw")
        self.assertEqual(up.status, Upload.Status.REVIEW)
        self.assertFalse(Rate.objects.exists())
        self._act(up, "ok", ids=[copy.pk])
        self._act(up, "commit")
        self.assertEqual(Rate.objects.get(shifr="Е0101-197-02").n_owners, 1)  # нусха қўлда олинса ҳам — бир манба

        # «Ҳамма сметалардан йиғиш» юклангандагиларни ўчирмайди
        h.harvest_job(job(screed(), owner=1))
        h.harvest_all()
        self.assertEqual(Rate.objects.get(shifr="Е0101-197-02").n_owners, 1)

        self.client.post(reverse("panel:rassenka_upload_act", args=[up.pk]), {"act": "delete"})
        self.assertFalse(Upload.objects.exists())
        self.assertFalse(Rate.objects.filter(shifr="Е0101-197-02").exists())

    def staff_cannot(self, up):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("panel:rassenka_upload_view", args=[up.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("panel:rassenka_upload_act", args=[up.pk]), {"act": "commit"}).status_code, 403)
        self.client.force_login(self.admin)

    def test_folder_upload_and_same_files_again(self):
        files = [SimpleUploadedFile("Папка/a.xlsx", lrv_bytes()), SimpleUploadedFile("Папка/b.xlsx", lrv_bytes(labor=6.1)),
                 SimpleUploadedFile("Папка/rasm.png", b"\x89PNG")]
        self._upload(files, folder="Папка")
        up = Upload.objects.get()
        self.assertEqual(up.title, "Папка")
        self.assertEqual(up.files.filter(state=UploadFile.State.OK).count(), 2)  # норма фарқли — такрор эмас
        self._act(up, "commit")
        r = Rate.objects.get(shifr="Е0101-197-02")
        self.assertEqual((r.n_owners, r.n_variants), (2, 1))
        # бир хил файллар қайта — янги юклаш очилмайди
        self._upload([SimpleUploadedFile("Папка/a.xlsx", lrv_bytes()), SimpleUploadedFile("Папка/b.xlsx", lrv_bytes(labor=6.1))],
                     folder="Папка")
        self.assertEqual(Upload.objects.count(), 1)
        # бошқа номда, лекин базада бор — «олинмайди», сабаби билан
        self._upload([SimpleUploadedFile("янги.xlsx", lrv_bytes())])
        f = Upload.objects.order_by("-pk").first().files.get()
        self.assertEqual(f.state, UploadFile.State.SKIP)
        self.assertIn("базада бор", f.dup)

    def test_nothing_excel(self):
        r = self.client.post(reverse("panel:rassenka_upload"), {"file": [SimpleUploadedFile("a.pdf", b"%PDF")]})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Upload.objects.exists())

    def test_pages_render(self):
        h.harvest_job(job(screed(), owner=1))
        for name in ("rassenka_uploads", "rassenka_stats", "rassenka_site", "rassenka_config", "rassenka"):
            r = self.client.get(reverse(f"panel:{name}"))
            self.assertEqual(r.status_code, 200, name)
            self.assertContains(r, 'href="/panel/rassenka/uploads/"')


class ConfigTests(TestCase):
    def setUp(self):
        cache.clear()
        h.harvest_job(job(screed(), owner=1))
        h.harvest_job(job(screed(), owner=2))
        from .tests_public import brick
        h.harvest_job(brick(owner=1))
        self.admin = User.objects.create_superuser("admin@test.uz", PASSWORD, first_name="A", last_name="D")
        self.staff = User.objects.create_user("staff@test.uz", PASSWORD, first_name="S", last_name="T", is_staff=True)

    def tearDown(self):
        cache.clear()

    def test_modes(self):
        cfg = Config.get()
        self.assertEqual(B.public_qs(cfg).count(), 1)
        cfg.site_mode = "all"
        self.assertEqual(B.public_qs(cfg).count(), 2)
        cfg.site_mode, cfg.top_n = "top", 1
        self.assertEqual(list(B.public_qs(cfg).values_list("shifr", flat=True)), ["Е1101-011-01"])
        cfg.site_mode = "off"
        self.assertEqual(B.public_qs(cfg).count(), 0)
        cfg.site_mode, cfg.trust = "trust", 1
        self.assertEqual(B.public_qs(cfg).count(), 2)

    def test_panel_saves_and_site_follows(self):
        url = reverse("panel:rassenka_config")
        r = self.client.get(reverse("rassenka_public"))
        self.assertContains(r, "Ҳозир очиқ рўйхатда")
        self.assertNotContains(r, "Е0801-002-01")
        self.client.force_login(self.staff)
        self.client.post(url, {"site_mode": "all"})
        self.assertEqual(Config.get().site_mode, "trust")  # staff — фақат кўради
        self.client.force_login(self.admin)
        r = self.client.post(url, {"site_mode": "all", "trust": "2", "top_n": "500"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Config.get().site_mode, "all")
        self.assertFalse(Config.get().note)  # белгиланмаган
        self.client.logout()
        r = self.client.get(reverse("rassenka_public"))
        self.assertContains(r, "Е0801-002-01")
        self.assertNotContains(r, "Ҳозир очиқ рўйхатда")
        r = self.client.get(reverse("rassenka_rate", args=["Е0801-002-01"]))
        self.assertContains(r, "КИРПИЧ КЕРАМИЧЕСКИЙ")
        self.assertNotIn("X-Robots-Tag", r)


class SiteStatsTests(TestCase):
    def setUp(self):
        cache.clear()
        h.harvest_job(job(screed(), owner=1))
        h.harvest_job(job(screed(), owner=2))

    def tearDown(self):
        cache.clear()

    def test_counts_views_searches_rates(self):
        ua = {"HTTP_USER_AGENT": "Mozilla/5.0 Chrome/120", "HTTP_REFERER": "https://t.me/x"}
        self.client.get(reverse("rassenka_public"), **ua)
        self.client.get(reverse("rassenka_public"), {"q": "стяжек"}, **ua)
        self.client.get(reverse("rassenka_public"), {"q": "стяжек"}, **ua)  # қайта — бир марта
        self.client.get(reverse("rassenka_public"), {"q": "кровля"}, **ua)
        self.client.get(reverse("rassenka_rate", args=["Е1101-011-01"]), **ua)
        self.client.get(reverse("rassenka_public"), HTTP_USER_AGENT="Googlebot/2.1")  # бот — санамайди
        SS.flush()
        d = SiteDay.objects.get()
        self.assertEqual((d.visitors, d.views, d.rate_views, d.searches, d.empty), (1, 4, 1, 2, 1))
        self.assertEqual(d.extra["src"]["tg"], 5)
        self.assertEqual(d.extra["rate"], {"Е1101-011-01": 1})
        self.assertEqual(SiteQuery.objects.get(text="кровля").empty, 1)
        rep = SS.report(7)
        self.assertEqual(rep["tot"]["searches"], 2)
        self.assertEqual(rep["rates"][0]["shifr"], "Е1101-011-01")
