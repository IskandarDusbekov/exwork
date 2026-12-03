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


def build():
    made = {}
    # --- далолатномалар
    act_doc(OUT / "yopiq-ishlar-dalolatnomasi.docx", ACT_UZ, refs=[SHNQ_UZ, "6-илова"], title="Ёпиқ ишлар далолатномаси",
            obj_hint="(объект номи ва жойлашиш ўрни)", obj_tail="да", what_prefix="бажарилган", what_hint="(ишлар номи)")
    act_doc(OUT / "akt-skrytyh-rabot-ru.docx", ACT_RU, refs=[f"Приложение 6 {SHNQ_RU}", RU_NOTE_RU],
            title="Акт освидетельствования скрытых работ", obj_hint="(наименование и местонахождение объекта)",
            what_prefix="выполненных", what_hint="(наименование работ)")
    act_doc(OUT / "oraliq-qabul-dalolatnomasi.docx", ACT_UZ, refs=[SHNQ_UZ, "7-илова"],
            title="Муҳимлик даражаси юқори бўлган конструкцияларни оралиқ қабул қилиш далолатномаси",
            obj_hint="(объектнинг манзили ва номи)", what_prefix="да бажарилган", what_hint="(конструкциялар номи)",
            date_hint="(қабул қилиш санаси)")
    act_doc(OUT / "akt-promezhutochnoy-priemki-ru.docx", ACT_RU, refs=[f"Приложение 7 {SHNQ_RU}", RU_NOTE_RU],
            title="Акт промежуточной приёмки ответственных конструкций",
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
            ws.title = "Журнал"
            sheet_table(ws, ref_lines=refs, title=title, cols=cols, rows=80)
            save_wb(wb, OUT / fname, title)
    for p in sorted(OUT.iterdir()):
        made[p.name] = p.stat().st_size
    print(json.dumps(made, ensure_ascii=False, indent=1))


build()
