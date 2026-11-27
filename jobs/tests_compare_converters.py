"""``manage.py compare_converters`` — ўгирувчилар сохтаси билан (LibreOffice ва Gnumeric шарт эмас)."""
import io

from django.core.management import call_command
from openpyxl import Workbook

from core import convert


def _save(out, value):
    wb = Workbook()
    ws = wb.active
    ws.append(["Наименование", "Ед. изм.", "Цена"])
    ws.append(["ЦЕМЕНТ ПЦ 400", "т", value])
    wb.save(out)
    return out


def test_report(tmp_path, monkeypatch):
    src = tmp_path / "s.xls"
    src.write_bytes(b"xls")
    monkeypatch.setattr(convert, "find_ssconvert", lambda: "ssconvert")
    monkeypatch.setattr(convert, "find_soffice", lambda s=None: "soffice")
    monkeypatch.setattr(convert, "_convert_libreoffice", lambda e, p, d, t: _save(d / "s.xlsx", 750000))
    monkeypatch.setattr(convert, "_convert_gnumeric", lambda e, p, d, t: _save(d / "s.xlsx", 760000))
    out = io.StringIO()
    call_command("compare_converters", "--path", str(src), stdout=out)
    text = out.getvalue()
    assert "value=1" in text and "ФАРҚЛИ" in text  # нарх фарқ қилди — нарх базаси қаторлари ҳам
    assert "ЖАМИ: 1 та файл" in text
