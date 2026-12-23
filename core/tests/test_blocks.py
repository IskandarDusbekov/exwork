"""Бир варақда бир неча объект: ҳар қисмнинг ресурс нархи RES'даги ўз рўйхатидан (core.blocks)."""
from openpyxl import Workbook

from core.pipeline import AMBIGUOUS, CHECK_TEXT, EXACT, Options, run

CAR = "АВТОМОБИЛИ БОРТОВЫЕ ГРУЗОПОДЪЕМНОСТЬЮ ДО 5 Т"


def _local(path, blocks):
    """``blocks`` — [(қисм номи ёки None (сарлавҳасиз), [миқдор, …]), …]; қаторлар рақами қайтади."""
    wb = Workbook()
    ws = wb.active
    ws.title, r, rows = "еден", 1, []
    for title, qtys in blocks:
        if title is not None:
            ws.cell(r, 1, "Основание:")
            ws.cell(r, 3, title)
            for c, v in enumerate(["N п.п.", "Шифр", "Наименование работ и затрат", "Единица измерения", "Количество"], 1):
                ws.cell(r + 1, c, v)
            for c in range(1, 7):
                ws.cell(r + 2, c, c)
            r += 3
        for i, q in enumerate(qtys, 1):
            for c, v in enumerate([i, "2509", CAR, "МАШ.-Ч", q], 1):
                ws.cell(r, c, v)
            rows.append(r)
            r += 1
        r += 1
    wb.save(path)
    return rows


def _res(path, blocks):
    """``blocks`` — [(қисм номи, миқдор, нарх, сарлавҳа борми), …]."""
    wb = Workbook()
    ws = wb.active
    ws.title, r = "_РС", 1
    for title, qty, price, header in blocks:
        ws.cell(r, 1, title)
        r += 1
        if header:
            for c, v in enumerate(["N п.п.", "Шифр", "Наименование работ и затрат", "Единица измерения", "Количество",
                                   "Сметная стоимость на ед.изм.", "Сметная стоимость общая"], 1):
                ws.cell(r, c, v)
            for c in range(1, 8):
                ws.cell(r + 1, c, c)
            r += 2
        ws.cell(r, 3, "СТРОИТЕЛЬНЫЕ МАШИНЫ И МЕХАНИЗМЫ")
        for c, v in enumerate([1, "2509", CAR, "МАШ.-Ч", qty, price, qty * price], 1):
            ws.cell(r + 1, c, v)
        r += 3
    wb.save(path)


def _price(tmp_path, local, res):
    rows = _local(tmp_path / "l.xlsx", local)
    _res(tmp_path / "r.xlsx", res)
    result = run(tmp_path / "l.xlsx", tmp_path / "r.xlsx", Options(mode="smart", output_path=tmp_path / "o.xlsx"))
    by = {x["row"]: x for x in result.rows}
    return [by[r] for r in rows]


# миқдори бир хил (3 ва 3): миқдор бўйича тақсимлаб бўлмайди — фақат қисм номи ажратади
RES = [("АС БЛОК №1", 3, 107615, True), ("ВЫГРЕБНОЙ ЯМА", 3, 54548, True)]


def test_price_comes_from_same_named_block(tmp_path):
    rows = _price(tmp_path, [("АС БЛОК №1", [1, 2]), ("ВЫГРЕБНОЙ ЯМА", [2, 1])], RES)
    assert [x["g"] for x in rows] == [107615, 107615, 54548, 54548]
    assert {x["status"] for x in rows} == {EXACT}
    assert "«АС БЛОК №1» қисмининг ўз рўйхатидан" in rows[0]["note"]


def test_block_order_does_not_matter(tmp_path):
    rows = _price(tmp_path, [("ВЫГРЕБНОЙ ЯМА", [2, 1]), ("АС БЛОК №1", [1, 2])], RES)
    assert [x["g"] for x in rows] == [54548, 54548, 107615, 107615]


