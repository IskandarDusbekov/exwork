# i18n: ok-file — тестлар
"""Очилмаган смета (billing/lock.py): бошидаги 25% очиқ, қолган нарх, жами ва НДС — сохта; ҳақиқий рақам
саҳифа, JSON ва Excel кўринишида умуман йўқ. Очгач — ҳаммаси."""
import copy
import json
import shutil
import tempfile
from pathlib import Path

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from billing import lock
from billing.models import Entry, Seen, Tariff, Unlock
from core.tests.conftest import build_local, build_res

from .models import Job
from .templatetags.narx import som

TMP_MEDIA = tempfile.mkdtemp(prefix="narxlash_lock_")
ON = override_settings(MEDIA_ROOT=TMP_MEDIA, BILLING_ON=True, BILLING_ROW_PRICE=4, BILLING_PREVIEW_PCT=25,
                       BILLING_UNOPENED_MAX=0)


def _nums(job):
    """Ҳақиқий жамилар ва очиқ қисмдан кейинги (яширин) қаторларнинг суммалари — саҳифада бўлмаслиги керак."""
    res = job.result
    last, _s, _t = lock.cut(res)
    shown = {som(r.get("h")) for r in res["rows"] if r["row"] <= last} | {som(r.get("g")) for r in res["rows"] if r["row"] <= last}
    hidden = [r["h"] for r in res["rows"] if r["row"] > last and isinstance(r.get("h"), (int, float)) and r["h"] > 1000]
    secret = {som(res["totals"]["s_nds"]), som(res["totals"]["bez_nds"])}
    secret |= {som(h) for h in sorted(hidden, reverse=True)[:5]} - shown
    # бутун қисми, оддий бўшлиқ билан: саҳифа (som —  ) ва Excel кўриниши (бўшлиқ, бошқа каср) бир хил текширилади
    out = {x.replace(" ", " ").split(",")[0] for x in secret}
    return {x for x in out if len(x.replace(" ", "")) >= 5}


def _norm(text):
    return text.replace(" ", " ").replace("&nbsp;", " ")


