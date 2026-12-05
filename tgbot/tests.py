import json
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User

from . import api, services as S
from .models import TgAccount, TgLogin

SECRET = "s3cret-hook"
TG = dict(TELEGRAM_BOT_NAME="mh_test_bot", TELEGRAM_BOT_TOKEN="123:abc", TELEGRAM_WEBHOOK_SECRET=SECRET,
          TELEGRAM_SYNC=True, SITE_URL="https://mhisobot.uz", NARXLASH_SIGNUP="open")
XHR = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
FROM = {"id": 777001, "first_name": "Ali", "last_name": "Valiyev", "username": "ali_v"}


class Calls:
    """``api.call`` ўрнига: юборилганлар рўйхати, Telegram жавоби ўрнида оддий қиймат."""

    def __init__(self):
        self.sent = []
        self.fail = None

    def __call__(self, method, **params):
        if self.fail:
            raise self.fail
        self.sent.append((method, params))
        return {"message_id": 41} if method == "sendMessage" else {}

    def texts(self):
        return [p.get("text", "") for m, p in self.sent if m == "sendMessage"]


@override_settings(**TG)
class TgBase(TestCase):
    def setUp(self):
        cache.clear()
        self.api = Calls()
        p = mock.patch.object(api, "call", self.api)
        p.start()
        self.addCleanup(p.stop)

    def hook(self, upd, secret=SECRET):
        return self.client.post(reverse("tg_hook"), json.dumps(upd), content_type="application/json",
                                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=secret)

    def begin(self):
        r = self.client.post(reverse("tg_start"), **XHR)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["url"].startswith("https://t.me/mh_test_bot?start=l"))
        return d["url"].split("start=")[1]

    def open_bot(self, arg, frm=FROM):
        self.hook({"message": {"chat": {"id": frm["id"], "type": "private"}, "from": frm, "text": f"/start {arg}"}})

    def press(self, ok=True, frm=FROM):
        tl = TgLogin.objects.latest("pk")
        self.hook({"callback_query": {"id": "q1", "from": frm, "data": f"{'ok' if ok else 'no'}:{tl.pk}",
                                      "message": {"message_id": 41, "chat": {"id": frm["id"]}}}})

    def poll(self):
        return self.client.get(reverse("tg_poll"), **XHR).json()


