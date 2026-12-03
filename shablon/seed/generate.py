# i18n: ok-file — ҳужжат матнлари (расмий ўзбек ва рус)
"""ШНҚ 3.01.01-22 иловалари асосида шаблон файллари: docx (далолатномалар) ва xlsx (журналлар), uz-кирилл (расмий
матн) + рус (норасмий таржима). Чиқиш: <repo>/shablon/seed/files/.

Фақат файлларни қайта ясаш учун (сайт ишлашига керак эмас):
    pip install --target <вақтинчалик папка>/pylib python-docx
    PYTHONPATH=<вақтинчалик папка>/pylib python shablon/seed/generate.py .
кейин ``manage.py shablon_seed --update``. Манифест (номи, тавсифи) — ``manifest.json`` да, қўлда."""
import json
import sys
from pathlib import Path

from docx import Document  # noqa: E402
from docx.enum.table import WD_TABLE_ALIGNMENT  # noqa: E402,F401
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Cm, Pt  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

REPO = Path(sys.argv[1])
OUT = REPO / "shablon" / "seed" / "files"
OUT.mkdir(parents=True, exist_ok=True)

LEX = "https://lex.uz/uz/docs/6299940"
SHNQ_UZ = "ШНҚ 3.01.01-22 «Қурилишда ишлаб чиқаришни ташкил қилиш» шаҳарсозлик нормалари ва қоидаларига"
SHNQ_RU = "к ШНК 3.01.01-22 «Организация строительного производства»"
RU_NOTE = "Норасмий таржима. Расмий матн — ўзбек тилида (lex.uz)."
RU_NOTE_RU = "Неофициальный перевод. Официальный текст — на узбекском языке (lex.uz)."

RIGHT = Cm(17.0)  # A4 ички кенглиги: 21 − 2.5 − 1.5


# ============================================================================ Word
def new_doc():
    d = Document()
    s = d.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.left_margin, s.right_margin, s.top_margin, s.bottom_margin = Cm(2.5), Cm(1.5), Cm(1.2), Cm(1.2)
    st = d.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(11)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    st.paragraph_format.space_after = Pt(0)
    st.paragraph_format.space_before = Pt(0)
    st.paragraph_format.line_spacing = 1.0
    return d


def para(d, text="", *, bold=False, italic=False, size=None, align=None, before=0, after=0, leader_to=None):
    p = d.add_paragraph()
    pf = p.paragraph_format
    pf.space_before, pf.space_after = Pt(before), Pt(after)
    if align:
        p.alignment = align
    if leader_to is not None:
        pf.tab_stops.add_tab_stop(leader_to, WD_TAB_ALIGNMENT.LEFT if leader_to != RIGHT else WD_TAB_ALIGNMENT.RIGHT,
                                  WD_TAB_LEADER.LINES)
    if text:
        r = p.add_run(text)
        r.bold, r.italic = bold, italic
        if size:
            r.font.size = Pt(size)
    return p


def field(d, label, hint=None, *, tail="", before=4, stop=RIGHT):
    """«Ёрлиқ ______» — чизиқ ўнг четгача (таб етакчиси: тўлдирилганда чизиқ ўзи қисқаради)."""
    text = f"{label} \t{tail}" if label else f"\t{tail}"
    p = para(d, text, before=before, leader_to=stop)
    if hint:
        para(d, hint, italic=True, size=9, align=WD_ALIGN_PARAGRAPH.CENTER)
    return p


def blank(d, n=1, hint=None, before=4):
    for i in range(n):
        para(d, "\t", before=before, leader_to=RIGHT)
    if hint:
        para(d, hint, italic=True, size=9, align=WD_ALIGN_PARAGRAPH.CENTER)


def ref(d, lines):
    """Норматив ҳавола — юқори колонтитулда (чоп этилади; сайт кўринишида сарлавҳа ҳужжат номи бўлади)."""
    hdr = d.sections[0].header
    d.sections[0].header_distance = Cm(0.6)
    first = True
    for i, ln in enumerate(lines):
        p = hdr.paragraphs[0] if first else hdr.add_paragraph()
        first = False
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        r = p.add_run(ln)
        r.italic, r.bold, r.font.size = True, i == len(lines) - 1, Pt(9)


def sign(d, role, hint):
    p = para(d, f"{role} \t", before=8, leader_to=Cm(14.5))
    h = para(d, hint, italic=True, size=8)
    h.paragraph_format.left_indent = Cm(11.5)
    return p


ACT_UZ = {
    "crew": "Ишчи гуруҳ таркиби:",
    "fio": "(Ф.И.О., лавозими)",
    "roles": ["Қурилиш-монтаж ташкилотининг вакили", "Буюртмачининг вакили", "Лойиҳа ташкилотининг вакили"],
    "org": "(қурилиш-монтаж ташкилотининг номи)",
    "made": "томонидан бажарилган қуйидаги: ______________________ ишлар бўйича кўрик ўтказди ва қуйидагилар тўғрисида "
            "ушбу далолатномани тузди:",
    "p1": "1. Аниқлик киритишга қуйидаги ишлар тақдим этилган", "p1h": "(ёпиқ ишларнинг номи)",
    "p2": "2. Ишлар қуйидаги лойиҳа бўйича бажарилган", "p2h": "(лойиҳалаш ташкилотининг номи, чизмалар рақами ва санаси)",
    "p3": "3. Ишларни бажаришда қўлланилди",
    "p3h": "(сертификатлар ёки сифатни тасдиқловчи бошқа ҳужжатлар илова қилинган ҳолда материаллар, конструкциялар, "
           "буюмларнинг номлари)",
    "p4": "4. Ишларни бажаришда лойиҳа ҳужжатидан четга чиқишга йўл қўйилмаган (ёки йўл қўйилган)",
    "p4h": "(чизмаларнинг рақами ва санаси)",
    "p5a": "5. Ишларнинг бошланиш санаси", "p5b": "Ишларнинг тугаш санаси",
    "concl": "Хулоса",
    "allow": "Юқорида таъкидланганларга асосан қуйидаги ишларни бажариш мумкин:",
    "allowh": "(ишлар ва конструкцияларнинг номлари)",
    "sroles": ["Қурилиш-монтаж ташкилоти вакили", "Буюртмачининг вакили", "Лойиҳа ташкилотининг вакили"],
    "sig": "(имзо)",
    "date": "«_____» _______________ 20___ й.",
}
ACT_RU = {
    "crew": "Рабочая группа в составе:",
    "fio": "(Ф.И.О., должность)",
    "roles": ["Представитель строительно-монтажной организации", "Представитель заказчика",
              "Представитель проектной организации"],
    "org": "(наименование строительно-монтажной организации)",
    "made": "произвела осмотр работ: ______________________, выполненных указанной организацией, и составила "
            "настоящий акт о нижеследующем:",
    "p1": "1. К освидетельствованию предъявлены следующие работы", "p1h": "(наименование скрытых работ)",
    "p2": "2. Работы выполнены по проекту", "p2h": "(наименование проектной организации, номера чертежей и дата)",
    "p3": "3. При выполнении работ применены",
    "p3h": "(наименование материалов, конструкций, изделий со ссылкой на сертификаты или другие документы, "
           "подтверждающие качество)",
    "p4": "4. При выполнении работ отклонения от проектной документации не допущены (или допущены)",
    "p4h": "(номера чертежей и дата)",
    "p5a": "5. Дата начала работ", "p5b": "Дата окончания работ",
    "concl": "Заключение",
    "allow": "На основании изложенного разрешается производство следующих работ:",
    "allowh": "(наименование работ и конструкций)",
    "sroles": ["Представитель строительно-монтажной организации", "Представитель заказчика",
               "Представитель проектной организации"],
    "sig": "(подпись)",
    "date": "«_____» _______________ 20___ г.",
}


def act_doc(path, t, *, refs, title, obj_hint, what_prefix, what_hint, date_hint=None, note=None, obj_tail=""):
    d = new_doc()
    ref(d, refs)
    para(d, title, bold=True, size=14 if len(title) < 45 else 12, align=WD_ALIGN_PARAGRAPH.CENTER, before=8, after=4)
    if obj_tail:
        field(d, "", obj_hint, tail=obj_tail, before=4, stop=Cm(16.2))
    else:
        blank(d, 1, obj_hint, before=4)
    field(d, what_prefix, what_hint, before=4)
    para(d, t["date"], align=WD_ALIGN_PARAGRAPH.RIGHT, before=5)
    if date_hint:
        para(d, date_hint, italic=True, size=9, align=WD_ALIGN_PARAGRAPH.RIGHT)
    para(d, t["crew"], bold=True, before=4)
    for role in t["roles"]:
        field(d, role, None, before=4)
        blank(d, 1, t["fio"], before=1)
    blank(d, 1, t["org"], before=5)
    para(d, t["made"], before=4)
    field(d, t["p1"], None, before=5)
    blank(d, 1, t["p1h"], before=1)
    field(d, t["p2"], None, before=4)
    blank(d, 1, t["p2h"], before=1)
    field(d, t["p3"], None, before=4)
    blank(d, 1, t["p3h"], before=1)
    para(d, t["p4"], before=4)
    blank(d, 1, t["p4h"], before=1)
    field(d, t["p5a"], None, before=4, stop=Cm(11))
    field(d, t["p5b"], None, before=4, stop=Cm(11))
    para(d, t["concl"], bold=True, before=4)
    blank(d, 4 if len(title) < 45 else 3, None, before=3)
    para(d, t["allow"], before=5)
    blank(d, 2, t["allowh"], before=4)
    for role in t["sroles"]:
        sign(d, role, t["sig"])
    if note:
        para(d, note, italic=True, size=8, before=10)
    d.core_properties.title = title
    d.core_properties.subject = refs[0]
    d.save(path)


# ============================================================================ Excel
THIN = Side(style="thin", color="7F7F7F")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="DDEBF7")
WRAP_C = Alignment(horizontal="center", vertical="center", wrap_text=True)
WRAP_L = Alignment(horizontal="left", vertical="top", wrap_text=True)