def test_other_name_is_not_guessed(tmp_path):
    rows = _price(tmp_path, [("АС БЛОК №1", [1, 2]), ("ЯМА 30 М3", [2, 2])], RES)
    assert [x["g"] for x in rows] == [107615, 107615, CHECK_TEXT, CHECK_TEXT]
    assert rows[2]["status"] == AMBIGUOUS


def test_block_without_header_in_local_is_not_guessed(tmp_path):
    """Локалда иккинчи қисмнинг сарлавҳаси тушиб қолган: миқдори тўғри келмайди — нарх ёзилмайди."""
    res = [("АС", 5, 107615, True), ("НЭС", 3, 107615, True), ("ЯМА", 3, 54548, True)]
    rows = _price(tmp_path, [("АС", [2.5, 2.5]), ("НЭС", [1, 2]), (None, [0.5, 2.6])], res)
    assert [x["g"] for x in rows] == [107615, 107615] + [CHECK_TEXT] * 4


def test_res_block_without_header_is_separate(tmp_path):
    """RES'да «ЯМА» жадвал сарлавҳасисиз, лекин ўз номи ва ресурс бўлими бор — НЭС нархига аралашмайди."""
    res = [("АС", 3, 107615, True), ("НЭС", 3, 107615, True), ("ЯМА", 3, 54548, False)]
    rows = _price(tmp_path, [("АС", [1, 2]), ("НЭС", [1, 2]), ("ЯМА", [2, 1])], res)
    assert [x["g"] for x in rows] == [107615] * 4 + [54548] * 2


def test_repeated_block_name_is_not_used(tmp_path):
    res = [("АС", 3, 107615, True), ("АС", 3, 54548, True)]
    rows = _price(tmp_path, [("АС", [1, 2]), ("АС", [2, 1.5])], res)
    assert [x["g"] for x in rows] == [CHECK_TEXT] * 4


def test_rest_is_split_without_the_resolved_block(tmp_path):
    """АС аниқланди (107 615) — қолган икки қисм фақат қолган вариантлар орасида миқдори бўйича тақсимланади."""
    res = [("АС", 3, 107615, True), ("НЭС", 3, 107615, True), ("ЯМА", 7, 54548, True)]
    rows = _price(tmp_path, [("АС", [1, 2]), ("БОШҚА НОМ", [3]), ("ЯНА БОШҚА", [7])], res)
    assert [x["g"] for x in rows] == [107615, 107615, 107615, 54548]


def test_title_row_without_repeated_header(tmp_path):
    """Локалда жадвал сарлавҳаси такрорланмаган, қисм номи ёлғиз қаторда («на ВЫГРЕБНОЙ ЯМА»)."""
    from openpyxl import load_workbook
    rows = _local(tmp_path / "l.xlsx", [("АС БЛОК №1", [1, 2]), (None, [2, 1])])
    wb = load_workbook(tmp_path / "l.xlsx")
    wb.active.cell(rows[2] - 1, 3, "на ВЫГРЕБНОЙ ЯМА")
    wb.save(tmp_path / "l.xlsx")
    _res(tmp_path / "r.xlsx", RES)
    result = run(tmp_path / "l.xlsx", tmp_path / "r.xlsx", Options(mode="smart", output_path=tmp_path / "o.xlsx"))
    by = {x["row"]: x["g"] for x in result.rows}
    assert [by[r] for r in rows] == [107615, 107615, 54548, 54548]


def test_single_price_left_needs_equal_quantity(tmp_path):
    """АС аниқлангач битта нарх қолади: миқдори тенг бўлсагина ёзилади."""
    res = [("АС", 3, 107615, True), ("ЯМА", 7, 54548, True)]
    ok = _price(tmp_path, [("АС", [1, 2]), ("БОШҚА", [3, 4])], res)
    assert [x["g"] for x in ok] == [107615, 107615, 54548, 54548]
    bad = _price(tmp_path, [("АС", [1, 2]), ("БОШҚА", [3, 5])], res)
    assert [x["g"] for x in bad] == [107615, 107615, CHECK_TEXT, CHECK_TEXT]