@ON
class LockTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = Path(tempfile.mkdtemp(prefix="narxlash_lock_src_"))
        cls.local = build_local(cls.src / "Локал 3.xlsx")
        cls.res = build_res(cls.src / "Ресурс 3.xlsx")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.src, ignore_errors=True)
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        cache.clear()
        Tariff.objects.all().delete()
        Tariff.objects.create(name="Бепул", price=0, rows=100000, objects_limit=1, order=0)
        self.user = User.objects.create_user("lock@test.uz", "Kuchli-parol-2026", first_name="Ali", last_name="V",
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

    def _open(self, job):
        """«Очиш» → тасдиқлаш саҳифаси (тарифдан бўлса ҳам) → «Тасдиқлаш ва очиш»."""
        r = self.client.get(reverse("job_open", args=[job.id]))
        self.assertEqual(r.status_code, 402)
        self.assertContains(r, "Тасдиқлаш ва очиш", status_code=402)
        self.assertFalse(Unlock.objects.filter(user=self.user, key=f"job:{job.id}").exists())
        return self._pay(r)

    def _pay(self, r):
        """Тасдиқлаш саҳифасидаги форма: POST ``billing:confirm`` → ``next`` (дарвоза энди ўтказади)."""
        self.assertContains(r, 'method="post"', status_code=402)
        back = self.client.post(r.context["pay_url"], {"pay": r.context["pay_token"], "next": r.context["next"]})
        self.assertEqual(back.status_code, 302)
        return self.client.get(back["Location"])

    def _all_views(self, job):
        """Смета саҳифаси, жадвал бўлаги, ҳолат JSON'и ва нархланган Excel кўриниши — бир матнда."""
        page = self.client.get(reverse("job", args=[job.id])).content.decode()
        grid = self.client.get(reverse("job_grid", args=[job.id]), {"from": 0}).json()["html"]
        state = json.dumps(self.client.get(reverse("job_state", args=[job.id])).json(), ensure_ascii=False)
        sheet = self.client.get(reverse("job_sheet", args=[job.id]), {"f": "out"}).json()["html"]
        return page, grid, state, sheet

    def test_mask_result_keeps_head_hides_rest(self):
        job = self._priced()
        before = json.dumps(job.result, sort_keys=True)
        m = lock.mask_result(job)
        last, shown, total = lock.cut(job.result)
        self.assertEqual(shown, -(-total * 25 // 100))
        real = {r["row"]: r for r in job.result["rows"]}
        for r in m["rows"]:
            if r["row"] <= last:
                self.assertEqual((r.get("g"), r.get("h")), (real[r["row"]].get("g"), real[r["row"]].get("h")))
                self.assertNotIn("_lk", r)
            elif isinstance(real[r["row"]].get("h"), (int, float)) and real[r["row"]]["h"]:
                self.assertTrue(r["_lk"])
                self.assertNotEqual(r["h"], real[r["row"]]["h"])
        for k, v in job.result["totals"].items():
            if isinstance(v, (int, float)):
                self.assertNotEqual(m["totals"][k], v)
        self.assertEqual(lock.mask_result(job)["totals"], m["totals"])  # сохта рақам ҳар сафар бир хил
        job.refresh_from_db()
        self.assertEqual(json.dumps(job.result, sort_keys=True), before)  # асл натижага тегилмади

    def test_locked_views_never_contain_real_money(self):
        job = self._priced()
        secret = _nums(job)
        page, grid, state, sheet = self._all_views(job)
        self.assertIn("Смета ҳали очилмаган", page)
        self.assertIn(reverse("job_open", args=[job.id]), page)
        self.assertIn("xs-lk", sheet)
        self.assertIn("xl-lk", grid)
        self.assertTrue(secret)
        for name, text in (("page", page), ("grid", grid), ("state", state), ("sheet", sheet)):
            for s in secret:
                self.assertNotIn(s, _norm(text), f"{name}: {s}")
        # бошидаги очиқ қаторнинг нархи — ҳақиқий
        last, _s, _t = lock.cut(job.result)
        first = next(r for r in job.result["rows"] if r["row"] <= last and isinstance(r.get("g"), (int, float)) and r["g"] > 0)
        self.assertIn(som(first["g"]), grid)

    def test_open_unlocks_everything(self):
        job = self._priced()
        r = self._open(job)  # тариф ҳисобидан — тасдиқлагач очилади
        self.assertRedirects(r, reverse("job", args=[job.id]), fetch_redirect_response=False)
        self.assertTrue(Unlock.objects.filter(user=self.user, key=f"job:{job.id}").exists())
        page, grid, state, sheet = self._all_views(job)
        self.assertNotIn("Смета ҳали очилмаган", page)
        self.assertNotIn("xs-lk", sheet)
        for s in _nums(job):  # очгач — Excel кўринишида ҳам ҳақиқий суммалар
            self.assertIn(s, _norm(sheet) + _norm(page))
        self.assertIn(som(job.result["totals"]["s_nds"]), page)
        self.assertIn(som(job.result["totals"]["s_nds"]), state)

    def test_lists_hide_totals(self):
        job = self._priced()
        real = som(job.result["totals"]["s_nds"])
        dash = self.client.get(reverse("dashboard")).content.decode()
        self.assertNotIn(real, dash)
        self._open(job)
        self.assertIn(real, self.client.get(reverse("dashboard")).content.decode())

    def test_off_and_staff_see_all(self):
        job = self._priced()
        real = som(job.result["totals"]["s_nds"])
        with override_settings(BILLING_ON=False):
            cache.clear()
            page = self.client.get(reverse("job", args=[job.id])).content.decode()
            self.assertIn(real, page)
            self.assertNotIn("Смета ҳали очилмаган", page)
        cache.clear()
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.assertIn(real, self.client.get(reverse("job", args=[job.id])).content.decode())

    def test_unopened_limit_blocks_upload(self):
        self._priced()
        with override_settings(BILLING_UNOPENED_MAX=1):
            cache.clear()
            files = {k: SimpleUploadedFile(p.name, p.read_bytes()) for k, p in (("local", self.local), ("res", self.res))}
            r = self.client.post(reverse("index"), files)
            self.assertContains(r, "очилмай турибди")
            self.assertEqual(Job.objects.count(), 1)
            self._open(Job.objects.get())
            files = {k: SimpleUploadedFile(p.name, p.read_bytes()) for k, p in (("local", self.local), ("res", self.res))}
            self.client.post(reverse("index"), files)
            self.assertEqual(Job.objects.count(), 2)  # очгач — яна юклаш мумкин

    def _grow(self, job, times):
        """Натижани ``times`` баробар катталаштириш — лист ёки файл алмашиб, қайта нархлангандек."""
        res = copy.deepcopy(job.result)
        step = max(r["row"] for r in res["rows"]) + 1
        res["rows"] += [{**r, "row": r["row"] + k * step} for k in range(1, times) for r in job.result["rows"]]
        job.result = res
        job.save()
        job.refresh_from_db()
        return job

    def test_grown_after_open_locks_again_and_charges_only_difference(self):
        job = self._priced()
        self._open(job)
        paid = job.rows_done
        job = self._grow(job, 5)
        self.assertGreater(job.rows_done, paid)
        self.assertTrue(lock.locked(self.user, job))  # ичи алмашди — яна ёпиқ
        self.assertIn("Смета ҳали очилмаган", self.client.get(reverse("job", args=[job.id])).content.decode())
        self.assertEqual(self.client.get(reverse("job_download", args=[job.id])).status_code, 402)
        r = self.client.get(reverse("job_open", args=[job.id]))
        self.assertEqual(r.context["q"].rows, job.rows_done - paid)  # фақат фарқи
        self._pay(r)
        lock.forget(self.user)
        self.assertFalse(lock.locked(self.user, job))
        self.assertEqual(sum(Unlock.objects.filter(user=self.user, key__startswith=f"job:{job.id}").values_list("rows", flat=True)),
                         job.rows_done)
        self.assertEqual(self.client.get(reverse("job_download", args=[job.id])).status_code, 200)
        # кичрайса ёки ўша ҳажмда қайта нархланса — яна ечилмайди
        before = Unlock.objects.filter(user=self.user).count()
        self.assertEqual(self.client.get(reverse("job_download", args=[job.id])).status_code, 200)
        self.assertEqual(Unlock.objects.filter(user=self.user).count(), before)

    def test_grown_beyond_balance_is_charged(self):
        Tariff.objects.update(rows=0)
        self.user.refresh_from_db()
        from billing import services as bs
        bs.post(self.user, 100000, Entry.Kind.ADMIN, "test")
        job = self._priced()
        self._open(job)
        spent = -sum(Entry.objects.filter(user=self.user, kind=Entry.Kind.ROWS).values_list("amount", flat=True))
        self.assertEqual(spent, job.rows_done * 4)
        first = job.rows_done
        job = self._grow(job, 3)
        r = self.client.get(reverse("job_open", args=[job.id]))
        self.assertEqual(r.status_code, 402)
        self._pay(r)
        spent = -sum(Entry.objects.filter(user=self.user, kind=Entry.Kind.ROWS).values_list("amount", flat=True))
        self.assertEqual(spent, job.rows_done * 4)  # жами — ҳозирги ҳажмича, икки марта эмас
        self.assertGreater(job.rows_done, first)

    def test_deleted_unopened_still_counts(self):
        with override_settings(BILLING_UNOPENED_MAX=1):
            cache.clear()
            job = self._priced()
            self.client.post(reverse("work_delete", args=["smeta", job.id]))
            self.assertFalse(Job.objects.exists())
            self.assertEqual(Seen.objects.filter(user=self.user).count(), 1)
            self.assertEqual(lock.unopened(self.user), 1)
            files = {k: SimpleUploadedFile(p.name, p.read_bytes()) for k, p in (("local", self.local), ("res", self.res))}
            self.assertContains(self.client.post(reverse("index"), files), "очилмай турибди")
            self.assertFalse(Job.objects.exists())

    def test_deleted_after_open_not_counted(self):
        job = self._priced()
        self._open(job)
        self.client.post(reverse("work_delete", args=["smeta", job.id]))
        self.assertFalse(Seen.objects.exists())
        self.assertEqual(lock.unopened(self.user), 0)

    def test_unverified_email_cannot_open(self):
        job = self._priced()
        type(self.user).objects.filter(pk=self.user.pk).update(email_verified=False)
        r = self.client.get(reverse("job_open", args=[job.id]))
        self.assertEqual(r.status_code, 402)
        self.assertContains(r, "Аввал email манзилингизни тасдиқланг", status_code=402)
        self.assertEqual(self.client.get(reverse("job_download", args=[job.id])).status_code, 402)
        self.assertFalse(Unlock.objects.exists())
        # тасдиқлагач — одатдагидек
        type(self.user).objects.filter(pk=self.user.pk).update(email_verified=True)
        self._open(job)
        self.assertFalse(lock.locked(self.user, job))

    def test_pay_link_by_get_charges_nothing(self):
        """Пул фақат POST (CSRF) билан ечилади: эски ``?pay=`` ҳавола ва GET ``billing:confirm`` — ҳеч нарса."""
        job = self._priced()
        r = self.client.get(reverse("job_open", args=[job.id]))
        token = r.context["pay_token"]
        self.assertEqual(self.client.get(reverse("job_open", args=[job.id]), {"pay": token}).status_code, 402)
        self.assertEqual(self.client.get(reverse("billing:confirm"), {"pay": token}).status_code, 405)
        from django.test import Client
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(reverse("billing:confirm"), {"pay": token, "next": "/"}).status_code, 403)
        self.assertFalse(Unlock.objects.exists())
        # бошқа одамнинг имзоси — ўтмайди
        other = type(self.user).objects.create_user("o@test.uz", "Kuchli-parol-2026", email_verified=True)
        self.client.force_login(other)
        self.client.post(reverse("billing:confirm"), {"pay": token, "next": "/"})
        self.assertFalse(Unlock.objects.exists())
        # ташқи ``next`` — ўз саҳифасига
        self.client.force_login(self.user)
        back = self.client.post(reverse("billing:confirm"), {"pay": token, "next": "https://evil.example/x"})
        self.assertEqual(back["Location"], reverse("billing:profile"))
        self.assertTrue(Unlock.objects.filter(user=self.user, key=f"job:{job.id}").exists())