class LoginFlow(TgBase):
    def test_new_user_registers_without_password_or_email(self):
        arg = self.begin()
        self.assertEqual(self.poll()["state"], "wait")
        self.open_bot(arg)
        self.assertIn("кириш сўралди", self.api.texts()[-1])
        self.assertTrue(self.poll()["asked"])
        self.press()
        d = self.poll()
        self.assertEqual(d, {"state": "done", "url": reverse("tg_new")})
        r = self.client.get(reverse("tg_new"))
        self.assertContains(r, 'value="Ali"')
        r = self.client.post(reverse("tg_new"), {"first_name": "Ali", "last_name": "Valiyev", "agree": "1"})
        self.assertEqual(r.status_code, 302)
        u = User.objects.get()
        self.assertTrue(u.tg_only)
        self.assertFalse(u.has_usable_password())
        self.assertEqual(u.tg.tg_id, FROM["id"])
        self.assertEqual(int(self.client.session["_auth_user_id"]), u.pk)
        self.assertFalse(S.can_unlink(u))
        # бир марта: такрор poll — эскирган
        self.assertEqual(self.poll()["state"], "expired")

    def test_existing_user_logs_in(self):
        u = User.objects.create_user("ali@mail.uz", "Kuchli-parol-2026", first_name="Ali")
        TgAccount.objects.create(user=u, tg_id=FROM["id"])
        self.open_bot(self.begin())
        self.press()
        d = self.poll()
        self.assertEqual(d["state"], "done")
        self.assertEqual(int(self.client.session["_auth_user_id"]), u.pk)
        self.assertIsNotNone(TgAccount.objects.get().last_login)

    def test_two_factor_still_asked(self):
        from accounts import totp
        from accounts.models import TwoFactor
        u = User.objects.create_user("boss@mail.uz", "Kuchli-parol-2026", is_staff=True)
        TwoFactor.objects.create(user=u, secret=totp.new_secret())
        TgAccount.objects.create(user=u, tg_id=FROM["id"])
        self.open_bot(self.begin())
        self.press()
        self.assertEqual(self.poll(), {"state": "done", "url": reverse("login_code")})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_denied(self):
        self.open_bot(self.begin())
        self.press(ok=False)
        self.assertEqual(self.poll()["state"], "denied")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_other_telegram_cannot_confirm(self):
        self.open_bot(self.begin())
        self.press(frm={**FROM, "id": 999})  # бегона тугма босди
        self.assertEqual(self.poll()["state"], "wait")
        self.open_bot(TgLogin.objects.get().token.join(["l", ""]), frm={**FROM, "id": 999})
        self.assertIn("бошқа Telegram", self.api.texts()[-1])

    def test_confirmation_does_not_leak_to_other_browser(self):
        """Тасдиқланган сўров фақат уни очган браузер сессиясига киради."""
        self.open_bot(self.begin())
        self.press()
        other = self.client_class()
        self.assertEqual(other.get(reverse("tg_poll")).json()["state"], "expired")
        self.assertNotIn("_auth_user_id", other.session)

    def test_expired(self):
        arg = self.begin()
        TgLogin.objects.update(created=timezone.now() - timedelta(minutes=6))
        self.open_bot(arg)
        self.assertIn("эскирган", self.api.texts()[-1])
        self.assertEqual(self.poll()["state"], "expired")

    def test_signup_closed(self):
        with override_settings(NARXLASH_SIGNUP="closed"):
            cache.clear()
            self.open_bot(self.begin())
            self.press()
            d = self.poll()
        self.assertEqual(d["state"], "error")
        self.assertEqual(User.objects.count(), 0)


