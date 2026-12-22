"""``python manage.py tn_import tnqurilish_baza.sqlite`` — TN Qurilish базасидан тайёр бўлимларни олади.

``--part katalog`` — фақат шу бўлим (бир неча марта ёзса бўлади). Бўлимлар рўйхати: ``--list``."""
from django.core.management.base import BaseCommand, CommandError

from tnbaza.parts import PARTS, ready
from tnbaza.services import run_import


class Command(BaseCommand):
    help = "TN Qurilish экспортидан (SQLite ёки ZIP) бўлимларни олади"

    def add_arguments(self, parser):
        parser.add_argument("file", nargs="?", help="tnqurilish_baza.sqlite ёки уни ичига олган ZIP")
        parser.add_argument("--part", action="append", default=[], help="бўлим калити (бўлмаса — ҳамма тайёрлари)")
        parser.add_argument("--list", action="store_true", help="бўлимлар рўйхати")

    def handle(self, *args, **opts):
        if opts["list"]:
            for p in PARTS:
                self.stdout.write(f"{p.num}. {p.key:<12} {'тайёр' if p.ready else 'ҳали йўқ':<9} {p.title}")
            return
        if not opts["file"]:
            raise CommandError("Файл кўрсатилмади.")
        keys = opts["part"] or [p.key for p in ready()]
        for imp in run_import(opts["file"], keys):
            if imp.status == imp.Status.OK:
                self.stdout.write(self.style.SUCCESS(f"{imp.part}: {imp.rows} та қатор, {imp.seconds} с — {imp.stats}"))
            else:
                self.stdout.write(self.style.ERROR(f"{imp.part}: {imp.error}"))
