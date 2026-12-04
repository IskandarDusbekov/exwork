"""Муҳандис AI журналидаги нархни ҳозирги нархлар бўйича қайта ҳисоблаш (ҳар чақирувнинг ўз модели бўйича).

Нарх ёки модель ўзгаргандан кейин: ``python manage.py ai_recost`` — аввал кўрсатади, ``--apply`` — ёзади.
Нархлар: .env ``OPENAI_PRICES`` (ва ``ai.service.KNOWN_PRICES``); рўйхатда йўқ модель — ``OPENAI_PRICE_IN/OUT``."""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from ai import service as AI
from ai.models import Call


class Command(BaseCommand):
    help = "AI чақирувлари нархини ҳар модельнинг нархи бўйича қайта ҳисоблайди (--apply бўлмаса — фақат кўрсатади)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Базага ёзиш")

    def handle(self, *args, apply=False, **opts):
        by = {}
        changed = []
        for c in Call.objects.filter(status=Call.Status.OK).only("pk", "model", "tokens_in", "tokens_out", "cost").iterator():
            new = AI.cost_of(c.tokens_in, c.tokens_out, c.model).quantize(Decimal("0.000001"))
            row = by.setdefault(c.model or "—", [0, Decimal(0), Decimal(0), AI.price_for(c.model)[2]])
            row[0] += 1
            row[1] += c.cost or 0
            row[2] += new
            if new != (c.cost or 0):
                changed.append((c.pk, new))
        for model, (n, old, new, known) in sorted(by.items(), key=lambda x: -x[1][2]):
            tag = "" if known else "  (нархи рўйхатда йўқ — OPENAI_PRICE_IN/OUT)"
            self.stdout.write(f"{model:32} {n:6} та   ${old:.4f} → ${new:.4f}{tag}")
        total_old = sum(r[1] for r in by.values())
        total_new = sum(r[2] for r in by.values())
        self.stdout.write(f"{'жами':32} {sum(r[0] for r in by.values()):6} та   ${total_old:.4f} → ${total_new:.4f}")
        if not apply:
            self.stdout.write(f"{len(changed)} та ёзув ўзгаради. Ёзиш учун: --apply")
            return
        with transaction.atomic():
            for pk, new in changed:
                Call.objects.filter(pk=pk).update(cost=new)
        self.stdout.write(self.style.SUCCESS(f"{len(changed)} та ёзув янгиланди."))
