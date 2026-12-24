"""«Фойдаланиш тартиби» — YouTube'даги 5 та дарс «Видео қўлланма»га қўшилади (кейин панелда таҳрирланади).

Рўйхатда бор видеога тегилмайди; фойдаланувчиси йўқ (янги, бўш) базага қўйилмайди.
"""
from django.db import migrations

ADDED = "2026-12-24"
LESSONS = (
    ("fySGZlIpZII", "upload", "Битта Excel файлни нархлаш",
     "Иш ҳажмлари ва нархлари битта Excel ичида бўлган сметани нархлаймиз: файл қандай бўлиши керак, қаерга ташланади, "
     "фоизлар қаерда ва тайёр Excel қандай олинади."),
    ("1F3xIV50QzA", "upload", "Нархлар файли йўқ бўлса: базадан нархлаш",
     "Фақат локал смета борми? Нарх даражаси ва вилоятни танлаб, сметани сайт базасидан нархлаймиз."),
    ("qmUno3GrDz0", "folder", "Кўп файлни бирга нархлаш: папка ва ZIP",
     "Папкани тўғри тайёрлаш, ҳамма сметани бирга нархлаш, нархсиз қаторни тўлдириш ва ҳаммасини юклаб олиш."),
    ("pQ8Bnx5bfbY", "folder", "Офёрта ва тендер жадвалларини тайёрлаш",
     "Нархланган сметалардан битта Excel офёрта тузамиз ва 3 та тендер жадвалини оламиз."),
    ("36qsK2o3d9g", "smeta", "Сметадаги хатоларни тўғрилаш",
     "Учта одатий ҳолат: ресурс ўлчами бошқа, номи бошқача ёзилган, нархи умуман йўқ. Ҳар бирини қандай тўғрилашни кўрсатамиз."),
)


def add_lessons(apps, schema_editor):
    if not apps.get_model("accounts", "User").objects.exists():
        return
    Setting = apps.get_model("panel", "SiteSetting")
    row = Setting.objects.filter(key="videos").first()
    old = row.value if row and isinstance(row.value, list) else []
    have = {v.get("id") for v in old if isinstance(v, dict)}
    new = [{"title": title, "id": vid, "page": page, "note": note, "added": ADDED}
           for vid, page, title, note in LESSONS if vid not in have]
    if new:
        Setting.objects.update_or_create(key="videos", defaults={"value": new + old})


class Migration(migrations.Migration):
    dependencies = [("panel", "0019_narxquery"), ("accounts", "0008_user_language")]
    operations = [migrations.RunPython(add_lessons, migrations.RunPython.noop)]
