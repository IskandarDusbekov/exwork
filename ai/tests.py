"""Йўналтирувчи (савол тури), кўринмас баҳо (Signal) ва панелдаги «Саволлар». Провайдер — сохта: пул сарфланмайди."""
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
import shutil
import tempfile

from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile

from ai import narx, provider, router
from ai.models import Call, Signal
from katalog import services as K
from katalog.models import Edition
from katalog.tests import sheet_rows, workbook_bytes
from rassenka.tests_ai import AI_ON, Base, reply


class RouterTests(TestCase):
    def test_intents(self):
        cases = {
            "ғишт терим 380 мм": "rassenka",
            "розетка накладной": "rassenka",
            "Ц08-03-591-9 мос келадими": "rassenka",
            "электр монтаж расценкаси нархи": "rassenka",  # «расценка» айтилса — доим расценка
            "beton M200 narxi Toshkent": "narx",
            "цемент қанча туради": "narx",
            "кабель ВВГ 3х2,5 цена": "narx",
            "yashirin ishlar akti namunasi": "shablon",
            "Ф-2 бланк": "shablon",
            "акт скрытых работ": "shablon",
            "10 m2 devorga nechta g'isht ketadi": "hisob",
            "кирпич М100 коди": "resurs",
            "яширин иш нима": "savol",
            "смета нима учун керак": "savol",
            "КС-2 ва Ф-2 фарқи": "savol",
            "massa oborudvnya nima ozi nimada ishlatiladi": "savol",  # умумий маълумот — расценка эмас
            "для чего нужна гидроизоляция": "savol",
            "salom menga samarqanda viloatini ishchi haqqi kerak shu yil uchun": "narx",
            "toshkent viloyati ish haqi 2026": "narx",
            "салом": "rassenka",  # таништирувни aipick ўзи беради
            "сен кимсан": "rassenka",
            "актив": "rassenka",
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(router.route(text).intent, want)

    def test_search_words_drop_question_marks(self):
        self.assertEqual(router.search_words("beton M200 narxi Toshkent"), "beton M200")
        self.assertEqual(router.search_words("яширин ишлар акти намунаси керак"), "яширин ишлар акти")


@override_settings(**AI_ON)
class RouteViewTests(Base):
    def test_calc_asks_missing_number_no_ai(self):
        """Ҳисоб саволида рақам етишмаса — AI'сиз савол ва вариантлар; вариант билан — натижа (чеклов ейилмайди)."""
        self.client.force_login(self.user)
        url = reverse("rassenka_ai")
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(url, {"q": "10 m2 devorga nechta g'isht ketadi", "chat": "c1"})
            self.assertContains(r, "Девор қалинлиги қанча?")
            self.assertContains(r, 'data-opt="380 мм (1,5 ғишт)"')
            self.assertContains(r, 'data-skill="hisob"')
            r = self.client.post(url, {"q": "10 m2 devorga nechta g'isht ketadi — 380 мм (1,5 ғишт)", "chat": "c1",
                                       "skill": "hisob"})
        self.assertContains(r, "1 498")  # 10 м² × 0,38 × 394 = 1497,2 → юқорига
        self.assertContains(r, 'data-sigv="h1"')
        c = Call.objects.filter(chat="c1").order_by("-pk").first()
        self.assertEqual((c.intent, c.task, c.status, c.found), ("hisob", "hisob", "algo", True))
        self.assertEqual(self.client.post(reverse("rassenka_ai_signal"), {"call": c.pk, "kind": "copy", "value": "h1"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("rassenka_ai_page")).context["ai_left"], 5)  # чеклов ейилмади

    def test_force_rassenka(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("rassenka_ai"), {"q": "Ц08-03-591-11 нархи", "skill": "rassenka"})
        self.assertContains(r, "Ц08-03-591-11")
        self.assertEqual(Call.objects.get().intent, "rassenka")

    def test_found_flag(self):
        self.client.force_login(self.user)
        self.client.post(reverse("rassenka_ai"), {"q": "Ц08-03-591-11"})  # шифр — топилди
        self.client.post(reverse("rassenka_ai"), {"q": "гидроизоляция подвал битум"})  # базада йўқ
        self.client.post(reverse("rassenka_ai"), {"q": "салом"})  # таништирув — ҳисобга кирмайди
        got = list(Call.objects.order_by("created").values_list("found", flat=True))
        self.assertEqual(got, [True, False, None])


@override_settings(**AI_ON)
class SignalTests(Base):
    def _ask(self, q="розетка наполный"):
        data = {"pick": [{"shifr": "Ц08-03-591-8", "why": "устига"}], "ask": "", "options": [], "note": ""}
        with mock.patch.object(provider, "complete", return_value=reply(data)):
            r = self.client.post(reverse("rassenka_ai"), {"q": q, "chat": "c1"})
        call = Call.objects.filter(chat="c1").latest("created")
        self.assertContains(r, f'data-call="{call.pk}"')
        self.assertContains(r, 'data-sig="Ц08-03-591-8"')
        return call

    def test_copy_open_vote(self):
        self.client.force_login(self.user)
        call = self._ask()
        url = reverse("rassenka_ai_signal")
        for _ in range(2):  # такрор — бир марта
            self.assertEqual(self.client.post(url, {"call": call.pk, "kind": "copy", "value": "Ц08-03-591-8"}).status_code, 200)
        other = call.answer["others"][0]
        self.client.post(url, {"call": call.pk, "kind": "open", "value": other})
        self.client.post(reverse("rassenka_ai_vote"), {"q": "розетка наполный", "shifr": "Ц08-03-591-8", "good": "1",
                                                       "call": call.pk})
        self.client.post(reverse("rassenka_ai_vote"), {"q": "розетка наполный", "shifr": "Ц08-03-591-8", "good": "0",
                                                       "call": call.pk})  # фикр ўзгарди — 👍 ўчади
        got = sorted(Signal.objects.values_list("kind", "value", "rank"))
        self.assertEqual(got, sorted([("copy", "Ц08-03-591-8", 1), ("open", other, 0), ("bad", "Ц08-03-591-8", 1)]))

    def test_cannot_touch_foreign_call_or_value(self):
        self.client.force_login(self.user)
        call = self._ask()
        url = reverse("rassenka_ai_signal")
        self.assertEqual(self.client.post(url, {"call": call.pk, "kind": "copy", "value": "Е9999-000"}).status_code, 400)
        self.assertEqual(self.client.post(url, {"call": call.pk, "kind": "hack", "value": "Ц08-03-591-8"}).status_code, 400)
        self.assertEqual(self.client.post(url, {"kind": "copy", "value": "Ц08-03-591-8"}).status_code, 400)
        stranger = User.objects.create_user("x@test.uz", "Kuchli-parol-2026", first_name="X", last_name="S")
        self.client.force_login(stranger)
        self.assertEqual(self.client.post(url, {"call": call.pk, "kind": "copy", "value": "Ц08-03-591-8"}).status_code, 400)
        self.client.logout()  # меҳмон ҳам бегона жавобга ёза олмайди
        self.assertEqual(self.client.post(url, {"call": call.pk, "kind": "copy", "value": "Ц08-03-591-8"}).status_code, 400)
        self.assertFalse(Signal.objects.exists())

    def test_panel_questions(self):
        self.client.force_login(self.user)
        call = self._ask()
        self.client.post(reverse("rassenka_ai_signal"), {"call": call.pk, "kind": "copy", "value": "Ц08-03-591-8"})
        for _ in range(2):
            self.client.post(reverse("rassenka_ai"), {"q": "гидроизоляция подвал битум", "chat": "c2"})
        self.client.post(reverse("rassenka_ai"), {"q": "100 м2 сувоққа қанча цемент кетади", "chat": "c3"})
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="S")
        self.client.force_login(admin)
        with self.settings(NARXLASH_STAFF_2FA=False):
            r = self.client.get(reverse("panel:ai_questions"))
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "гидроизоляция подвал битум")
            self.assertEqual(r.context["lost"][0]["n"], 2)
            self.assertEqual((r.context["n_found"], r.context["n_lost"]), (1, 2))
            self.assertEqual(r.context["took_top"], 1)
            n = {i["key"]: i["n"] for i in r.context["intents"]}["hisob"]
            self.assertEqual(n, 1)
            r = self.client.get(reverse("panel:ai_questions"), {"t": "hisob"})
            self.assertContains(r, "100 м2 сувоққа қанча цемент кетади")
        self.client.force_login(self.user)
        self.assertNotEqual(self.client.get(reverse("panel:ai_questions")).status_code, 200)


