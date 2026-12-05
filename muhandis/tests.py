"""Муҳандис AI: ҳисоблар (алгоритм), асбоблар, саҳифа, API калитисиз режим ва Claude билан асбоб айланиши."""
import json
import tempfile
from types import SimpleNamespace
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User

from . import calc, engine, tools
from .models import Chat, Message

PASSWORD = "Kuchli-parol-2026"


class CalcTests(TestCase):
    def test_rebar(self):
        out = calc.run("armatura_massasi", {"diametr": 12, "uzunlik": 6, "soni": 150})
        self.assertAlmostEqual(out["natija"], 0.00617 * 144 * 900, places=1)  # ≈ 799,63 кг
        self.assertEqual(out["birlik"], "кг")

    def test_concrete_with_reserve(self):
        out = calc.run("beton_hajmi", {"uzunlik": 48, "kenglik": 0.6, "balandlik": 1.2, "zaxira": 2})
        self.assertAlmostEqual(out["natija"], 48 * 0.6 * 1.2 * 1.02, places=3)

    def test_vat_both_ways(self):
        self.assertEqual(calc.run("qqs", {"summa": 100, "foiz": 12})["natija"], 112)
        out = calc.run("qqs", {"summa": 112, "rejim": "ajratish"})
        self.assertEqual(out["natija"], 100)
        self.assertEqual(out["qoshimcha"]["ҚҚС"], 12)

    def test_bricks_round_up(self):
        self.assertEqual(calc.run("gisht_soni", {"maydon": 10, "qalinlik": 1})["natija"], 1020)
        self.assertEqual(calc.run("gisht_soni", {"maydon": 1.01, "qalinlik": 0.5})["natija"], 52)

    def test_bad_values(self):
        with self.assertRaises(calc.CalcError):
            calc.run("beton_hajmi", {"uzunlik": -1, "kenglik": 1, "balandlik": 1})
        with self.assertRaises(calc.CalcError):
            calc.run("armatura_massasi", {"uzunlik": 6})  # диаметр йўқ
        with self.assertRaises(calc.CalcError):
            calc.run("truba_massasi", {"diametr": 10, "devor": 6, "uzunlik": 1})

    def test_every_calc_is_a_tool(self):
        for key in calc.CALCS:
            self.assertIn(f"hisob_{key}", tools.TOOLS)
        names = [t["name"] for t in tools.specs()]
        self.assertEqual(len(names), len(set(names)))


class PageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ai@test.uz", PASSWORD, first_name="Ai", last_name="T")
        self.client.force_login(self.user)
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.media.name, MUHANDIS_AI_KEY=""))
        self.enterContext(mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}))

    def test_page_and_menu(self):
        r = self.client.get(reverse("muhandis:index"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Қандай иш қиламиз?")
        self.assertContains(r, "Оддий режим")  # калит йўқ
        self.assertContains(self.client.get(reverse("dashboard")), reverse("muhandis:index"))

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("muhandis:index")).status_code, 302)

    def test_offline_works_list(self):
        r = self.client.post(reverse("muhandis:send"), {"text": "ишларим ҳолати"})
        d = r.json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["assistant"]["cards"][0]["title"], "Сўнгги ишлар")
        chat = Chat.objects.get(owner=self.user)
        self.assertEqual(chat.messages.count(), 2)
        self.assertEqual(self.client.get(d["url"]).status_code, 200)

    def test_offline_file_goes_to_pricing(self):
        f = SimpleUploadedFile("smeta.xlsx", b"PK..", content_type="application/octet-stream")
        batch = SimpleNamespace(id="7f6e1f1c-0000-4000-8000-000000000001", name="smeta.xlsx", pairs=[["a", "b"]])
        with mock.patch("jobs.services.create_batch", return_value=batch) as cb, \
                mock.patch("jobs.services.check_quota"), mock.patch.object(tools, "reverse", return_value="/object/x/"):
            d = self.client.post(reverse("muhandis:send"), {"text": "нархлаб бер", "files": [f]}).json()
        self.assertTrue(d["ok"], d)
        self.assertEqual(cb.call_args[0][1][0].name, "smeta.xlsx")
        self.assertEqual(d["assistant"]["cards"][0]["title"], "Нархлашга қўйилди")
        self.assertFalse(Chat.objects.get().attachments.filter(used=False).exists())

    def test_wrong_file_type(self):
        f = SimpleUploadedFile("photo.png", b"x")
        r = self.client.post(reverse("muhandis:send"), {"text": "", "files": [f]})
        self.assertEqual(r.status_code, 400)

    def test_other_users_chat_hidden(self):
        other = User.objects.create_user("b@test.uz", PASSWORD)
        c = Chat.objects.create(owner=other, title="сир")
        self.assertEqual(self.client.get(reverse("muhandis:chat", args=[c.id])).status_code, 404)
        r = self.client.post(reverse("muhandis:send"), {"text": "салом", "chat": str(c.id)})
        self.assertEqual(r.status_code, 404)


def _block(**kw):
    b = SimpleNamespace(**kw)
    b.to_dict = lambda mode="python": {k: v for k, v in kw.items()}
    return b


class EngineTests(TestCase):
    """Claude асбобни чақиради → тизим ҳисоблайди → натижа Claude'га қайтади → жавоб."""

    def setUp(self):
        self.user = User.objects.create_user("e@test.uz", PASSWORD)
        self.chat = Chat.objects.create(owner=self.user)

    def test_tool_loop(self):
        first = SimpleNamespace(stop_reason="tool_use", content=[
            _block(type="text", text="Ҳисоблаяпман."),
            _block(type="tool_use", id="tu1", name="hisob_armatura_massasi", input={"diametr": 12, "uzunlik": 6, "soni": 150})])
        second = SimpleNamespace(stop_reason="end_turn", content=[_block(type="text", text="Жами ≈ 799,63 кг.")])
        client = mock.Mock()
        client.beta.messages.create.side_effect = [first, second]
        with mock.patch.object(engine, "_client", return_value=client):
            text, cards = engine.reply(self.chat, self.user, "Ø12 6 м 150 дона", [], [])
        self.assertIn("799,63", text)
        self.assertEqual(cards[0]["title"], "Арматура массаси")
        # тарих: user → assistant(tool_use) → user(tool_result) → assistant(жавоб)
        self.assertEqual([m["role"] for m in self.chat.api], ["user", "assistant", "user", "assistant"])
        result = self.chat.api[2]["content"][0]
        self.assertEqual(result["tool_use_id"], "tu1")
        self.assertFalse(result["is_error"])
        self.assertAlmostEqual(json.loads(result["content"])["natija"], 799.63, places=1)
        kw = client.beta.messages.create.call_args.kwargs
        self.assertEqual(kw["model"], engine.MODEL)
        self.assertEqual(kw["fallbacks"], "default")

    def test_tool_error_goes_back_to_model(self):
        out, card, err = tools.call(tools.Ctx(self.user, self.chat, []), "hisob_beton_hajmi", {"uzunlik": 1})
        self.assertTrue(err)
        self.assertIsNone(card)
        out, _c, err = tools.call(tools.Ctx(self.user, self.chat, []), "smeta_narxlash", {})
        self.assertTrue(err)
        self.assertIn("файл", out["xato"])
