# i18n: ok-file — намуна сметанинг ичи (Excel маълумоти) таржима қилинмайди
"""«Намуна билан синаб кўриш»: файли йўқ янги фойдаланувчи тизим нима қилишини бир босишда кўради.

Кичик ўқув сметаси шу ернинг ўзида ясалади (локал ва RES — битта файлнинг икки листи) ва одатдаги йўл билан
(``create_batch`` → ``confirm_batch``) нархланади: кўрсатилгани — ҳақиқий натижа, расм эмас. Битта қаторнинг нархи
атайлаб йўқ — «Топилмаганлар» қадами ҳам кўринсин. Нархлар шартли.

Пулли режим: намуна дарров очиқ (``Unlock`` — ``free``, тариф ҳисобига кирмайди). Очилгани қатор сонига боғлиқ
(``lock.opened``): намуна ичига бошқа, катта смета солинса — одатдагидек ёпиқ, бепул йўл очилмайди."""
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile

from .models import Batch, Job, Setting

KEY = "sample"
FILE_NAME = "Намуна смета.xlsx"
MISSING = "ГЕОТЕКСТИЛЬ НЕТКАНЫЙ 200 Г/М2"

# (шифр, иш номи, бирлиги, ҳажми, [(шифр, ресурс, бирлиги, 1 бирликка сарфи)])
WORKS = (
    ("Е0101-013-08", "РАЗРАБОТКА ГРУНТА ЭКСКАВАТОРОМ С ПОГРУЗКОЙ В АВТОМОБИЛИ", "1000М3", 0.42, (
        ("1", "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", 9.52),
        ("258", "ЭКСКАВАТОРЫ ОДНОКОВШОВЫЕ 0,65 М3", "МАШ.-Ч", 26.4),
        ("321", "БУЛЬДОЗЕРЫ 79 КВТ", "МАШ.-Ч", 6.8))),
    ("Е0601-001-01", "УСТРОЙСТВО БЕТОННОЙ ПОДГОТОВКИ", "100М3", 0.18, (
        ("1", "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", 180),
        ("762", "КРАНЫ НА АВТОМОБИЛЬНОМ ХОДУ 10 Т", "МАШ.-Ч", 18),
        ("6310", "БЕТОН ТЯЖЕЛЫЙ КЛАССА В7,5", "М3", 102),
        ("23469", "ВОДА", "М3", 1.75),
        ("44650", MISSING, "М2", 120))),
    ("Е0802-001-01", "КЛАДКА СТЕН ИЗ КИРПИЧА", "М3", 64, (
        ("1", "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", 5.4),
        ("762", "КРАНЫ НА АВТОМОБИЛЬНОМ ХОДУ 10 Т", "МАШ.-Ч", 0.4),
        ("12010", "КИРПИЧ КЕРАМИЧЕСКИЙ ОДИНАРНЫЙ М100", "1000ШТ", 0.394),
        ("14020", "РАСТВОР КЛАДОЧНЫЙ ЦЕМЕНТНЫЙ М50", "М3", 0.24))),
)
PRICES = (
    ("ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", 29800), ("ЭКСКАВАТОРЫ ОДНОКОВШОВЫЕ 0,65 М3", "МАШ.-Ч", 310000),
    ("БУЛЬДОЗЕРЫ 79 КВТ", "МАШ.-Ч", 285000), ("КРАНЫ НА АВТОМОБИЛЬНОМ ХОДУ 10 Т", "МАШ.-Ч", 244000),
    ("БЕТОН ТЯЖЕЛЫЙ КЛАССА В7,5", "М3", 520000), ("ВОДА", "М3", 4000),
    ("КИРПИЧ КЕРАМИЧЕСКИЙ ОДИНАРНЫЙ М100", "1000ШТ", 1150000), ("РАСТВОР КЛАДОЧНЫЙ ЦЕМЕНТНЫЙ М50", "М3", 460000),
)


