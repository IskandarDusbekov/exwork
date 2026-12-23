# i18n: ok-file — бошланғич маълумот (панелда ўзгартирилади; калит ёқилмагунча сотилмайди)
from django.db import migrations

PACKS = [("5 та смета", 5, 15000, 1), ("20 та смета", 20, 50000, 2), ("50 та смета", 50, 100000, 3)]


def add(apps, schema_editor):
    Pack = apps.get_model("billing", "Pack")
    if not Pack.objects.exists():
        for name, docs, price, order in PACKS:
            Pack.objects.create(name=name, docs=docs, price=price, order=order)


class Migration(migrations.Migration):
    dependencies = [("billing", "0006_packs_card_payments")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
