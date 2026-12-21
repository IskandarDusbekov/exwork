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


@override_settings(**AI_ON, AI_UPLOAD_INLINE=False)
class BackgroundUploadTests(TestCase):
    """Файллар фонда очилади: сўров дарҳол «қабул қилинди» карточкасини қайтаради, чат ҳолатни сўраб туради."""

    def test_upload_returns_at_once_then_plan(self):
        import tempfile
        from pathlib import Path
        from core.tests.test_batch import OBJ_LOCAL
        from ai import yuklash
        user = User.objects.create_user("bg@test.uz", "Kuchli-parol-2026")
        other = User.objects.create_user("bg2@test.uz", "Kuchli-parol-2026")
        media = tempfile.mkdtemp(prefix="ai_bg_")
        self.addCleanup(__import__("shutil").rmtree, media, True)
        started = []

        class FakeThread:  # оқимни сўровдан кейин қўлда ишга туширамиз (синовда — шу уланишда)
            def __init__(self, target, args, **kw):
                self.run = lambda: target(*args)

            def start(self):
                started.append(self)
        self.client.force_login(user)
        with override_settings(MEDIA_ROOT=media), NO_AI, mock.patch.object(yuklash.threading, "Thread", FakeThread), \
                mock.patch.object(yuklash, "close_old_connections"):
            r = self.client.post(reverse("rassenka_ai"),
                                 {"q": "", "files": [SimpleUploadedFile(Path(OBJ_LOCAL).name, Path(OBJ_LOCAL).read_bytes())]})
            self.assertContains(r, "файллар қабул қилинди")
            url = r.context["token"] and reverse("rassenka_ai_upload", args=[r.context["token"]])
            self.assertContains(r, url)
            self.assertEqual(self.client.get(url).json()["state"], "wait")
            started[0].run()
            s = self.client.get(url).json()
            self.assertEqual(s["state"], "done", s)
            self.assertIn("Ҳисоблашни бошлаш", s["html"])
            self.client.force_login(other)  # бошқанинг юклаши кўринмайди
            self.assertEqual(self.client.get(url).json()["state"], "gone")
        self.assertFalse((Path(media) / "ai_upload" / r.context["token"] / "in").exists())  # нусхалар ўчирилди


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
            # сайтдаги ҳақиқий саволлар (лотинда; илгари «нарх» деб кетиб, «топилмади» деярди)
            "menga smetani narxlab bera olasinmi": "yoriqnoma",
            "eng oxirgi narxlagan smetamdan nds qancha edi va nechta topilmagan qator bor edi va material uskuna "
            "va ish haqi alohida alohida narxlar qanchadan boladi": "oxirgi",
            "oxirgi smetam": "oxirgi",
            "последняя смета ндс": "oxirgi",
            "ofyortalarim qoldigi": "texnazor",
            "smeta narxlash qanday boladi": "",  # тушунтириш — эски йўл (китоб / тезкор жавоб)
            "бетон М200 нархи": "",  # нарх — эски кўникма
            "ғишт терим 380 мм": "",  # расценка
            "яширин ишлар акти намунаси": "",  # шаблон
        }
        for q, want in cases.items():
            with self.subTest(q=q):
                self.assertEqual(ilova.detect(q), want)
        self.assertEqual(ilova.detect("бетон нархи", files=["x"]), "narxlash")  # файл бор — доим нархлаш


