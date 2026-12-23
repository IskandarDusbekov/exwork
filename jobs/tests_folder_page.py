"""Ичма-ич папка саҳифаси: битта хулоса, иш керак бўлгани тепада, етишмаган нарх файли шу ерда қўшилади."""
import re
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.tests.test_batch import OBJ_LOCAL, OBJ_RES

from . import folders
from .models import Batch, Project
from .tests import LoggedInTestCase
from .views import _common_parents

LOCAL, RES = Path(OBJ_LOCAL).read_bytes(), Path(OBJ_RES).read_bytes()


class FolderPageTests(LoggedInTestCase):
    def _folder(self, files):
        data = {"files": [SimpleUploadedFile(p.split("/")[-1], b) for p, b in files.items()], "paths": list(files)}
        with mock.patch.object(folders, "start", lambda project: folders._run(project.id)):
            r = self.client.post(reverse("project_create"), data)
        self.assertEqual(r.status_code, 200, r.content)
        self.project = Project.objects.get()
        return self._page()

    def _page(self, extra=""):
        return self.client.get(reverse("project", args=[self.project.id]) + extra).content.decode()

    def _two(self):
        return self._folder({"Мактаб/1-блок/Электр/lokal.xlsx": LOCAL, "Мактаб/1-блок/Электр/res.xlsx": RES,
                             "Мактаб/2-блок/Сантехника/lokal.xlsx": LOCAL})

    def _add(self, part, name="res.xlsx", body=RES):
        with mock.patch.object(folders, "start", lambda project: None):
            return self.client.post(reverse("batch_file_add", args=[part.id]), {"file": SimpleUploadedFile(name, body)},
                                    headers={"x-requested-with": "fetch"})

    def test_part_that_needs_work_is_first_and_counted_once(self):
        html = self._two()
        self.assertEqual(re.findall(r'class="pp-part [^"]*" data-state="(\w+)" data-path="([^"]+)"', html),
                         [("review", "2-блок/Сантехника"), ("ready", "1-блок/Электр")])
        self.assertIn('<span class="pp-par">2-блок › </span>Сантехника', html)
        self.assertIn("1 тасини тўғирлаш керак", html)
        self.assertRegex(html, r'id="pp-ready" data-n="[1-9]\d*"')
        self.assertIn("1 таси қолади", html)
        self.assertNotIn("Ҳаммасини бошлаш", html)
        self.assertNotIn("{#", html)

    def test_all_ready_says_press_start(self):
        html = self._folder({"М/а/lokal.xlsx": LOCAL, "М/а/res.xlsx": RES})
        self.assertNotIn("pp-now is-need", html)
        self.assertNotIn("data-fop=\"add\"", html)
        self.assertRegex(html, r'data-for="pct_prochie"[^>]*>[^<]*<b>')  # фоизлар ойнасиз кўринади

    def test_missing_price_file_is_added_in_place(self):
        self._two()
        part = self.project.parts.get(folder="2-блок/Сантехника")
        own = {p["local"]: p["res"] for p in part.pairs if p["res"]}  # файлнинг ўзидаги RES билан жуфтланганлари
        self.assertLess(len(own), len(part.pairs))
        n = len(part.pairs)
        r = self._add(part)
        self.assertEqual((r.status_code, r.json()["ok"]), (200, True), r.content)
        part.refresh_from_db()
        self.project.refresh_from_db()
        self.assertEqual((part.stage, len(part.pairs)), (Batch.Stage.READY, n))
        self.assertTrue(all(p["res"] and p["include"] for p in part.pairs))
        self.assertEqual({p["local"]: p["res"] for p in part.pairs if p["local"] in own}, own)  # тегилмади
        self.assertIn("2-блок/Сантехника/res.xlsx", [f["path"] for f in self.project.files])
        self.assertTrue(self.project.abs("src/2-блок/Сантехника/res.xlsx").is_file())
        self.assertNotIn("тасини тўғирлаш керак", self._page())
        with mock.patch.object(folders, "start", lambda project: folders._run(project.id)):
            self.client.post(reverse("project_price", args=[self.project.id]))
        part.refresh_from_db()
        self.assertEqual(part.stage, Batch.Stage.DONE, part.message)
        self.assertFalse(self._add(part).json()["ok"])  # нархланганига қўшилмайди

    def test_added_file_never_overwrites_and_broken_file_changes_nothing(self):
        self._two()
        part = self.project.parts.get(folder="2-блок/Сантехника")
        r = self._add(part, "bad.xlsx", b"not excel")
        self.assertEqual(r.status_code, 400)
        part.refresh_from_db()
        self.assertEqual(len(part.files), 1)
        self.assertFalse(self.project.abs("src/2-блок/Сантехника/bad.xlsx").exists())
        self.assertTrue(self._add(part, "lokal.xlsx").json()["ok"])  # номи бир хил — «(2)» бўлиб тушади
        part.refresh_from_db()
        self.assertEqual([f["name"] for f in part.files], ["lokal.xlsx", "lokal (2).xlsx"])
        self.assertEqual(self.project.abs("src/2-блок/Сантехника/lokal.xlsx").read_bytes(), LOCAL)

    def test_only_owner_can_add(self):
        from django.contrib.auth import get_user_model
        self._two()
        part = self.project.parts.get(folder="2-блок/Сантехника")
        self.client.force_login(get_user_model().objects.create_user("boshqa@test.uz", "Kuchli-parol-2026"))
        self.assertEqual(self._add(part).status_code, 404)

    def test_low_match_is_flagged_but_not_blocked(self):
        self._folder({"М/а/lokal.xlsx": LOCAL, "М/а/res.xlsx": RES})
        part = self.project.parts.get()
        for p in part.pairs:
            p["overlap"] = 0.5
        part.save()
        html = self._page()
        self.assertIn("Бошлаш мумкин, лекин 1 тасини кўриб қўйинг", html)
        self.assertNotIn('class="pk-go" disabled', html)
        for p in part.pairs:
            p["picked"] = True  # смета­чи ўзи танлаган — қайта сўралмайди
        part.save()
        self.assertNotIn("кўриб қўйинг", self._page())

    def test_saved_pick_redraws_summary_and_counter(self):
        self._two()
        part = self.project.parts.get(folder="1-блок/Электр")
        html = self._page(f"?partial=part&id={part.id}")
        for k in ("head", "todo", "note"):
            self.assertIn(f'data-live="{k}"', html)

    def test_common_parents(self):
        self.assertEqual(_common_parents(["М/1/а", "М/2/б"]), 1)
        self.assertEqual(_common_parents(["М/1/а", "М/1/б"]), 2)
        self.assertEqual(_common_parents(["а", "М/1/б"]), 0)
        self.assertEqual(_common_parents([""]), 0)