@override_settings(**AI_ON, KATALOG_INLINE=True)
class NarxTests(TestCase):
    """Нарх кўникмаси: каталог (очиқ нашр) + нарх базаси (фақат кирганга). AI чақирилмайди."""

    def setUp(self):
        cache.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        admin = User.objects.create_superuser("adm@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        self.client.force_login(admin)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("panel:katalog_upload"), {"file": SimpleUploadedFile(
                "Каталог 2026 2 квартал.xlsx", workbook_bytes([("г. Ташкент, сум", sheet_rows())]))})
        Edition.objects.update(public=True)
        self.client.logout()
        self.user = User.objects.create_user("n@test.uz", "Kuchli-parol-2026", first_name="N", last_name="S")

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)
        cache.clear()

    def _nb(self):
        from narxbaza.models import Item, Stat
        it = Item.objects.create(key="плиты 1 пк 63.12-8|шт", name="ПЛИТЫ 1 ПК 63.12-8", unit="шт", category="K")
        Stat.objects.create(item=it, region="toshkent_sh", year=2026, low=900, mid=980, high=1200, n=7)

    def test_region_and_words(self):
        self.assertEqual(narx._region_and_words("sement narxi Samarqandda"), ("samarqand", True, "sement"))
        self.assertEqual(narx._terms("sement"), [K.search_text("цемент")])
        self.assertEqual(narx._region_and_words("плиты нархи")[:2], ("toshkent_sh", False))

    def test_price_card_no_ai_no_limit(self):
        self.client.force_login(self.user)
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "плиты 1ПК 63.12 нархи", "chat": "p1"})
        nx = r.context["nx"]
        self.assertEqual(nx.cards[0].name, "Плиты 1 ПК 63.12-8")
        self.assertEqual((nx.cards[0].low, nx.cards[0].mid, nx.cards[0].high), (1000, 1050, 1100))
        self.assertEqual(nx.cards[0].firms_n, 2)
        self.assertContains(r, "1 050")
        self.assertContains(r, "2 та завод")
        self.assertContains(r, 'data-sigv="c1"')
        self.assertIn("ўртача 1 050 сўм / шт", nx.summary[0])
        c = Call.objects.get(chat="p1")
        self.assertEqual((c.task, c.intent, c.found), ("narx", "narx", True))
        self.assertEqual(self.client.get(reverse("rassenka_ai_page")).context["ai_left"], 5)
        url = reverse("rassenka_ai_signal")
        self.assertEqual(self.client.post(url, {"call": c.pk, "kind": "copy", "value": "c1"}).status_code, 200)
        self.assertEqual(self.client.post(url, {"call": c.pk, "kind": "copy", "value": "c9"}).status_code, 400)
        self.assertEqual(Signal.objects.get().rank, 1)

    def test_narxbaza_only_for_members(self):
        self._nb()
        r = self.client.post(reverse("rassenka_ai"), {"q": "плиты 63.12 нархи"})  # меҳмон
        self.assertEqual(r.context["nx"].nb, [])
        self.assertContains(r, "Кирсангиз — сметалардан")
        self.client.force_login(self.user)
        r = self.client.post(reverse("rassenka_ai"), {"q": "плиты 63.12 нархи"})
        self.assertEqual(r.context["nx"].nb[0].mid, 980)
        self.assertContains(r, "Сметалардаги нархлар")
        self.assertContains(r, 'data-sigv="n1"')

    def test_labor_wage_typos_and_year(self):
        """«ишчи ҳаққи» = «затраты труда рабочих»; хато ёзилган сўзлар, йил ва «вилоатини» қидирувга халақит бермайди."""
        from narxbaza.models import Item, Stat
        it = Item.objects.create(key="затраты труда рабочих-строителей|чел.-ч", name="Затраты труда рабочих-строителей",
                                 unit="чел.-ч", category="T")
        Stat.objects.create(item=it, region="toshkent_v", year=2025, low=40000, mid=45000, high=50000, n=3)
        Stat.objects.create(item=it, region="toshkent_v", year=2026, low=50000, mid=53000, high=56000, n=9)
        Stat.objects.create(item=it, region="samarqand", year=2026, low=48000, mid=51000, high=52000, n=4)
        self.assertEqual(narx._region_and_words("salom menga samarqanda viloatini ishchi haqqi")[2], "salom menga ishchi haqqi")
        self.client.force_login(self.user)
        for q in ("zatradi truda rabochix straiteliy narxi samarqand 2026",
                  "salom menga samarqanda viloatini ishchi haqqi kerak shu yil uchun"):
            with self.subTest(q=q):
                nb = self.client.post(reverse("rassenka_ai"), {"q": q}).context["nx"].nb
                self.assertEqual((nb[0].name, nb[0].mid, nb[0].year), ("Затраты труда рабочих-строителей", 51000, 2026))
        nx = self.client.post(reverse("rassenka_ai"), {"q": "ишчи хаққи Тошкент вилояти 2025"}).context["nx"]
        self.assertEqual((nx.nb[0].mid, nx.year), (45000, 2025))
        nx = self.client.post(reverse("rassenka_ai"), {"q": "ишчи хаққи Фарғонада"}).context["nx"]
        self.assertIn("ҳали йўқ", nx.summary[0])
        self.assertEqual(narx._nb_score(narx._terms("бетон"), K.search_text("Затраты труда рабочих")), (1, 0))

    def test_alt_product_and_units(self):
        """«арматура 12» — аввал пўлат (т), композит (п.м.) пастда; бирлик фарқи ва т ↔ м очиқ айтилади."""
        t = narx._terms("armatura 12 mm")
        steel = narx._tokens(K.search_text("Пруток (арматура) 2Ф 12х11700 мм, класс стали А500С"))
        bas = narx._tokens(K.search_text("Базальтовая арматура диам. 12 мм"))
        self.assertFalse(narx._is_alt(steel, t))
        self.assertTrue(narx._is_alt(bas, t))
        self.assertFalse(narx._is_alt(bas, narx._terms("базальтовая арматура 12")))  # сўралса — пастга тушмайди
        self.assertEqual((narx.unit_key("тн"), narx.unit_key("п.м."), narx.unit_key("Т")), ("т", "м", "т"))
        line = narx.rebar_line("Пруток (арматура) 2Ф 12х11700 мм", "тн", 7455359, words="armatura 12 mm")
        self.assertIn("1 т ≈ 1 126 м", line)
        self.assertIn("6 620 сўм/м", line)
        self.assertEqual(narx.rebar_line("Базальтовая арматура диам. 12 мм", "п.м.", 8438), "")
        card = lambda name, unit, mid: narx.Card(name=name, unit=unit, region="toshkent_sh", region_label="Тошкент",
                                                 currency="UZS", low=mid, mid=mid, high=mid, firms_n=1, date=None, growth=None)
        res = narx.Result(query="q", words="armatura 12 mm", edition=mock.Mock(period="2026 · 2-чорак"),
                          cards=[card("Базальтовая арматура диам. 12 мм", "п.м.", 8438),
                                 card("Пруток (арматура) 12 мм", "тн", 7455359)],
                          nb=[narx.NbRow(name="АРМАТУРА А3 12ММ", unit="ТН", low=1, mid=7800000, high=9, n=3, year=2026,
                                         region_label="Тошкент")])
        out = " ".join(narx._summary(res))
        self.assertIn("бирлик ҳар хил", out)
        self.assertIn("бевосита солиштириб бўлмайди", out)

    def test_region_remembered_in_chat(self):
        self.client.force_login(self.user)
        url = reverse("rassenka_ai")
        self.client.post(url, {"q": "плиты 63.12 нархи Самарқандда", "chat": "rg"})
        nx = self.client.post(url, {"q": "плиты 1ПК 63.12 нархи", "chat": "rg"}).context["nx"]
        self.assertEqual((nx.region, nx.region_from_chat), ("samarqand", True))
        nx = self.client.post(url, {"q": "Тошкентда-чи?", "chat": "rg"}).context["nx"]
        self.assertEqual((nx.region, nx.region_from_chat, nx.words), ("toshkent_sh", False, "плиты 1ПК 63.12"))
        nx = self.client.post(url, {"q": "плиты 1ПК 63.12 нархи", "chat": "yangi"}).context["nx"]
        self.assertFalse(nx.region_from_chat)

    def test_not_found(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("rassenka_ai"), {"q": "олтин қошиқ нархи", "chat": "p2"})
        self.assertContains(r, "нарх топилмади")
        self.assertIs(Call.objects.get(chat="p2").found, False)
        r = self.client.post(reverse("rassenka_ai"), {"q": "нархи", "chat": "p3"})
        self.assertContains(r, "Қайси материал")
        self.assertIsNone(Call.objects.get(chat="p3").found)