def sheet_table(ws, *, ref_lines, title, cols, rows=60, note=None):
    """Сарлавҳа + устун номлари + рақамлар қатори + бўш чегараланган қаторлар (чоп этишга тайёр)."""
    n = len(cols)
    last = get_column_letter(n)
    r = 1
    ws.merge_cells(f"A{r}:{last}{r}")
    c = ws[f"A{r}"]
    c.value, c.font, c.alignment = title, Font(bold=True, size=13), Alignment(horizontal="center", wrap_text=True)
    ws.row_dimensions[r].height = 36 if len(title) > 70 else 22
    r += 1
    for ln in ref_lines:
        ws.merge_cells(f"A{r}:{last}{r}")
        c = ws[f"A{r}"]
        c.value, c.font, c.alignment = ln, Font(italic=True, size=9), Alignment(horizontal="center")
        r += 1
    ws.oddHeader.right.text = " · ".join(ref_lines)
    ws.oddHeader.right.size = 7
    r += 1
    head = r
    for i, (name, width) in enumerate(cols, 1):
        c = ws.cell(r, i, name)
        c.font, c.alignment, c.border, c.fill = Font(bold=True, size=10), WRAP_C, BOX, HEAD_FILL
        ws.column_dimensions[get_column_letter(i)].width = width
    import math
    lines = max(math.ceil(len(nm) / max(w * 0.85 - 1, 4)) for nm, w in cols)
    ws.row_dimensions[r].height = max(30, 13.5 * lines + 6)
    r += 1
    for i in range(1, n + 1):  # устун рақамлари
        c = ws.cell(r, i, i)
        c.font, c.alignment, c.border = Font(size=8, italic=True), WRAP_C, BOX
    r += 1
    for _ in range(rows):
        for i in range(1, n + 1):
            c = ws.cell(r, i)
            c.border, c.alignment = BOX, WRAP_L
        ws.row_dimensions[r].height = 30
        r += 1
    if note:
        ws.cell(r + 1, 1, note).font = Font(italic=True, size=8)
    ws.freeze_panes = ws.cell(head + 2, 1)
    ws.print_title_rows = f"{head}:{head + 1}"
    ws.page_setup.orientation = "landscape" if n > 4 else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True