class AuthPages(TgBase):
    """Кириш ва рўйхатдан ўтиш саҳифаларида Telegram — биринчи ва асосий йўл; почта формаси ҳам бор."""

    def test_register_puts_telegram_first_and_mail_form_folded(self):
        html = self.client.get(reverse("register")).content.decode()
        self.assertIn('class="tgreg"', html)
        self.assertLess(html.index("tgb-btn"), html.index('name="email"'))
        self.assertIn('<details class="mailreg">', html)  # бўш саҳифада — ёпиқ

    def test_register_mail_form_open_after_failed_post(self):
        html = self.client.post(reverse("register"), {"email": "x"}).content.decode()
        self.assertIn('<details class="mailreg" open>', html)

    def test_login_puts_telegram_above_password(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertLess(html.index("tgb-btn"), html.index('name="password"'))

    @override_settings(TELEGRAM_BOT_TOKEN="")
    def test_without_bot_plain_mail_form(self):
        html = self.client.get(reverse("register")).content.decode()
        self.assertNotIn('class="tgreg"', html)
        self.assertNotIn('<details class="mailreg"', html)
        self.assertIn('name="email"', html)


class LinkFlow(TgBase):
    def setUp(self):
        super().setUp()
        self.u = User.objects.create_user("ali@mail.uz", "Kuchli-parol-2026", first_name="Ali", email_verified=True)
        self.client.force_login(self.u)

    def test_link_and_settings(self):
        self.open_bot(self.begin())
        self.assertIn("боғлаш сўралди", self.api.texts()[-1])
        self.press()
        self.assertEqual(self.poll()["url"], reverse("user_settings") + "#telegram")
        acc = TgAccount.objects.get(user=self.u)
        self.assertEqual(acc.username, "ali_v")
        r = self.client.get(reverse("user_settings"))
        self.assertContains(r, "@ali_v")
        self.client.post(reverse("tg_settings"), {"act": "off"})
        self.assertFalse(TgAccount.objects.get().notify)
        self.client.post(reverse("tg_settings"), {"act": "unlink"})
        self.assertFalse(TgAccount.objects.exists())

    def test_taken_by_other_account(self):
        other = User.objects.create_user("b@mail.uz", "Kuchli-parol-2026")
        TgAccount.objects.create(user=other, tg_id=FROM["id"])
        self.open_bot(self.begin())
        self.press()
        self.assertEqual(self.poll()["state"], "error")
        self.assertEqual(TgAccount.objects.get().user, other)

    def test_tg_only_cannot_unlink(self):
        u = S.create_user(FROM, "Ali", "V")
        self.client.force_login(u)
        self.client.post(reverse("tg_settings"), {"act": "unlink"})
        self.assertTrue(TgAccount.objects.filter(user=u).exists())


class Hook(TgBase):
    def test_secret_required(self):
        self.assertEqual(self.hook({"message": {}}, secret="wrong").status_code, 403)
        self.assertEqual(self.client.post(reverse("tg_hook"), "{}", content_type="application/json").status_code, 403)
        self.assertEqual(self.hook({"message": {}}).status_code, 200)

    def test_bad_body_is_ok(self):
        r = self.client.post(reverse("tg_hook"), "not json", content_type="application/json",
                             HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=SECRET)
        self.assertEqual(r.status_code, 200)

    def test_stop_on_and_group_silence(self):
        u = User.objects.create_user("ali@mail.uz", "x")
        TgAccount.objects.create(user=u, tg_id=FROM["id"])
        msg = lambda t, typ="private": {"message": {"chat": {"id": 1, "type": typ}, "from": FROM, "text": t}}  # noqa: E731
        self.hook(msg("/stop"))
        self.assertFalse(TgAccount.objects.get().notify)
        self.hook(msg("/on"))
        self.assertTrue(TgAccount.objects.get().notify)
        n = len(self.api.sent)
        self.hook(msg("/start", "group"))
        self.assertEqual(len(self.api.sent), n)  # гуруҳда жим

    def test_block_unblock(self):
        u = User.objects.create_user("ali@mail.uz", "x")
        TgAccount.objects.create(user=u, tg_id=FROM["id"])
        self.hook({"my_chat_member": {"chat": {"type": "private"}, "from": FROM, "new_chat_member": {"status": "kicked"}}})
        self.assertTrue(TgAccount.objects.get().blocked)
        self.hook({"message": {"chat": {"id": 1, "type": "private"}, "from": FROM, "text": "/start"}})
        self.assertFalse(TgAccount.objects.get().blocked)

    def test_disabled_without_settings(self):
        with override_settings(TELEGRAM_BOT_TOKEN=""):
            self.assertEqual(self.hook({}).status_code, 404)
            self.assertEqual(self.client.post(reverse("tg_start")).status_code, 404)
            self.assertNotContains(self.client.get(reverse("login")), "Telegram орқали")
        self.assertContains(self.client.get(reverse("login")), "Telegram орқали кириш")


class Notify(TgBase):
    def setUp(self):
        super().setUp()
        self.u = User.objects.create_user("ali@mail.uz", "x")
        self.acc = TgAccount.objects.create(user=self.u, tg_id=FROM["id"])

    def test_sends_with_button(self):
        self.assertTrue(S.notify(self.u, "салом", url="/x/", button="Очиш"))
        m, p = self.api.sent[-1]
        self.assertEqual(p["chat_id"], FROM["id"])
        self.assertEqual(p["reply_markup"]["inline_keyboard"][0][0]["url"], "https://mhisobot.uz/x/")

    def test_off_and_blocked(self):
        TgAccount.objects.update(notify=False)
        self.assertFalse(S.notify(self.u, "x"))
        TgAccount.objects.update(notify=True)
        self.api.fail = api.ApiError(403, "Forbidden: bot was blocked by the user")
        S.notify(self.u, "x")
        self.assertTrue(TgAccount.objects.get().blocked)
        self.assertFalse(S.notify(self.u, "x"))

    def test_safe_never_raises(self):
        self.api.fail = api.ApiError(500, "boom")
        self.assertTrue(S.notify_safe(self.u, "x"))
        with mock.patch.object(S, "notify", side_effect=RuntimeError):
            self.assertFalse(S.notify_safe(self.u, "x"))

    def test_tg_linked_counts_as_verified(self):
        from billing.services import verified
        self.assertTrue(verified(self.u))
        self.assertFalse(verified(User.objects.create_user("b@mail.uz", "x")))


class BotSearch(TgBase):
    """2-босқич: ботда қидирув ва inline — кўринадиганлари сайтдагидек (боғланган = кирган)."""

    def setUp(self):
        super().setUp()
        from rassenka import harvest as h
        from rassenka.tests import job, screed
        from rassenka.tests_public import brick
        h.harvest_job(job(screed(), owner=1))
        h.harvest_job(job(screed(mortar=("12104", "РАСТВОР ГОТОВЫЙ КЛАДОЧНЫЙ ТЯЖЕЛЫЙ ЦЕМЕНТНЫЙ")), owner=2))
        h.harvest_job(brick(owner=1))  # битта смета­чида — меҳмонга ёпиқ
        p = mock.patch("tgbot.search.prices", return_value=([], 0, None))
        p.start()
        self.addCleanup(p.stop)

    def say(self, text, frm=FROM):
        self.hook({"message": {"chat": {"id": frm["id"], "type": "private"}, "from": frm, "text": text}})
        return self.api.texts()[-1]

    def test_name_search_with_buttons(self):
        t = self.say("стяжек цементных")
        self.assertIn("Е1101-011-01", t)
        kb = self.api.sent[-1][1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(kb[0][0]["callback_data"], "r:Е1101-011-01")

    def test_shifr_latin_gives_composition(self):
        t = self.say("e1101-011-01")
        self.assertIn("Затраты труда", t)
        self.assertIn("Меҳнат", t)

    def test_guest_vs_linked(self):
        self.assertIn("🔒", self.say("Е0801-002-01"))  # ёпиқ: борлиги айтилади, таркиби эмас
        self.assertNotIn("Кирпич керамический", self.api.texts()[-1])
        u = User.objects.create_user("ali@mail.uz", "x")
        TgAccount.objects.create(user=u, tg_id=FROM["id"])
        self.assertIn("Кирпич керамический", self.say("Е0801-002-01"))

    def test_button_shows_composition(self):
        self.hook({"callback_query": {"id": "q9", "from": FROM, "data": "r:Е1101-011-01",
                                      "message": {"message_id": 3, "chat": {"id": FROM["id"]}}}})
        self.assertIn("Затраты труда", self.api.texts()[-1])

    def test_not_found_and_short(self):
        self.assertIn("топилмади", self.say("кровля"))
        self.assertIn("Камида 2", self.say("а"))

    def test_rate_limit(self):
        from . import search as Q
        for _ in range(Q.LIMIT_GUEST):
            self.say("стяжек")
        self.assertIn("Жуда кўп", self.say("стяжек"))

    def test_inline(self):
        self.hook({"inline_query": {"id": "iq1", "from": FROM, "query": "стяжек"}})
        m, p = self.api.sent[-1]
        self.assertEqual(m, "answerInlineQuery")
        self.assertTrue(p["is_personal"])
        self.assertTrue(any("Е1101-011-01" in r["title"] for r in p["results"]))

    def test_inline_share_is_answer_not_ad(self):
        """Гуруҳда улашиш: биринчиси — рўйхат битта хабарда; манба ва тугмалар бор, реклама шиори йўқ."""
        self.hook({"inline_query": {"id": "iq2", "from": FROM, "query": "стяжек"}})
        res = self.api.sent[-1][1]["results"]
        self.assertIn("битта хабарда", res[0]["title"])
        text = res[0]["input_message_content"]["message_text"]
        self.assertTrue(text.startswith("📘 <b>Стяжек</b> — расценкалар"))
        self.assertNotIn("mhisobot", text.lower())  # сайт номи матнда эмас — тугмада ва «via @бот»да
        urls = [b["url"] for b in res[0]["reply_markup"]["inline_keyboard"][0]]
        self.assertIn("utm_source=telegram", urls[0])
        self.assertEqual(urls[1], "https://t.me/mh_test_bot")
        one = next(r for r in res if r["title"].startswith("📘 Е1101-011-01"))
        self.assertIn("смета бўйича йиғилган норма", one["input_message_content"]["message_text"])
        self.assertIn("https://t.me/mh_test_bot?start=r_E1101-011-01", [b["url"] for b in one["reply_markup"]["inline_keyboard"][0]])

    def test_start_link_from_group_opens_rate(self):
        t = self.say("/start r_E1101-011-01")
        self.assertIn("Затраты труда", t)

    def test_html_rejected_falls_back_to_plain(self):
        orig = self.api.__call__

        def picky(method, **p):
            if p.get("parse_mode"):
                raise api.ApiError(400, "Bad Request: can't parse entities")
            return orig(method, **p)
        with mock.patch.object(api, "call", picky):
            t = self.say("e1101-011-01")
        self.assertIn("Затраты труда", t)
        self.assertNotIn("<b>", t)

    def test_groups_still_silent(self):
        n = len(self.api.sent)
        self.hook({"message": {"chat": {"id": -5, "type": "supergroup"}, "from": FROM, "text": "стяжек"}})
        self.assertEqual(len(self.api.sent), n)


class Format(TestCase):
    def test_price_line(self):
        from . import search as Q
        i = {"name": "Цемент М400 <A&B>", "unit": "тн", "currency": "UZS", "region_label": "Тошкент шаҳри",
             "st": {"mid": 691964.3, "low": 650000, "high": 720000, "n": 3, "firms": 2}}
        self.assertEqual(Q.price_line(i), "Цемент М400 &lt;A&amp;B&gt;\n    <b>691 964 сўм</b> / тн "
                                          "<i>(650 000 сўм – 720 000 сўм)</i> · Тошкент шаҳри · 2 та завод")

    @override_settings(**TG)
    def test_share_prices_has_source(self):
        from types import SimpleNamespace

        from . import search as Q
        i = {"pk": 7, "name": "Цемент М400", "unit": "тн", "currency": "UZS", "region_label": "Тошкент шаҳри",
             "st": {"mid": 691964.3, "low": 650000, "high": 720000, "n": 3, "firms": 2}}
        r = Q.share_prices("цемент", [i], 12, SimpleNamespace(year=2026, quarter=2))
        text = r["input_message_content"]["message_text"]
        self.assertTrue(text.startswith("🏷 <b>Цемент</b> — завод нархлари"))
        self.assertIn("<i>Каталог цен РУз · 2026 йил 2-чорак · ҚҚС'сиз, завод нархи · жами 12 та маҳсулот</i>", text)
        self.assertEqual(r["description"], "1 та маҳсулот, 691 964 сўм дан")

    def test_nice_names(self):
        from . import search as Q
        cases = {"УСТРОЙСТВО БЕТОННОЙ ПОДГОТОВКИ": "Устройство бетонной подготовки",
                 "БЕТОН ТЯЖЕЛЫЙ, КЛАСС В 7,5 (М100)": "Бетон тяжелый, класс В 7,5 (М100)",
                 "ЭМАЛЬ ПФ-115 ПЛЕНКА ПВХ 0,15 ММ": "Эмаль ПФ-115 пленка ПВХ 0,15 мм",
                 "КРАНЫ БАШЕННЫЕ 8 Т": "Краны башенные 8 т",
                 "Портландцемент Цем I": "Портландцемент Цем I"}  # аралаш ёзилгани — тегилмайди
        for a, b in cases.items():
            self.assertEqual(Q.nice(a), b)

    def test_web_app_only_https(self):
        from . import search as Q
        self.assertEqual(Q.app_btn("x", "https://a.uz/r/")[1], {"web_app": {"url": "https://a.uz/r/"}})
        self.assertEqual(Q.app_btn("x", "http://a.uz/r/")[1], {"url": "http://a.uz/r/"})

    def test_long_text_cut_on_whole_lines(self):
        from . import search as Q
        out = Q.join(["<b>" + "я" * 100 + "</b>"] * 100)
        self.assertLessEqual(len(out), Q.MAX_TEXT + 50)
        self.assertEqual(out.count("<b>"), out.count("</b>"))


class Framing(TestCase):
    """Mini App: расценка ва каталог саҳифалари фақат Telegram Web рамкасида очилади, бошқа саҳифалар — ҳеч қаерда."""

    def test_public_pages_allow_telegram_only(self):
        for name in ("rassenka_public", "katalog_public"):
            r = self.client.get(reverse(name))
            self.assertIsNone(r.get("X-Frame-Options"))
            self.assertIn("frame-ancestors https://web.telegram.org", r["Content-Security-Policy"])
        r = self.client.get(reverse("login"))
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


@override_settings(MEDIA_ROOT=None)
class Profile(TgBase):
    """Панел учун: охирги фаоллик, ўз рақами (бошқанинг контакти эмас), профил расми."""

    def setUp(self):
        super().setUp()
        import tempfile
        from pathlib import Path
        self.media = Path(tempfile.mkdtemp())
        p = override_settings(MEDIA_ROOT=self.media)
        p.enable()
        self.addCleanup(p.disable)
        import shutil
        self.addCleanup(shutil.rmtree, self.media, True)
        self.u = User.objects.create_user("ali@mail.uz", "Kuchli-parol-2026", first_name="Ali")
        self.acc = TgAccount.objects.create(user=self.u, tg_id=FROM["id"], username="old")

    def msg(self, text="", **extra):
        return {"update_id": 1, "message": {"message_id": 5, "chat": {"id": FROM["id"], "type": "private"},
                                            "from": {**FROM, "language_code": "uz", "is_premium": True},
                                            "text": text, **extra}}

    def test_touch_updates_activity_and_names(self):
        self.hook(self.msg("/on"))
        self.hook(self.msg("/on"))
        a = TgAccount.objects.get()
        self.assertIsNotNone(a.last_seen)
        self.assertEqual((a.hits, a.username, a.lang, a.premium), (2, "ali_v", "uz", True))

    def test_group_messages_do_not_count(self):
        upd = self.msg("салом")
        upd["message"]["chat"]["type"] = "group"
        self.hook(upd)
        self.assertEqual(TgAccount.objects.get().hits, 0)

    def test_own_contact_saved_and_deleted(self):
        self.hook(self.msg(contact={"user_id": FROM["id"], "phone_number": "998 90 123-45-67"}))
        self.assertEqual(TgAccount.objects.get().phone, "+998901234567")
        self.assertIn("Рақам сақланди", self.api.texts()[-1])
        self.hook(self.msg("/delphone"))
        self.assertEqual(TgAccount.objects.get().phone, "")

    def test_someone_elses_contact_rejected(self):
        self.hook(self.msg(contact={"user_id": 555, "phone_number": "+998901111111"}))
        self.hook(self.msg(contact={"phone_number": "+998901111111"}))  # user_id йўқ — бирор кишининг визиткаси
        self.assertEqual(TgAccount.objects.get().phone, "")
        self.assertIn("ўзингизнинг", self.api.texts()[-1])

    def test_phone_asked_once_with_contact_button(self):
        from . import profile as P
        P.after_link(FROM["id"])
        P.after_link(FROM["id"])
        asks = [p for m, p in self.api.sent if m == "sendMessage" and (p.get("reply_markup") or {}).get("keyboard")]
        self.assertEqual(len(asks), 1)
        self.assertTrue(asks[0]["reply_markup"]["keyboard"][0][0]["request_contact"])
        self.hook(self.msg("/phone"))  # ўзи сўраса — яна
        self.assertEqual(sum(1 for m, p in self.api.sent if (p.get("reply_markup") or {}).get("keyboard")), 2)

    def _photos(self, uid="u1"):
        def call(method, **params):
            self.api.sent.append((method, params))
            if method == "getUserProfilePhotos":
                return {"total_count": 1, "photos": [[{"file_id": "s", "file_unique_id": uid + "s", "width": 160},
                                                      {"file_id": "b", "file_unique_id": uid, "width": 640}]]}
            if method == "getFile":
                return {"file_path": "photos/x.jpg"}
            return {}
        return call

    def test_photo_downloaded_once_and_served_to_staff_only(self):
        from . import profile as P
        with mock.patch.object(api, "call", self._photos()), mock.patch.object(api, "download", return_value=JPEG) as dl:
            self.assertEqual(P.fetch_photo(self.acc.pk), "new")
            self.assertEqual(P.fetch_photo(self.acc.pk), "same")
        self.assertEqual(dl.call_count, 1)
        a = TgAccount.objects.get()
        self.assertEqual(a.photo_uid, "u1s")  # 160px — аватар учун кичиги
        self.assertTrue((self.media / a.photo).is_file())
        url = reverse("panel:tg_photo", args=[a.pk])
        self.client.force_login(self.u)
        self.assertEqual(self.client.get(url).status_code, 404)  # оддий фойдаланувчи — йўқ
        staff = User.objects.create_user("boss@mail.uz", "Kuchli-parol-2026", is_staff=True)
        self.client.force_login(staff)
        r = self.client.get(url)
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "image/jpeg"))

    def test_not_jpeg_not_saved(self):
        from . import profile as P
        with mock.patch.object(api, "call", self._photos()), mock.patch.object(api, "download", return_value=b"<html>"):
            self.assertEqual(P.fetch_photo(self.acc.pk), "error")
        self.assertEqual(TgAccount.objects.get().photo, "")


