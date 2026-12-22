"""TN Qurilish базасининг бўлимлари — ЯГОНА РЎЙХАТ.

Янги бўлим қўшиш (масалан, «ДОПОЛНЕНИЕ нормалари»):
1. ``tnbaza/parts/<ном>.py`` файл: ``run(src) -> (қаторлар_сони, {сонлар})`` функцияси билан
   (намуна — ``katalog.py``). ``src`` — юкланган файл (``tnbaza.source.Source``): ``src.db()`` — TN SQLite базаси,
   ``src.files(r"ДОПОЛНЕНИЕ")`` — китоб файллари (ZIP ёки папка ичидан). Ҳаммаси фақат ўқиш учун.
2. Маълумот учун жадвал керак бўлса — ``tnbaza/models.py``га модел ва ``manage.py makemigrations tnbaza``.
3. Шу ердаги ``PARTS`` рўйхатида бўлимни топиб ``module="<ном>"`` ёзинг (ёки янги ``Part`` қўшинг).
Панелдаги «TN Qurilish базаси» саҳифаси ва ``manage.py tn_import`` буйруғи бўлимни шу рўйхатдан ўзи олади."""
import importlib
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Part:
    key: str  # ички номи (журналда, буйруқда): «katalog»
    num: int  # тартиб рақами (панелда)
    title: str  # панелдаги сарлавҳа
    what: str  # нима олинади — оддий тилда
    use: str  # бизда қаерда ишлатилади
    tables: tuple = ()  # TN базасидаги қайси жадваллардан (ёки қайси китоб файлларидан)
    needs: str = "tnqurilish_baza.sqlite (ёки уни ичига олган ZIP)"  # панелда: қайси файл керак
    module: str = ""  # tnbaza/parts/<module>.py; бўш — ҳали қилинмаган
    links: tuple = field(default_factory=tuple)  # панелдаги ҳаволалар: ((url номи, матн), …)

    @property
    def ready(self) -> bool:
        return bool(self.module)

    def run(self, src):
        return importlib.import_module(f"{__name__}.{self.module}").run(src)


PARTS = [
    Part("katalog", 1, "Иш каталоги",
         "КМК ва ШНК тўпламлари дарахти: тўплам → бўлим → жадвал. Ҳар жадвалнинг расмий номи ва иш таркиби "
         "(состав работ). Нормаси йўқ — фақат «қайси жадвал нима ҳақида».",
         "Расценка базасида: ҳар расценка ёнида ШНК жадвали номи ва иш таркиби кўринади; «Тўплам номлари»ни "
         "каталогдан бир тугма билан тўлдириш.",
         tables=("ish_katalogi",), module="katalog",
         links=(("panel:tnbaza_katalog", "Каталогни кўриш"), ("panel:rassenka_books", "Тўплам номлари"))),
    Part("dopolnenie", 2, "ДОПОЛНЕНИЕ 01–06 нормалари",
         "Асосий базага кирмаган қўшимча нормалар (3 300 га яқин шифр) ва ҳар бирининг ресурс сарфи; тузатишлар "
         "(«Следует читать») ва мавжуд нормага қўшиладиган / олинадиган ресурслар алоҳида белги билан.",
         "Расценка базасида: расценка ёнида расмий норма ва фарқи; сметада учрамаган ишлар рўйхати.",
         tables=("kitoblar/kutubxona/*ДОПОЛНЕНИЕ*.mht",), module="dopolnenie",
         needs="tnqurilish-data.zip ёки TNQurilish_kitoblar.zip (ичида ДОПОЛНЕНИЕ .mht китоблари)",
         links=(("panel:tnbaza_dop", "Нормаларни кўриш"),)),
    Part("normalar", 3, "Қисман ШНК нормалари",
         "Дастур базасидан очиқ ўқилган ≈660 та иш нормаси ва 6 272 та ресурс сарфи (тўлиқ база паролли — у олинмайди).",
         "Расценка базаси: смета­чилардан йиғилган нормани расмий норма билан солиштириш.",
         tables=("normalar_ish", "normalar_resurs", "resurs_lugati", "ish_normalari"), module="normalar",
         links=(("panel:tnbaza_shnk", "Нормаларни кўриш"),)),
    Part("texqism", 4, "Техник қисмлар",
         "Е, Ц, У тўпламлари ва ШНК 4.xx техник қисмлари матни (81 та): қоидалар ва коэффициент шартлари.",
         "Расценка ва каталог: шу жадвал ҳақидаги қоидалар; кейин — AI ёрдамчи китоблари ва смета аудити.",
         tables=("kitoblar/texnik_qism/*.txt",), module="texqism",
         needs="tnqurilish-data.zip (ичида texnik_qism папкаси); аввал 1-бўлим юкланган бўлсин",
         links=(("panel:tnbaza_tex", "Техник қисмларни кўриш"),)),
    Part("koeff", 5, "Коэффициентлар",
         "1 438 та тузатиш коэффициенти ва қайси иш/жадвалга қўлланиши (95 704 боғланиш).",
         "Смета аудити: «қўлланиши керак эди, сметада йўқ» текшируви.",
         tables=("koeffitsientlar", "koeffitsient_ish_bogliqligi")),
]
BY_KEY = {p.key: p for p in PARTS}


def ready():
    return [p for p in PARTS if p.ready]
