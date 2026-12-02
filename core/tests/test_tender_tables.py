# i18n: ok-file — тестлар
"""Тендер жадваллари (core.tender_tables): иш + ресурслари бир бирлик нархга, компонентлар, жамилар тенглиги."""
from io import BytesIO

from openpyxl import Workbook, load_workbook

from core import tender_tables as tt

P = {"transport_mat": 0.03, "transport_kabel": 0.02, "transport_obor": 0.02, "prochie": 0.17,
     "strahovanie": 0.0032, "s_nds": 0.12}


def _sheet():
    """Нархланган ЛРВ кўриниши (қийматлар — Excel сақлагандек): A №, B шифр, C номи, D бирлик, E/F миқдор,
    G нарх, H сумма, I..M турлар."""
    wb = Workbook()
    ws = wb.active
    ws["B2"] = "Toshkent shahar 5-maktabni ta'mirlash"
    ws["C4"] = "ЛОКАЛЬНАЯ РЕСУРСНАЯ ВЕДОМОСТЬ №"
    rows = [
        # A, B, C, D, E, F, H, кат
        (None, None, "ВНУТРЕННАЯ ОТДЕЛКА", None, None, None, 0, None),
        ("1", "Е1501-001", "ШТУКАТУРКА СТЕН", "100 М2", 2, None, 0, None),
        ("1.1", "1", "ЗАТРАТЫ ТРУДА РАБОЧИХ-СТРОИТЕЛЕЙ", "ЧЕЛ.-Ч", 50, 100, 1_000_000, "I"),
        ("1.2", "3", "ЗАТРАТЫ ТРУДА МАШИНИСТОВ", "ЧЕЛ.-Ч", 2, 4, 0, None),
        ("1.3", "1609", "РАСТВОРОНАСОСЫ", "МАШ.-Ч", 1, 2, 200_000, "J"),
        ("1.4", "1001", "ЦЕМЕНТ М400", "Т", 0.5, 1, 500_000, "K"),
        ("1.5", "1002", "ПЕСОК ДЛЯ СТРОИТЕЛЬНЫХ РАБОТ", "М3", 2, 4, 400_000, "K"),
        ("2", "С", "АРМАТУРА КЛАССА А-III", "Т", 3, None, 3_000_000, "K"),
        (None, None, "ОБОРУДОВАНИЕ", None, None, None, 0, None),
        ("3", "С", "КОНДИЦИОНЕР", "ШТ", 2, None, 1_000_000, "M"),
        ("4", "С", "КАБЕЛЬ ВВГ 3Х2,5", "М", 100, None, 100_000, "L"),
        ("5", "С", "УГОЛОВАЯ ПОЛКА", "ШТ", 1, None, 10_000, "K"),
        ("6", "С", "УГЛОВАЯ СТАЛЬ 75Х6", "Т", 0.2, None, 20_000, "K"),
    ]
    for i, (a, b, c, d, e, f, h, cat) in enumerate(rows, start=10):
        for col, v in zip("ABCDEFH", (a, b, c, d, e, f, h)):
            ws[f"{col}{i}"] = v
        if cat:
            ws[f"{cat}{i}"] = h
    return ws, 10, 10 + len(rows) - 1


def test_material_kind():
    k = tt.material_kind
    assert k("ЦЕМЕНТ М400") == tt.CEMENT
    assert k("Портландцемент") == tt.CEMENT
    assert k("РАСТВОР ЦЕМЕНТНЫЙ М-150") == tt.OTHER_MAT
    assert k("ПЕСОК ДЛЯ СТРОИТЕЛЬНЫХ РАБОТ") == tt.SAND
    assert k("ПЕСКИ") == tt.SAND
    assert k("КИРПИЧ ЖЖЕННЫЙ") == tt.BRICK
    assert k("ДОСКИ ОБРЕЗНЫЕ") == tt.TIMBER
    assert k("БРУСКИ ОБРЕЗНЫЕ") == tt.TIMBER
    assert k("АРМАТУРА А-III") == tt.METAL
    assert k("ТРУБЫ СТАЛЬНЫЕ ЭЛЕКТРОСВАРНЫЕ") == tt.METAL
    assert k("ТРУБЫ ПОЛИПРОПИЛЕНОВЫЕ") == tt.OTHER_MAT
    assert k("БЕНЗИН АВТОМОБИЛЬНЫЙ") == tt.FUEL
    assert k("МАСЛО МОТОРНОЕ") == tt.FUEL
    assert k("КРАСКА МАСЛЯНАЯ") == tt.OTHER_MAT
    assert k("ЭЛЕКТРОЭНЕРГИЯ") == tt.POWER
    # оғирликда — пўлат буюм металл, донада — йўқ; лист металл — бирлигидан қатъи назар
    assert k("УГЛОВАЯ СТАЛЬ 75Х6", "Т") == tt.METAL
    assert k("БОЛТЫ С ГАЙКАМИ", "кг") == tt.METAL
    assert k("БОЛТЫ АНКЕРНЫЕ", "ШТ") == tt.OTHER_MAT
    assert k("ТУНУКАПОН С ПОЛИМЕРНЫМ ПОКРЫТИЕМ", "М2") == tt.METAL


