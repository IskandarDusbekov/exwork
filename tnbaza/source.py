"""TN Qurilish экспорт файлини очиш. Бўлимлар маълумотни шу ердан олади (``Source``):

* ``src.db()`` — SQLite база (``tnqurilish_baza.sqlite``): файлнинг ўзи ёки ZIP ичидаги энг каттаси;
* ``src.files(r"ДОПОЛНЕНИЕ")`` — китоб файллари (``.mht``, ``.rtf``, ``.txt``): ZIP ёки папка ичидан, номи бўйича.

Бир файлда иккаласи ҳам бўлиши мумкин (``tnqurilish-data.zip``) — ҳар бўлим ўзига кераклисини олади.
Ҳаммаси фақат ўқиш учун очилади. Керакли нарса бўлмаса — ``SourceError`` тушунарли матн билан."""
import contextlib
import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile

SQLITE_HEAD = b"SQLite format 3\x00"
MAX_SQLITE = 2 * 1024 ** 3  # ZIP ичидаги база 2 ГБ дан катта бўлмасин
MAX_BOOK = 200 * 1024 ** 2  # битта китоб файли
DB_EXT = (".sqlite", ".sqlite3", ".db")


class SourceError(Exception):
    """Файл TN базаси эмас ёки керакли жадвал/китоб йўқ."""


def sha1_of(path) -> str:
    h = hashlib.sha1()
    if os.path.isdir(path):
        h.update(os.path.abspath(path).encode())
        return h.hexdigest()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_sqlite(path) -> bool:
    with open(path, "rb") as f:
        return f.read(16) == SQLITE_HEAD


def zip_name(info) -> str:
    """ZIP'даги ном: UTF-8 белгиси қўйилмаган архивларда (Windows) кирилл ном cp437 бўлиб ўқилади — тикланади."""
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            try:
                name = name.encode("cp437").decode("cp866")
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
    return name.replace("\\", "/")


class Source:
    def __init__(self, path, tmp):
        self.path, self.tmp = path, tmp
        self.zip = None
        if os.path.isfile(path) and zipfile.is_zipfile(path):
            try:
                self.zip = zipfile.ZipFile(path)
            except zipfile.BadZipFile as e:
                raise SourceError("ZIP очилмади: файл бузилган.") from e
        self._db = None

    # ---------- SQLite ----------
    def db(self):
        """SQLite уланиш (фақат ўқиш). Бир марта очилади."""
        if self._db is None:
            self._db = sqlite3.connect(f"file:{self._db_path()}?mode=ro", uri=True)
        return self._db

    def _db_path(self) -> str:
        if self.zip is not None:
            items = [i for i in self.zip.infolist() if not i.is_dir() and i.filename.lower().endswith(DB_EXT)]
            if not items:
                raise SourceError("ZIP ичида .sqlite файл йўқ. TN Qurilish экспортидаги tnqurilish_baza.sqlite керак.")
            item = max(items, key=lambda i: i.file_size)
            if item.file_size > MAX_SQLITE:
                raise SourceError("ZIP ичидаги база жуда катта.")
            out = os.path.join(self.tmp, "tn.sqlite")
            with self.zip.open(item) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
            path = out
        elif os.path.isdir(self.path):
            found = sorted((os.path.join(d, f) for d, _, fs in os.walk(self.path) for f in fs
                            if f.lower().endswith(DB_EXT)), key=os.path.getsize)
            if not found:
                raise SourceError("Папкада .sqlite файл йўқ.")
            path = found[-1]
        else:
            path = self.path
        if not _is_sqlite(path):
            raise SourceError("Бу SQLite база эмас. TN Qurilish экспортидаги tnqurilish_baza.sqlite (ёки шу ZIP) керак.")
        return path

    # ---------- китоб файллари ----------
    def files(self, pattern, ext=(".mht",), folder="") -> list:
        """Номи ``pattern``га мос китоблар: [(файл номи, байтлари)…], ном бўйича тартибда.
        ``folder`` — фақат шу номли папка ичидагилар (масалан «texnik_qism»)."""
        rx = re.compile(pattern, re.I)
        out = []
        if self.zip is not None:
            for info in self.zip.infolist():
                name = zip_name(info)
                base = name.rsplit("/", 1)[-1]
                if info.is_dir() or not base.lower().endswith(ext) or not rx.search(base):
                    continue
                if folder and f"/{folder}/" not in "/" + name:
                    continue
                if info.file_size > MAX_BOOK:
                    raise SourceError(f"«{base}» жуда катта.")
                out.append((base, self.zip.read(info)))
        elif os.path.isdir(self.path):
            for d, _, fs in os.walk(self.path):
                if folder and folder not in os.path.relpath(d, self.path).replace("\\", "/").split("/"):
                    continue
                for f in fs:
                    if f.lower().endswith(ext) and rx.search(f):
                        with open(os.path.join(d, f), "rb") as fh:
                            out.append((f, fh.read()))
        return sorted(out, key=lambda x: x[0])

    def close(self):
        if self._db is not None:
            self._db.close()
        if self.zip is not None:
            self.zip.close()


@contextlib.contextmanager
def open_source(path):
    """``with open_source(path) as src:`` — ``src.db()``, ``src.files(…)``. Файл (.sqlite, ZIP) ёки папка."""
    if not os.path.exists(path):
        raise SourceError("Файл топилмади.")
    tmp = tempfile.mkdtemp(prefix="tnbaza-")
    src = None
    try:
        src = Source(path, tmp)
        yield src
    finally:
        if src is not None:
            src.close()
        shutil.rmtree(tmp, ignore_errors=True)


def require(conn, table: str, columns) -> None:
    """Жадвал ва устунлар борлигини текширади, бўлмаса ``SourceError``."""
    try:
        have = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
    except sqlite3.DatabaseError as e:
        raise SourceError(f"Базани ўқиб бўлмади: {e}") from e
    if not have:
        raise SourceError(f"Файлда «{table}» жадвали йўқ.")
    missing = [c for c in columns if c not in have]
    if missing:
        raise SourceError(f"«{table}» жадвалида устун етишмайди: {', '.join(missing)}.")
