"""Номдан параметрлар ва смета ↔ каталог мослиги: тури ва ўлчами бир хил бўлса — мос, фарқ қилса — йўқ."""
from django.test import SimpleTestCase

from . import params as P


def q(a, b):
    sa, sb = P.signature(a), P.signature(b)
    assert sa and sb, (a, sa, b, sb)
    return P.compare(sa, sb)[0]


class SignatureTests(SimpleTestCase):
    def test_cable(self):
        self.assertEqual(q("КАБЕЛЬ ВВГНГ(А)-LS 3Х2,5", "Кабели силовые с медными жилами ВВГнг(А)LS 3х2,5 на напряжение до 0,66 кв"),
                         "exact")
        self.assertEqual(q("КАБЕЛИ СИЛОВЫЕ МАРКИ ВВГнг, С ЧИСЛОМ ЖИЛ И СЕЧ.ММ2:3Х2,5", "Кабель силовой ВВГнг 3х2,5(ож)-0,66"),
                         "exact")
        self.assertEqual(q("КАБЕЛЬ ВВГнг(А)-0,66-1(5Х35) ММ2", "Кабели силовые ВВГнг(А) 5х35мк-0,66"), "exact")
        # бошқа марка, бошқа кесим, ёнғин синфи — мос эмас
        self.assertIsNone(q("КАБЕЛЬ ВВГНГ(А)-LS 3Х2,5", "Кабели силовые ВВГнг(А) FRLS 3х2,5 на напряжение до 0,66 кВ"))
        self.assertIsNone(q("КАБЕЛЬ ВВГНГ(А)-LS 3Х2,5", "Кабели силовые ВВГнг(А)LS 3х1,5"))
        self.assertIsNone(q("КАБЕЛЬ АВВГ 4Х16", "Кабель ВВГ 4х16"))
        self.assertIsNone(P.signature("КАБЕЛЬНЫЙ КАНАЛ 12Х12"))
        self.assertEqual(P.signature("ТРОЙНИК ПЕРЕХОДНОЙ Д25Х20Х25ММ PPRS")["kind"], "fit")  # кабель эмас

    def test_pipe(self):
        self.assertEqual(q("ТРУБЫ ПОЛИПРОПИЛЕНОВЫЕ ХВС PN 20 Д. 20 ММ", "Трубы полипропиленовые для ХВС PN 20 диаметром 20 мм"),
                         "exact")
        self.assertIsNone(q("ТРУБЫ ПОЛИПРОПИЛЕНОВЫЕ КОМПОЗИТНАЯ ДЛЯ ГВС Д.20 ММ PN 25",
                            "Трубы полипропиленовые SDR 11 PN10, наружный диаметр 20"))  # PN 25 ≠ 10
        self.assertIsNone(q("ТРУБЫ КАНАЛИЗАЦИОННЫЕ ИЗ ПВХ Д. 50 ММ", "Труба гладкая жесткая ПВХ d=50мм серая 3м IEK"))
        self.assertIsNone(q("ТРУБА ВИНИПЛАСТОВАЯ ГЛАДКАЯ ПВХ Д 16 ММ", "Труба гофр. ПВХ d=16 с зондом (100м) GENERICA"))
        self.assertIsNone(q("ТРУБА ПОЛИЭТИЛЕНОВАЯ Д25 ММ", "Труба PE-Xa 25х3,5 с защитой EVOH"))  # ПЭ ≠ PE-X
        self.assertEqual(q("ТРУБЫ ПОЛИЭТИЛЕНОВЫЕ SDR17 Д110Х6,6ММ",
                           "Трубы напорные из полиэтилена низкого давления (ПНД) SDR 17 диаметром 110 мм, толщина 6,6 мм"),
                         "exact")
        self.assertEqual(q("ТРУБА ПОЛИЭТИЛЕНОВАЯ 32Х2 ММ", "Трубы напорные ПНД SDR 17 диаметром 32 мм, толщина стенки 2 мм"),
                         "partial")  # SDR сметада ёзилмаган

    def test_profile_and_fittings(self):
        self.assertEqual(q("ТРУБЫ СТАЛЬНЫЕ ПРЯМОУГОЛЬНЫЕ Д 40Х20Х2ММ", "Трубы профильные диам. 40x20x2,0 марка стали ст.3"),
                         "exact")
        self.assertIsNone(q("ТРУБЫ СТАЛЬНЫЕ ПРЯМОУГОЛЬНЫЕ ГОСТ 8645-68, РАЗМЕР 40Х20 ММ, ТОЛЩИНА СТЕНКИ 2,0 ММ",
                            "Трубы профильные 40х20х1,5"))
        self.assertEqual(q("ОТВОДЫ(УГОЛЬНИКИ) ПОЛИПРОПИЛЕНОВЫЕ ГР.90 Д. 20 ММ", "Отводы полипропиленовые 90 градусов д. 20 мм"),
                         "exact")
        self.assertIsNone(q("ОТВОДЫ(УГОЛЬНИКИ) ПОЛИПРОПИЛЕНОВЫЕ ГР.90 Д. 20 ММ", "Отводы полипропиленовые 45 градусов д. 20 мм"))
        self.assertIsNone(q("МУФТЫ ПОЛИПРОПИЛЕНОВЫЕ СОЕД Д.20 ММ", "П/П Муфта комб. ВР 20х1/2 белая LAMMIN"))
        self.assertIsNone(q("ТРОЙНИКИ ПОЛИПРОПИЛЕНОВЫЕ ПЕРЕХОДНЫЕ Д. 25-20-25 ММ", "П/П Тройник переходной 25х20х20"))
        self.assertEqual(q("ТРОЙНИКИ ПОЛИПРОПИЛЕНОВЫЕ ПЕРЕХОДНЫЕ Д. 32-20-32 ММ",
                           "Тройники полипропиленовые переходные д. 32х20х32 мм"), "exact")

    def test_marked(self):
        self.assertEqual(q("ПЛИТЫ 2ПК62.12-8А 400-С8", "Плиты перекрытий многопустотные 2 ПК 62.12-8А 400в С9"), "exact")
        self.assertEqual(q("ФУНДАМЕНТНЫЕ БЛОКИ ФБС 24.3.6Т 2380Х300Х580", "Фундаментные блоки ФБС 24.3.6Т"), "exact")
        self.assertIsNone(q("ПЛИТЫ 1ПК 63.12-8", "Плиты 1ПК 63.15-8"))
        self.assertIsNone(P.signature("БЛОК ПИТАНИЯ СО ВСТРОЕННЫМ АККУМУЛЯТОРОМ УБП-1,5А-12V"))

    def test_units(self):
        self.assertAlmostEqual(P.convert(19128571, "км", "м"), 19128.571)
        self.assertAlmostEqual(P.convert(19128571, "км", "1000 М"), 19128571)
        self.assertAlmostEqual(P.convert(1000, "т", "кг"), 1)
        self.assertIsNone(P.convert(1000, "шт", "м"))
        self.assertEqual(P.convert(500, "п.м", "м"), 500)


