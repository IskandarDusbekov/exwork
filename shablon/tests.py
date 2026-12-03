# i18n: ok-file — тестлар
"""Шаблонлар кутубхонаси: кириш қоидаси, қоралама 404, макросли файл рад, sitemap, ҳисоблагичлар, версия, панел."""
import shutil
import tempfile
import zipfile
from pathlib import Path
from io import BytesIO

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from accounts.models import User

from . import services as S
from .models import Category, DayStat, Shablon, ShablonFile

TMP = tempfile.mkdtemp(prefix="shablon-test-")


def xlsx_bytes(title="Ф-2") -> bytes:
    wb = Workbook()
    wb.active["A1"] = title
    wb.active["B2"] = 123
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def docx_bytes(paras=("АКТ освидетельствования скрытых работ", "№ ____")) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("word/document.xml", '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
                   f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
        z.writestr("docProps/core.xml", '<?xml version="1.0"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
                   'package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>PTO</dc:creator>'
                   '</cp:coreProperties>')
    return buf.getvalue()


def macro_xlsx() -> bytes:
    src = zipfile.ZipFile(BytesIO(xlsx_bytes()))
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for item in src.infolist():
            z.writestr(item, src.read(item.filename))
        z.writestr("xl/vbaProject.bin", b"\x00VBA")
    return buf.getvalue()


def up(name, data):
    return SimpleUploadedFile(name, data)


@override_settings(MEDIA_ROOT=TMP)
class ShablonBase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser("a@test.uz", "Kuchli-parol-2026", first_name="A", last_name="D",
                                                   is_staff=True)
        self.user = User.objects.create_user("u@test.uz", "Kuchli-parol-2026", first_name="U", last_name="S")
        self.cat = Category.objects.create(name="АКТ ва далолатномалар", slug="akt")

    def make(self, access=Shablon.Access.USER, status=Shablon.Status.PUBLISHED, title="Яширин ишлар далолатномаси",
             slug="akt-skrytyh", file=("akt.docx", None)):
        sh = Shablon.objects.create(title=title, slug=slug, description="ШНК 3.01.01 бўйича намуна", category=self.cat,
                                    audience=["pto", "texnazor"], access=access, status=status, bridge="texnazor")
        f = None
        if file:
            name, data = file
            f = S.add_file(sh, up(name, data if data is not None else docx_bytes()), self.admin)
        return sh, f


class PublicTests(ShablonBase):
    def test_list_and_detail_open(self):
        sh, f = self.make()
        r = self.client.get(reverse("shablon_list"))
        self.assertContains(r, sh.title)
        r = self.client.get(reverse("shablon_detail", args=[sh.slug]))
        self.assertContains(r, sh.title)
        self.assertContains(r, "ШНК 3.01.01")
        self.assertContains(r, "АКТ освидетельствования скрытых работ")  # Word кўриниши — ҳаммага
        self.assertContains(r, "рўйхатдан ўтинг")  # access=user — кирмаганга юклаш тугмаси йўқ
        self.assertNotContains(r, reverse("shablon_file", args=[sh.slug, f.pk]))
        self.assertContains(r, "Техназор")  # кўприк

    def test_user_access_requires_login(self):
        sh, f = self.make(access=Shablon.Access.USER)
        url = reverse("shablon_file", args=[sh.slug, f.pk])
        r = self.client.get(url)
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("login"), r["Location"])
        self.assertIn("next=", r["Location"])
        self.client.force_login(self.user)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])

    def test_all_access_anonymous_download(self):
        sh, f = self.make(access=Shablon.Access.ALL)
        r = self.client.get(reverse("shablon_file", args=[sh.slug, f.pk]))
        self.assertEqual(r.status_code, 200)

    def test_draft_is_404(self):
        sh, f = self.make(status=Shablon.Status.DRAFT, access=Shablon.Access.ALL)
        self.assertEqual(self.client.get(reverse("shablon_detail", args=[sh.slug])).status_code, 404)
        self.assertEqual(self.client.get(reverse("shablon_file", args=[sh.slug, f.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("shablon_list")), reverse("shablon_detail", args=[sh.slug]))

    def test_archived_file_not_downloadable(self):
        sh, f = self.make(access=Shablon.Access.ALL)
        f.archived = True
        f.save()
        self.assertEqual(self.client.get(reverse("shablon_file", args=[sh.slug, f.pk])).status_code, 404)

    def test_counters(self):
        sh, f = self.make(access=Shablon.Access.ALL)
        self.client.get(reverse("shablon_detail", args=[sh.slug]))
        self.client.get(reverse("shablon_file", args=[sh.slug, f.pk]))
        self.client.get(reverse("shablon_file", args=[sh.slug, f.pk]))
        sh.refresh_from_db()
        f.refresh_from_db()
        self.assertEqual((sh.views, sh.downloads, f.downloads), (1, 2, 2))
        d = DayStat.objects.get(shablon=sh)
        self.assertEqual((d.views, d.downloads), (1, 2))

    def test_xlsx_preview_and_brand(self):
        sh, f = self.make(access=Shablon.Access.ALL, file=("f2.xlsx", xlsx_bytes("Ф-2 намуна")))
        r = self.client.get(reverse("shablon_detail", args=[sh.slug]))
        self.assertContains(r, "Ф-2 намуна")  # xlview жадвали
        r = self.client.get(reverse("shablon_file", args=[sh.slug, f.pk]))
        with zipfile.ZipFile(BytesIO(r.content)) as z:
            self.assertIn(b"mhisobot.uz", z.read("docProps/app.xml"))  # метамаълумот
        wb = load_workbook(BytesIO(r.content))
        self.assertEqual(wb.active["A1"].value, "Ф-2 намуна")  # жадвалнинг ўзига тегилмаган

    def test_filters(self):
        self.make()
        other = Category.objects.create(name="М-29", slug="m29")
        Shablon.objects.create(title="М-29 ҳисобот", slug="m29-hisobot", category=other, audience=["smetachi"],
                               status=Shablon.Status.PUBLISHED)
        akt, m29 = reverse("shablon_detail", args=["akt-skrytyh"]), reverse("shablon_detail", args=["m29-hisobot"])
        r = self.client.get(reverse("shablon_list") + "?cat=m29")
        self.assertContains(r, m29)
        self.assertNotContains(r, akt)
        r = self.client.get(reverse("shablon_list") + "?aud=pto")
        self.assertContains(r, akt)
        self.assertNotContains(r, m29)
        r = self.client.get(reverse("shablon_list") + "?q=яширин")
        self.assertContains(r, akt)
        self.assertNotContains(r, m29)

    def test_sitemap_only_published(self):
        pub, _f = self.make()
        draft, _f = self.make(status=Shablon.Status.DRAFT, slug="qoralama", title="Қоралама")
        body = self.client.get(reverse("sitemap_xml")).content.decode()
        self.assertIn(reverse("shablon_detail", args=[pub.slug]), body)
        self.assertNotIn(reverse("shablon_detail", args=[draft.slug]), body)
        self.assertIn(reverse("shablon_list"), body)

    def test_header_link_only_when_published(self):
        r = self.client.get(reverse("rassenka_public"))
        self.assertNotContains(r, reverse("shablon_list"))
        self.make()
        cache.clear()
        r = self.client.get(reverse("rassenka_public"))
        self.assertContains(r, reverse("shablon_list"))


class FileCheckTests(ShablonBase):
    def test_macro_rejected(self):
        sh, _f = self.make(file=None)
        for name, data in (("m.xlsm", xlsx_bytes()), ("m.docm", docx_bytes()), ("m.xlsx", macro_xlsx()),
                           ("x.exe", b"MZ"), ("fake.pdf", b"not pdf"), ("fake.xlsx", b"hello"),
                           ("old.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "_VBA_PROJECT".encode("utf-16-le"))):
            with self.subTest(name=name), self.assertRaises(S.FileError):
                S.add_file(sh, up(name, data), self.admin)
        self.assertEqual(sh.files.count(), 0)

    def test_pdf_ok_and_size_limit(self):
        sh, _f = self.make(file=None)
        S.add_file(sh, up("a.pdf", b"%PDF-1.4\n%..."), self.admin)
        with override_settings(SHABLON_MAX_UPLOAD=10):
            cache.clear()
            with self.assertRaises(S.FileError):
                S.add_file(sh, up("b.pdf", b"%PDF-1.4\n" + b"x" * 20), self.admin)

    def test_new_version_archives_old(self):
        sh, f1 = self.make(access=Shablon.Access.ALL)
        f2 = S.add_file(sh, up("akt v2.docx", docx_bytes(["Иккинчи версия"])), self.admin, replace=f1)
        f1.refresh_from_db()
        self.assertTrue(f1.archived)
        self.assertEqual((f2.version, f2.slot, f2.archived), (2, f1.slot, False))
        self.assertEqual(list(sh.current_files()), [f2])
        self.assertTrue(S.file_path(f1).is_file())  # эскиси дискда қолади
        r = self.client.get(reverse("shablon_detail", args=[sh.slug]))
        self.assertContains(r, "Иккинчи версия")


class PanelTests(ShablonBase):
    def test_staff_only(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("panel:shablon_list")).status_code, 404)

    def test_create_with_file_publish_delete(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("panel:shablon_new"), {
            "title": "Ф-2 намунаси", "description": "Бажарилган ишлар", "category": self.cat.pk,
            "audience": ["smetachi", "pto"], "access": "all", "status": "draft", "bridge": "texnazor",
            "files": [up("f2.xlsx", xlsx_bytes()), up("bad.xlsm", xlsx_bytes())]})
        self.assertEqual(r.status_code, 302)
        sh = Shablon.objects.get(title="Ф-2 намунаси")
        self.assertEqual(sh.slug, "f-2-namunasi")
        self.assertEqual(sh.audience, ["smetachi", "pto"])
        self.assertEqual(sh.files.count(), 1)  # макросли рад этилди
        self.assertEqual(self.client.get(reverse("shablon_detail", args=[sh.slug])).status_code, 404)
        self.client.post(reverse("panel:shablon_status", args=[sh.pk]), {"status": "published"})
        self.assertEqual(self.client.get(reverse("shablon_detail", args=[sh.slug])).status_code, 200)
        page = self.client.get(reverse("panel:shablon_item", args=[sh.pk]))
        self.assertContains(page, "f2.xlsx")
        # ўчириш: тасдиқ сўзисиз — ўчмайди
        self.client.post(reverse("panel:shablon_delete", args=[sh.pk]), {"confirm": "ха"})
        self.assertTrue(Shablon.objects.filter(pk=sh.pk).exists())
        self.client.post(reverse("panel:shablon_delete", args=[sh.pk]), {"confirm": "ўчирилсин"})
        self.assertFalse(Shablon.objects.filter(pk=sh.pk).exists())
        self.assertFalse(ShablonFile.objects.exists())

    def test_staff_cannot_change(self):
        sh, _f = self.make()
        staff = User.objects.create_user("s@test.uz", "Kuchli-parol-2026", first_name="S", last_name="T", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse("panel:shablon_item", args=[sh.pk])).status_code, 200)
        r = self.client.post(reverse("panel:shablon_status", args=[sh.pk]), {"status": "draft"})
        self.assertEqual(r.status_code, 403)
        sh.refresh_from_db()
        self.assertTrue(sh.published)

    def test_version_and_restore(self):
        sh, f1 = self.make()
        self.client.force_login(self.admin)
        self.client.post(reverse("panel:shablon_file_version", args=[sh.pk, f1.pk]), {"file": up("v2.docx", docx_bytes())})
        f2 = sh.files.get(archived=False)
        self.assertEqual(f2.version, 2)
        self.client.post(reverse("panel:shablon_file_archive", args=[sh.pk, f1.pk]))  # эскисини қайтариш
        self.assertEqual(list(sh.current_files()), [ShablonFile.objects.get(pk=f1.pk)])

    def test_stats_and_cats_pages(self):
        sh, f = self.make(access=Shablon.Access.ALL)
        self.client.get(reverse("shablon_file", args=[sh.slug, f.pk]))
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("panel:shablon_stats")), sh.title)
        self.client.post(reverse("panel:shablon_cats"), {"act": "add", "name": "Ижро ҳужжатлари"})
        self.assertTrue(Category.objects.filter(name="Ижро ҳужжатлари").exists())