@override_settings(**AI_ON)
class ShablonSkillTests(TestCase):
    """Шаблон кўникмаси: кутубхонадан, AI'сиз; ёпиқ шаблонни меҳмон кўради, юклай олмайди."""

    def setUp(self):
        from shablon import services as SS
        from shablon.models import Category, Shablon
        from shablon.tests import docx_bytes, up, xlsx_bytes
        cache.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        admin = User.objects.create_superuser("adm2@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        akt = Category.objects.create(name="АКТ ва далолатномалар", slug="akt")
        forms = Category.objects.create(name="Ҳисобот шакллари (Ф-2, Ф-3, М-29)", slug="forms")
        P = Shablon.Status.PUBLISHED
        self.hidden = Shablon.objects.create(title="Акт освидетельствования скрытых работ (Ёпиқ ишлар далолатномаси)",
                                             slug="yopiq", description="Кейинги ишлар билан ёпиладиган ишлар учун.",
                                             category=akt, access=Shablon.Access.USER, status=P)
        SS.add_file(self.hidden, up("yopiq.docx", docx_bytes()), admin)
        self.f2 = Shablon.objects.create(title="Форма Ф-2 — Акт выполненных работ", slug="f2", category=forms,
                                         description="Ойлик бажарилган ишлар далолатномаси.", access=Shablon.Access.ALL,
                                         status=P)
        SS.add_file(self.f2, up("f2.xlsx", xlsx_bytes()), admin)
        Shablon.objects.create(title="Яширин қоралама", slug="draft", category=akt, status=Shablon.Status.DRAFT)
        self.user = User.objects.create_user("s@test.uz", "Kuchli-parol-2026", first_name="S", last_name="S")

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)
        cache.clear()

    def test_terms_and_synonyms(self):
        from ai import hujjat
        self.assertEqual(hujjat.terms("f-3 shakli kerak"), ["ф3"])
        self.assertEqual(hujjat.terms("Ф 2 бланк"), ["ф2"])
        r = hujjat.answer(AnonymousUser(), "yashirin ishlar akti namunasi")  # «яширин» = «скрытых» = «ёпиқ», «акт» = «далолатнома»
        self.assertEqual(r.cards[0].sh.slug, "yopiq")
        self.assertNotIn("draft", [c.sh.slug for c in r.cards])

    def test_member_gets_download(self):
        self.client.force_login(self.user)
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "акт скрытых работ скачать", "chat": "h1"})
        hj = r.context["hj"]
        self.assertEqual(hj.cards[0].sh.slug, "yopiq")
        fid = hj.cards[0].files[0]["id"]
        self.assertContains(r, reverse("shablon_file", args=["yopiq", fid]))
        self.assertContains(r, 'data-sigd="s1"')
        c = Call.objects.get(chat="h1")
        self.assertEqual((c.task, c.intent, c.found), ("shablon", "shablon", True))
        self.assertEqual(self.client.get(reverse("rassenka_ai_page")).context["ai_left"], 5)
        url = reverse("rassenka_ai_signal")
        self.assertEqual(self.client.post(url, {"call": c.pk, "kind": "down", "value": "s1"}).status_code, 200)
        self.assertEqual(self.client.post(url, {"call": c.pk, "kind": "down", "value": "s7"}).status_code, 400)
        self.assertEqual(Signal.objects.get().kind, "down")

    def test_guest_sees_but_closed_file_needs_login(self):
        r = self.client.post(reverse("rassenka_ai"), {"q": "ёпиқ ишлар далолатномаси"})
        self.assertContains(r, "Ёпиқ ишлар далолатномаси")
        self.assertNotContains(r, reverse("shablon_file", args=["yopiq", self.hidden.files.get().pk]))
        self.assertContains(r, "рўйхатдан ўтганларга")
        r = self.client.post(reverse("rassenka_ai"), {"q": "Ф-2 бланк"})  # очиқ шаблон — меҳмонга ҳам файл
        self.assertContains(r, reverse("shablon_file", args=["f2", self.f2.files.get().pk]))

    def test_not_found(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("rassenka_ai"), {"q": "гидравлик синов далолатномаси шаблони", "chat": "h2"})
        self.assertContains(r, "кутубхонада ҳали йўқ")
        self.assertIs(Call.objects.get(chat="h2").found, False)