def build() -> bytes:
    """Намуна китоб: «Локал» (Форма 5 тузилиши) ва «RES» листлари."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    wb = Workbook()
    ws = wb.active
    ws.title = "Локал"
    bold, line = Font(name="Times New Roman", sz=10, b=True), Side(style="thin")
    box = Border(left=line, right=line, top=line, bottom=line)
    for col, w in zip("ABCDEF", (6, 15, 70, 12, 14, 14)):
        ws.column_dimensions[col].width = w
    ws["F1"] = "Форма N 5"
    ws["C2"] = "НАМУНА ОБЪЕКТ (ЎҚУВ УЧУН)"
    ws["C4"], ws["D4"] = "ЛОКАЛЬНАЯ РЕСУРСНАЯ ВЕДОМОСТЬ  № ", "1-1"
    for col, text in zip("ABCDE", ("N п.п.", "Шифр", "Наименование работ и затрат", "Единица измерения", "Количество")):
        ws[f"{col}5"] = text
    ws["E6"], ws["F6"] = "на ед. измерения", "по проектным данным"
    for a in ("A5:A6", "B5:B6", "C5:C6", "D5:D6", "E5:F5"):
        ws.merge_cells(a)
    for i, col in enumerate("ABCDEF", start=1):
        ws[f"{col}7"] = i
    r = 8
    for n, (code, name, unit, volume, items) in enumerate(WORKS, start=1):
        for col, v in zip("ABCDE", (str(n), code, name, unit, volume)):
            ws[f"{col}{r}"] = v
            ws[f"{col}{r}"].font = bold
        r += 1
        for k, (rcode, rname, runit, norm) in enumerate(items, start=1):
            for col, v in zip("ABCDEF", (f"{n}.{k}", rcode, rname, runit, norm, round(norm * volume, 4))):
                ws[f"{col}{r}"] = v
            r += 1
    for row in ws.iter_rows(min_row=5, max_row=r - 1, max_col=6):
        for c in row:
            c.border = box
            if c.row < 8:
                c.font, c.alignment = bold, Alignment(horizontal="center", vertical="center", wrap_text=True)

    rs = wb.create_sheet("RES")
    for col, w in zip("ABCD", (6, 60, 12, 16)):
        rs.column_dimensions[col].width = w
    for col, text in zip("ABCD", ("N п.п.", "Наименование ресурсов", "Ед. изм.", "Цена")):
        rs[f"{col}1"] = text
        rs[f"{col}1"].font = bold
    for i, (name, unit, price) in enumerate(PRICES, start=1):
        for col, v in zip("ABCD", (i, name, unit, price)):
            rs[f"{col}{i + 1}"] = v
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def batch_id(user) -> str:
    """Шу фойдаланувчининг намунаси (``Batch`` id) ёки бўш."""
    s = Setting.objects.filter(owner_id=getattr(user, "pk", user), key=KEY).first()
    return str(s.value.get("batch") or "") if s and isinstance(s.value, dict) else ""


def find(user):
    """Аввал очилган намуна (ўчирилган бўлса — ``None``)."""
    bid = batch_id(user)
    return Batch.objects.filter(pk=bid, owner=user).first() if bid else None


def is_sample(user, work_id) -> bool:
    """``work_id`` — намуна объекти ёки унинг сметасими."""
    bid = batch_id(user)
    if not bid or not work_id:
        return False
    return str(work_id) == bid or Job.objects.filter(pk=work_id, batch_id=bid).exists()


def create(user) -> Batch:
    """Намунани ясайди, нархлайди ва очиқ қилиб беради. Хатода — ``UploadError``."""
    from billing import lock
    from billing import services as bs
    from billing.models import Unlock

    from .services import confirm_batch, create_batch
    # усул ва нарх манбаи смета­чи созламасига боғлиқ эмас: доим «Автоматик» ва намунанинг ўз RES'и
    batch = create_batch(user, [SimpleUploadedFile(FILE_NAME, build())], auto=True)
    res = next((s["key"] for s in batch.sheets if s["role"] == "resource"), "")
    jobs = confirm_batch(batch, {n: {"include": True, "res": res, "label": "Намуна смета"} for n in range(len(batch.pairs))})
    for j in jobs:
        Unlock.objects.get_or_create(user=user, key=bs.job_key(j.id), defaults=dict(
            kind=Unlock.Kind.ROWS, title=(j.local_name or "")[:255], rows=int(j.rows_done or 0), free=True))
    lock.forget(user)
    Setting.objects.update_or_create(owner=user, key=KEY, defaults={"value": {"batch": str(batch.pk)}})
    return batch