class SeedTests(ShablonBase):
    """``manage.py shablon_seed``: тайёр шаблонлар қоралама бўлиб тушади, такрор юкланмайди, --update версия қилади."""

    def test_seed_creates_drafts_once(self):
        from shablon.management.commands import shablon_seed as cmd
        data = cmd.load()
        out = cmd.seed()
        self.assertEqual(out["created"], len(data["items"]))
        self.assertEqual(out["files"], sum(len(it["files"]) for it in data["items"]))
        for it in data["items"]:
            sh = Shablon.objects.get(slug=it["slug"])
            self.assertEqual(sh.status, Shablon.Status.DRAFT)  # админ кўриб чоп этади
            self.assertEqual(sorted(f.name for f in sh.current_files()), sorted(it["files"]))
            self.assertTrue(S.preview(sh.current_files()[0])["kind"] in ("docx", "xlsx"))
        # қоралама сайтда кўринмайди
        self.assertEqual(self.client.get(reverse("shablon_detail", args=[data["items"][0]["slug"]])).status_code, 404)
        again = cmd.seed()
        self.assertEqual((again["created"], again["skipped"], again["files"]), (0, len(data["items"]), 0))
        # тоифа номи бўйича қайта ишлатилади (setUp'даги «АКТ ва далолатномалар»)
        self.assertEqual(Category.objects.filter(name="АКТ ва далолатномалар").count(), 1)

    def test_seed_update_makes_new_version(self):
        from shablon.management.commands import shablon_seed as cmd
        tmp = Path(tempfile.mkdtemp(prefix="shablon-seed-"))
        shutil.copytree(cmd.SEED, tmp, dirs_exist_ok=True)
        cmd.seed(seed_dir=tmp, publish=True)
        name = cmd.load(tmp)["items"][0]["files"][0]
        (tmp / "files" / name).write_bytes(docx_bytes(("Янги таҳрир",)))
        out = cmd.seed(seed_dir=tmp, update=True)
        self.assertEqual(out["versions"], 1)
        f = ShablonFile.objects.get(name=name, archived=False)
        self.assertEqual(f.version, 2)
        self.assertTrue(ShablonFile.objects.filter(name=name, archived=True, version=1).exists())
        shutil.rmtree(tmp, ignore_errors=True)

    def test_seed_rejects_bad_manifest(self):
        from django.core.management.base import CommandError
        from shablon.management.commands import shablon_seed as cmd
        tmp = Path(tempfile.mkdtemp(prefix="shablon-seed-"))
        (tmp / "files").mkdir()
        (tmp / "manifest.json").write_text('{"categories": [], "items": [{"slug": "x", "title": "X", '
                                           '"files": ["yoq.docx"]}]}', encoding="utf-8")
        with self.assertRaises(CommandError):
            cmd.load(tmp)
        shutil.rmtree(tmp, ignore_errors=True)