def sheet_title(ws, *, ref_lines, title, fields, note=None):
    """Титул варағи: «ёрлиқ | қиймат» (қиймат катагининг ости чизиқли)."""
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 58, 70
    r = 1
    ws.merge_cells(f"A{r}:B{r}")
    c = ws[f"A{r}"]
    c.value, c.font, c.alignment = title, Font(bold=True, size=14), Alignment(horizontal="center")
    ws.row_dimensions[r].height = 24
    r += 1
    for ln in ref_lines:
        ws.merge_cells(f"A{r}:B{r}")
        c = ws[f"A{r}"]
        c.value, c.font, c.alignment = ln, Font(italic=True, size=9), Alignment(horizontal="center")
        r += 1
    r += 1
    under = Border(bottom=THIN)
    for label in fields:
        a = ws.cell(r, 1, label)
        a.alignment, a.font = WRAP_L, Font(size=11)
        b = ws.cell(r, 2)
        b.border, b.alignment = under, WRAP_L
        ws.row_dimensions[r].height = 15 * -(-len(label) // 52) + 5
        r += 1
    if note:
        ws.cell(r + 1, 1, note).font = Font(italic=True, size=8)
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def save_wb(wb, path, title):
    wb.properties.title = title
    wb.save(path)


# ----------------------------------------------------------------------------- журналлар матни
J1 = {
    "uz": {
        "title": "Ишларнинг умумий журнали № ____",
        "ref": [SHNQ_UZ, "1-илова"],
        "fields": [
            "Қурилиш пудрат ташкилоти",
            "Объект қурилиши бўйича (корхона, бино, иншоот)",
            "Объект манзили",
            "Объект қурилиши ва ишларнинг умумий журналини юритиш учун масъул шахс (лавозими, Ф.И.О. ва имзоси)",
            "Бош лойиҳа ташкилоти: лойиҳа бош муҳандисининг Ф.И.О. ва имзоси",
            "Буюртмачи (ташкилот): техник назорат раҳбари (раиси)нинг лавозими, Ф.И.О. ва имзоси",
            "Ишнинг бошланиши: шартнома бўйича",
            "Ишнинг бошланиши: амалда",
            "Ишларнинг тугаши (эксплуатацияга топшириш): шартнома бўйича",
            "Ишларнинг тугаши (эксплуатацияга топшириш): амалда",
            "Мазкур журналда ____ та бет рақамланган ва ип ўтказилиб боғланган",
            "Журнални тутишга берган қурилиш ташкилоти раҳбарининг лавозими, Ф.И.О. ва имзоси",
            "Берилган вақти",
            "Қурилаётган объектнинг асосий кўрсаткичлари (қуввати, иш унумдорлиги, фойдали майдони, сиғими ва ҳ.з.) "
            "ва шартномавий нархи",
            "Инстанцияни тасдиқловчи: лойиҳа-смета ҳужжатини экспертизадан ўтказиш ва лойиҳа (ишчи лойиҳа)ни тасдиқлаш",
            "Субпудратчи ташкилотлар ва улар томонидан бажариладиган ишлар",
            "Лойиҳа ҳужжатини ишлаб чиққан ташкилот",
            "Титул варағидаги ёзувларга киритилган ўзгартиришларни белгилаш",
        ],
        "sheets": [
            ("1-жадвал", "1-жадвал. Объект қурилишидаги муҳандис-техник ходимлар рўйхати",
             [("Ф.И.О.", 40), ("Объект қурилиши ишларининг бошланиш санаси", 24),
              ("Ишларни бажаришга рухсат олинганлиги белгиси", 28), ("Объект қурилиши ишларининг тугаш санаси", 24)]),
            ("2-жадвал", "2-жадвал. Юк кўтарувчи конструкцияларни оралиқ даврда қабул қилиш далолатномалари ва ёпиқ "
                         "ишларни кўздан кечириш",
             [("Т/р", 7), ("Далолатномаларнинг номланиши (ўрнатилган жойини кўрсатган ҳолда)", 70), ("Имзо ва сана", 24)]),
            ("3-жадвал", "3-жадвал. Назорат натижаларининг ёзма ифодаси ва қурилиш-монтаж ишлари сифатини баҳолаш",
             [("Сана", 13), ("Конструктив қисмлар ва элементларнинг номланиши, уларнинг жойлашишини чизмалар рақамларини "
                             "ҳавола қилган ҳолда кўрсатиш", 55), ("Сифатни баҳолаш натижалари", 30),
              ("Ишлар сифати баҳоланган сана ва имзо", 22)]),
            ("4-жадвал", "4-жадвал. Ишларнинг бажарилиши тўғрисида маълумотлар",
             [("Сана", 14), ("Ишларнинг қисқача баёни ва уларни бажариш шарт-шароитлари", 95)]),
        ],
        "titul": "Титул варағи",
    },
    "ru": {
        "title": "Общий журнал работ № ____",
        "ref": [f"Приложение 1 {SHNQ_RU}", RU_NOTE_RU],
        "fields": [
            "Строительная подрядная организация",
            "По строительству объекта (предприятие, здание, сооружение)",
            "Адрес объекта",
            "Лицо, ответственное за строительство объекта и ведение общего журнала работ (должность, Ф.И.О. и подпись)",
            "Генеральная проектная организация: Ф.И.О. и подпись главного инженера проекта",
            "Заказчик (организация): должность, Ф.И.О. и подпись руководителя (председателя) технического надзора",
            "Начало работ: по договору",
            "Начало работ: фактически",
            "Окончание работ (сдача в эксплуатацию): по договору",
            "Окончание работ (сдача в эксплуатацию): фактически",
            "В настоящем журнале ____ страниц пронумерованы и прошнурованы",
            "Должность, Ф.И.О. и подпись руководителя строительной организации, выдавшего журнал",
            "Дата выдачи",
            "Основные показатели строящегося объекта (мощность, производительность, полезная площадь, вместимость и т.п.) "
            "и договорная стоимость",
            "Утверждающая инстанция: экспертиза проектно-сметной документации и утверждение проекта (рабочего проекта)",
            "Субподрядные организации и выполняемые ими работы",
            "Организация, разработавшая проектную документацию",
            "Отметки о внесённых изменениях в записи на титульном листе",
        ],
        "sheets": [
            ("Таблица 1", "Таблица 1. Список инженерно-технического персонала, занятого на строительстве объекта",
             [("Ф.И.О.", 40), ("Дата начала работ на строительстве объекта", 24),
              ("Отметка о допуске к производству работ", 28), ("Дата окончания работ на строительстве объекта", 24)]),
            ("Таблица 2", "Таблица 2. Акты промежуточной приёмки несущих конструкций и освидетельствования "
                          "скрытых работ",
             [("№ п/п", 7), ("Наименование актов (с указанием места расположения)", 70), ("Подпись и дата", 24)]),
            ("Таблица 3", "Таблица 3. Письменное изложение результатов контроля и оценка качества "
                          "строительно-монтажных работ",
             [("Дата", 13), ("Наименование конструктивных частей и элементов, их расположение со ссылкой на номера "
                             "чертежей", 55), ("Результаты оценки качества", 30),
              ("Дата оценки качества работ и подпись", 22)]),
            ("Таблица 4", "Таблица 4. Сведения о производстве работ",
             [("Дата", 14), ("Краткое описание работ и условия их производства", 95)]),
        ],
        "titul": "Титульный лист",
    },
}

J_BETON = {
    "key": "beton",
    "uz": ("Бетон ишлари журнали", [SHNQ_UZ, "11-илова"],
           [("Ишни бажариш санаси", 12),
            ("Иншоот ва конструктив элементнинг бетонланаётган қисмининг номи (координата ўқлари ва баландлик белгилари "
             "кўрсатилади)", 40),
            ("Олиб келинган бетон қоришмасининг синфи (маркаси)", 15), ("Лойиҳада белгиланган бетон синфи (маркаси)", 15),
            ("Бетон қоришмасининг қуйиш пайтидаги ҳарорати, °С", 14), ("Жойига қуйилган бетон ҳажми (бир сменада), м³", 14),
            ("Ташқи ҳаво ҳарорати, °С", 12), ("Назорат намуналарининг тамғаси (маркировкаси)", 16),
            ("Лаборатория синовлари натижалари", 22)]),
    "ru": ("Журнал бетонных работ", [f"Приложение 11 {SHNQ_RU}", RU_NOTE_RU],
           [("Дата выполнения работ", 12),
            ("Наименование бетонируемой части сооружения и конструктивного элемента (с указанием координационных осей и "
             "отметок)", 40),
            ("Класс (марка) доставленной бетонной смеси", 15), ("Класс (марка) бетона по проекту", 15),
            ("Температура бетонной смеси при укладке, °С", 14), ("Объём уложенного бетона (за смену), м³", 14),
            ("Температура наружного воздуха, °С", 12), ("Маркировка контрольных образцов", 16),
            ("Результаты лабораторных испытаний", 22)]),
}
J_KIRISH = {
    "key": "kirish",
    "uz": ("Бетон ва пўлат прокати маҳсулотлари (конструкциялари) ҳамда тўлдирувчи элементларнинг кириш назорати журнали",
           [SHNQ_UZ, "11-илова"],
           [("Маҳсулот қабул қилинган сана", 12), ("Маҳсулотнинг номи, тури ва маркаси", 30),
            ("Маҳсулот сифатини тасдиқловчи ҳужжатларнинг рақами ҳамда электрон нусхаси", 22),
            ("Ишлаб чиқарувчи ёки етказиб берувчи ташкилотнинг номи ва СТИРи", 24),
            ("Товар-кузатув ҳужжатининг (шартнома, ҳисобварақ-фактура, юк хати ва бошқалар) рақами ҳамда электрон нусхаси",
             24),
            ("Маҳсулот миқдори ва фотосурати", 16),
            ("Лойиҳа ҳужжатлари ҳамда норматив ҳужжатлар талабларига номувофиқ маҳсулот миқдори", 18),
            ("Бартараф этиш мумкин бўлган нуқсонларни бартараф этиш бўйича амалга оширилган ишлар", 22),
            ("Номувофиқ маҳсулот бўйича кўрилган чоралар", 20)]),
    "ru": ("Журнал входного контроля бетонной и стальной прокатной продукции (конструкций) и комплектующих элементов",
           [f"Приложение 11 {SHNQ_RU}", RU_NOTE_RU],
           [("Дата приёмки продукции", 12), ("Наименование, вид и марка продукции", 30),
            ("Номер и электронная копия документов, подтверждающих качество продукции", 22),
            ("Наименование и ИНН изготовителя или поставщика", 24),
            ("Номер и электронная копия товаросопроводительного документа (договор, счёт-фактура, накладная и др.)", 24),
            ("Количество продукции и фотография", 16),
            ("Количество продукции, не соответствующей требованиям проектной и нормативной документации", 18),
            ("Работы по устранению устранимых дефектов", 22),
            ("Принятые меры по несоответствующей продукции", 20)]),
}


# Журналларнинг титул варағи — ёзилиш тартиби (бўш катаклар); меъёрий матн эмас, фақат тўлдириш учун.
TITUL = {
    "uz": {
        "sheet": "Титул варағи",
        "beton": ["Қурилиш номи", "Объект номи ва манзили", "Буюртмачи", "Пудратчи",
                  "Бетон ҳажми, м³ — жами", "шу жумладан арматураланган", "шу жумладан арматураланмаган",
                  "Бетон синфлари (маркалари)", "Иш бажарувчи (прораб): лавозими, Ф.И.О.", "Лаборант: Ф.И.О.",
                  "Журнал бошланган сана", "Журнал тугаган сана",
                  "Журналда ____ бет рақамланган ва ип ўтказилиб боғланган",
                  "Журнални берган раҳбар: лавозими, Ф.И.О., имзо, М.Ў."],
        "kirish": ["Объект номи ва манзили", "Буюртмачи", "Пудратчи",
                   "Кириш назорати учун масъул шахс: лавозими, Ф.И.О., имзо",
                   "Журнал бошланган сана", "Журнал тугаган сана",
                   "Журналда ____ бет рақамланган ва ип ўтказилиб боғланган",
                   "Журнални берган раҳбар: лавозими, Ф.И.О., имзо, М.Ў."],
    },
    "ru": {
        "sheet": "Титульный лист",
        "beton": ["Наименование строительства", "Наименование и адрес объекта", "Заказчик", "Подрядчик",
                  "Объём бетона, м³ — всего", "в том числе армированного", "в том числе неармированного",
                  "Классы (марки) бетона", "Производитель работ (прораб): должность, Ф.И.О.", "Лаборант: Ф.И.О.",
                  "Журнал начат", "Журнал окончен", "В журнале ____ страниц пронумеровано и прошнуровано",
                  "Руководитель, выдавший журнал: должность, Ф.И.О., подпись, М.П."],
        "kirish": ["Наименование и адрес объекта", "Заказчик", "Подрядчик",
                   "Лицо, ответственное за входной контроль: должность, Ф.И.О., подпись",
                   "Журнал начат", "Журнал окончен", "В журнале ____ страниц пронумеровано и прошнуровано",
                   "Руководитель, выдавший журнал: должность, Ф.И.О., подпись, М.П."],
    },
}


def build():
    made = {}
    # --- далолатномалар
    act_doc(OUT / "yopiq-ishlar-dalolatnomasi.docx", ACT_UZ, refs=[SHNQ_UZ, "6-илова"], title="Ёпиқ ишлар далолатномаси № ____",
            obj_hint="(объект номи ва жойлашиш ўрни)", obj_tail="да", what_prefix="бажарилган", what_hint="(ишлар номи)")
    act_doc(OUT / "akt-skrytyh-rabot-ru.docx", ACT_RU, refs=[f"Приложение 6 {SHNQ_RU}", RU_NOTE_RU],
            title="Акт № ____ освидетельствования скрытых работ", obj_hint="(наименование и местонахождение объекта)",
            what_prefix="выполненных", what_hint="(наименование работ)")
    act_doc(OUT / "oraliq-qabul-dalolatnomasi.docx", ACT_UZ, refs=[SHNQ_UZ, "7-илова"],
            title="Муҳимлик даражаси юқори бўлган конструкцияларни оралиқ қабул қилиш далолатномаси № ____",
            obj_hint="(объектнинг манзили ва номи)", what_prefix="да бажарилган", what_hint="(конструкциялар номи)",
            date_hint="(қабул қилиш санаси)")
    act_doc(OUT / "akt-promezhutochnoy-priemki-ru.docx", ACT_RU, refs=[f"Приложение 7 {SHNQ_RU}", RU_NOTE_RU],
            title="Акт № ____ промежуточной приёмки ответственных конструкций",
            obj_hint="(адрес и наименование объекта)", what_prefix="выполненных", what_hint="(наименование конструкций)",
            date_hint="(дата приёмки)")
    # --- умумий журнал
    for lang, fname in (("uz", "ishlar-umumiy-jurnali.xlsx"), ("ru", "obshchiy-zhurnal-rabot-ru.xlsx")):
        t = J1[lang]
        wb = Workbook()
        ws = wb.active
        ws.title = t["titul"]
        sheet_title(ws, ref_lines=t["ref"], title=t["title"], fields=t["fields"])
        for name, title, cols in t["sheets"]:
            sheet_table(wb.create_sheet(name), ref_lines=t["ref"][:1], title=title, cols=cols, rows=60)
        save_wb(wb, OUT / fname, t["title"])
    # --- бетон ва кириш назорати
    for data, names in ((J_BETON, ("beton-ishlari-jurnali.xlsx", "zhurnal-betonnyh-rabot-ru.xlsx")),
                        (J_KIRISH, ("kirish-nazorati-jurnali.xlsx", "zhurnal-vhodnogo-kontrolya-ru.xlsx"))):
        for lang, fname in zip(("uz", "ru"), names):
            title, refs, cols = data[lang]
            wb = Workbook()
            ws = wb.active
            # гуруҳдаги намуналардагидек — олдин титул варағи (объект, масъуллар, бетлар сони), кейин журнал
            ws.title = TITUL[lang]["sheet"]
            sheet_title(ws, ref_lines=refs, title=title, fields=TITUL[lang][data["key"]])
            sheet_table(wb.create_sheet("Журнал"), ref_lines=refs, title=title, cols=cols, rows=80)
            save_wb(wb, OUT / fname, title)
    build2()
    for p in sorted(OUT.iterdir()):
        made[p.name] = p.stat().st_size
    print(json.dumps(made, ensure_ascii=False, indent=1))


# ============================================================================ 2-тўплам: ҳисобот шакллари ва
# эркин шакллар (Telegram гуруҳларида энг кўп сўралганлари). Норматив иловадан олинмаган — «намуна шакл»:
# Ф-2/Ф-3 — техназор амалда юритадиган Excel (texnazor/f2.py, f3.py) тартибида; М-29 — материаллар сарфини
# меъёр билан солиштириш ҳисоботининг амалиётдаги кўриниши; далолатнома, баённома, дефект акт — эркин шакл.
SAMPLE_UZ = "Намуна шакл — ташкилотингиз талабига мос ўзгартириш мумкин"
SAMPLE_RU = "Примерная форма — можно изменить под требования вашей организации"
MONEY = "#,##0.00"
PCT = "0.00%"
EDIT_FILL = PatternFill("solid", fgColor="FFF2CC")  # фойдаланувчи тўлдирадиган фоиз катаклари


def _cell(ws, r, c, v=None, *, bold=False, italic=False, size=10, box=True, align=WRAP_L, fill=None, fmt=None):
    x = ws.cell(r, c, v)
    x.font = Font(bold=bold, italic=italic, size=size, name="Times New Roman")
    x.alignment = align
    if box:
        x.border = BOX
    if fill:
        x.fill = fill
    if fmt:
        x.number_format = fmt
    return x


def _line(ws, r, c1, c2, text, *, bold=False, italic=False, size=11, center=False, height=None):
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    _cell(ws, r, c1, text, bold=bold, italic=italic, size=size, box=False,
          align=Alignment(horizontal="center" if center else "left", vertical="center", wrap_text=True))
    if height:
        ws.row_dimensions[r].height = height


def _print(ws, landscape=True, title_rows=None):
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    if title_rows:
        ws.print_title_rows = title_rows


from openpyxl.worksheet.datavalidation import DataValidation  # noqa: E402

# Ф-2 — гуруҳдаги намуналар («Ф-2 Ф-3 суб.xls», «ДЕФЕКТНЫЙ АКТ … .xlsx» ЛРВ, «Ф-3 за июнь 2025» СВОД) тартибида:
# сарлавҳада буюртмачи / пудратчи / қурилиш / объект / асос, устунлар — шифр, номи, ўлчов, миқдор (бирликка ва
# лойиҳа бўйича), нарх ва сумма; пастда ресурс турлари бўйича йиғма ва сводка (бошқа харажатлар, суғурта, ускуна, ҚҚС).
F2 = {
    "uz": {
        "sheet": "Ф-2",
        "top": ["Буюртмачи:", "Пудратчи (субпудратчи):", "Қурилиш номи:", "Объект номи:"],
        "title": "БАЖАРИЛГАН ИШЛАР ДАЛОЛАТНОМАСИ", "period": "20____ йил ________________ ойи учун",
        "local": "Локал смета (ресурс ведомости) № ________   ________________________________________",
        "basis": "Асос: шартнома № ________  «___» ____________ 20___ й.",
        "head": ["№", "Асос (шифр, норматив ва ресурс коди)", "Ишлар ва ресурслар номи", "Ўлчов бирлиги",
                 "Миқдори", "бирликка", "лойиҳа бўйича", "Нархи, сўм", "Суммаси, сўм", "Ресурс тури"],
        "kinds": ["иш ҳақи", "машина", "материал", "ускуна"],
        "sum": ["Иш ҳақи (ижтимоий суғурта билан)", "Машина ва механизмлардан фойдаланиш",
                "Қурилиш материаллари, буюмлар ва конструкциялар"],
        "direct": "ЖАМИ тўғридан-тўғри харажатлар", "other": "Пудратчининг бошқа харажатлари",
        "smr": "ЖАМИ қурилиш-монтаж ишлари", "ins": "Қурилишни суғурталаш харажатлари",
        "equip": "Ускуна, мебель ва инвентарь", "eq_tr": "Ускуна транспорт харажатлари",
        "novat": "ЖАМИ ҚҚСсиз", "vat": "ҚҚС", "total": "ҲАММАСИ ҚҚС БИЛАН",
        "note": "«Ресурс тури» устунида рўйхатдан танланг — пастдаги йиғма шу бўйича ҳисобланади. Сариқ катакларга "
                "шартнома (офёрта)даги фоизларни ёзинг.",
        "signs": ["Пудратчи", "Буюртмачи", "Техник назорат"], "sig": "(лавозими, Ф.И.О., имзо)",
    },
    "ru": {
        "sheet": "Ф-2",
        "top": ["Заказчик:", "Подрядчик (субподрядчик):", "Наименование стройки:", "Наименование объекта:"],
        "title": "АКТ ВЫПОЛНЕННЫХ РАБОТ", "period": "за ________________ 20____ г.",
        "local": "Локальная смета (ресурсная ведомость) № ________   ________________________________________",
        "basis": "Основание: договор № ________ от «___» ____________ 20___ г.",
        "head": ["№ п/п", "Обоснование (шифр нормы и код ресурса)", "Наименование работ и ресурсов", "Ед. изм.",
                 "Количество", "на единицу", "по проекту", "Цена, сум", "Сумма, сум", "Вид ресурса"],
        "kinds": ["зарплата", "машины", "материалы", "оборудование"],
        "sum": ["Затраты на основную заработную плату с учётом начислений на социальное страхование",
                "Затраты на эксплуатацию машин и механизмов",
                "Затраты на строительные материалы, изделия и конструкции"],
        "direct": "ИТОГО прямые затраты", "other": "Прочие затраты подрядчика", "smr": "ИТОГО СМР",
        "ins": "Затраты на страхование строительства", "equip": "Оборудование, мебель и инвентарь",
        "eq_tr": "Транспортные расходы на оборудование", "novat": "ИТОГО без НДС", "vat": "НДС",
        "total": "ВСЕГО С НДС",
        "note": "В графе «Вид ресурса» выберите значение из списка — итоги внизу считаются по нему. В жёлтые ячейки "
                "впишите проценты из договора (оферты).",
        "signs": ["Подрядчик", "Заказчик", "Технический надзор"], "sig": "(должность, Ф.И.О., подпись)",
    },
}


def f2_book(path, t, rows=60):
    wb = Workbook()
    ws = wb.active
    ws.title = t["sheet"]
    for col, w in zip("ABCDEFGHIJ", (7, 16, 58, 9, 11, 12, 14, 17, 2, 13)):
        ws.column_dimensions[col].width = w
    ws.column_dimensions["I"].width = 17
    r = 1
    for lab in t["top"]:
        _line(ws, r, 1, 9, f"{lab} " + "_" * 70, bold=True, size=10)
        r += 1
    r += 1
    _line(ws, r, 1, 9, t["title"], bold=True, size=13, center=True)
    _line(ws, r + 1, 1, 9, t["period"], bold=True, center=True)
    _line(ws, r + 2, 1, 9, t["local"], size=10)
    _line(ws, r + 3, 1, 9, t["basis"], size=10)
    h = r + 5
    H = t["head"]
    for c, name in ((1, H[0]), (2, H[1]), (3, H[2]), (4, H[3]), (8, H[7]), (9, H[8]), (10, H[9])):
        ws.merge_cells(start_row=h, start_column=c, end_row=h + 1, end_column=c)
        _cell(ws, h, c, name, bold=True, align=WRAP_C, fill=HEAD_FILL)
        _cell(ws, h + 1, c, None, fill=HEAD_FILL)
    ws.merge_cells(start_row=h, start_column=5, end_row=h, end_column=7)
    _cell(ws, h, 5, H[4], bold=True, align=WRAP_C, fill=HEAD_FILL)
    for c in (6, 7):
        _cell(ws, h, c, None, fill=HEAD_FILL)
    _cell(ws, h + 1, 5, H[5], bold=True, align=WRAP_C, fill=HEAD_FILL)
    ws.merge_cells(start_row=h + 1, start_column=6, end_row=h + 1, end_column=7)
    _cell(ws, h + 1, 6, H[6], bold=True, align=WRAP_C, fill=HEAD_FILL)
    _cell(ws, h + 1, 7, None, fill=HEAD_FILL)
    ws.row_dimensions[h].height, ws.row_dimensions[h + 1].height = 28, 28
    # 5 — бирликка, 6 — лойиҳа бўйича (иш ҳажмига), 7 — нарх, 8 — сумма (намуналардагидек рақамланади)
    for c, n in zip(range(1, 11), (1, 2, 3, 4, 5, 6, None, 7, 8, None)):
        _cell(ws, h + 2, c, n, italic=True, size=8, align=WRAP_C)
    ws.merge_cells(start_row=h + 2, start_column=6, end_row=h + 2, end_column=7)
    first = h + 3
    kinds = '"' + ",".join(t["kinds"]) + '"'
    dv = DataValidation(type="list", formula1=kinds, allow_blank=True)
    ws.add_data_validation(dv)
    for rr in range(first, first + rows):
        for c in range(1, 11):
            _cell(ws, rr, c, fmt=MONEY if c in (8, 9) else None, align=WRAP_C if c in (1, 4, 5, 6, 10) else WRAP_L)
        ws.merge_cells(start_row=rr, start_column=6, end_row=rr, end_column=7)
        ws.cell(rr, 9).value = f'=IF(OR(F{rr}="",H{rr}=""),"",F{rr}*H{rr})'
        ws.row_dimensions[rr].height = 18
    dv.add(f"J{first}:J{first + rows - 1}")
    last = first + rows - 1
    r = last + 1
    rng = lambda col: f"{col}{first}:{col}{last}"  # noqa: E731

    def row(label, formula, *, bold=False, pct=False):
        nonlocal r
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=7)
        _cell(ws, r, 1, label, bold=bold, align=Alignment(horizontal="right", vertical="center", wrap_text=True))
        for c in range(2, 8):
            _cell(ws, r, c)
        _cell(ws, r, 8, None, fmt=PCT, align=WRAP_C, fill=EDIT_FILL if pct else None)
        _cell(ws, r, 9, formula.replace("{r}", str(r)), bold=bold, fmt=MONEY)
        _cell(ws, r, 10)
        ws.row_dimensions[r].height = 30 if len(label) > 60 else 18
        r += 1
        return r - 1

    k = t["kinds"]
    parts = [row(lab, f'=SUMIF({rng("J")},"{kind}",{rng("I")})') for lab, kind in zip(t["sum"], k[:3])]
    direct = row(t["direct"], f"=SUM(I{parts[0]}:I{parts[-1]})", bold=True)
    other = row(t["other"], f"=I{direct}*H{{r}}", pct=True)
    smr = row(t["smr"], f"=I{direct}+I{other}", bold=True)
    ins = row(t["ins"], f"=I{smr}*H{{r}}", pct=True)
    eq = row(t["equip"], f'=SUMIF({rng("J")},"{k[3]}",{rng("I")})')
    eq_tr = row(t["eq_tr"], f"=I{eq}*H{{r}}", pct=True)
    novat = row(t["novat"], f"=I{smr}+I{ins}+I{eq}+I{eq_tr}", bold=True)
    vat = row(t["vat"], f"=I{novat}*H{{r}}", pct=True)
    ws.cell(vat, 8).value = 0.12
    row(t["total"], f"=I{novat}+I{vat}", bold=True)
    _line(ws, r + 1, 1, 10, t["note"], italic=True, size=8, height=24)
    r += 3
    for role in t["signs"]:
        _line(ws, r, 1, 3, f"{role}:  " + "_" * 45, size=11)
        _line(ws, r + 1, 3, 3, t["sig"], italic=True, size=8, center=True)
        r += 3
    ws.freeze_panes = ws.cell(first, 1)
    _print(ws, title_rows=f"{h}:{h + 2}")
    save_wb(wb, path, t["title"])


