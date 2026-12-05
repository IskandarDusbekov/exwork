"""Нарх манбаи файл юклангандан кейин алмашса — жуфтликлар ва «ресурс топилмади» ҳолати янгиланади."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from jobs.folders import ready_stage
from jobs.models import Batch, Project
from jobs.services import remember_price_source, sync_source

LOCAL = {"key": "0:LRV", "file": 0, "sheet": "LRV", "file_name": "smeta.xls", "role": "local"}
RES = {"key": "1:RES", "file": 1, "sheet": "RES", "file_name": "res.xls", "role": "resource", "prices": 10}


class SourceSyncTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email="s@example.com", password="x")
        ready = mock.patch("jobs.services.base_ready", return_value=True)  # вилоят ва давр танланган
        self.base_ready = ready.start()
        self.addCleanup(ready.stop)

    def batch(self, sheets, pairs, **kw):
        return Batch.objects.create(owner=self.user, name="b", sheets=sheets, pairs=pairs, **kw)

    def test_local_without_res_switches_to_base(self):
        """Фақат локал юкланди («RES файлдан»), кейин «ресурс базасидан» танланди — жуфтлик базадан нархланади."""
        b = self.batch([LOCAL], [{"local": "0:LRV", "res": None, "include": False, "base": False}])
        remember_price_source(self.user, "base")
        self.assertTrue(sync_source(b))
        self.assertTrue(b.pairs[0]["base"] and b.pairs[0]["include"])
        self.assertIsNone(b.pairs[0]["res"])
        self.assertFalse(sync_source(b))  # иккинчи марта — ўзгармайди

    def test_back_to_res_restores_res_pick(self):
        b = self.batch([LOCAL, RES], [{"local": "0:LRV", "res": "1:RES", "include": True, "base": False}])
        remember_price_source(self.user, "base")
        sync_source(b)
        self.assertEqual((b.pairs[0]["res"], b.pairs[0]["base"]), (None, True))
        remember_price_source(self.user, "res")
        sync_source(b)
        self.assertEqual((b.pairs[0]["res"], b.pairs[0]["base"], b.pairs[0]["include"]), ("1:RES", False, True))

    def test_user_pick_is_kept(self):
        """Смета­чи ўзи танлаган жуфтликка тегилмайди."""
        b = self.batch([LOCAL, RES], [{"local": "0:LRV", "res": "1:RES", "include": True, "base": False, "picked": True}])
        remember_price_source(self.user, "base")
        self.assertFalse(sync_source(b))
        self.assertEqual(b.pairs[0]["res"], "1:RES")

    def test_base_without_period_keeps_res_mode(self):
        """Давр танланмаган бўлса — база ишламайди, жуфтлик ўзгармайди."""
        self.base_ready.return_value = False
        b = self.batch([LOCAL], [{"local": "0:LRV", "res": None, "include": False, "base": False}])
        remember_price_source(self.user, "base")
        self.assertFalse(sync_source(b))

    def test_folder_page_updates_review_state(self):
        """Папкадаги қисм: «локал бор, лекин унга мос ресурс топилмади» — база танлангач «тайёр» бўлади."""
        project = Project.objects.create(owner=self.user, name="p")
        part = self.batch([LOCAL], [{"local": "0:LRV", "res": None, "include": False, "base": False}],
                          project=project, folder="a", files=[{"name": "smeta.xls", "src": "a/smeta.xls"}])
        part.stage, part.message = ready_stage(part)
        part.save()
        self.assertEqual(part.stage, Batch.Stage.REVIEW)
        remember_price_source(self.user, "base")
        self.client.force_login(self.user)
        self.client.get(f"/folder/{project.id}/")
        part.refresh_from_db()
        self.assertEqual(part.stage, Batch.Stage.READY)
        self.assertTrue(part.pairs[0]["base"])
