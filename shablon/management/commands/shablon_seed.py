# i18n: ok-file — буйруқ (доим кирилл)
"""Тайёр шаблонларни (``shablon/seed/manifest.json`` + ``shablon/seed/files/``) базага юклаш:
``manage.py shablon_seed [--update] [--publish]``.

* Янги шаблонлар **қоралама** бўлиб тушади — админ панелда кўриб, ўзи чоп этади (``--publish`` берилмаса).
* Бор шаблонга (slug бўйича) тегилмайди; ``--update`` — файли ўзгарганлари янги версия бўлади (эскиси архивга),
  шаблонда йўқ файл қўшилади. Номи ва тавсифи панелда ўзгартирилган бўлиши мумкин — уларга фақат ``--meta`` билан
  тегилади (manifest'дагиси ёзилади); кириш қоидаси ва ҳолатига ҳеч қачон тегилмайди.
* Тоифа slug бўйича, топилмаса номи бўйича олинади, бўлмаса яратилади."""
import hashlib
import json
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from shablon import services as S
from shablon.models import AUDIENCES, BRIDGES, Category, Shablon

SEED = Path(__file__).resolve().parents[2] / "seed"


def load(seed: Path = SEED) -> dict:
    path = seed / "manifest.json"
    if not path.is_file():
        raise CommandError(f"{path} топилмади")
    data = json.loads(path.read_text(encoding="utf-8"))
    aud, br = {a for a, _ in AUDIENCES}, {b for b, _ in BRIDGES}
    cats = {c["slug"] for c in data.get("categories", [])}
    for it in data.get("items", []):
        for f in it["files"]:
            if not (seed / "files" / f).is_file():
                raise CommandError(f"{it['slug']}: {f} файли йўқ")
        if set(it.get("audience", [])) - aud:
            raise CommandError(f"{it['slug']}: нотаниш аудитория {set(it['audience']) - aud}")
        if it.get("bridge", "") not in br:
            raise CommandError(f"{it['slug']}: нотаниш bridge {it['bridge']!r}")
        if it.get("category") and it["category"] not in cats:
            raise CommandError(f"{it['slug']}: тоифа {it['category']!r} manifest'да йўқ")
        if it.get("access", "user") not in Shablon.Access.values:
            raise CommandError(f"{it['slug']}: нотаниш access {it['access']!r}")
    return data


def _category(c: dict) -> Category:
    cat = Category.objects.filter(slug=c["slug"]).first() or Category.objects.filter(name__iexact=c["name"]).first()
    if cat is None:
        cat = Category.objects.create(slug=c["slug"], name=c["name"], order=c.get("order", 100))
    return cat


def seed(*, update=False, publish=False, meta=False, seed_dir: Path = SEED) -> dict:
    data = load(seed_dir)
    out = {"created": 0, "skipped": 0, "files": 0, "versions": 0, "meta": 0}
    with transaction.atomic():
        cats = {c["slug"]: _category(c) for c in data.get("categories", [])}
        for it in data["items"]:
            sh = Shablon.objects.filter(slug=it["slug"]).first()
            if sh is None:
                sh = Shablon.objects.create(
                    slug=it["slug"], title=it["title"], description=it.get("description", ""),
                    category=cats.get(it.get("category")), audience=it.get("audience", []),
                    access=it.get("access", Shablon.Access.USER), bridge=it.get("bridge", ""),
                    status=Shablon.Status.PUBLISHED if publish else Shablon.Status.DRAFT)
                out["created"] += 1
            else:
                if meta and (sh.title, sh.description) != (it["title"], it.get("description", "")):
                    sh.title, sh.description = it["title"], it.get("description", "")
                    sh.save(update_fields=["title", "description", "updated"])
                    out["meta"] += 1
                if not update:
                    out["skipped"] += 1
                    continue
            current = {f.name: f for f in sh.current_files()}
            for name in it["files"]:
                raw = (seed_dir / "files" / name).read_bytes()
                old = current.get(name)
                if old is not None and old.sha1 == hashlib.sha1(raw).hexdigest():
                    continue
                S.add_file(sh, SimpleUploadedFile(name, raw), None, replace=old)
                out["versions" if old is not None else "files"] += 1
    return out


class Command(BaseCommand):
    help = "Тайёр шаблонларни (shablon/seed) базага юклайди — қоралама сифатида"

    def add_arguments(self, parser):
        parser.add_argument("--update", action="store_true", help="бор шаблонларда ўзгарган файлларни янги версия қилиш")
        parser.add_argument("--publish", action="store_true", help="янгиларини дарров чоп этиш (қоралама эмас)")
        parser.add_argument("--meta", action="store_true", help="бор шаблонларнинг номи ва тавсифини manifest'дан ёзиш")

    def handle(self, *args, **opts):
        try:
            out = seed(update=opts["update"], publish=opts["publish"], meta=opts["meta"])
        except S.FileError as e:
            raise CommandError(str(e)) from e
        self.stdout.write(self.style.SUCCESS(
            f"янги шаблон: {out['created']}, ўтказиб юборилди: {out['skipped']}, "
            f"янги файл: {out['files']}, янги версия: {out['versions']}, номи янгиланди: {out['meta']}"))