SAMPLE = {
    "title": "Гидроизоляция қатламлари",
    "answer": "Ертўла девори ташқаридан қатламма-қатлам ҳимояланади.<script>alert(1)</script>",
    "blocks": [
        {"type": "layers", "title": "Кесим", "items": [{"t": "Тупроқ", "d": "засыпка", "mm": 0},
                                                       {"t": "Ҳимоя девори", "mm": 120}, {"t": "Битум", "mm": 3}]},
        {"type": "steps", "items": [{"t": "Тозалаш", "d": "чанг ва ёғ"}, {"t": "Праймер"}, {"t": "Битум 2 қатлам"}]},
        {"type": "bars", "unit": "кг/м²", "items": [{"t": "Праймер", "v": "0,3"}, {"t": "Мастика", "v": 2.5}]},
        {"type": "compare", "cols": ["Белги", "Битум"], "rows": [["Нархи", "арзон"]]},
        {"type": "html", "items": ["<b>x</b>"]},  # номаълум тур — ташланади
    ],
    "followups": ["Праймер нима учун керак?", "x"],
}


@override_settings(**AI_ON)
class TushuntirTests(Base):
    """Pro кўргазмали тушунтириш: AI фақат JSON беради, шаблон чизади; ҳозирча фақат админга (``ai_visual``)."""

    def test_clean_validates_blocks(self):
        from ai import tushuntir
        d = tushuntir.clean(SAMPLE)
        self.assertEqual([b["type"] for b in d["blocks"]], ["layers", "steps", "bars", "compare"])
        self.assertNotIn("<script>", d["answer"])
        lay = d["blocks"][0]
        self.assertEqual([it["h"] for it in lay["items"]], [40, 72, 30])  # қалинига мос, ингичка ҳам ўқилади
        self.assertEqual(lay["height"], 142)
        bars = d["blocks"][2]["items"]
        self.assertEqual([(b["v"], b["pct"]) for b in bars], [(0.3, 12), (2.5, 100)])
        self.assertEqual([b["vs"] for b in bars], ["0,3", "2,5"])
        self.assertEqual(d["followups"], ["Праймер нима учун керак?"])
        self.assertEqual(tushuntir.clean({"blocks": [{"type": "steps", "items": ["бир"]}]}), {})

    def test_admin_gets_visual_answer(self):
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        self.client.force_login(admin)
        with mock.patch.object(provider, "complete", return_value=reply(SAMPLE)) as m:
            r = self.client.post(reverse("rassenka_ai"), {"q": "гидроизоляция нима учун керак", "chat": "t1"})
            self.assertEqual(m.call_args.kwargs["max_tokens"], 1800)
            r2 = self.client.post(reverse("rassenka_ai"), {"q": "Гидроизоляция нима учун керак?", "chat": "t2"})
            self.assertEqual(m.call_count, 1)  # иккинчиси — кешдан
        self.assertContains(r, "Гидроизоляция қатламлари")
        self.assertContains(r, 'class="tub tu-layers"')
        self.assertContains(r, "120 мм")
        self.assertContains(r, 'data-ex="Праймер нима учун керак?"')
        self.assertNotContains(r, "<script>alert")
        self.assertContains(r2, "аввалги жавоб")
        c = Call.objects.get(chat="t1")
        self.assertEqual((c.task, c.intent, c.found), ("tushuntir", "savol", True))
        self.assertEqual(c.answer["blocks"], ["layers", "steps", "bars", "compare"])

    def test_member_without_access_gets_route_no_ai(self):
        self.client.force_login(self.user)
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "гидроизоляция нима учун керак"})
        self.assertContains(r, "билим китобларида ҳали бўлим йўқ")

    def test_access_modes(self):
        from ai import tushuntir
        from panel import conf as C
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        self.assertTrue(tushuntir.allowed(admin))
        self.assertFalse(tushuntir.allowed(self.user))
        self.assertFalse(tushuntir.allowed(AnonymousUser()))
        with mock.patch.object(C, "get", side_effect=lambda k: "members" if k == "ai_visual" else C.BY_KEY[k] and 5):
            self.assertTrue(tushuntir.allowed(self.user))
        with mock.patch.object(C, "get", side_effect=lambda k: "off"):
            self.assertFalse(tushuntir.allowed(admin))
        with mock.patch.object(C, "get", side_effect=lambda k: "paid"):
            self.assertFalse(tushuntir.allowed(self.user))  # обунаси йўқ


class RouterProcessTests(TestCase):
    """Фойдаланувчи синовидан: «қандай бўлади», «кетма-кетлиги» — тушунтириш, нарх ёки расценка эмас."""

    def test_process_questions_are_savol(self):
        for q in ["smeta narxlash qanday boladi", "menga katlavan qazish ishi ketma ketligi qnd",
                  "гидроизоляция қандай қилинади", "порядок производства работ", "massa oborudvnya nima ozi"]:
            self.assertEqual(router.route(q).intent, "savol", q)
        self.assertEqual(router.route("бетон М200 нархи қандай").intent, "narx")
        self.assertEqual(router.route("Ф-2 қандай тўлдирилади").intent, "shablon")
        for q in ("ғишт ва газоблок девор: қайси яхши", "кирпич или газоблок что лучше"):
            self.assertEqual(router.route(q).intent, "savol", q)

    def test_split_worker_word(self):
        _r, _a, w = narx._region_and_words("menga samarqand viloatini shu yildagi ish chi haqqi narxi kerak qancha u")
        self.assertEqual(narx._terms(w)[:1], narx._terms("затраты труда рабочих")[:1])
        self.assertNotIn("йилдаги", " ".join(narx._terms(w)))


RICH = {
    "title": "Котлован", "answer": "Котлован белгилашдан бошланади.",
    "blocks": [
        {"type": "steps", "items": [{"t": "Белгилаш", "d": "Геодезист ўқларни чиқаради", "m": ["нивелир", "қозиқ"], "chk": "ўқлар"},
                                    {"t": "Қазиш", "d": "Экскаватор", "m": "экскаватор, самосвал"}]},
        {"type": "layers", "items": [{"t": "Бетон тайёрлов", "mm": 100}, {"t": "Шағал", "mm": 150}, {"t": "Тупроқ"}]},
        {"type": "pc", "plus": ["тез"], "minus": ["қиммат"]},
        {"type": "check", "items": [{"t": "Чуқурлик", "d": "лойиҳа бўйича"}]},
    ],
    "ask": "Қайси грунт?", "options": ["Қумли", "Лойли", ""], "followups": ["Ҳажмини қандай ҳисоблайман?"],
}


