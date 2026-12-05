"""Таржима функцияси ``_`` бир функция ичида номга боғланмасин (``for k, _ in …``, ``x, _ = …``).

Python 3.12'да (серверда) comprehension ичидаги ``_`` бутун функциянинг маҳаллий номи бўлиб қолади ва шу
функциядаги ``_("…")`` чақируви ``UnboundLocalError`` (500) беради. 3.13'да (локалда) бу кўринмайди — шунинг учун
кодни ўзи текширилади. 2026-12-02: /katalog/ саралаш ҳаволаларида шундай бўлган."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = {"venv", "node_modules", "migrations", ".git", "frontend", "media", "staticfiles"}


def offenders():
    out = []
    for p in ROOT.rglob("*.py"):
        if SKIP & set(p.relative_to(ROOT).parts):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            names = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "_"]
            calls = {id(c.func) for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
            if any(id(n) in calls for n in names) and any(isinstance(n.ctx, ast.Store) for n in names):
                out.append(f"{p.relative_to(ROOT)}:{fn.lineno} {fn.name}")
    return out


def test_no_underscore_binding_next_to_gettext():
    assert offenders() == [], "«_» таржима учун; бошқа ном қўйинг (_t, _x): " + ", ".join(offenders())