class NewKindsTests(SimpleTestCase):
    def test_rebar(self):
        self.assertEqual(q("АРМАТУРА ДЛЯ МОНОЛИТНЫХ ЖЕЛЕЗОБЕТОННЫХ КОНСТРУКЦИЙ, ПЕРИОДИЧЕСКОГО ПРОФИЛЯ КЛАССА АIII, ДИАМЕТРОМ 14 ММ",
                           "Сталь арматурная Ф-14 А-III, марка стали А500С/35ГС ГОСТ 5781-82"), "exact")
        self.assertEqual(q("АРМАТУРА А3 Д28", "Пруток 2Ф-МД1-28х11700, класс стали А-400"), "exact")  # А-III = А400
        self.assertIsNone(q("АРМАТУРА А3 Д16", "Пруток (арматура) 2Ф 18х11700 МД1, класс стали А-500С"))  # диаметр
        self.assertIsNone(q("АРМАТУРА КЛАССА АI, ДИАМЕТРОМ 16 ММ", "Пруток 2Ф 16х11700 МД1, класс стали А-500С"))  # синф
        self.assertIsNone(P.signature("СЕТКА АРМАТУРНАЯ АБК Д4"))
        self.assertEqual(P.signature("Плиты перекрытия 1ПК 38.10-8, арматура А-12")["kind"], "mark")
        # т ↔ п.м: ГОСТ 5781 масса (ø10 — 0,617 кг/м)
        m = P.signature("АРМАТУРА А3 Д10")["mass"]
        self.assertAlmostEqual(P.convert(6170, "п.м.", "т", mass=m), 10_000_000)
        self.assertAlmostEqual(P.convert(10_000_000, "тн", "м", mass=m), 6170)

    def test_concrete(self):
        self.assertEqual(q("БЕТОН ТЯЖЕЛЫЙ КЛАССА В15 /М-200/ ФРАКЦИИ 5-10 ММ", "Товарный бетон БСЛ В15 П4 F50 (М-200)"), "exact")
        self.assertEqual(q("БЕТОН ШТРАБНОЙ В12,5", "Товарный бетон М-150"), "exact")  # B12,5 → М150
        self.assertEqual(q("БЕТОН М-300", "Бетон М-300 ок 5-9 на ССПЦ (Км)"), "partial")  # сульфатга чидамли
        self.assertIsNone(q("БЕТОН В15 F100", "Товарный бетон БСТ В15 (М200) F50 W2"))  # F фарқ
        self.assertIsNone(q("БЕТОН М-200", "Раствор М-200"))
        self.assertEqual(q("РАСТВОР ГОТОВЫЙ КЛАДОЧНЫЙ ЦЕМЕНТНЫЙ, МАРКА: 150", "Раствор М-150"), "exact")
        for n in ("Пескобетон М-200", "БЕНЗИН РАСТВОРИТЕЛЬ", "РАСТВОР 1:2", "СМЕСЬ РАСТВОРНАЯ СУХАЯ М150"):
            self.assertIsNone(P.signature(n), n)

    def test_sheet_wire_pipe(self):
        self.assertEqual(q("СТАЛЬ ЛИСТОВАЯ ГОРЯЧЕКАТАНАЯ ТОЛЩИНОЙ 4 ММ", "Лист Б-ПН-НО 4,0х1000х2500"), "exact")
        self.assertIsNone(q("ЛИСТ 6Х150Х150 ГОСТ 19903-91", "Лист Б-ПН-НО 6,0х1500х6000"))  # ўлчами фарқ
        self.assertIsNone(P.signature("ОЦИНКОВЫЙ ЛИСТ ТОЛЩ 0,5 ММ"))
        self.assertAlmostEqual(P.convert(1000, "т", "м2", mass=P.signature("ЛИСТ ТОЛЩ 2 ММ")["mass"]), 15.7)
        self.assertEqual(q("ПРОВОД АПВ 1Х185", "Провода бытовые на напряжение до 0,25 кв АПВ 185"), "exact")
        self.assertEqual(q("ПРОВОД ПВ3 1Х95", "Провода установочные ПВЗ 95"), "exact")
        self.assertEqual(q("ПРОВОД АС-35", "Провод неизолированный АС-35/6,2"), "partial")
        self.assertEqual(P.signature("Кабели экранированные с алюминиевой жилой с ПВХ изоляцией АКВВГЭ 5х6")["key"],
                         "cable|акввгэ|5х6")  # «ПВХ» — марка эмас
        self.assertIsNone(q("КАБЕЛЬ АПВПУ 1Х240 10КВ", "Кабель АПвПу 1х240 на напряжение 6кв"))
        self.assertEqual(q("ТРУБЫ ПОЛИЭТИЛЕНОВЫЕ SDR11 Д140", "Полиэтиленовые трубы PE-80 д. 140 мм SDR 11"), "exact")
        self.assertIsNone(P.signature("ТРУБКИ ТЕПЛОИЗОЛЯЦИОННЫЕ, B=10 ММ ДЛЯ Д=40 ММ"))
        self.assertEqual(q("ТРУБА СТАЛЬНАЯ Д 108Х4 ММ", "Трубы стальные с ОЦ оболочкой 108х4,0-180-1-ППУ"), "partial")