@override_settings(**AI_ON)
class KitobTests(Base):
    """Билим китоблари: қидирув, AI'сиз жавоб, Pro жавобига манба, панелда ёзиш."""

    def setUp(self):
        super().setUp()
        from ai.models import Bolim, Kitob
        self.k = Kitob.objects.create(title="Ер ишлари")
        self.b = Bolim.objects.create(kitob=self.k, title="Котлован қазиш кетма-кетлиги", status="ok",
                                      keywords="котлован, kotlovan, қазиш, разработка грунта", source="амалиёт",
                                      body="## Кетма-кетлик\n1. Геодезик **белгилаш**\n2. Қазиш\n\n<script>x</script>")
        Bolim.objects.create(kitob=self.k, title="Котлован қоралама", status="draft", keywords="котлован", body="x" * 50)

    def test_find_and_render(self):
        from ai import kitob
        hits = kitob.find("menga katlavan qazish ishi ketma ketligi qnd")
        self.assertEqual(kitob.find("kotlovan qazish ketma ketligi")[0].bolim, self.b)
        self.assertEqual([h.bolim for h in kitob.find("котлован")], [self.b])  # қоралама чиқмайди
        self.assertEqual(kitob.find("розетка ўрнатиш"), [])
        html = kitob.render(self.b.body)
        self.assertIn("<ol><li>Геодезик <b>белгилаш</b></li>", html)
        self.assertNotIn("<script>", html)
        self.assertIsInstance(hits, list)

    def test_member_gets_book_without_ai(self):
        self.client.force_login(self.user)
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "kotlovan qazish ketma ketligi qanday", "chat": "k1"})
        self.assertContains(r, "Котлован қазиш кетма-кетлиги")
        self.assertContains(r, "билим китобидан")
        self.assertContains(r, "Манба: амалиёт")
        c = Call.objects.get(chat="k1")
        self.assertEqual((c.task, c.found), ("kitob", True))
        self.b.refresh_from_db()
        self.assertEqual(self.b.hits, 1)

    def test_pro_answer_uses_book_and_shows_source(self):
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        self.client.force_login(admin)
        with mock.patch.object(provider, "complete", return_value=reply(RICH)) as m:
            r = self.client.post(reverse("rassenka_ai"), {"q": "kotlovan qazish ketma ketligi qanday"})
        self.assertIn("КИТОБ «Ер ишлари»", m.call_args.args[1])
        self.assertContains(r, "Манба — билим китоби")
        self.assertContains(r, "Китобдаги текширилган матн: Котлован қазиш кетма-кетлиги")
        self.assertContains(r, 'class="tum"')  # қадам материаллари
        self.assertContains(r, "url(#tup-concrete)")  # кесимда бетон штрихи
        self.assertContains(r, 'class="tupc"')
        self.assertContains(r, 'class="tucheck"')
        self.assertContains(r, 'data-opt="Қумли"')
        self.assertContains(r, 'data-ex="Ҳажмини қандай ҳисоблайман?"')

    def test_not_found_price_offers_switch(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("rassenka_ai"), {"q": "ғалати-нарса-йўқ нархи"})
        self.assertContains(r, 'data-skill="rassenka"')
        self.assertNotContains(r, 'data-skill="savol"')  # Pro эмас

    def test_panel_write_and_queue(self):
        from ai.models import Bolim
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        Call.objects.create(task="router", status="algo", intent="savol", query="ертўла гидроизоляцияси нима учун керак")
        self.client.force_login(admin)
        r = self.client.get(reverse("panel:ai_books"))
        self.assertContains(r, "ертўла гидроизоляцияси")
        r = self.client.post(reverse("panel:ai_bolim_new"), {"kitob": self.k.pk, "title": "Гидроизоляция",
                             "body": "Ертўла деворини сувдан ҳимоя қилиш учун " * 3, "status": "ok", "act": "save"})
        b = Bolim.objects.get(title="Гидроизоляция")
        self.assertRedirects(r, reverse("panel:ai_bolim", args=[b.pk]))
        self.assertEqual(b.status, "ok")
        r = self.client.get(reverse("panel:ai_bolim", args=[b.pk]) + "?test=gidroizolyatsiya")
        self.assertContains(r, "Ер ишлари → Гидроизоляция")
        with mock.patch.object(provider, "complete", return_value=reply({"body": "## Қисқа\n" + "матн " * 40, "keywords": "a, b"})):
            self.client.post(reverse("panel:ai_bolim", args=[b.pk]), {"kitob": self.k.pk, "title": "Гидроизоляция",
                             "body": "", "status": "ok", "act": "draft"})
        b.refresh_from_db()
        self.assertEqual((b.status, b.by_ai), ("draft", True))  # AI ёзгани — доим қоралама
        self.assertEqual(self.client.get(reverse("panel:ai_books"), HTTP_HOST="x").status_code in (200, 400), True)


