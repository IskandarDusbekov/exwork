"""API v1 хавфсизлиги: калит, токен (хеш, муддат, бекор, парол), cookie ишламаслиги, ҳуқуқ, чекловлар, IP блоки,
ходимга токен йўқлиги, сайтдаги «API токенлар» саҳифаси."""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from panel.models import BlockedIP, Event

from . import auth, tokens
from .models import ApiToken

PASSWORD = "Kuchli-parol-2026"


@override_settings(NARXLASH_API=True)
class ApiTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("ali@mail.uz", PASSWORD, first_name="Ali", last_name="Valiyev",
                                             email_verified=True)
        self.tok, self.raw = tokens.create(self.user, "Excel", ["read"])
        self.c = Client(REMOTE_ADDR="203.0.113.5")

    def me(self, raw=None, client=None, **extra):
        h = {"HTTP_AUTHORIZATION": f"Bearer {self.raw if raw is None else raw}"} if raw != "" else {}
        return (client or self.c).get(reverse("api_me"), **h, **extra)


class TokenTests(ApiTestCase):
    def test_only_hash_is_stored(self):
        self.assertTrue(self.raw.startswith(f"mh_{self.tok.prefix}_"))
        self.assertGreaterEqual(len(self.raw), 50)
        self.assertNotIn(self.raw.split("_", 2)[2], self.tok.digest)
        self.assertEqual(len(self.tok.digest), 64)
        for field in ("name", "prefix", "digest", "scopes", "pw_mark"):
            self.assertNotEqual(getattr(self.tok, field), self.raw)

    def test_me_ok(self):
        r = self.me()
        self.assertEqual(r.status_code, 200)
        d = r.json()["data"]
        self.assertEqual(d["user"]["email"], "ali@mail.uz")
        self.assertEqual(d["token"]["scopes"], ["read"])
        self.assertEqual(r["Cache-Control"], "no-store")
        self.tok.refresh_from_db()
        self.assertIsNotNone(self.tok.last_used)
        self.assertEqual(self.tok.last_ip, "203.0.113.5")

    def test_bad_tokens_same_answer(self):
        wrong_secret = self.raw[:-4] + ("aaaa" if not self.raw.endswith("aaaa") else "bbbb")
        for raw in ("", "x", "mh_xxxxxxxx_" + "a" * 43, wrong_secret, "Basic abc", self.raw + "x", "mh_" + "a" * 200):
            r = self.me(raw)
            self.assertEqual(r.status_code, 401, raw)
            self.assertEqual(r.json()["error"]["code"], "invalid_token")
            self.assertIn("Bearer", r["WWW-Authenticate"])
        self.assertEqual(self.c.get(reverse("api_me"), HTTP_AUTHORIZATION=f"Basic {self.raw}").status_code, 401)

    def test_session_cookie_is_ignored(self):
        """Сайтга кирган браузер (cookie) токенсиз API'ни очолмайди — CSRF орқали API'ни чақириб бўлмайди."""
        self.c.force_login(self.user)
        self.assertEqual(self.me("").status_code, 401)

    def test_revoked_expired_password_inactive(self):
        tokens.revoke(self.tok)
        self.assertEqual(self.me().status_code, 401)
        tok, raw = tokens.create(self.user, "2", ["read"])
        ApiToken.objects.filter(pk=tok.pk).update(expires=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.me(raw).status_code, 401)
        tok, raw = tokens.create(self.user, "3", ["read"])
        self.assertEqual(self.me(raw).status_code, 200)
        self.user.set_password("Boshqa-parol-2026")  # парол ўзгарди — ҳамма токен ўзи бекор
        self.user.save()
        self.assertEqual(self.me(raw).status_code, 401)
        tok, raw = tokens.create(self.user, "4", ["read"])
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.me(raw).status_code, 401)

    def test_staff_never_gets_token(self):
        for flag in ("is_staff", "is_superuser"):
            u = User.objects.create_user(f"{flag}@mail.uz", PASSWORD, first_name="A", last_name="B", **{flag: True})
            with self.assertRaises(tokens.TokenError):
                tokens.create(u, "x", ["read"])
        # оддий ҳисоб кейин ходим қилинса — олдинги токени ишламай қолади
        self.user.is_staff = True
        self.user.save()
        self.assertEqual(self.me().status_code, 401)

    def test_max_active_and_scopes_sanitized(self):
        for i in range(tokens.MAX_ACTIVE - 1):
            tokens.create(self.user, f"t{i}", ["read", "admin", "price"])
        self.assertEqual(ApiToken.objects.filter(user=self.user).last().scopes, "read")  # биринчиси
        self.assertEqual(ApiToken.objects.filter(user=self.user).first().scopes, "price,read")  # «admin» ташланди
        with self.assertRaises(tokens.TokenError):
            tokens.create(self.user, "extra", ["read"])
        with self.assertRaises(tokens.TokenError):
            tokens.create(User.objects.create_user("b@mail.uz", PASSWORD, first_name="B", last_name="B"), "  ", ["read"])