def test_items_group_resources_into_work():
    ws, start, end = _sheet()
    t = tt.build(ws, start, end, P)
    assert t.title == "Toshkent shahar 5-maktabni ta'mirlash"
    names = [(i.heading, i.num, i.name) for i in t.items]
    assert names[0] == (True, "", "ВНУТРЕННАЯ ОТДЕЛКА")
    work = t.items[1]
    assert (work.num, work.code, work.unit, work.qty) == ("1", "Е1501-001", "100 М2", 2)
    # меҳнат + машина + (цемент + қум) транспорт билан
    assert abs(work.total - (1_000_000 + 200_000 + 900_000 * 1.03)) < 1e-6
    assert [i.num for i in t.items if not i.heading] == ["1", "2", "3", "4", "5", "6"]
    assert t.items[-3].total == 100_000 * 1.02  # кабель
    assert t.warnings == []


def test_components_and_totals_match():
    ws, start, end = _sheet()
    t = tt.build(ws, start, end, P)
    c = t.components
    assert c[tt.LABOR] == {"sum": 1_000_000, "qty": 100, "unit": "ЧЕЛ.-Ч"}  # машинист соатлари қўшилмайди
    assert c[tt.CEMENT]["qty"] == 1 and c[tt.CEMENT]["unit"] == "Т"
    assert c[tt.SAND]["qty"] == 4
    assert abs(c[tt.METAL]["sum"] - 3_020_000 * 1.03) < 1e-6
    assert c[tt.METAL]["qty"] == 3.2
    assert abs(c[tt.OTHER_MAT]["sum"] - (10_000 * 1.03 + 100_000 * 1.02)) < 1e-6
    assert c[tt.EQUIPMENT]["sum"] == 1_000_000 * 1.02
    assert c[tt.EQUIPMENT]["qty"] is None
    tot = tt.totals_of(t)
    pr = sum(i.total for i in t.items)
    assert abs(tot["pryamye"] - pr) < 1e-6
    assert abs(tot["pryamye"] - sum(v["sum"] for v in c.values())) < 1e-6
    assert abs(tot["prochie"] - (pr - 1_020_000) * 0.17) < 1e-6
    assert abs(tot["s_nds"] - tot["bez_nds"] * 1.12) < 1e-6


def test_expect_pryamye_warns_on_mismatch():
    ws, start, end = _sheet()
    t = tt.build(ws, start, end, P, expect_pryamye=1.0)
    assert any("Всего прямых затрат" in w for w in t.warnings)


def test_no_numbering_uses_work_rows():
    """«1.1» рақамлаш йўқ — тизим топган иш сарлавҳасидан кейинги қаторлар ўша ишники."""
    ws, start, end = _sheet()
    for r in range(start, end + 1):
        ws[f"A{r}"] = None
    t = tt.build(ws, start, end, P, work_rows=[11])
    assert t.items[1].name == "ШТУКАТУРКА СТЕН"
    assert t.items[1].total > 2_000_000  # ресурслари қўшилди
    # ҳеч нарса йўқ — ҳар қатор ўзи
    t2 = tt.build(ws, start, end, P)
    assert len([i for i in t2.items if not i.heading]) == 11


def test_workbooks():
    ws, start, end = _sheet()
    t = tt.build(ws, start, end, P)
    files = dict(tt.workbooks_bytes(t))
    assert set(files) == {"Ведомость объемов работ.xlsx", "Ведомость компонентов.xlsx", "Сводная таблица.xlsx"}
    vor = load_workbook(BytesIO(files["Ведомость объемов работ.xlsx"])).active
    assert vor["G1"].value == "Форма N 5"
    assert vor["A2"].value == t.title
    assert vor["C7"].value == "ВНУТРЕННАЯ ОТДЕЛКА"
    assert vor["A8"].value == "1" and vor["E8"].value == 2 and vor["G8"].value == "=E8*F8"
    assert abs(vor["F8"].value * 2 - t.items[1].total) < 1e-6
    texts = [vor.cell(r, 3).value for r in range(1, vor.max_row + 1)]
    assert "ИТОГО ПРЯМЫЕ ЗАТРАТЫ" in texts and "НДС - 12%" in texts
    comp = load_workbook(BytesIO(files["Ведомость компонентов.xlsx"])).active
    assert comp["B6"].value == "Трудовые затраты" and comp["D6"].value == 100 and comp["E6"].value == "=F6/D6"
    assert comp["B18"].value == "ИТОГО ПРЯМЫЕ ЗАТРАТЫ" and comp["F18"].value == "=SUM(F6:F17)"
    sv = load_workbook(BytesIO(files["Сводная таблица.xlsx"])).active
    assert sv["C1"].value == "Форма 4"
    assert sv["B14"].value == "ПРОЧИЕ ЗАТРАТЫ И РАСХОДЫ ПОДРЯДЧИКА - 17%"
    assert sv["C13"].value == "=SUM(C9:C12)" and sv["C14"].value == "=(C13-C9)*0.17"
    assert sv["C19"].value == "=C17+C18"


