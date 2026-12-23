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

    def test_direct_path_only_in_auto_mode(self):
        url = reverse("index")
        html = self.client.get(url, HTTP_REFERER="http://testserver/dashboard/").content.decode()
        self.assertIn('id="up-quick-in" checked', html)
        self.assertIn('id="up-run"', html)
        self.client.post(reverse("nf_mode"), {"nf_mode": "manual"})
        html = self.client.get(url, HTTP_REFERER="http://testserver/dashboard/").content.decode()
        self.assertNotIn('id="up-quick-in"', html)  # «Қўлда»: листларни смета­чи ўзи белгилайди — аввалгидек

    def test_simple_result_after_pricing_and_full_page_stays(self):
        from .pricing import fresh_url, result_url
        self._picker()
        n = next(i for i, p in enumerate(self.batch.pairs) if p["res"])
        pair = self.batch.pairs[n]
        r = self.client.post(reverse("batch_confirm", args=[self.batch.id]),
                             {f"include_{n}": "1", f"res_{n}": pair["res"], f"label_{n}": pair["label"]},
                             HTTP_X_REQUESTED_WITH="XMLHttpRequest").json()
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.jobs.count(), 1)
        self.assertEqual(r["url"], result_url(self.batch) + "?natija=1")
        html = self.client.get(r["url"]).content.decode()
        self.assertIn('id="rv-h"', html)
        self.assertIn('getElementById("rv-svodka").appendChild', html)  # сводка ва фоизлар ҳам натижанинг ўзида
        self.assertEqual(html.count('id="svodka"'), 1)
        self.assertIn('class="job-page"', html)  # батафсил саҳифа ҳам шу ерда — йўқолмайди
        self.assertNotIn('id="rv-h"', self.client.get(result_url(self.batch)).content.decode())
        self.batch.auto = False  # «Қўлда» — аввалгидек батафсил саҳифа
        self.assertEqual(fresh_url(self.batch), result_url(self.batch))

    def test_region_is_asked_until_user_picks_it(self):
        """Админ белгилаган вилоят билимсиз ишлатилмайди: йил тайёр, вилоят бўш."""
        from narxbaza.models import Config
        from resbase.models import BaseConfig
        from resbase.services import period_complete

        from .services import base_period_of
        Config.objects.update_or_create(pk=1, defaults={"enabled": True})
        cfg = BaseConfig.get()
        cfg.region, cfg.year = "toshkent_v", 2026
        cfg.save()
        period = base_period_of(self.user)
        self.assertFalse(period_complete(period))
        self.assertEqual(period["year"], 2026)
        self.client.post(reverse("base_period"), {"region": "samarqand", "year": "2026"})
        self.assertEqual(base_period_of(self.user)["region"], "samarqand")

    def test_zero_priced_resources_are_listed_once(self):
        from .views import _zero_rows

        def row(n, name, g, kind="other", status="EXACT"):
            return {"row": n, "name": name, "unit": "Т", "g": g, "kind": kind, "status": status}
        out = _zero_rows([row(1, "КРАН", 0, "machines"), row(2, "КРАН", 0, "machines"), row(3, "ПЕСОК", 5),
                          row(4, "ТРУД МАШИНИСТОВ", 0, "workers"), row(5, "ИШ", 0, status="WORK_HEADER")])
        self.assertEqual([(r["row"], r["count"]) for r in out], [(1, 2)])