class DocxHtmlTests(ShablonBase):
    """Word кўриниши Word'дагидек: колонтитул, қалин сарлавҳа, таб чизиқлари; матн экранланади."""

    def test_render_seed_act(self):
        from shablon.docx_html import render
        from shablon.management.commands import shablon_seed as cmd
        out = render(cmd.SEED / "files" / "yopiq-ishlar-dalolatnomasi.docx")
        self.assertIn('class="wd"', out)
        self.assertIn('class="wd-h"', out)  # ШНҚ ҳаволаси колонтитулда
        self.assertIn("6-илова", out)
        self.assertIn("font-weight:700", out)  # сарлавҳа қалин
        self.assertIn('class="ld"', out)  # «Ф.И.О. ______» чизиқлари
        self.assertIn("text-align:center", out)
        mini = render(cmd.SEED / "files" / "yopiq-ishlar-dalolatnomasi.docx", limit=5)
        self.assertNotIn("wd-h", mini)
        self.assertLess(len(mini), len(out))

    def test_render_escapes_and_survives_bad_file(self):
        from shablon.docx_html import render
        p = Path(TMP) / "x.docx"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(docx_bytes(("&lt;script&gt;alert(1)&lt;/script&gt;", "Оддий")))  # XML ичида — матн «<script>»
        out = render(p)
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)
        bad = Path(TMP) / "bad.docx"
        bad.write_bytes(b"not a zip")
        self.assertEqual(render(bad), "")

    def test_detail_shows_word_view(self):
        sh, _ = self.make(access=Shablon.Access.ALL)
        r = self.client.get(reverse("shablon_detail", args=[sh.slug]))
        self.assertContains(r, 'class="wd"')
        self.assertContains(r, "Word файлининг кўриниши")

    def test_badge_lock_only_for_anonymous(self):
        self.make()  # access=user
        r = self.client.get(reverse("shablon_list"))
        self.assertContains(r, "кирганларга")
        self.client.force_login(self.user)
        r = self.client.get(reverse("shablon_list"))
        self.assertNotContains(r, "кирганларга")
        self.assertContains(r, "Кўриш")

    def test_seed_meta_updates_title(self):
        from shablon.management.commands import shablon_seed as cmd
        cmd.seed()
        it = cmd.load()["items"][0]
        Shablon.objects.filter(slug=it["slug"]).update(title="эски ном")
        self.assertEqual(cmd.seed()["meta"], 0)  # --meta сиз тегилмайди
        self.assertEqual(Shablon.objects.get(slug=it["slug"]).title, "эски ном")
        self.assertEqual(cmd.seed(meta=True)["meta"], 1)
        self.assertEqual(Shablon.objects.get(slug=it["slug"]).title, it["title"])
