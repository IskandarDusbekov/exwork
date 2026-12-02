"""Каталог маҳсулотлари имзосини (параметрлар) қайта ҳисоблаш — ``katalog/params.py`` қоидалари ўзгарганда."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Каталог маҳсулотлари имзосини қайта ҳисоблаш"

    def handle(self, *args, **opts):
        from katalog.params import refresh_signatures
        self.stdout.write(f"Ўзгарди: {refresh_signatures()} та маҳсулот")