@override_settings(**AI_ON, AI_UPLOAD_INLINE=True)  # файл очиш шу сўровда (фон йўли — BackgroundUploadTests)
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

    def test_files_priced_inside_chat(self):
        """Файл → режа (жуфтлик, «Ҳисоблашни бошлаш») → чатдан бошлаш → натижа (топилмаганлар ва таклифлар) →
        таклифни қабул қилиш. AI чақирилмайди; нархлаш — «Объект» саҳифасидаги билан бир хил алгоритм."""
        import tempfile
        from pathlib import Path
        from core.tests.test_batch import OBJ_LOCAL, OBJ_RES
        from jobs.models import Batch
        media = tempfile.mkdtemp(prefix="ai_media_")
        self.addCleanup(__import__("shutil").rmtree, media, True)
        self.client.force_login(self.user)
        with override_settings(MEDIA_ROOT=media), NO_AI:
            files = [SimpleUploadedFile(Path(p).name, Path(p).read_bytes()) for p in (OBJ_LOCAL, OBJ_RES)]
            r = self.client.post(self.url, {"q": "", "files": files})
            il = r.context["il"]
            batch = Batch.objects.get(owner=self.user)
            self.assertEqual(il.kind, "narxlash")
            self.assertTrue(il.plan["ready"])
            self.assertEqual(len(il.plan["pairs"]), 4)
            for p in il.plan["pairs"]:  # қайси локал (файл · лист) қайси RES (файл · лист) билан
                self.assertTrue(p["local"]["sheet"] and p["local"]["file"] and p["res"]["sheet"] and p["res"]["file"])
            self.assertTrue(il.plan["pairs"][0]["same"])  # биринчиси: RES листи локал файлнинг ўзида
            self.assertContains(r, "шу файлнинг ичида")
            self.assertContains(r, "Ҳисоблашни бошлаш")
            self.assertContains(r, reverse("rassenka_ai_price", args=[batch.id]))

            d = self.client.post(reverse("rassenka_ai_price", args=[batch.id]), {"source": "res"}).json()
            self.assertTrue(d["ok"], d)
            batch.refresh_from_db()
            self.assertEqual(batch.status, Batch.Status.DONE)
            p = self.client.get(d["progress"]).json()
            self.assertTrue(p["finished"])

            page = self.client.get(d["result"])
            jobs = page.context["jobs"]
            self.assertEqual(len(jobs), 4)
            self.assertFalse(page.context["rerun"])  # RES билан топилди — «қайта нархлаш» таклифи йўқ
            prev = jobs[0]["preview"]  # жадвал тўлиб бориши — ҳақиқий нархлар билан
            self.assertTrue(prev and all(v["name"] and v["cls"] in ("ok", "nf", "zero") for v in prev))
            self.assertTrue(any(v["cls"] == "ok" and v["price"] for v in prev))
            self.assertContains(page, "data-play", count=1)  # фақат биринчи сметада ўзи ўйнайди
            self.assertContains(page, "нархлаш тугади")
            self.assertContains(page, "ҚҚС билан жами")
            for x in jobs:
                self.assertContains(page, x["job"].local_name)
            pick = next(((x, r) for x in jobs for r in x["sug"]), None)
            if pick:  # таклифли қатор — «Қабул қилиш» → нарх қўйилади, натижада бу қатор қолмайди
                x, row = pick
                self.assertContains(page, f'data-rows="[{row["row"]}]"')
                ok = self.client.post(reverse("job_prices", args=[x["job"].id]), {"rows": [row["row"]], "action": "accept"},
                                      content_type="application/json").json()
                self.assertTrue(ok["ok"])
                again = [j for j in self.client.get(d["result"]).context["jobs"] if j["job"].pk == x["job"].pk][0]["rows"]
                self.assertNotIn(row["row"], [r["row"] for r in again])
            # ёзувли қаторлар (бўлим номи): «Қизилни олиб ташлаш» — бир босишда, кейин рўйхатда қолмайди
            from ai.ilova import _text_rows
            job = batch.jobs.order_by("batch_order").first()
            job.auto_cleared = True
            res = dict(job.result)
            res["rows"] = [dict(r) for r in res["rows"]]
            fake = next(r for r in res["rows"] if r.get("name") and not r.get("unit"))
            fake.update(status="NOT_FOUND", cleared=False, marked=False)
            job.result = res
            job.save(update_fields=["result", "auto_cleared"])
            self.assertIn(fake["row"], [r["row"] for r in _text_rows(job)])
            ok = self.client.post(reverse("job_not_found", args=[job.id]), {"rows": [fake["row"]], "action": "clear"},
                                  content_type="application/json").json()
            self.assertTrue(ok["ok"], ok)
            job.refresh_from_db()
            self.assertIn(fake["row"], job.cleared)

    def test_no_res_asks_price_base_with_period(self):
        """RES топилмади, нарх базаси ёқиқ — савол «Нарх базасидан нархлаймизми?», вилоят / йил шу ерда; танланган давр
        эслаб қолинади ва жуфтлик базадан нархланади."""
        from jobs.models import Batch
        from jobs.services import base_period_of, price_source_of
        batch = Batch.objects.create(owner=self.user, name="Мактаб", files=[{"name": "local.xlsx", "path": "x", "sheets": []}],
                                     sheets=[{"key": "0:Л", "file": 0, "sheet": "Смета 1", "role": "local"}],
                                     pairs=[{"local": "0:Л", "res": None, "label": "Смета 1", "include": False, "base": False}])
        self.client.force_login(self.user)
        with mock.patch("resbase.services.base_on", return_value=True), mock.patch("resbase.services.new_base_on", return_value=False):
            from ai import ilova
            pl = ilova.plan(self.user, batch)
            self.assertEqual((pl["ask"], pl["source"], pl["ready"]), ("base", "base", True))
            self.assertIsNone(pl["pairs"][0]["res"])
            with mock.patch("jobs.pricing.queue", return_value=False) as q:
                err = ilova.start(self.user, batch, "base", {"region": "toshkent_sh", "year": "2026"})
            period = base_period_of(self.user)
        self.assertEqual(err, "")
        self.assertEqual(price_source_of(self.user), "base")
        self.assertEqual((period["region"], period["year"]), ("toshkent_sh", 2026))
        decisions = q.call_args[0][1]
        from jobs.services import BASE_RES
        self.assertEqual(decisions[0]["res"], BASE_RES)

    def test_job_page_can_open_in_own_modal(self):
        """Смета саҳифаси модалда (iframe) очилади — фақат шу сайтнинг ўзида; бошқа саҳифалар аввалгидек ёпиқ."""
        from jobs.models import Job
        job = Job.objects.create(owner=self.user, local_name="a.xlsx", res_name="r.xlsx")
        self.client.force_login(self.user)
        r = self.client.get(reverse("job", args=[job.id]) + "?embed=1")
        self.assertEqual(r["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("frame-ancestors 'self'", r["Content-Security-Policy"])
        self.assertContains(r, "is-embed")
        self.assertContains(r, "embed=1/.test(location.search)")  # модалда доим «Оддий» режим
        self.assertNotContains(r, 'id="guide-pop"')
        self.assertEqual(self.client.get(reverse("dashboard"))["X-Frame-Options"], "DENY")

    def test_xls_conversion_waits_like_upload_page(self):
        """.xls (LibreOffice навбати) — «Смета нархлаш» саҳифасидагидек кўпи билан 180 с кутади: сўров сервер
        чегарасидан (300 с) олдин тушунарли хато билан қайтади, «қабул қилинмади» бўлиб узилмайди."""
        from jobs import lo_queue
        from jobs.models import Batch
        seen = []
        real = lo_queue.notify

        def spy(cb, max_wait=None):
            seen.append(max_wait)
            return real(cb, max_wait)
        batch = Batch.objects.create(owner=self.user, name="x", pairs=[], sheets=[])
        self.client.force_login(self.user)
        with NO_AI, mock.patch.object(lo_queue, "notify", side_effect=spy), \
                mock.patch("jobs.services.create_batch", return_value=batch), mock.patch("jobs.services.check_quota"):
            r = self.client.post(self.url, {"q": "", "files": [SimpleUploadedFile("smeta.xls", b"x")]})
        self.assertEqual(seen, [180])
        self.assertEqual(r.context["il"].kind, "narxlash")

    def test_client_error_goes_to_server_log(self):
        """Брузерда файлни юбориб / ўқиб бўлмаса — сабаби сервер журналига (панел → «Тизим»), кўпи билан 20 та."""
        from django.core.cache import cache
        cache.clear()
        self.client.force_login(self.user)
        url = reverse("rassenka_ai_clientlog")
        with self.assertLogs("ai.chat", level="WARNING") as cm:
            self.assertTrue(self.client.post(url, {"kind": "file-read", "detail": "bv800ЛС.xls | online=true"}).json()["ok"])
        self.assertIn("bv800ЛС.xls", cm.output[0])
        with self.assertLogs("ai.chat", level="WARNING") as cm:
            for _ in range(30):
                self.client.post(url, {"kind": "send", "detail": "x"})
        self.assertEqual(len(cm.output), 19)
        self.assertContains(self.client.get(reverse("rassenka_ai_page")), url)

    def test_price_start_only_own_batch(self):
        from jobs.models import Batch
        other = User.objects.create_user("o2@test.uz", "Kuchli-parol-2026")
        b = Batch.objects.create(owner=other, name="сир")
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(reverse("rassenka_ai_price", args=[b.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse("rassenka_ai_result", args=[b.id])).status_code, 404)

    def test_files_no_pairs(self):
        self.client.force_login(self.user)
        from jobs.models import Batch
        batch = Batch.objects.create(owner=self.user, name="Объект 1", pairs=[], sheets=[])
        with NO_AI, mock.patch("jobs.services.create_batch", return_value=batch), mock.patch("jobs.services.check_quota"):
            r = self.client.post(self.url, {"q": "", "files": [SimpleUploadedFile("a.xlsx", b"x")]})
        il = r.context["il"]
        self.assertFalse(il.plan["ready"])
        self.assertIn("локал смета топилмади", il.lead)
        self.assertNotContains(r, "Ҳисоблашни бошлаш")

    def test_last_estimate_breakdown(self):
        """«Охирги сметам ндс…» — охирги нархланган смета: ҚҚС, топилмаган қаторлар ва сводка (ҳисоб — result.totals дан)."""
        from jobs.models import Job
        totals = {"zarplata": 1000.0, "mashina": 200.0, "materialy": 5000.0, "transport_mat": 150.0, "kabel": 0,
                  "transport_kabel": 0.0, "oborudovanie": 3000.0, "transport_obor": 60.0, "pryamye": 9410.0,
                  "prochie": 1787.9, "strahovanie": 30.1, "bez_nds": 11228.0, "s_nds": 12575.36}
        from datetime import timedelta
        from django.utils import timezone
        old = Job.objects.create(owner=self.user, status="done", local_name="эски.xlsx", res_name="r.xlsx",
                                 result={"totals": {"s_nds": 1}, "stats": {}})
        Job.objects.filter(pk=old.pk).update(created=timezone.now() - timedelta(hours=1))
        Job.objects.create(owner=self.user, status="done", local_name="Мактаб.xlsx", res_name="r.xlsx",
                           result={"totals": totals, "stats": {"EXACT": 40, "NOT_PRICED": 3}})
        self.client.force_login(self.user)
        with NO_AI:
            r = self.client.post(self.url, {"q": "eng oxirgi narxlagan smetamdan nds qancha edi va nechta topilmagan qator bor edi"})
        il = r.context["il"]
        self.assertEqual((il.kind, il.title), ("oxirgi", "Мактаб.xlsx"))
        kv = {k: v for k, v, _s in il.kv}
        self.assertEqual(kv["Иш ҳақи (ишчилар)"], "1 000,00")
        self.assertEqual(kv["Ускуналар"], "3 000,00")
        self.assertEqual(kv["Транспорт хизматлари"], "210,00")
        self.assertEqual(kv["ҚҚС (12%)"], "1 347,36")  # 12 575,36 − 11 228,00
        self.assertNotIn("Кабель маҳсулотлари", kv)  # 0 — кўрсатилмайди
        self.assertIn("3 та қатор топилмаган", il.lead)
        self.assertContains(r, "ҚҚС билан жами")

    def test_how_to_price_without_file(self):
        self.client.force_login(self.user)
        with NO_AI:
            r = self.client.post(self.url, {"q": "menga smetani narxlab bera olasinmi"})
        self.assertEqual(r.context["il"].kind, "yoriqnoma")
        self.assertContains(r, "📎")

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
