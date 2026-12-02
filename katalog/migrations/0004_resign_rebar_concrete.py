from django.db import migrations


def resign(apps, schema_editor):
    from katalog.params import refresh_signatures
    refresh_signatures(apps.get_model("katalog", "Product"))


class Migration(migrations.Migration):
    """Янги турлар (арматура, бетон/қоришма, пўлат лист, бир толали сим) — имзолар қайта ҳисобланади."""

    dependencies = [("katalog", "0003_offer_off")]
    operations = [migrations.RunPython(resign, migrations.RunPython.noop)]
