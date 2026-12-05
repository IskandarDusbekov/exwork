"""Расценка базасини ҳамма нархланган сметалардан йиғиш: ``manage.py rassenka_harvest [--force]``."""
from django.core.management.base import BaseCommand

from rassenka.harvest import harvest_all, stats


class Command(BaseCommand):
    help = "Расценка базасини ҳамма нархланган сметалардан йиғади"  # i18n: ok — буйруқ

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="ўзгармаган сметаларни ҳам қайта йиғиш")  # i18n: ok

    def handle(self, *args, **opts):
        def progress(n, total):
            if n % 100 == 0 or n == total:
                self.stdout.write(f"{n} / {total}")
        out = harvest_all(progress, force=opts["force"])
        s = stats()
        self.stdout.write(self.style.SUCCESS(  # i18n: ok — буйруқ
            f"{out['jobs']} та смета ({out['changed']} таси янгиланди, {out['dropped']} таси ўчирилган) · "
            f"{s['rates']} та расценка, {s['trusted']} таси ≥2 смета­чида, {s['res']} та ресурс қатори"))
