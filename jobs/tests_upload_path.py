"""Юклаш йўли (2-босқич): ҳаммаси аниқ бўлса қисқа хулоса, қолгани «Листларни кўриш»да; фоизлар ойнасиз."""
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.tests.test_batch import OBJ_LOCAL, OBJ_RES

from .models import Batch
from .tests import LoggedInTestCase


class UploadPathTests(LoggedInTestCase):
    def _picker(self, extra=""):
        files = [SimpleUploadedFile(Path(p).name, Path(p).read_bytes()) for p in (OBJ_LOCAL, OBJ_RES)]
        self.client.post(reverse("index"), {"files": files})
        self.batch = Batch.objects.latest("created")
        return self._get(extra)

    def _get(self, extra=""):
        return self.client.get(reverse("batch", args=[self.batch.id]) + "?partial=picker" + extra).content.decode()

    def test_summary_lists_each_smeta_with_its_price_source(self):
        html = self._picker()
        self.assertIn('class="pk-sum" hidden', html)  # қайси ҳолат — picker.js очади
        self.assertIn('data-sum="ok"', html)
        self.assertIn(Path(OBJ_RES).name, html[html.index('data-sum="ok"'):html.index('data-sum="nores"')])
        self.assertIn('data-step="1"', html)  # жадвалнинг ўзи ҳам бор — «Листларни кўриш» билан очилади
        self.assertNotIn("{#", html)

    def test_no_summary_in_manual_mode_or_folder_part(self):
        self._picker()
        self.assertNotIn("pk-sum", self._get("&embed=1"))
        self.client.post(reverse("nf_mode"), {"nf_mode": "manual", "batch": self.batch.id})
        self.assertNotIn("pk-sum", self._get())  # «Қўлда»: листларни смета­чи ўзи белгилайди — яширилмайди

    def test_percent_values_are_visible_before_start(self):
        self.client.post(reverse("upload_percents"), {"pct_prochie": "17,5"})
        self.assertRegex(self._picker(), r'data-for="pct_prochie" class="is-changed">[^<]*<b>17,5</b>%')

    def test_index_asks_only_for_file_first(self):
        html = self.client.get(reverse("index"), HTTP_REFERER="http://testserver/dashboard/").content.decode()
        self.assertNotIn("pk-num\"", html)  # қадам рақами фақат умумий йўлда
        self.assertIn('id="flow-2" hidden', html)