@override_settings(**TG)
class PanelTgUsers(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user("boss@mail.uz", "Kuchli-parol-2026", is_staff=True)
        a = User.objects.create_user("tg1@telegram.invalid", None, first_name="Ali", last_name="Valiyev")
        b = User.objects.create_user("vali@mail.uz", "Kuchli-parol-2026", first_name="Vali")
        TgAccount.objects.create(user=a, tg_id=1, username="ali_v", first_name="Ali", phone="+998901234567",
                                 last_seen=timezone.now(), hits=7)
        TgAccount.objects.create(user=b, tg_id=2, username="", first_name="Vali", blocked=True)

    def test_list_for_staff_only(self):
        url = reverse("panel:tg_users")
        self.assertNotEqual(self.client.get(url).status_code, 200)  # кирмаган — кўрмайди
        self.client.force_login(User.objects.get(email="vali@mail.uz"))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.staff)
        r = self.client.get(url)
        self.assertContains(r, "@ali_v")
        self.assertContains(r, 'href="tel:+998901234567"')
        self.assertContains(r, "фақат Telegram орқали киради")
        self.assertContains(r, "Ботни блоклаган")

    def test_filters_and_search(self):
        self.client.force_login(self.staff)
        url = reverse("panel:tg_users")
        self.assertNotContains(self.client.get(url, {"show": "phone"}), "Vali</b>")
        self.assertContains(self.client.get(url, {"show": "blocked"}), "Vali")
        r = self.client.get(url, {"q": "90 123"})
        self.assertContains(r, "@ali_v")
        self.assertEqual(r.context["page"].paginator.count, 1)
        for s in ("seen", "site", "new", "hits"):
            self.assertEqual(self.client.get(url, {"sort": s}).status_code, 200)