class ProfileEquipmentTests(SimpleTestCase):
    def test_profile_pipe(self):
        self.assertEqual(q("ПРОФИЛЬ 100Х100Х4,0ММ, L=2800ММ", "Трубы профильные 100х100х4 ,марка стали 3СП/ПС (РОССИЯ)"), "exact")
        self.assertIsNone(q("ПРОФИЛЬ 80Х80Х3 ТУ 67-2287-80", "Трубы профильные диам. 80x80x4,0 марка стали ст.3"))  # девор
        for n in ("ПРОФИЛЬ П-ОБРАЗНЫЙ 60Х60 ТОЛЩИНОЙ 1,2ММ ОЦИНКОВАННЫЙ", "ПРОФИЛЬ 60Х3 ММ", "ПРОФИЛЬ МЕТАЛЛИЧЕСКИЙ"):
            self.assertIsNone(P.signature(n), n)
        # т ↔ м: ГОСТ 30245 формуласи (100×100×4 — 11,84 кг/м)
        m = P.signature("ПРОФИЛЬ 100Х100Х4")["mass"]
        self.assertAlmostEqual(m["м"], 11.8416)
        self.assertAlmostEqual(P.convert(100_000, "метр", "т", mass=m), 100_000 / 11.8416 * 1000)

    def test_gkl(self):
        self.assertEqual(q("ПРОФИЛЬ НАПРАВЛЯЮЩИЙ ПН50/40", "Кнауф-Профиль направляющий 3000х50х40х0,6"), "exact")
        self.assertEqual(q("ПРОФИЛЬ ПОТОЛОЧНЫЙ ПП 60Х27",
                           "Профиль для гипсокартона б-0,5 мм Потолочный, размер 118 мм. (ПП 60/27, вес 0,46315 кг)"), "exact")
        self.assertIsNone(q("ПРОФИЛЬ НАПРАВЛЯЮЩИЙ ПН50/40", "Кнауф-Профиль направляющий 3000х75х40х0,6"))
        self.assertIsNone(P.signature("Кнауф-Профиль UA 3000х50х40х2,0"))

    def test_equipment_model(self):
        self.assertEqual(q("ФАНКОЙЛ НАПОЛЬНЫЙ FIM1-P18SE МОЩНОСТЬ ОХДАЖДЕНИЯ 1.4/1.6/1.8 КВТ",
                           "Напольный фанкойл (Мощность от 1,8 кВт до 8,9 кВт) FIM1-P18SE"), "exact")
        self.assertIsNone(q("ФАНКОЙЛ НАПОЛЬНЫЙ FIM1-P18SE", "Напольный фанкойл FIM1-P89SE"))
        self.assertIsNone(q("НАСОС DI-9105E", "DI-9105E Адресный линейно-лучевой дымовой извещатель"))  # тури бошқа
        for n in ("ФАНКОЙЛ НАПОЛЬНЫЙ QX=3,5КВТ QM=4,4КВТ N=65BM U=230", "Светильник LED 200Вт 6500К IP65",
                  "ДИЗЕЛЬНО-ГЕНЕРАТОРНАЯ УСТАНОВКА МОЩН.150,0КВТ", "Насос циркуляционный Q=2м3/час, 3-380V-50HZ"):
            self.assertIsNone(P.signature(n), n)
        self.assertEqual(P.convert(1000, "компл.", "шт", kit=True), 1000)
        self.assertIsNone(P.convert(1000, "компл.", "шт"))

    def test_equipment_size_power(self):
        # бир модел, турли DN ёки двигатель — мос эмас; бир томонда ёзилмаса — солиштирилмайди (юмшоқ)
        self.assertIsNone(q("Счетчик воды АК-411 DN15", "Счетчик воды АК-411 DN20"))
        self.assertEqual(q("Счетчик воды АК-411 Ду15", "Счетчик воды АК-411 DN15"), "exact")
        self.assertEqual(q("Счетчик воды АК-411", "Счетчик воды АК-411 DN15"), "exact")  # юмшоқ белги
        self.assertIsNone(q("Вентилятор ВОД-063-ДУ с электродвигателем 2,2 кВт",
                            "Вентилятор ВОД-063-ДУ с электродвигателем 3 кВт"))
        self.assertEqual(P.signature("Насос 2хCDL12-10FSWPC")["key"], P.signature("Насос CDL12-10FSWPC")["key"])