@override_settings(**AI_ON)
class KitobSeedTests(Base):
    """Тайёр китоблар: юклаш, одатий саволларда топилиши, расценка топилмаса — китобга ўтиш, баҳо сигнали."""

    def test_seed_and_typical_questions(self):
        from ai import kitob, kitob_seed
        n = kitob_seed.load("ok")
        self.assertGreaterEqual(n["bolim"], 20)
        self.assertEqual(kitob_seed.load("ok")["bolim"], 0)  # қайта юкланмайди
        cases = {
            "ertula gidroizolyatsiyasi nima uchun kerak": "Ертўла гидроизоляцияси",
            "прочие затраты нима": "Прочие затраты нима",
            "Ф-2 ва Ф-3 фарқи нима": "Ф-2 ва Ф-3 нима, фарқи",
            "beton markasi va sinfi farqi": "Бетон маркаси ва синфи (М ва B)",
            "katlavan qazish ketma ketligi qanday": "Котлован қазиш кетма-кетлиги",
            "380 mm g'isht devorga nechta g'isht ketadi": "Ғишт девор қалинлиги ва сарфи",
            "яширин ишлар далолатномаси нима учун керак": "Яширин ишлар далолатномаси",
            "ndc bilan narxni ndc siz qilish": "НДС билан ва НДС'сиз нарх",
            "smeta narxlash qanday boladi": "Смета қандай нархланади (кетма-кетлик)",
            "ғишт ва газоблок девор: қайси яхши": "Ғишт ёки газоблок: қайси яхши",
            "g'isht yoki gazoblok qaysi yaxshi": "Ғишт ёки газоблок: қайси яхши",
            "кирпич или газоблок что лучше": "Ғишт ёки газоблок: қайси яхши",
        }
        for q, title in cases.items():
            hits = kitob.find(q)
            self.assertTrue(hits, q)
            self.assertEqual(hits[0].bolim.title, title, q)

    def test_comparison_needs_both_things(self):
        """«ғишт ёки газоблок» — фақат ғишт ҳақидаги бўлим жавоб бўлмайди (иккаласи ҳам бўлимда бўлиши шарт)."""
        from ai import kitob, kitob_seed
        from ai.models import Bolim
        kitob_seed.load("ok")
        Bolim.objects.filter(title="Ғишт ёки газоблок: қайси яхши").delete()
        self.assertEqual(kitob.find("ғишт ва газоблок девор: қайси яхши"), [])
        self.assertEqual(kitob.find("ғишт девор қалинлиги")[0].bolim.title, "Ғишт девор қалинлиги ва сарфи")

    def test_about_question_and_lost_rassenka_go_to_book(self):
        from ai.models import Bolim, Kitob
        k = Kitob.objects.create(title="MuxandisAI")
        Bolim.objects.create(kitob=k, title="MuxandisAI nimlar qila oladi", status="ok",
                             keywords="mhisobot, kim yasagan, qila olasan",
                             body="MuxandisAI mhisobot jamoasi tomonidan ishlab chiqilgan. Narx, rassenka, shablon topadi.")
        self.assertEqual(router.route("mhisobot va MuhxandisAi kim tomonidan nima maqsadd yasalgan").intent, "savol")
        self.assertFalse(router.route("розетка накладной").sure)
        self.client.force_login(self.user)
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "mhisobot va MuhxandisAi kim tomonidan nima maqsadd yasalgan"})
            self.assertContains(r, "MuxandisAI nimlar qila oladi")
            r = self.client.post(reverse("rassenka_ai"), {"q": "mhisobot jamoasi haqida gapir"})  # белгисиз → расценка йўқ → китоб
            self.assertContains(r, "MuxandisAI nimlar qila oladi")
            self.assertContains(r, 'data-fb="k')

    def test_feedback_signal_on_book_answer(self):
        from ai import kitob_seed
        kitob_seed.load("ok")
        self.client.force_login(self.user)
        self.client.post(reverse("rassenka_ai"), {"q": "прочие затраты нима", "chat": "s1"})
        c = Call.objects.get(chat="s1")
        pk = c.answer["books"][0]
        r = self.client.post(reverse("rassenka_ai_signal"), {"call": c.pk, "kind": "bad", "value": f"k{pk}"})
        self.assertEqual(r.json(), {"ok": True})
        self.assertEqual(Signal.objects.get(call=c).kind, "bad")
        r = self.client.post(reverse("rassenka_ai_signal"), {"call": c.pk, "kind": "good", "value": "k99999"})
        self.assertEqual(r.status_code, 400)  # жавобда кўрсатилмаган бўлим

    def test_panel_seed_and_approve(self):
        from ai.models import Bolim
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        self.client.force_login(admin)
        self.client.post(reverse("panel:ai_books"), {"act": "seed"})
        self.assertFalse(Bolim.objects.filter(status="ok").exists())
        r = self.client.get(reverse("panel:ai_books"))
        self.assertContains(r, "та бўлим қоралама")
        k = Bolim.objects.first().kitob
        self.client.post(reverse("panel:ai_books"), {"act": "approve", "id": k.pk})
        self.assertFalse(k.bolimlar.filter(status="draft").exists())