# Ф-3 — гуруҳдаги учта намуна (2019 субпудрат, 2025 июнь, Word йўриқномаси) тартибида: тасдиқланган шакл ҳақидаги
# изоҳ, ҳужжат № / сана / давр, икки томон реквизитлари, объект ва шартнома, 16 устунли жадвал (этап ва иш турлари
# қаторлари), ИТОГО, ҚҚС, тўлашга жами, сўз билан, раҳбар ва бош бухгалтер имзолари, техназор.
F3 = {
    "uz": {
        "sheet": "Ф-3",
        "approved": "Қурилиш соҳасидаги ислоҳотларни амалга ошириш мониторинги ва фаолиятни лицензиялаш бўйича "
                    "Республика комиссиясининг қарори билан тасдиқланган шакл",
        "title": "БАЖАРИЛГАН ИШЛАР (ҚИЛИНГАН ХАРАЖАТЛАР) ҚИЙМАТИ ТЎҒРИСИДА МАЪЛУМОТНОМА-ҲИСОБВАРАҚ-ФАКТУРА",
        "doc": ["№", "Тузилган сана", "Ҳисобот даври", "дан", "гача"],
        "sides": ["Буюртмачи (бош пудратчи)", "Пудратчи (субпудратчи)"],
        "req": ["Номи", "Манзили", "Телефон", "Ҳисоб рақами", "Банк", "МФО", "СТИР", "ИФУТ (ОКЭД)"],
        "obj": "Объект номи ва манзили:", "contract": "Шартнома № ________  «___» ____________ 20___ й.",
        "cost": "Шартнома жорий нархларидаги умумий қиймати (минг сўм):",
        "head": ["№", "Объектлар, босқичлар, бажарилган ишлар турлари ва ускуна номи", "Ўлч. бирл.",
                 "Иш ҳажми (физик кўрсаткичларда)", "Шартнома жорий нархларидаги қиймати (минг сўм)",
                 "Бажарилган ишлар (қилинган харажатлар)", "жами", "шу жумладан жорий йилга",
                 "қурилиш бошидан", "йил бошидан", "шу жумладан ҳисобот ойида", "физик кўрсаткичларда",
                 "умумий ҳажмга нисбатан %", "шартнома жорий нархларида (минг сўм)"],
        "pct": ["(8-уст. : 4-уст.)", "(11-уст. : 5-уст.)", "(14-уст. : 5-уст.)"],
        "itogo": "ЖАМИ", "vat": "ҚҚС", "pay": "ҚҚС БИЛАН ТЎЛАШГА ЖАМИ", "words": "Сўз билан:",
        "signs": ["Раҳбар", "Бош бухгалтер"], "sig": "(имзо)", "mp": "М.Ў.", "tn": "Техник назорат:",
        "note": "Оқ катакларга иш ҳажми ва қийматини ёзинг — фоизлар, ЖАМИ ва ҚҚС формула билан ҳисобланади; ҚҚС "
                "ставкаси сариқ катакда.",
    },
    "ru": {
        "sheet": "Ф-3",
        "approved": "Форма утверждена решением Республиканской комиссии по мониторингу за реализацией реформ и "
                    "лицензированию деятельности в области строительства",
        "title": "СПРАВКА-СЧЁТ-ФАКТУРА О СТОИМОСТИ ВЫПОЛНЕННЫХ РАБОТ (ПОНЕСЁННЫХ ЗАТРАТ)",
        "doc": ["№", "Дата составления", "Отчётный период", "с", "по"],
        "sides": ["Заказчик (генподрядчик)", "Подрядчик (субподрядчик)"],
        "req": ["Наименование", "Адрес", "Телефон", "Расчётный счёт", "Банк", "МФО", "ИНН", "ОКЭД"],
        "obj": "Наименование объекта и его адрес:", "contract": "Договор № ________ от «___» ____________ 20___ г.",
        "cost": "Общая стоимость в договорных текущих ценах (тыс. сум):",
        "head": ["№ п/п", "Наименование объектов, этапов, видов выполненных работ, оборудования", "Ед. изм.",
                 "Объём работ в физических показателях", "Стоимость в договорных текущих ценах (тыс. сум)",
                 "Выполненные работы (понесённые затраты)", "всего", "в т.ч. на текущий год",
                 "с начала строительства", "с начала года", "в том числе за отчётный месяц",
                 "в физических показателях", "в % к объёму всего работ", "в договорных текущих ценах (тыс. сум)"],
        "pct": ["(гр. 8 : гр. 4)", "(гр. 11 : гр. 5)", "(гр. 14 : гр. 5)"],
        "itogo": "ИТОГО", "vat": "НДС", "pay": "ИТОГО К ОПЛАТЕ С УЧЁТОМ НДС", "words": "Сумма прописью:",
        "signs": ["Руководитель", "Главный бухгалтер"], "sig": "(подпись)", "mp": "М.П.",
        "tn": "Технический надзор:",
        "note": "В белые ячейки вносятся объёмы и стоимость — проценты, ИТОГО и НДС считаются формулами; ставка НДС — "
                "в жёлтой ячейке.",
    },
}