def test_text_quantities_are_read():
    ws, start, end = _sheet()
    ws["E11"] = "2,0"
    t = tt.build(ws, start, end, P)
    assert t.items[1].qty == 2.0


def test_combine_blocks_and_sums():
    ws, start, end = _sheet()
    a = tt.build(ws, start, end, P)
    b = tt.build(ws, start, end, P)
    t = tt.combine([("Блок А", a), ("Блок Б", b)], "Объект")
    assert t.title == "Объект"
    assert [i.name for i in t.items if i.block] == ["Блок А", "Блок Б"]
    assert t.fixed is None  # фоизлар бир хил — сводка формула билан
    assert abs(tt.totals_of(t)["s_nds"] - 2 * tt.totals_of(a)["s_nds"]) < 1e-3
    assert t.components[tt.CEMENT]["qty"] == 2 and t.components[tt.LABOR]["qty"] == 200
    vor = load_workbook(BytesIO(dict(tt.workbooks_bytes(t))["Ведомость объемов работ.xlsx"])).active
    texts = {vor.cell(r, 3).value: r for r in range(1, vor.max_row + 1)}
    assert "Итого: Блок А" in texts and "Итого: Блок Б" in texts
    r = texts["ИТОГО"]
    assert vor[f"G{r}"].value == f"=G{texts['Итого: Блок А']}+G{texts['Итого: Блок Б']}"
    assert vor["A7"].value == "Блок А" and vor["A7"].fill.fgColor.rgb == "FFFFFF00"


def test_combine_mixed_percents_sums_each_smeta():
    ws, start, end = _sheet()
    a = tt.build(ws, start, end, P)
    b = tt.build(ws, start, end, {**P, "prochie": 0.19})
    t = tt.combine([("А", a), ("Б", b)], "Объект")
    assert t.fixed is not None
    tot = tt.totals_of(t)
    assert abs(tot["prochie"] - (tt.totals_of(a)["prochie"] + tt.totals_of(b)["prochie"])) < 1e-6
    sv = load_workbook(BytesIO(dict(tt.workbooks_bytes(t))["Сводная таблица.xlsx"])).active
    assert sv["B14"].value == "ПРОЧИЕ ЗАТРАТЫ И РАСХОДЫ ПОДРЯДЧИКА"  # фоиз ёзилмайди — ҳар хил
    assert abs(sv["C14"].value - tot["prochie"]) < 1e-6


def test_formula_results_are_stored():
    """Excel'да очилмаса ҳам (кўрувчи, телеграм, data_only) суммалар бўш эмас — формула натижаси ёзилган."""
    ws, start, end = _sheet()
    t = tt.build(ws, start, end, P)
    files = dict(tt.workbooks_bytes(t))
    vor = load_workbook(BytesIO(files["Ведомость объемов работ.xlsx"]), data_only=True).active
    assert abs(vor["G8"].value - t.items[1].total) < 1e-6
    empty = [r for r in range(7, vor.max_row + 1) if vor.cell(r, 4).value and vor.cell(r, 7).value is None]
    assert not empty
    comp = load_workbook(BytesIO(files["Ведомость компонентов.xlsx"]), data_only=True).active
    assert abs(comp["F18"].value - tt.totals_of(t)["pryamye"]) < 1e-3
    sv = load_workbook(BytesIO(files["Сводная таблица.xlsx"]), data_only=True).active
    assert abs(sv["C19"].value - tt.totals_of(t)["s_nds"]) < 1e-3


def test_repeated_header_and_machinist_rows_are_skipped():
    ws, start, end = _sheet()
    extra = [("1", "2", "3", "4"), (None, None, "Наименование работ", "Ед. изм."),
             ("7", "3", "ЗАТРАТЫ ТРУДА МАШИНИСТОВ", "ЧЕЛ.-Ч")]
    for i, vals in enumerate(extra, start=end + 1):
        for col, v in zip("ABCD", vals):
            ws[f"{col}{i}"] = v
    ws[f"E{end + 3}"] = 2
    names = [i.name for i in tt.build(ws, start, end + 3, P, skip_rows=[end + 3]).items]
    assert "3" not in names and "Наименование работ" not in names
    assert "ЗАТРАТЫ ТРУДА МАШИНИСТОВ" not in names
    assert "ЗАТРАТЫ ТРУДА МАШИНИСТОВ" in [i.name for i in tt.build(ws, start, end + 3, P).items]