class CostTests(TestCase):
    """Нарх ҳар модельга алоҳида: жавобдаги версияли ном ҳам топилади; эски ёзувлар ai_recost билан қайта ҳисобланади."""

    @override_settings(OPENAI_PRICES="gpt-6-luna:0.10/0.50, gpt-6-sol:2/10, xato:abc", OPENAI_PRICE_IN="1", OPENAI_PRICE_OUT="1")
    def test_price_per_model_and_recost(self):
        from decimal import Decimal
        from io import StringIO

        from django.core.management import call_command

        from ai import service as AI
        self.assertEqual(AI.price_for("gpt-4o-2024-08-06")[:2], (Decimal("2.50"), Decimal("10.00")))
        self.assertEqual(AI.price_for("gpt-4o-mini-2024-07-18")[:2], (Decimal("0.15"), Decimal("0.60")))
        self.assertEqual(AI.price_for("gpt-6-sol")[:2], (Decimal(2), Decimal(10)))
        self.assertEqual(AI.price_for("boshqa-model"), (Decimal(1), Decimal(1), False))
        self.assertEqual(AI.cost_of(1_000_000, 100_000, "gpt-6-luna"), Decimal("0.15"))
        c = Call.objects.create(task="t", model="gpt-6-sol", tokens_in=1_000_000, tokens_out=0, cost=Decimal("0.10"))
        out = StringIO()
        call_command("ai_recost", stdout=out)
        self.assertIn("$0.1000 → $2.0000", out.getvalue())
        c.refresh_from_db()
        self.assertEqual(c.cost, Decimal("0.10"))  # --apply'сиз ёзилмайди
        call_command("ai_recost", "--apply", stdout=StringIO())
        c.refresh_from_db()
        self.assertEqual(c.cost, Decimal("2"))

    def test_run_logs_cost_of_answer_model(self):
        from decimal import Decimal

        from ai import service as AI
        with override_settings(OPENAI_PRICES="gpt-6-sol:2/10"),                 mock.patch.object(provider, "complete", return_value=provider.Reply(
                    data={"a": 1}, tokens_in=1000, tokens_out=100, model="gpt-6-sol", ms=5)):
            with mock.patch.object(AI, "is_on", return_value=True):
                AI.run("t", user=User.objects.create_superuser("c@test.uz", "Kuchli-parol-2026", first_name="C", last_name="T"), key="k-cost", query="q", system="s", prompt="p")
        self.assertEqual(Call.objects.get(task="t").cost, Decimal("0.003"))

    @override_settings(OPENAI_PRICES="gpt-6-sol:2/10")
    def test_panel_shows_cost_by_model(self):
        from decimal import Decimal
        admin = User.objects.create_superuser("p@test.uz", "Kuchli-parol-2026", first_name="P", last_name="T")
        Call.objects.create(task="t", model="gpt-6-sol", tokens_in=1000, tokens_out=0, cost=Decimal("0.002"))
        Call.objects.create(task="t", model="nomalum-model", tokens_in=1000, tokens_out=0, cost=Decimal("0"))
        self.client.force_login(admin)
        r = self.client.get(reverse("panel:ai"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Модель бўйича")
        self.assertContains(r, "gpt-6-sol")
        self.assertContains(r, "nomalum-model")


QUICK = {"answer": "Юк кўтарувчи деворга ғишт, тўсиқ деворга газоблок <b>яхши</b>.", "points": ["Газоблок иссиқ", "Ғишт мустаҳкам"],
         "ask": "", "options": ["бекор"], "followups": ["Газоблок девор расценкаси қайси?"]}
DEEPD = {"title": "Ғишт ва газоблок", "answer": "Иккаласи ҳам ишлатилади.",
         "sections": [{"t": "Мустаҳкамлик", "items": ["Ғишт М100–М150"]}, {"t": "бўш", "items": []}],
         "tip": "Газоблокни сувоқсиз қолдирманг.", "followups": []}


@override_settings(**{**AI_ON, "AI_QUICK": "members"})
class TezkorTests(Base):
    """Тезкор жавоб: ҳамма кирганларга арзон модель, аввал қисқа; «Батафсил» — Pro'га чизмали, бошқаларга матнли."""

    def test_clean(self):
        from ai import tezkor
        d = tezkor.clean(QUICK)
        self.assertEqual(d["points"], ["Газоблок иссиқ", "Ғишт мустаҳкам"])
        self.assertEqual(d["options"], [])  # ask бўлмаса — вариант ҳам йўқ
        self.assertNotIn("<b>", d["answer"])
        self.assertEqual([x["t"] for x in tezkor.clean(DEEPD)["sections"]], ["Мустаҳкамлик"])
        self.assertEqual(tezkor.clean({"points": ["бир"]}), {})
        self.assertTrue(tezkor.wants_deep("ғишт терими батафсил тушунтир"))
        self.assertFalse(tezkor.wants_deep("ғишт терими"))

    def test_member_gets_quick_then_deep_both_from_limit(self):
        self.client.force_login(self.user)
        url = reverse("rassenka_ai")
        with mock.patch.object(provider, "complete", return_value=reply(QUICK)) as m:
            r = self.client.post(url, {"q": "ғишт ва газоблок девор: қайси яхши", "chat": "z1"})
            self.assertEqual(m.call_args.kwargs["max_tokens"], 450)
            self.assertEqual(m.call_args.kwargs["model"], "test-model")
        self.assertContains(r, "тезкор жавоб")
        self.assertContains(r, "Газоблок иссиқ")
        self.assertContains(r, 'data-deep="ғишт ва газоблок девор: қайси яхши"')
        self.assertNotContains(r, "чизма билан")  # Pro эмас
        self.assertContains(r, 'data-ex="Газоблок девор расценкаси қайси?"')
        self.assertContains(r, 'data-skill="savol"')
        c = Call.objects.get(chat="z1")
        self.assertEqual((c.task, c.answer["source"]), ("tezkor", "tezkor"))
        self.assertEqual(self.client.post(reverse("rassenka_ai_signal"), {"call": c.pk, "kind": "good", "value": "t1"}).status_code, 200)
        with mock.patch.object(provider, "complete", return_value=reply(DEEPD)) as m:
            r = self.client.post(url, {"q": "ғишт ва газоблок девор: қайси яхши", "chat": "z1", "skill": "savol", "mode": "deep"})
            self.assertEqual(m.call_args.kwargs["max_tokens"], 1200)
        self.assertContains(r, "Мустаҳкамлик")
        self.assertContains(r, "Газоблокни сувоқсиз")
        self.assertNotContains(r, "data-deep=")
        self.assertEqual(Call.objects.filter(task="tezkor", status=Call.Status.OK).count(), 2)
        self.assertEqual(self.client.get(reverse("rassenka_ai_page")).context["ai_left"], 3)

    def test_followup_gets_dialog_history(self):
        """«бу коэффициент…» — олдинги савол-жавобга ишора: AI'га суҳбат тарихи берилади; мустақил саволга — йўқ."""
        from ai import kontekst
        self.client.force_login(self.user)
        url = reverse("rassenka_ai")
        with mock.patch.object(provider, "complete", return_value=reply(QUICK)) as m:
            self.client.post(url, {"q": "ғишт ва газоблок девор: қайси яхши", "chat": "h1"})
            self.assertNotIn("СУҲБАТ ТАРИХИ", m.call_args.args[1])
            self.client.post(url, {"q": "бу деворнинг иссиқлик ўтказиши қандай?", "chat": "h1"})
            prompt = m.call_args.args[1]
        self.assertIn("СУҲБАТ ТАРИХИ", prompt)
        self.assertIn("ғишт ва газоблок девор: қайси яхши", prompt)
        self.assertIn("Юк кўтарувчи деворга ғишт", prompt)  # олдинги жавобнинг қисқаси
        ctx = kontekst.load(self.user, "", "h1")
        self.assertEqual(kontekst.dialog("армокамар нима учун керак ва қандай қуйилади", ctx), [])
        self.assertEqual(len(kontekst.dialog("унинг нархи-чи", ctx)), 2)
        self.assertEqual(kontekst.dialog("бу нима", kontekst.Ctx()), [])

    def test_pro_deep_is_visual(self):
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D")
        self.client.force_login(admin)
        with mock.patch.object(provider, "complete", return_value=reply(QUICK)):
            r = self.client.post(reverse("rassenka_ai"), {"q": "гидроизоляция нима учун керак"})
        self.assertContains(r, "Батафсил · чизма билан")
        with mock.patch.object(provider, "complete", return_value=reply(SAMPLE)) as m:
            r = self.client.post(reverse("rassenka_ai"), {"q": "гидроизоляция нима учун керак", "skill": "savol", "mode": "deep"})
            self.assertEqual(m.call_args.kwargs["max_tokens"], 1800)
        self.assertContains(r, 'class="tub tu-layers"')

    def test_limit_over_falls_back_to_book(self):
        from ai import kitob_seed
        kitob_seed.load("ok")
        self.client.force_login(self.user)
        with override_settings(AI_USER_DAILY=0), \
                mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "ғишт ва газоблок девор: қайси яхши"})
        self.assertContains(r, "билим китобидан")
        self.assertContains(r, "Ғишт ёки газоблок: қайси яхши")

    def test_quick_off_and_guest(self):
        from ai import tezkor
        self.assertTrue(tezkor.allowed(self.user))
        self.assertFalse(tezkor.allowed(AnonymousUser()))
        with override_settings(AI_QUICK="all"):
            self.assertTrue(tezkor.allowed(AnonymousUser()))
        with override_settings(AI_QUICK="off"):
            self.assertFalse(tezkor.allowed(self.user))