def f3_book(path, t, rows=12):
    wb = Workbook()
    ws = wb.active
    ws.title = t["sheet"]
    for col, w in zip("ABCDEFGHIJKLMNOP", (5, 44, 8, 11, 11, 14, 14, 11, 10, 14, 11, 10, 14, 11, 10, 14)):
        ws.column_dimensions[col].width = w
    _line(ws, 1, 10, 16, t["approved"], italic=True, size=8, height=36)
    _line(ws, 3, 1, 16, t["title"], bold=True, size=12, center=True, height=22)
    r = 5
    D = t["doc"]
    for c1, c2, lab in ((4, 5, D[0]), (6, 7, D[1]), (9, 12, D[2])):
        ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
        _cell(ws, r, c1, lab, bold=True, align=WRAP_C)
        _cell(ws, r, c2)
    for c1, c2, lab in ((9, 10, D[3]), (11, 12, D[4])):
        ws.merge_cells(start_row=r + 1, start_column=c1, end_row=r + 1, end_column=c2)
        _cell(ws, r + 1, c1, lab, align=WRAP_C)
        _cell(ws, r + 1, c2)
    for c1, c2 in ((4, 5), (6, 7), (9, 10), (11, 12)):
        ws.merge_cells(start_row=r + 2, start_column=c1, end_row=r + 2, end_column=c2)
        _cell(ws, r + 2, c1, fmt="dd.mm.yyyy" if c1 > 4 else None, align=WRAP_C)
        _cell(ws, r + 2, c2)
    for c1, c2 in ((4, 5), (6, 7)):  # «№» ва «сана» катаклари икки қаторли сарлавҳа остида
        ws.merge_cells(start_row=r + 1, start_column=c1, end_row=r + 1, end_column=c2)
        _cell(ws, r + 1, c1)
        _cell(ws, r + 1, c2)
    r += 4
    for side, (c1, c2) in enumerate(((1, 7), (9, 16))):
        _line(ws, r, c1, c2, t["sides"][side], bold=True)
        for i, lab in enumerate(t["req"], 1):
            _line(ws, r + i, c1, c2, f"{lab}: " + "_" * 50, size=10)
    r += len(t["req"]) + 2
    _line(ws, r, 1, 16, f"{t['obj']} " + "_" * 110)
    _line(ws, r + 1, 1, 7, t["contract"])
    _line(ws, r + 1, 9, 14, t["cost"])
    _cell(ws, r + 1, 15, fmt=MONEY)
    ws.merge_cells(start_row=r + 1, start_column=15, end_row=r + 1, end_column=16)
    r += 3
    _cell(ws, r, 2, t["vat"] + ":", bold=True, box=False, align=Alignment(horizontal="right"))
    rate = f"$C${r}"
    _cell(ws, r, 3, 0.12, bold=True, fmt="0%", align=WRAP_C, fill=EDIT_FILL)
    r += 2
    # ---- сарлавҳа: 3 қатор + устун рақамлари ----
    h, H = r, t["head"]
    for c, name in ((1, H[0]), (2, H[1]), (3, H[2])):
        ws.merge_cells(start_row=h, start_column=c, end_row=h + 2, end_column=c)
        _cell(ws, h, c, name, bold=True, align=WRAP_C)
    for c1, name in ((4, H[3]), (6, H[4])):
        ws.merge_cells(start_row=h, start_column=c1, end_row=h + 1, end_column=c1 + 1)
        _cell(ws, h, c1, name, bold=True, align=WRAP_C)
        _cell(ws, h + 2, c1, H[6], bold=True, align=WRAP_C)
        _cell(ws, h + 2, c1 + 1, H[7], bold=True, align=WRAP_C)
    ws.merge_cells(start_row=h, start_column=8, end_row=h, end_column=16)
    _cell(ws, h, 8, H[5], bold=True, align=WRAP_C)
    for i, (c1, name) in enumerate(((8, H[8]), (11, H[9]), (14, H[10]))):
        ws.merge_cells(start_row=h + 1, start_column=c1, end_row=h + 1, end_column=c1 + 2)
        _cell(ws, h + 1, c1, name, bold=True, align=WRAP_C)
        _cell(ws, h + 2, c1, H[11], bold=True, align=WRAP_C)
        _cell(ws, h + 2, c1 + 1, f"{H[12]} {t['pct'][i]}", bold=True, align=WRAP_C)
        _cell(ws, h + 2, c1 + 2, H[13], bold=True, align=WRAP_C)
    for rr in range(h, h + 3):
        for c in range(1, 17):
            ws.cell(rr, c).border, ws.cell(rr, c).fill = BOX, HEAD_FILL
            ws.cell(rr, c).font = Font(bold=True, size=9, name="Times New Roman")
    ws.row_dimensions[h].height, ws.row_dimensions[h + 1].height, ws.row_dimensions[h + 2].height = 30, 30, 66
    for c in range(1, 17):
        _cell(ws, h + 3, c, c, italic=True, size=8, align=WRAP_C)
    first = h + 4
    for rr in range(first, first + rows):
        for c in range(1, 17):
            pct = c in (9, 12, 15)
            _cell(ws, rr, c, fmt=PCT if pct else ("#,##0.000" if c >= 4 else None),
                  align=WRAP_L if c == 2 else WRAP_C)
        ws.cell(rr, 9).value = f'=IF(OR(D{rr}="",D{rr}=0,H{rr}=""),"",H{rr}/D{rr})'
        ws.cell(rr, 12).value = f'=IF(OR(E{rr}="",E{rr}=0,K{rr}=""),"",K{rr}/E{rr})'
        ws.cell(rr, 15).value = f'=IF(OR(E{rr}="",E{rr}=0,N{rr}=""),"",N{rr}/E{rr})'
        ws.row_dimensions[rr].height = 18
    last = first + rows - 1
    itogo, vat, pay = last + 1, last + 2, last + 3
    for row, label in ((itogo, t["itogo"]), (vat, t["vat"]), (pay, t["pay"])):
        for c in range(1, 17):
            _cell(ws, row, c, fmt="#,##0.000", align=WRAP_C, bold=row != vat)
        _cell(ws, row, 2, label, bold=row != vat, align=WRAP_L)
        for c in (3, 4, 5, 8, 9, 11, 12, 14, 15):
            ws.cell(row, c).value = "х"
    for c in (6, 7, 10, 13, 16):
        L = get_column_letter(c)
        ws.cell(itogo, c).value = f"=SUM({L}{first}:{L}{last})"
        ws.cell(vat, c).value = f"={L}{itogo}*{rate}"
        ws.cell(pay, c).value = f"={L}{itogo}+{L}{vat}"
    r = pay + 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
    _cell(ws, r, 1, t["words"], bold=True)
    ws.merge_cells(start_row=r, start_column=4, end_row=r, end_column=16)
    _cell(ws, r, 4)
    ws.row_dimensions[r].height = 30
    _line(ws, r + 1, 1, 16, t["note"], italic=True, size=8, height=20)
    r += 3
    for side, (c1, c2) in enumerate(((1, 7), (9, 16))):
        _line(ws, r, c1, c2, t["sides"][side], bold=True)
        for j, role in enumerate(t["signs"]):
            _line(ws, r + 1 + j * 2, c1, c2, f"{role}  " + "_" * 30 + "  " + "_" * 20)
            _line(ws, r + 2 + j * 2, c1, c2, f"{' ' * 40}{t['sig']}", italic=True, size=8)
        _line(ws, r + 5, c1, c2, t["mp"])
    _line(ws, r + 7, 1, 16, f"{t['tn']}  " + "_" * 60)
    ws.freeze_panes = ws.cell(first, 1)
    _print(ws, title_rows=f"{h}:{h + 3}")
    save_wb(wb, path, t["title"])


