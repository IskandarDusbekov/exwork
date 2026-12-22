"""Юклаш: файл → танланган бўлимлар → журнал (``Import``). Панел ва ``manage.py tn_import`` шуни чақиради."""
import logging
import sqlite3
import time

from django.core.cache import cache

from .models import Import
from .parts import BY_KEY
from .source import SourceError, open_source, sha1_of

log = logging.getLogger(__name__)
CACHE_VER = "tnbaza:ver"


def bump():
    """Каталог ўзгарди — кешдаги калитлар эскирди (``lookup``)."""
    cache.set(CACHE_VER, time.time(), None)


def run_import(path, part_keys, user=None, file_name="") -> list:
    """Ҳар бўлим алоҳида: бири хато берса қолганлари барибир олинади. Натижа — ``Import`` ёзувлари."""
    file_name = (file_name or str(path))[:300]
    digest = sha1_of(path)
    done = []
    try:
        with open_source(path) as src:
            for key in part_keys:
                part = BY_KEY.get(key)
                if not part or not part.ready:
                    done.append(Import.objects.create(part=key, file_name=file_name, sha1=digest, created_by=user,
                                                      status=Import.Status.FAILED, error="Бу бўлим ҳали қилинмаган."))
                    continue
                t0 = time.monotonic()
                error = ""
                try:
                    rows, stats = part.run(src)
                except SourceError as e:
                    error = str(e)
                except sqlite3.DatabaseError as e:
                    error = f"Базани ўқиб бўлмади: {e}"
                except Exception as e:  # noqa: BLE001 — журналга ёзилади, бошқа бўлимлар тўхтамайди
                    log.exception("tnbaza: %s бўлими олинмади", key)
                    error = f"Кутилмаган хато: {e}"
                if error:
                    done.append(Import.objects.create(part=key, file_name=file_name, sha1=digest, created_by=user,
                                                      status=Import.Status.FAILED, error=error[:500]))
                    continue
                done.append(Import.objects.create(part=key, file_name=file_name, sha1=digest, created_by=user,
                                                  rows=rows, stats=stats, seconds=round(time.monotonic() - t0, 2)))
    except SourceError as e:  # файлнинг ўзи очилмади — ҳамма бўлимга бир хил хато
        done = [Import.objects.create(part=k, file_name=file_name, sha1=digest, created_by=user,
                                      status=Import.Status.FAILED, error=str(e)[:500]) for k in part_keys]
    bump()
    return done


def last_imports() -> dict:
    """{бўлим: охирги муваффақиятли юклаш}."""
    out = {}
    for imp in Import.objects.filter(status=Import.Status.OK).select_related("created_by").order_by("-created"):
        out.setdefault(imp.part, imp)
    return out