class HisobTests(TestCase):
    """Ҳисоб-китоб: формула билан, AI'сиз; саволдан рақамларни ажратиш."""

    def test_calculations(self):
        from ai import hisob

        def res(q):
            c = hisob.parse(q)
            return c.kind, {r["t"]: r["v"] for r in c.results}, c.ask

        cases = {
            "10x3 metr 380 mm g'isht devorga nechta g'isht ketadi": ("brick", "Ғишт", "4 492"),
            "1,5 ғишт девор 12 м2": ("brick", "Ғишт", "1 797"),
            "uzunligi 10 balandligi 3 g'isht 250 mm": ("brick", "Ғишт", "2 955"),
            "12 mm armatura 500 metr necha kg": ("rebar", "Оғирлиги", "444"),
            "1 tonna 12 armatura necha metr": ("rebar", "Узунлиги", "1 126"),
            "beton 6x0.4x0.5 necha kub": ("concrete", "Бетон", "1,2"),
            "10x400x600 fundament beton": ("concrete", "Бетон", "2,4"),
            "1 200 000 so'm ndc siz qancha": ("nds", "НДС'сиз", "1 071 429"),
            "500 000 ga ndc qo'shib": ("nds", "НДС билан", "560 000"),
            "gazoblok 300 mm 20 m2 nechta blok": ("block", "Газоблок", "176"),
            "xona 4x5x3 bo'yoq qancha ketadi": ("room", "Девор юзаси", "54"),
        }
        for q, (kind, key, val) in cases.items():
            with self.subTest(q=q):
                k, r, _a = res(q)
                self.assertEqual((k, r.get(key)), (kind, val))
        self.assertEqual(res("1 kub beton M200 qancha sement")[1]["Цемент М400 (М200 учун)"], "250")
        self.assertEqual(res("gazoblok 10x3 devor")[2], "Газоблок қалинлиги (девор қалинлиги) қанча?")
        self.assertEqual(res("ғишт нархи")[0], "brick")

    def test_price_question_is_not_calc(self):
        from ai import hisob
        self.assertFalse(hisob.strong("armatura 12 mm narxi", hisob.parse("armatura 12 mm narxi")))
        self.assertTrue(hisob.strong("12 mm armatura 500 metr necha kg", hisob.parse("12 mm armatura 500 metr necha kg")))
        self.assertEqual(hisob.parse("салом").kind, "")

    def test_extract_cleans_ai_json(self):
        from ai import hisob
        self.assertEqual(hisob._clean_extract({"kind": "x"}), {})
        self.assertEqual(hisob._clean_extract({"kind": "rebar", "mm": 12, "length": "500", "kg": True}),
                         {"kind": "rebar", "mm": 12.0})


@override_settings(**{**AI_ON, "AI_QUICK": "members"})
class HisobViewTests(Base):
    def test_price_still_goes_to_narx(self):
        self.client.force_login(self.user)
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "12 mm armatura 500 metr necha kg"})
        self.assertContains(r, "444")
        self.assertContains(r, "ҳисоб · формула")

    def test_ai_extracts_numbers_when_rules_fail(self):
        self.client.force_login(self.user)
        data = {"kind": "concrete", "L": 8, "W": 0.4, "H": 0.6}
        with mock.patch.object(provider, "complete", return_value=reply(data)) as m:
            r = self.client.post(reverse("rassenka_ai"), {"q": "саккиз метрлик, қирқ сантиметр энли, олтмиш баландли пойдеворга қанча қоришма кетади"})
            self.assertEqual(m.call_args.kwargs["max_tokens"], 150)
        self.assertContains(r, "1,92")
        self.assertContains(r, "рақамлар AI")
        self.assertEqual(Call.objects.get(task="hisob").intent, "hisob")



class KontekstTests(TestCase):
    """Суҳбат давоми: қисқа савол ўз мавзусиз — олдингиси билан; мустақил савол — тегилмайди."""

    def ctx(self, q, answer, intent=""):
        from ai import kontekst
        return kontekst.Ctx(calls=[{"q": q, "intent": intent, "answer": answer}])

    def test_followups(self):
        from ai import kontekst
        brick = self.ctx("10x3 metr 380 mm g'isht devor", {"source": "hisob", "kind": "brick",
                                                          "inputs": [["Девор юзаси", "30 м²"], ["Қалинлик", "380 мм"]]})
        self.assertEqual(kontekst.followup("250 мм бўлса-чи", brick),
                         ("250 мм бўлса-чи — 10x3 metr 380 mm g'isht devor", "hisob", "10x3 metr 380 mm g'isht devor"))
        self.assertEqual(kontekst.followup("narxi qancha?", brick)[:2], ("ғишт нархи", "narx"))
        self.assertEqual(kontekst.followup("расценкаси қайси", brick)[:2], ("ғишт терим 380 мм расценкаси", "rassenka"))
        self.assertIsNone(kontekst.followup("бетон 6x0.4x0.5 неча куб", brick))  # ўз мавзуси бор
        rebar = self.ctx("12 armatura 500 metr", {"source": "hisob", "kind": "rebar", "inputs": [["Диаметр", "Ø12 мм · 0,888 кг/м"]]})
        self.assertEqual(kontekst.followup("нархи", rebar)[0], "арматура 12 мм нархи")
        price = self.ctx("цемент М400 нархи", {"source": "narx", "words": "цемент М400", "region": "toshkent_sh", "asked": False})
        self.assertEqual(kontekst.followup("Samarqandda-chi?", price), ("цемент М400 Samarqandda", "narx", "цемент М400"))
        self.assertEqual(kontekst.followup("2025 йилда-чи", price)[1], "narx")
        self.assertIsNone(kontekst.followup("ғишт нархи Самарқандда", price))
        tez = self.ctx("гидроизоляция нима учун керак", {"source": "tezkor"})
        self.assertEqual(kontekst.followup("ертўла учун-чи?", tez)[:2], ("гидроизоляция нима учун керак — ертўла учун-чи?", "savol"))
        self.assertIsNone(kontekst.followup("котлован қазиш тартиби", tez))
        self.assertIsNone(kontekst.followup("нархи", kontekst.Ctx()))


@override_settings(**{**AI_ON, "AI_QUICK": "members"})
class KontekstViewTests(Base):
    def test_calc_followup_and_price_of_topic(self):
        self.client.force_login(self.user)
        url = reverse("rassenka_ai")
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            self.client.post(url, {"q": "10x3 metr 380 mm g'isht devorga nechta g'isht", "chat": "k1"})
            r = self.client.post(url, {"q": "250 мм бўлса-чи", "chat": "k1"})
            self.assertContains(r, "2 955")
            self.assertContains(r, "давоми:")
            r = self.client.post(url, {"q": "нархи қанча?", "chat": "k1"})
            self.assertEqual(Call.objects.filter(chat="k1").order_by("-pk").first().query, "ғишт нархи")
        with mock.patch.object(provider, "complete", return_value=reply({})):
            r = self.client.post(url, {"q": "250 мм бўлса-чи", "chat": "boshqa"})  # бошқа суҳбат — давоми йўқ
        self.assertNotContains(r, "давоми:")

    def test_other_user_chat_is_not_used(self):
        other = User.objects.create_user("o@test.uz", "Kuchli-parol-2026", first_name="O", last_name="T")
        Call.objects.create(user=other, task="hisob", chat="k2", query="10x3 metr 380 mm g'isht devor",
                            answer={"source": "hisob", "kind": "brick"})
        from ai import kontekst
        self.assertEqual(kontekst.load(self.user, "", "k2").calls, [])
        self.assertEqual(len(kontekst.load(other, "", "k2").calls), 1)

    def test_savol_followup_sends_previous_question(self):
        self.client.force_login(self.user)
        url = reverse("rassenka_ai")
        with mock.patch.object(provider, "complete", return_value=reply(QUICK)) as m:
            self.client.post(url, {"q": "гидроизоляция нима учун керак", "chat": "k3"})
            self.client.post(url, {"q": "ертўла учун-чи?", "chat": "k3"})
            self.assertIn("гидроизоляция нима учун керак — ертўла учун-чи?", m.call_args.args[1])