# М-29 — гуруҳдаги «Бланк М-29.xls» ва «м-19 м-29.xls» тартибида: 1) титул варағи (форма №, ТАСДИҚЛАЙМАН, ТЕКШИРДИ),
# 2) ишлар × материаллар жадвали (ҳар материалга «бирликка меъёр» ва «бажарилган ҳажмга» устуни, пастда — меъёр бўйича
# жами, амалдаги сарф, тежам/ортиқча сарф, таннархга ҳисобдан чиқариш), 3) материаллар бўйича йиғма ҳисобот.
M29 = {
    "uz": {
        "form": "М-29 шакл", "annex": "____-илова",
        "org": ["Трест, бошқарма:", "Қурилиш участкаси бошлиғи", "(иш бажарувчи — прораб):"],
        "approve": ["ТАСДИҚЛАЙМАН:", "Бошқарма бошлиғи (бош муҳандиси)", "________________________",
                    "«___» ____________ 20___ й."],
        "check": ["ТЕКШИРДИ:", "ИТБ (ПТО) бошлиғи", "«___» ____________ 20___ й."],
        "title": ["ҚУРИЛИШДА АСОСИЙ МАТЕРИАЛЛАР САРФИНИ", "ИШЛАБ ЧИҚАРИШ МЕЪЁРЛАРИ БИЛАН", "СОЛИШТИРИШ ҲИСОБОТИ"],
        "period": "________________ 20___ й. учун", "obj": "объект бўйича: ",
        "boss": "Қурилиш участкаси бошлиғи (иш бажарувчи)",
        "titul": "Титул", "matrix": "Меъёр бўйича сарф", "summary": "Йиғма",
        "m_head": ["№", "Объектлар ва ишлар турлари номи", "Иш ўлчов бирлиги", "Якка расценкалар №",
                   "Амалда бажарилган иш ҳажми", "МАТЕРИАЛЛАР НОМИ (ўлчов бирлиги билан)"],
        "m_sub": ["Иш бирлигига меъёр", "Бажарилган ҳажмга"],
        "m_mat": "материал",
        "m_foot": ["Меъёр бўйича сарф жами", "Амалдаги сарф", "Тежам (−), ортиқча сарф (+)",
                   "Таннархга ҳисобдан чиқариш *"],
        "m_star": "* Иш бажарувчи (прораб) тўлдирмайди.",
        "s_title": "Материаллар бўйича йиғма", "s_head": ["№", "Материаллар, конструкциялар ва буюмлар номи",
                                                         "Ўлчов бирлиги", "Ишлаб чиқариш меъёрлари бўйича", "Амалда",
                                                         "Тежам (−), ортиқча сарф (+)", "Таннархга ҳисобдан чиқариш"],
        "signs": ["Қурилиш участкаси бошлиғи (прораб)", "Текширди: ИТБ (ПТО) муҳандиси", "Текширди: бухгалтер"],
        "sig": "(Ф.И.О.)          (имзо)",
    },
    "ru": {
        "form": "Форма № М-29", "annex": "Приложение № ____",
        "org": ["Трест, управление:", "Начальник строительного участка", "(производитель работ):"],
        "approve": ["УТВЕРЖДАЮ:", "Начальник (гл. инженер) управления", "________________________",
                    "«___» ____________ 20___ г."],
        "check": ["ПРОВЕРИЛ:", "Начальник ПТО", "«___» ____________ 20___ г."],
        "title": ["ОТЧЁТ О РАСХОДЕ ОСНОВНЫХ МАТЕРИАЛОВ", "В СТРОИТЕЛЬСТВЕ В СОПОСТАВЛЕНИИ",
                  "С ПРОИЗВОДСТВЕННЫМИ НОРМАМИ"],
        "period": "за ________________ 20___ г.", "obj": "по объекту: ",
        "boss": "Начальник строительного участка (производитель работ)",
        "titul": "Титул", "matrix": "Расход по нормам", "summary": "Сводка",
        "m_head": ["№ п/п", "Наименование объектов и видов работ", "Единица измерения работ",
                   "№№ единичных расценок", "Количество фактически выполненных работ",
                   "НАИМЕНОВАНИЕ МАТЕРИАЛОВ (с единицей измерения)"],
        "m_sub": ["Норма на единицу работ", "На выполненный объём работ"],
        "m_mat": "материал",
        "m_foot": ["Итого расход по норме", "Фактический расход", "Экономия (−), перерасход (+)",
                   "Списать на себестоимость *"],
        "m_star": "* Производителем работ не заполняется.",
        "s_title": "Сводка по материалам", "s_head": ["№ п/п", "Наименование материалов, конструкций и изделий",
                                                     "Единица измерения", "По производственным нормам", "Фактически",
                                                     "Экономия (−), перерасход (+) против производственных норм",
                                                     "Списать на себестоимость"],
        "signs": ["Начальник строительного участка (прораб)", "Проверил: инженер ПТО", "Проверил: бухгалтер"],
        "sig": "(Ф.И.О.)          (подпись)",
    },
}


def m29_book(path, t, rows=30, mats=8):
    wb = Workbook()
    # ---- 1. титул ----
    ws = wb.active
    ws.title = t["titul"]
    for col, w in zip("ABCDEFGH", (4, 30, 12, 12, 6, 12, 26, 8)):
        ws.column_dimensions[col].width = w
    _line(ws, 1, 6, 8, t["annex"], size=10)
    _line(ws, 2, 6, 8, t["form"], bold=True)
    for i, s in enumerate(t["org"]):
        _line(ws, 4 + i, 1, 4, s + (" " + "_" * 30 if i in (0, 2) else ""), size=11)
    for i, s in enumerate(t["approve"]):
        _line(ws, 9 + i, 6, 8, s, bold=i == 0, size=11)
    for i, s in enumerate(t["check"]):
        _line(ws, 9 + i, 1, 4, s + (" " + "_" * 20 if i == 1 else ""), bold=i == 0, size=11)
    for i, s in enumerate(t["title"]):
        _line(ws, 17 + i * 2, 1, 8, s, bold=True, size=14, center=True)
    _line(ws, 24, 1, 8, t["period"], bold=True, size=12, center=True)
    _line(ws, 26, 1, 8, t["obj"] + "_" * 60, size=12, center=True)
    _line(ws, 32, 1, 8, f"{t['boss']}  " + "_" * 25, size=11)
    _print(ws, landscape=False)

    # ---- 2. ишлар × материаллар ----
    ws = wb.create_sheet(t["matrix"])
    widths = {1: 6, 2: 40, 3: 10, 4: 13, 5: 12}
    for c, w in widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    H = t["m_head"]
    h = 1
    for c in range(1, 6):
        ws.merge_cells(start_row=h, start_column=c, end_row=h + 2, end_column=c)
        _cell(ws, h, c, H[c - 1], bold=True, align=WRAP_C, fill=HEAD_FILL)
    last_c = 5 + 2 * mats
    ws.merge_cells(start_row=h, start_column=6, end_row=h, end_column=last_c)
    _cell(ws, h, 6, H[5], bold=True, align=WRAP_C, fill=HEAD_FILL)
    for k in range(mats):
        c = 6 + 2 * k
        ws.column_dimensions[get_column_letter(c)].width = 10
        ws.column_dimensions[get_column_letter(c + 1)].width = 12
        ws.merge_cells(start_row=h + 1, start_column=c, end_row=h + 1, end_column=c + 1)
        _cell(ws, h + 1, c, f"{k + 1}-{t['m_mat']}: ____________, ____", italic=True, align=WRAP_C)
        _cell(ws, h + 2, c, t["m_sub"][0], bold=True, size=9, align=WRAP_C, fill=HEAD_FILL)
        _cell(ws, h + 2, c + 1, t["m_sub"][1], bold=True, size=9, align=WRAP_C, fill=HEAD_FILL)
    for rr in range(h, h + 3):
        for c in range(1, last_c + 1):
            ws.cell(rr, c).border = BOX
    ws.row_dimensions[h + 1].height, ws.row_dimensions[h + 2].height = 30, 42
    for c in range(1, last_c + 1):
        _cell(ws, h + 3, c, c, italic=True, size=8, align=WRAP_C)
    first = h + 4
    for rr in range(first, first + rows):
        for c in range(1, last_c + 1):
            _cell(ws, rr, c, fmt="#,##0.000" if c >= 5 else None, align=WRAP_L if c == 2 else WRAP_C)
        for k in range(mats):
            c = 6 + 2 * k
            a, b = get_column_letter(c), get_column_letter(c + 1)
            ws.cell(rr, c + 1).value = f'=IF(OR($E{rr}="",{a}{rr}=""),"",$E{rr}*{a}{rr})'
        ws.row_dimensions[rr].height = 18
    last = first + rows - 1
    foot = [last + 1 + i for i in range(4)]
    for i, rr in enumerate(foot):
        ws.merge_cells(start_row=rr, start_column=1, end_row=rr, end_column=5)
        _cell(ws, rr, 1, t["m_foot"][i], bold=i < 3, align=Alignment(horizontal="right", vertical="center"))
        for c in range(2, last_c + 1):
            _cell(ws, rr, c, fmt="#,##0.000", align=WRAP_C, fill=EDIT_FILL if i == 1 and c >= 6 and c % 2 == 1
                  else None)
        for k in range(mats):
            c = 6 + 2 * k
            ws.cell(rr, c).value = "х"
            b = get_column_letter(c + 1)
            if i == 0:
                ws.cell(rr, c + 1).value = f"=SUM({b}{first}:{b}{last})"
            elif i == 2:
                ws.cell(rr, c + 1).value = f'=IF({b}{foot[1]}="","",{b}{foot[1]}-{b}{foot[0]})'
    _line(ws, foot[-1] + 1, 1, 10, t["m_star"], italic=True, size=8)
    ws.freeze_panes = ws.cell(first, 3)
    _print(ws, title_rows=f"{h}:{h + 3}")

    # ---- 3. материаллар бўйича йиғма ----
    ws = wb.create_sheet(t["summary"])
    for col, w in zip("ABCDEFG", (6, 46, 11, 16, 14, 20, 16)):
        ws.column_dimensions[col].width = w
    _line(ws, 1, 1, 7, t["s_title"], bold=True, size=12, center=True)
    for c, name in enumerate(t["s_head"], 1):
        _cell(ws, 3, c, name, bold=True, align=WRAP_C, fill=HEAD_FILL)
        _cell(ws, 4, c, c, italic=True, size=8, align=WRAP_C)
    ws.row_dimensions[3].height = 58
    for rr in range(5, 5 + mats + 12):
        for c in range(1, 8):
            _cell(ws, rr, c, fmt="#,##0.000" if c >= 4 else None, align=WRAP_L if c == 2 else WRAP_C)
        ws.cell(rr, 6).value = f'=IF(OR(D{rr}="",E{rr}=""),"",E{rr}-D{rr})'
        ws.row_dimensions[rr].height = 18
    r = 5 + mats + 13
    for role in t["signs"]:
        _line(ws, r, 1, 4, f"{role}  " + "_" * 30)
        _line(ws, r + 1, 3, 5, t["sig"], italic=True, size=8)
        r += 3
    _print(ws, landscape=False, title_rows="3:4")
    save_wb(wb, path, " ".join(t["title"]))


