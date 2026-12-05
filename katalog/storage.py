"""Каталогнинг сервердаги файллари (``media/katalog/``): нима жой эгаллайди ва нимасини тозалаш мумкин.

* ``up_<hex>/src`` ва ``unpack`` — асл юкланган файл ва архивдан чиқарилганлар: ўқиб бўлингач керак эмас
  (фақат «Қайта ўқиш» учун — у хато берган ёки тўхтаб қолган нашрда, улар тозаланмайди);
* ``up_<hex>/view`` — Excel кўриниши (лист «Excel каби» очилади) — ихтиёрий: ўчирилса нархлар қолади, кўриниш йўқ;
* ``preview`` — кўриниш кеши (керак бўлса қайта тузилади);
* эгасиз ``up_*`` — ўчирилган ёки ёзилмай қолган юклашлар (24 соатдан эски).
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from narxbaza.storage import _empty_dirs, _size, human  # noqa: F401 — human панелда

from .models import Edition, Sheet
from .services import media, upload_dir

DONE = (Edition.Status.READY, Edition.Status.REVIEW)


def _root(ed: Edition) -> Path | None:
    rel = (ed.progress or {}).get("root")
    if not rel:
        return None
    d = (media() / rel).resolve()
    return d if d.parent == upload_dir().resolve() and d.name.startswith("up_") and d.is_dir() else None


def _keep(ed: Edition) -> set:
    m = media()
    return {(m / p).resolve() for p in ed.sheets.exclude(view_path="").values_list("view_path", flat=True)}


def _prunable(ed: Edition) -> list:
    d = _root(ed)
    if d is None or ed.status not in DONE:
        return []
    keep = _keep(ed)
    if not keep or not all(p.is_file() for p in keep):
        return []  # кўриниш йўқолган бўлса — ҳеч нарса ўчирилмайди
    return [f for f in d.rglob("*") if f.is_file() and f.resolve() not in keep]


def _orphans() -> list:
    owned = {_root(e) for e in Edition.objects.all()}
    cutoff = time.time() - 24 * 3600
    return [d for d in upload_dir().glob("up_*") if d.is_dir() and d.resolve() not in owned and d.stat().st_mtime < cutoff]


def plan() -> dict:
    eds = list(Edition.objects.filter(status__in=DONE))
    prune = {e.pk: _prunable(e) for e in eds}
    views = [e for e in eds if _root(e) is not None]
    orph = _orphans()
    rows = [
        {"key": "src", "label": "Асл файллар ва архивлар", "count": sum(1 for v in prune.values() if v),
         "size": sum(f.stat().st_size for v in prune.values() for f in v), "optional": False,
         "hint": "Ўқиб бўлинган нашрларнинг юкланган файли ва архивдан чиқарилганлари. Нархлар ва Excel кўриниши қолади."},
        {"key": "preview", "label": "Кўриниш кеши", "count": 0, "size": _size(upload_dir() / "preview"), "optional": False,
         "hint": "Лист «Excel каби» очилганда сақланган нусха — керак бўлса ўзи қайта тузилади."},
        {"key": "orphans", "label": "Эгасиз папкалар", "count": len(orph), "size": sum(_size(d) for d in orph), "optional": False,
         "hint": "Ўчирилган ёки охиригача ёзилмаган юклашлардан қолган (24 соатдан эски)."},
        {"key": "views", "label": "Excel нусхалари", "count": len(views), "size": sum(_size(_root(e)) for e in views),
         "optional": True, "hint": "Нархлар қолади, лекин листни «Excel каби» очиб, асл қаторни кўриб бўлмай қолади."},
    ]
    total = _size(upload_dir())
    free = sum(r["size"] for r in rows if not r["optional"])
    return {"rows": rows, "total": total, "free": free, "any": any(r["size"] for r in rows),
            "total_h": human(total), "free_h": human(free)}


def cleanup(keys) -> int:
    keys = set(keys)
    freed = 0
    eds = list(Edition.objects.filter(status__in=DONE))
    if "views" in keys:
        for e in eds:
            d = _root(e)
            if d is None:
                continue
            freed += _size(d)
            shutil.rmtree(d, ignore_errors=True)
            Sheet.objects.filter(edition=e).update(view_path="")
            Edition.objects.filter(pk=e.pk).update(progress={**(e.progress or {}), "src": [], "pruned": True, "dropped": True})
    elif "src" in keys:
        for e in eds:
            files = _prunable(e)
            if not files:
                continue
            for f in files:
                freed += f.stat().st_size
                f.unlink(missing_ok=True)
            _empty_dirs(_root(e))
            Edition.objects.filter(pk=e.pk).update(progress={**(e.progress or {}), "src": [], "pruned": True})
    if "preview" in keys:
        p = upload_dir() / "preview"
        freed += _size(p)
        shutil.rmtree(p, ignore_errors=True)
    if "orphans" in keys:
        for d in _orphans():
            freed += _size(d)
            shutil.rmtree(d, ignore_errors=True)
    return freed