class GateTests(ApiTestCase):
    def test_disabled_by_default(self):
        with override_settings(NARXLASH_API=False):
            for url in (reverse("api_ping"), reverse("api_me")):
                r = self.c.get(url, HTTP_AUTHORIZATION=f"Bearer {self.raw}")
                self.assertEqual(r.status_code, 503)
                self.assertEqual(r.json()["error"]["code"], "api_disabled")
            self.c.force_login(self.user)
            self.assertEqual(self.c.get(reverse("api_tokens")).status_code, 404)

    def test_ping_public_and_methods(self):
        self.assertEqual(self.c.get(reverse("api_ping")).json()["data"]["api"], "1")
        r = self.c.post(reverse("api_me"), HTTP_AUTHORIZATION=f"Bearer {self.raw}")
        self.assertEqual(r.status_code, 405)
        self.assertEqual(r["Allow"], "GET")

    def test_scope_required(self):
        @auth.api_view(methods=("POST",), scope="price")
        def priced(request):
            return auth.ok({"user": request.user.email})
        rf = RequestFactory()
        req = rf.post("/api/v1/x", HTTP_AUTHORIZATION=f"Bearer {self.raw}", REMOTE_ADDR="203.0.113.5")
        r = priced(req)
        self.assertEqual(r.status_code, 403)
        _, raw = tokens.create(self.user, "full", ["read", "price"])
        r = priced(rf.post("/api/v1/x", HTTP_AUTHORIZATION=f"Bearer {raw}", REMOTE_ADDR="203.0.113.5"))
        self.assertEqual(r.status_code, 200)

    def test_internal_error_hidden(self):
        @auth.api_view()
        def broken(request):
            raise RuntimeError("/srv/narxlash/secret.py: SELECT password")
        with self.assertLogs("api.auth", "ERROR"):
            r = broken(RequestFactory().get("/api/v1/x", HTTP_AUTHORIZATION=f"Bearer {self.raw}"))
        self.assertEqual(r.status_code, 500)
        self.assertNotIn(b"secret", r.content)
        self.assertNotIn(b"SELECT", r.content)

    def test_rate_limit(self):
        with mock.patch.object(auth, "PER_MINUTE", 3):
            codes = [self.me().status_code for _ in range(4)]
        self.assertEqual(codes[:3], [200, 200, 200])
        self.assertEqual(codes[3], 429)
        r = None
        with mock.patch.object(auth, "PER_MINUTE", 3):
            r = self.me()
        self.assertGreaterEqual(int(r["Retry-After"]), 1)

    def test_token_guessing_blocks_ip(self):
        from accounts.throttle import FLOOD_LIMITS
        bad = Client(REMOTE_ADDR="45.83.84.99")
        codes = [self.me("mh_aaaaaaaa_" + "x" * 43, client=bad).status_code for _ in range(FLOOD_LIMITS["api_auth"])]
        self.assertEqual(codes[-1], 403)
        self.assertTrue(BlockedIP.objects.filter(ip="45.83.84.99", reason__contains="api_auth").exists())
        self.assertEqual(self.me(client=bad).status_code, 403)  # тўғри токен билан ҳам — IP ёпиқ
        self.assertEqual(self.me().status_code, 200)  # бошқа IP'га таъсир йўқ


class TokensPageTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.c.force_login(self.user)

    def test_create_shows_token_once(self):
        r = self.c.post(reverse("api_tokens"), {"name": "Excel — уй", "scopes": ["read", "price"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Cache-Control"].split(",")[0].strip() if "," in r["Cache-Control"] else r["Cache-Control"], "no-store")
        tok = ApiToken.objects.get(name="Excel — уй")
        self.assertEqual(tok.scopes, "price,read")
        html = r.content.decode()
        import re
        raw = re.search(r'value="(mh_[^"]+)"', html).group(1)
        self.assertIsNotNone(tokens.authenticate(raw))
        page = self.c.get(reverse("api_tokens")).content.decode()
        self.assertNotIn(raw, page)  # иккинчи марта кўрсатилмайди
        self.assertIn(f"mh_{tok.prefix}_…", page)
        self.assertTrue(Event.objects.filter(kind=Event.Kind.API_TOKEN, actor=self.user).exists())

    def test_revoke_only_own(self):
        other = User.objects.create_user("vali@mail.uz", PASSWORD, first_name="V", last_name="V")
        theirs, _ = tokens.create(other, "x", ["read"])
        self.assertEqual(self.c.post(reverse("api_token_revoke", args=[theirs.pk])).status_code, 404)
        theirs.refresh_from_db()
        self.assertIsNone(theirs.revoked)
        self.assertRedirects(self.c.post(reverse("api_token_revoke", args=[self.tok.pk])), reverse("api_tokens"))
        self.assertEqual(self.me().status_code, 401)
        self.assertEqual(self.c.get(reverse("api_token_revoke", args=[self.tok.pk])).status_code, 405)

    def test_staff_page_refuses(self):
        boss = User.objects.create_user("boss@mail.uz", PASSWORD, first_name="B", last_name="B", is_staff=True)
        c = Client()
        c.force_login(boss)
        r = c.post(reverse("api_tokens"), {"name": "x", "scopes": ["read"]})
        self.assertContains(r, "Ходим ва админ")
        self.assertFalse(ApiToken.objects.filter(user=boss).exists())

    def test_settings_link(self):
        self.assertContains(self.c.get(reverse("user_settings")), reverse("api_tokens"))
        with override_settings(NARXLASH_API=False):
            self.assertNotContains(self.c.get(reverse("user_settings")), reverse("api_tokens"))