# ----------------------------------------------------------------------------- Word: эркин шакллар
def grid(d, head, widths, rows=8, *, extra=()):
    """Чегарали жадвал (сайт кўринишида ҳам чегара чиқади — tblBorders ёзилади)."""
    from docx.oxml import OxmlElement
    t = d.add_table(rows=1 + rows + len(extra), cols=len(head))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    pr = t._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{side}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), "4")
        e.set(qn("w:color"), "7F7F7F")
        b.append(e)
    pr.append(b)
    for i, (name, w) in enumerate(zip(head, widths)):
        for row in t.rows:
            row.cells[i].width = Cm(w)
        c = t.rows[0].cells[i]
        c.text = ""
        run = c.paragraphs[0].add_run(name)
        run.bold, run.font.size = True, Pt(9.5)
        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    for k in range(rows):
        t.rows[1 + k].cells[0].paragraphs[0].add_run(str(k + 1)).font.size = Pt(9.5)
        t.rows[1 + k].cells[0].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    for j, label in enumerate(extra):
        row = t.rows[1 + rows + j]
        a, z = row.cells[0], row.cells[len(head) - 2]
        m = a.merge(z)
        m.text = ""
        run = m.paragraphs[0].add_run(label)
        run.bold, run.font.size = True, Pt(9.5)
        m.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    return t


def sign_pair(d, left, right, lines):
    """Икки томон имзоси ёнма-ён (чегарасиз жадвал)."""
    t = d.add_table(rows=1, cols=2)
    for i, (who, cell) in enumerate(((left, t.rows[0].cells[0]), (right, t.rows[0].cells[1]))):
        cell.width = Cm(8.5)
        p = cell.paragraphs[0]
        r = p.add_run(who)
        r.bold = True
        for ln in lines:
            q = cell.add_paragraph(ln)
            q.paragraph_format.space_before = Pt(6)
            for run in q.runs:
                run.font.size = Pt(10.5)
    return t


def head_line(d, text):
    hdr = d.sections[0].header
    p = hdr.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = p.add_run(text)
    r.italic, r.font.size = True, Pt(8)


ACT_DONE = {
    "uz": dict(
        sample=SAMPLE_UZ, title="Бажарилган ишлар тўғрисида далолатнома № ____",
        place="__________________ ш. (туман)", date="«____» ________________ 20___ й.",
        intro=["Биз, қуйида имзо чекувчилар: буюртмачи", "номидан", "бир томондан, ва пудратчи", "номидан",
               "иккинчи томондан, 20___ йил «____» ________________ даги № ______ шартнома бўйича ушбу далолатномани "
               "туздик:"],
        intro_h=["(ташкилот номи)", "(лавозими, Ф.И.О.)"],
        p1="1. Пудратчи қуйидаги объектда", p1h="(объект номи ва манзили)", p1b="қуйидаги ишларни бажарди:",
        head=["№", "Ишлар (хизматлар) номи", "Ўлч. бирл.", "Ҳажми", "Нархи, сўм", "Суммаси, сўм"],
        extra=["Жами:", "Шу жумладан ҚҚС ____ %:"],
        p2="2. Бажарилган ишлар қиймати (ҚҚС билан):", p2b="сўм",
        p2h="(рақам ва сўз билан)",
        p3="3. Ишлар бажарилган муддат: «____» ________________ 20___ й. дан «____» ________________ 20___ й. гача.",
        p4="4. Буюртмачининг ишлар ҳажми, сифати ва муддатига эътирози: йўқ / бор (кераклисини белгиланг):",
        p5="5. Далолатнома бир хил юридик кучга эга икки нусхада тузилди — ҳар бир томонга биттадан.",
        sides=("Буюртмачи", "Пудратчи"),
        lines=["______________________________", "(ташкилот номи)", "Лавозими: ____________________",
               "Ф.И.О.: ______________________", "Имзо: ________________  М.Ў."],
        tn="Техник назорат (зарур бўлса):"),
    "ru": dict(
        sample=SAMPLE_RU, title="Акт о выполненных работах № ____",
        place="г. (район) __________________", date="«____» ________________ 20___ г.",
        intro=["Мы, нижеподписавшиеся: заказчик", "в лице", "с одной стороны, и подрядчик", "в лице",
               "с другой стороны, составили настоящий акт по договору № ______ от «____» ________________ 20___ г. "
               "о нижеследующем:"],
        intro_h=["(наименование организации)", "(должность, Ф.И.О.)"],
        p1="1. Подрядчик на объекте", p1h="(наименование и адрес объекта)", p1b="выполнил следующие работы:",
        head=["№", "Наименование работ (услуг)", "Ед. изм.", "Объём", "Цена, сум", "Сумма, сум"],
        extra=["Итого:", "В том числе НДС ____ %:"],
        p2="2. Стоимость выполненных работ (с НДС):", p2b="сум",
        p2h="(цифрами и прописью)",
        p3="3. Срок выполнения работ: с «____» ________________ 20___ г. по «____» ________________ 20___ г.",
        p4="4. Претензии заказчика по объёму, качеству и срокам работ: не имеются / имеются (нужное отметить):",
        p5="5. Акт составлен в двух экземплярах, имеющих одинаковую юридическую силу, — по одному для каждой стороны.",
        sides=("Заказчик", "Подрядчик"),
        lines=["______________________________", "(наименование организации)", "Должность: ____________________",
               "Ф.И.О.: ______________________", "Подпись: ________________  М.П."],
        tn="Технический надзор (при необходимости):"),
}


def act_done_doc(path, t):
    d = new_doc()
    head_line(d, t["sample"])
    para(d, t["title"], bold=True, size=14, align=WD_ALIGN_PARAGRAPH.CENTER, before=6, after=6)
    para(d, t["place"], before=2)
    para(d, t["date"], align=WD_ALIGN_PARAGRAPH.RIGHT)
    i = t["intro"]
    field(d, i[0], t["intro_h"][0], before=8)
    field(d, i[1], t["intro_h"][1], before=2)
    field(d, i[2], t["intro_h"][0], before=4)
    field(d, i[3], t["intro_h"][1], before=2)
    para(d, i[4], before=4)
    field(d, t["p1"], t["p1h"], before=8)
    para(d, t["p1b"], before=2, after=4)
    grid(d, t["head"], (1.0, 7.6, 1.8, 1.8, 2.3, 2.5), rows=10, extra=t["extra"])
    field(d, t["p2"], None, tail=t["p2b"], before=8, stop=Cm(16))
    blank(d, 1, t["p2h"], before=2)
    para(d, t["p3"], before=6)
    para(d, t["p4"], before=6)
    blank(d, 2, None, before=3)
    para(d, t["p5"], before=6, after=10)
    sign_pair(d, *t["sides"], t["lines"])
    para(d, f"{t['tn']} \t", before=12, leader_to=RIGHT)
    d.core_properties.title = t["title"].replace(" № ____", "")
    d.save(path)


# Нархларни келишиш баённомаси — гуруҳдаги «Протокол согласования цен.PDF» тартибида: КЕЛИШИЛДИ (буюртмачи) ва
# ТАСДИҚЛАЙМАН (пудратчи), объект, ресурслар жадвали бўлимлар билан (меҳнат, машина, материал, ускуна, бошқа),
# ҳар нарх ёнида асоси (ҳисобварақ-фактура ёки тижорат таклифи рақами ва санаси, ёки каталог), изоҳ, тузди/текширди.
PROTOCOL = {
    "uz": dict(
        sample=SAMPLE_UZ, title="НАРХЛАРНИ КЕЛИШИШ БАЁННОМАСИ",
        left=["«КЕЛИШИЛДИ»", "Буюртмачи раҳбари", "________________________", "________________  Ф.И.О.",
              "«___» ____________ 20___ й.", "М.Ў."],
        right=["«ТАСДИҚЛАЙМАН»", "Пудратчи раҳбари", "________________________", "________________  Ф.И.О.",
               "«___» ____________ 20___ й.", "М.Ў."],
        obj="Объект бўйича:", objh="(объект номи ва манзили)",
        basis="Смета (лойиҳа) асоси:", basish="(смета ҳужжатлари, шартнома рақами ва санаси)",
        head=["№", "Ресурс номи", "Ўлчов бирлиги", "ҚҚСсиз нархи, сўм", "Асоси (ҳужжат рақами ва санаси)"],
        sections=["МЕҲНАТ РЕСУРСЛАРИ", "ҚУРИЛИШ МАШИНАЛАРИ ВА МЕХАНИЗМЛАРИ", "МАТЕРИАЛЛАР", "УСКУНАЛАР",
                  "БОШҚА РЕСУРСДАН ТАШҚАРИ ХАРАЖАТЛАР"],
        rows=[2, 2, 8, 3, 2],
        note="Изоҳ: нарх кўрсаткичларини асословчи ҳужжатларни тақдим этиш учун пудратчи жавобгар. Асоси тақдим "
             "этилмаган ресурслар бўйича томонлар биргаликда қарор қабул қилади (масалан, бажарилган ишлар "
             "далолатномаларида амалдаги нарх смета қиймати доирасида қабул қилинади).",
        made="Тузди:", checked="Текширди:", sig="(лавозими, Ф.И.О., имзо)"),
    "ru": dict(
        sample=SAMPLE_RU, title="ПРОТОКОЛ СОГЛАСОВАНИЯ ЦЕН",
        left=["«СОГЛАСОВАНО»", "Руководитель заказчика", "________________________", "________________  Ф.И.О.",
              "«___» ____________ 20___ г.", "М.П."],
        right=["«УТВЕРЖДАЮ»", "Руководитель подрядчика", "________________________", "________________  Ф.И.О.",
               "«___» ____________ 20___ г.", "М.П."],
        obj="по объекту:", objh="(наименование и адрес объекта)",
        basis="Основание (смета, проект):", basish="(сметная документация, номер и дата договора)",
        head=["№", "Наименование ресурса", "Ед. изм.", "Стоимость без НДС, сум", "Основание (номер и дата документа)"],
        sections=["ТРУДОВЫЕ РЕСУРСЫ", "СТРОИТЕЛЬНЫЕ МАШИНЫ И МЕХАНИЗМЫ", "МАТЕРИАЛЫ", "ОБОРУДОВАНИЕ",
                  "ПРОЧИЕ ВНЕРЕСУРСНЫЕ ЗАТРАТЫ"],
        rows=[2, 2, 8, 3, 2],
        note="Примечание: ответственность за обоснование и предоставление документов, подтверждающих ценовые "
             "показатели, несёт подрядчик. По ресурсам, по которым обоснование не представлено, стороны принимают "
             "совместное решение (например, в актах выполненных работ принимаются фактические цены в пределах "
             "сметной стоимости).",
        made="Составил:", checked="Проверил:", sig="(должность, Ф.И.О., подпись)"),
}


