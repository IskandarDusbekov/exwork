"""Йўналтирувчи (савол тури), кўринмас баҳо (Signal) ва панелдаги «Саволлар». Провайдер — сохта: пул сарфланмайди."""
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
import shutil
import tempfile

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
    def test_template_question_gets_link_no_ai(self):
        self.client.force_login(self.user)
        with mock.patch.object(provider, "complete", side_effect=AssertionError("пул кетмасин")):
            r = self.client.post(reverse("rassenka_ai"), {"q": "яширин ишлар акти намунаси", "chat": "c1"})
        self.assertContains(r, "Шаблонлар кутубхонасидан қидириш")
        self.assertContains(r, reverse("shablon_list") + "?q=")
        self.assertContains(r, 'data-force="яширин ишлар акти намунаси"')
        c = Call.objects.get(chat="c1")
        self.assertEqual((c.intent, c.task, c.status), ("shablon", "router", "algo"))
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
        self.client.post(reverse("rassenka_ai"), {"q": "акт скрытых работ бланк", "chat": "c3"})
        admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="S")
        self.client.force_login(admin)
        with self.settings(NARXLASH_STAFF_2FA=False):
            r = self.client.get(reverse("panel:ai_questions"))
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "гидроизоляция подвал битум")
            self.assertEqual(r.context["lost"][0]["n"], 2)
            self.assertEqual((r.context["n_found"], r.context["n_lost"]), (1, 2))
            self.assertEqual(r.context["took_top"], 1)
            n = {i["key"]: i["n"] for i in r.context["intents"]}["shablon"]
            self.assertEqual(n, 1)
            r = self.client.get(reverse("panel:ai_questions"), {"t": "shablon"})
            self.assertContains(r, "акт скрытых работ бланк")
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

    def test_not_found(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("rassenka_ai"), {"q": "олтин қошиқ нархи", "chat": "p2"})
        self.assertContains(r, "нарх топилмади")
        self.assertIs(Call.objects.get(chat="p2").found, False)
        r = self.client.post(reverse("rassenka_ai"), {"q": "нархи", "chat": "p3"})
        self.assertContains(r, "Қайси материал")
        self.assertIsNone(Call.objects.get(chat="p3").found)
