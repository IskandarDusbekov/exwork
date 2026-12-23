"""Ботга ташланган смета: файл → нархлаш → Excel (Telegram ўрнида — ``Calls``)."""
import shutil
import tempfile
from unittest import mock

from django.test import override_settings

from billing import services as bs
from billing.models import Entry, Tariff, Unlock
from jobs import sample
from jobs.models import Batch, Job
from panel.models import Event

from . import api
from .models import TgAccount, TgSmeta
from .tests import FROM, TgBase, User

TMP = tempfile.mkdtemp(prefix="narxlash_tg_")
DOC = {"file_id": "F1", "file_unique_id": "U1", "file_name": "smeta.xlsx", "file_size": 9000}


@override_settings(TELEGRAM_SMETA=True, MEDIA_ROOT=TMP)
class SmetaTests(TgBase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.u = User.objects.create_user("tg777001@telegram.invalid", None, first_name="Ali")
        TgAccount.objects.create(user=self.u, tg_id=FROM["id"])
        # намунада номларнинг 67% и мос (70% дан кам — бот тахмин қилмайди): геотекстиль RES да бор, нархи йўқ
        with mock.patch.object(sample, "PRICES", sample.PRICES + ((sample.MISSING, "М2", None),)):
            self.file = sample.build()
        self.docs = []
        for name, fn in (("download", lambda p, **kw: self.file),
                         ("send_file", lambda chat, path, name: self.docs.append((chat, name, path.stat().st_size)))):
            p = mock.patch.object(api, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def drop(self, frm=FROM, **doc):
        self.hook({"message": {"chat": {"id": frm["id"], "type": "private"}, "from": frm, "document": {**DOC, **doc}}})

    def tap(self, data, frm=FROM):
        self.hook({"callback_query": {"id": "q", "from": frm, "data": data, "message": {"message_id": 41, "chat": {"id": frm["id"]}}}})

    def button(self, text):
        for _m, p in reversed(self.api.sent):
            for row in (p.get("reply_markup") or {}).get("inline_keyboard", []):
                for b in row:
                    if text in b["text"]:
                        return b.get("callback_data")
        self.fail(f"{text}: {self.api.sent}")

    def price(self):
        self.drop()
        self.tap(self.button("Нархлаш"))
        return TgSmeta.objects.get()

    def test_free_mode_full_way(self):
        s = self.price()
        self.assertEqual(s.status, "done", s.error)
        self.assertIn("Жами (НДС билан)", self.api.texts()[-1])
        self.assertIn("1 та қаторга нарх топилмади", self.api.texts()[-1])
        self.assertEqual(Event.objects.filter(kind="upload", actor=self.u).count(), 1)  # соатлик чегарага киради
        self.tap(self.button("Excel олиш"))
        self.assertEqual(len(self.docs), 1)
        self.assertEqual(self.docs[0][0], FROM["id"])
        self.assertTrue(self.docs[0][1].endswith(".xlsx") and self.docs[0][2] > 1000)

    @override_settings(BILLING_ON=True, BILLING_ROW_PRICE=100)
    def test_paid_mode_asks_then_charges_once(self):
        Tariff.objects.update(rows=0)
        self.price()
        rows = Job.objects.get().rows_done
        self.assertNotIn("Жами (НДС", self.api.texts()[-1])
        self.tap(self.button("Excel олиш"))
        self.assertIn("етмайди", self.api.texts()[-1])
        bs.post(self.u, 100000, Entry.Kind.TOPUP)
        self.tap(self.button("Excel олиш"))
        self.assertEqual((self.docs, bs.account(self.u).total), ([], 100000))  # тасдиқсиз ечилмайди
        pk = TgSmeta.objects.get().pk
        self.tap(f"y:{pk}:1:0")  # бошқа сумма — қайта сўралади
        self.assertFalse(Unlock.objects.exists())
        yes = self.button("Тасдиқлаш")
        self.tap(yes)
        self.tap(yes)
        self.assertEqual(bs.account(self.u).total, 100000 - rows * 100)
        self.assertEqual(len(self.docs), 2)  # қайта олиш — бепул

    def test_unsure_goes_to_site_not_guessed(self):
        from io import BytesIO

        from openpyxl import load_workbook
        wb = load_workbook(BytesIO(self.file))
        del wb["RES"]
        out = BytesIO()
        wb.save(out)
        self.file = out.getvalue()
        s = self.price()
        self.assertEqual((s.status, Batch.objects.count(), Job.objects.count()), ("failed", 1, 0))
        self.assertIn("RES", self.api.texts()[-1])

    def test_low_match_not_guessed(self):
        self.file = sample.build()
        self.assertEqual((self.price().status, Job.objects.count()), ("failed", 0))
        self.assertIn("аниқ эмас", self.api.texts()[-1])

    def test_collect_two_files_no_duplicates(self):
        self.drop()
        self.drop()  # Telegram қайта юборди
        self.drop(file_id="F2", file_unique_id="U2", file_name="res.xls")
        self.assertEqual([f["name"] for f in TgSmeta.objects.get().files], ["smeta.xlsx", "res.xls"])

    def test_refused(self):
        self.drop(file_name="a.pdf")
        self.assertIn("Фақат Excel", self.api.texts()[-1])
        self.drop(file_size=30 * 1024 * 1024)
        self.assertIn("20 МБ", self.api.texts()[-1])
        self.drop(frm={"id": 5, "first_name": "X"})
        self.assertIn("боғланмаган", self.api.texts()[-1])
        with override_settings(TELEGRAM_SMETA=False):
            self.drop()
        self.assertFalse(TgSmeta.objects.exists())

    def test_stranger_cannot_press(self):
        s = self.price()
        other = User.objects.create_user("o@mail.uz", "x-pass-123")
        TgAccount.objects.create(user=other, tg_id=9)
        self.tap(f"x:{s.pk}", frm={"id": 9, "first_name": "O"})
        self.assertEqual(self.docs, [])

    def test_download_failure_told(self):
        with mock.patch.object(api, "download", side_effect=api.ApiError(0, "x")):
            s = self.price()
        self.assertEqual(s.status, "failed")
        self.assertIn("қайта юборинг", self.api.texts()[-1])