def protocol_doc(path, t):
    from docx.oxml import OxmlElement
    d = new_doc()
    head_line(d, t["sample"])
    top = d.add_table(rows=1, cols=2)
    for cell, lines in ((top.rows[0].cells[0], t["left"]), (top.rows[0].cells[1], t["right"])):
        cell.width = Cm(8.5)
        for i, ln in enumerate(lines):
            p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
            r = p.add_run(ln)
            r.bold, r.font.size = i == 0, Pt(10.5)
            p.paragraph_format.space_before = Pt(3 if i else 0)
    para(d, t["title"], bold=True, size=14, align=WD_ALIGN_PARAGRAPH.CENTER, before=14, after=2)
    field(d, t["obj"], t["objh"], before=4)
    field(d, t["basis"], t["basish"], before=4)
    para(d, "", after=4)
    total = 1 + len(t["sections"]) + sum(t["rows"])
    tb = d.add_table(rows=total, cols=5)
    tb.alignment = WD_TABLE_ALIGNMENT.CENTER
    b = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{side}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), "4")
        e.set(qn("w:color"), "7F7F7F")
        b.append(e)
    tb._tbl.tblPr.append(b)
    widths = (1.0, 7.4, 1.8, 2.9, 3.9)
    for row in tb.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Cm(w)

    def put(cell, text, *, bold=False, center=False, size=9.5):
        cell.text = ""
        run = cell.paragraphs[0].add_run(text)
        run.bold, run.font.size = bold, Pt(size)
        if center:
            cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER

    for i, name in enumerate(t["head"]):
        put(tb.rows[0].cells[i], name, bold=True, center=True)
    ri, n = 1, 0
    for sec, cnt in zip(t["sections"], t["rows"]):
        m = tb.rows[ri].cells[0].merge(tb.rows[ri].cells[4])
        put(m, sec, bold=True, center=True)
        ri += 1
        for _ in range(cnt):
            n += 1
            put(tb.rows[ri].cells[0], str(n), center=True)
            ri += 1
    para(d, t["note"], italic=True, size=9.5, before=8)
    field(d, t["made"], t["sig"], before=12, stop=Cm(12))
    field(d, t["checked"], t["sig"], before=6, stop=Cm(12))
    d.core_properties.title = t["title"].capitalize()
    d.save(path)


DEFECT = {
    "uz": dict(
        sample=SAMPLE_UZ, title="Дефект далолатномаси № ____",
        place="__________________ ш. (туман)", date="«____» ________________ 20___ й.",
        obj="Объект (бино, иншоот):", objh="(номи ва манзили)", owner="Балансда сақловчи:",
        crew="Комиссия таркиби:",
        roles=["Комиссия раиси", "Буюртмачи вакили", "Балансда сақловчи (фойдаланувчи) вакили", "Пудратчи (лойиҳачи) вакили"],
        fio="(ташкилот, лавозими, Ф.И.О.)",
        intro="Комиссия объектни кўздан кечириб, қуйидаги нуқсонларни аниқлади ва уларни бартараф этиш учун зарур "
              "ишлар ҳажмини белгилади:",
        head=["№", "Конструкция, элемент ёки жиҳоз (жойлашган ўрни)", "Аниқланган нуқсон ва ҳолати",
              "Бартараф этиш учун зарур ишлар", "Ўлч. бирл.", "Ҳажми", "Изоҳ"],
        concl="Хулоса:", annex="Иловалар: фотосуратлар ____ дона, ўлчов чизмалари ____ варақ.",
        use="Далолатнома таъмирлаш ишлари ҳажмини аниқлаш ва смета ҳужжатларини тузиш учун асос бўлади.",
        sig="(имзо)",
        agree=["«КЕЛИШИЛДИ»", "Балансда сақловчи раҳбари", "________________________", "________________  Ф.И.О.",
               "«___» ____________ 20___ й."],
        approve=["«ТАСДИҚЛАЙМАН»", "Буюртмачи раҳбари", "________________________", "________________  Ф.И.О.",
                 "«___» ____________ 20___ й."]),
    "ru": dict(
        sample=SAMPLE_RU, title="Дефектный акт № ____",
        place="г. (район) __________________", date="«____» ________________ 20___ г.",
        obj="Объект (здание, сооружение):", objh="(наименование и адрес)", owner="Балансодержатель:",
        crew="Комиссия в составе:",
        roles=["Председатель комиссии", "Представитель заказчика", "Представитель балансодержателя (эксплуатирующей организации)",
               "Представитель подрядчика (проектировщика)"],
        fio="(организация, должность, Ф.И.О.)",
        intro="Комиссия произвела осмотр объекта, выявила следующие дефекты и определила объёмы работ, необходимых для "
              "их устранения:",
        head=["№", "Конструкция, элемент или оборудование (место расположения)", "Выявленный дефект и его состояние",
              "Работы, необходимые для устранения", "Ед. изм.", "Объём", "Примечание"],
        concl="Заключение:", annex="Приложения: фотографии ____ шт., обмерные чертежи ____ л.",
        use="Акт является основанием для определения объёмов ремонтных работ и составления сметной документации.",
        sig="(подпись)",
        agree=["«СОГЛАСОВАНО»", "Руководитель балансодержателя", "________________________",
               "________________  Ф.И.О.", "«___» ____________ 20___ г."],
        approve=["«УТВЕРЖДАЮ»", "Руководитель заказчика", "________________________", "________________  Ф.И.О.",
                 "«___» ____________ 20___ г."]),
}


def defect_doc(path, t):
    d = new_doc()
    s = d.sections[0]  # жадвал кенг — альбом варақ
    from docx.enum.section import WD_ORIENT
    s.orientation = WD_ORIENT.LANDSCAPE
    s.page_width, s.page_height = Cm(29.7), Cm(21)
    s.left_margin, s.right_margin = Cm(2), Cm(1.5)
    wide = Cm(26.2)
    head_line(d, t["sample"])
    top = d.add_table(rows=1, cols=2)  # гуруҳдаги намунадагидек: юқорида келишилди / тасдиқлайман
    for cell, lines in ((top.rows[0].cells[0], t["agree"]), (top.rows[0].cells[1], t["approve"])):
        cell.width = Cm(13)
        for i, ln in enumerate(lines):
            p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
            r = p.add_run(ln)
            r.bold, r.font.size = i == 0, Pt(10.5)
            p.paragraph_format.space_before = Pt(3 if i else 0)
    para(d, t["title"], bold=True, size=14, align=WD_ALIGN_PARAGRAPH.CENTER, before=10, after=6)
    para(d, t["place"], before=2)
    para(d, t["date"], align=WD_ALIGN_PARAGRAPH.RIGHT)
    field(d, t["obj"], t["objh"], before=8, stop=wide)
    field(d, t["owner"], None, before=4, stop=wide)
    para(d, t["crew"], bold=True, before=8)
    for role in t["roles"]:
        field(d, role, t["fio"], before=4, stop=wide)
    para(d, t["intro"], before=8, after=6)
    grid(d, t["head"], (1.0, 6.0, 6.0, 6.2, 1.8, 2.0, 3.2), rows=10)
    para(d, t["concl"], bold=True, before=10)
    for _ in range(3):
        para(d, "\t", before=4, leader_to=wide)
    para(d, t["annex"], before=8)
    para(d, t["use"], italic=True, size=10, before=4)
    for role in t["roles"]:
        p = para(d, f"{role} \t", before=12, leader_to=Cm(22))
        para(d, t["sig"], italic=True, size=8, align=WD_ALIGN_PARAGRAPH.RIGHT)
    d.core_properties.title = t["title"].replace(" № ____", "")
    d.save(path)


def build2():
    f2_book(OUT / "f2-bajarilgan-ishlar.xlsx", F2["uz"])
    f2_book(OUT / "f2-akt-vypolnennyh-rabot-ru.xlsx", F2["ru"])
    f3_book(OUT / "f3-malumotnoma-hisobvaraq.xlsx", F3["uz"])
    f3_book(OUT / "f3-spravka-schet-faktura-ru.xlsx", F3["ru"])
    m29_book(OUT / "m29-materiallar-sarfi.xlsx", M29["uz"])
    m29_book(OUT / "m29-otchet-rashod-materialov-ru.xlsx", M29["ru"])
    act_done_doc(OUT / "bajarilgan-ishlar-dalolatnomasi.docx", ACT_DONE["uz"])
    act_done_doc(OUT / "akt-vypolnennyh-rabot-ru.docx", ACT_DONE["ru"])
    protocol_doc(OUT / "narxlarni-kelishish-bayonnomasi.docx", PROTOCOL["uz"])
    protocol_doc(OUT / "protokol-soglasovaniya-cen-ru.docx", PROTOCOL["ru"])
    defect_doc(OUT / "defekt-dalolatnomasi.docx", DEFECT["uz"])
    defect_doc(OUT / "defektnyy-akt-ru.docx", DEFECT["ru"])


build()
