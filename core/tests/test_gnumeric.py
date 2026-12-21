"""Gnumeric (ssconvert) билан .xls ўгириш ва ўгирувчиларни солиштириш (ssconvert'нинг ўзи керак эмас — сохтаси)."""
import subprocess

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Border, Font, Side

from core import convcompare, convert


def _book(path, bold=False, value=750000, merge=True, width=40):
    wb = Workbook()
    ws = wb.active
    ws.title = "Смета"
    ws["A1"], ws["B1"], ws["C1"] = "ЦЕМЕНТ", "т", value
    ws["C2"] = "=C1*2"
    ws["A1"].font = Font(name="Times New Roman", size=10, bold=bold)
    ws["A1"].border = Border(left=Side(style="thin"))
    if merge:
        ws.merge_cells("A3:C3")
    ws.column_dimensions["A"].width = width
    wb.save(path)
    return path


def test_compare_same_and_differences(tmp_path):
    a = _book(tmp_path / "a.xlsx")
    same = convcompare.compare(a, _book(tmp_path / "b.xlsx"))
    assert not +same["diff"] and same["cells"] >= 4
    other = convcompare.compare(a, _book(tmp_path / "c.xlsx", bold=True, value=760000, merge=False, width=20))
    d = other["diff"]
    assert (d["value"], d["font"], d["merge"], d["width"]) == (1, 1, 1, 1)
    assert d["formula"] == 0
    assert other["samples"]["value"][0][1:] == ("C1", 750000.0, 760000.0)


@pytest.fixture
def xls(tmp_path, monkeypatch):
    monkeypatch.setattr(convert, "_CACHE_DIR", None)
    monkeypatch.setattr(convert, "_OFFICE", [])
    monkeypatch.setenv(convert.CONVERTER_ENV, "gnumeric")
    monkeypatch.setattr(convert, "find_soffice", lambda s=None: "soffice")
    (tmp_path / "a.xls").write_bytes(b"xls")
    lo = []

    def cold(exe, path, out_dir, timeout):
        lo.append(path)
        out = out_dir / (path.stem + ".xlsx")
        Workbook().save(out)
        return out
    monkeypatch.setattr(convert, "_convert_cold", cold)
    return lo


def test_gnumeric_mode_uses_ssconvert(tmp_path, monkeypatch, xls):
    calls = []
    monkeypatch.setattr(convert, "find_ssconvert", lambda: "/usr/bin/ssconvert")
    monkeypatch.setenv("DATABASE_URL", "postgres://sir")  # сайт сирлари ssconvert'га ўтмаслиги керак

    def run(cmd, **kw):
        calls.append((cmd, kw["env"]))
        _book(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(convert.subprocess, "run", run)
    out = convert.ensure_xlsx(tmp_path / "a.xls", tmp_path / "out")
    assert load_workbook(out).active["A1"].value == "ЦЕМЕНТ"
    (cmd, env), = calls
    assert cmd[0] == "/usr/bin/ssconvert" and cmd[1:] == [str(tmp_path / "a.xls"), str(out)]
    assert "DATABASE_URL" not in env and env["HOME"] != "" and env["HOME"] == env["XDG_CONFIG_HOME"]
    assert xls == []  # LibreOffice чақирилмади
    assert convert.converter_name() == "gnumeric"


def test_gnumeric_failure_falls_back_to_libreoffice(tmp_path, monkeypatch, xls):
    monkeypatch.setattr(convert, "find_ssconvert", lambda: "/usr/bin/ssconvert")
    monkeypatch.setattr(convert.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "Unsupported file format."))
    out = convert.ensure_xlsx(tmp_path / "a.xls", tmp_path / "out")
    assert out.is_file() and xls == [tmp_path / "a.xls"]


def test_no_ssconvert_falls_back(tmp_path, monkeypatch, xls):
    monkeypatch.delenv(convert.SSCONVERT_ENV, raising=False)
    monkeypatch.setattr(convert.shutil, "which", lambda name: None)
    convert.ensure_xlsx(tmp_path / "a.xls", tmp_path / "out")
    assert xls == [tmp_path / "a.xls"]
    assert convert.converter_name() == "libreoffice"
