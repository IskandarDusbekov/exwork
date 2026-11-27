""".xls ўгирувчиларни ҳақиқий файлларда солиштириш: LibreOffice (асос) ва Gnumeric — вақти ва натижа фарқи.

    deploy/manage.sh compare_converters                 # media/ даги охирги 10 та ҳар хил .xls
    deploy/manage.sh compare_converters --limit 30
    deploy/manage.sh compare_converters --path a.xls b.xls

Gnumeric'ни ёқишдан (``NARXLASH_CONVERTER=gnumeric``) олдин: қийматлар, формулалар, бирлашган катаклар,
услублар, устун эни / қатор баландлиги фарқи ва нарх базаси ўқийдиган қаторлар бир хилми. Кеш ишлатилмайди."""
import hashlib
import tempfile
import time
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from core import convcompare, convert


class Command(BaseCommand):
    help = ".xls: LibreOffice ва Gnumeric натижаларини солиштириш"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=10, help="media/ дан нечта файл (энг янгилари)")
        parser.add_argument("--path", nargs="*", default=[], help="аниқ файллар")
        parser.add_argument("--samples", type=int, default=2, help="ҳар фарқ туридан нечта мисол")

    def _files(self, limit):
        seen, out = set(), []
        files = sorted(Path(settings.MEDIA_ROOT).rglob("*.xls"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files:
            if p.suffix.lower() != ".xls" or not p.is_file():
                continue
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            out.append(p)
            if len(out) >= limit:
                break
        return out

    def handle(self, *args, limit, path, samples, **opts):
        convert.set_cache(None)  # ҳалол ўлчаш: ҳар файл ҳақиқатан ўгирилади
        gn = convert.find_ssconvert()
        so = convert.find_soffice()
        files = [Path(p) for p in path] if path else self._files(limit)
        if not files:
            self.stdout.write("Файл топилмади")
            return
        total, t_lo, t_gn, same_rows = Counter(), 0.0, 0.0, 0
        for i, f in enumerate(files, 1):
            self.stdout.write(f"\n[{i}/{len(files)}] {f.name} ({f.stat().st_size // 1024} КБ) — {f.parent}")
            with tempfile.TemporaryDirectory(prefix="cmpconv_") as d:
                d = Path(d)
                (d / "lo").mkdir()
                (d / "gn").mkdir()
                try:
                    t = time.monotonic()
                    a = convert._convert_libreoffice(so, f, d / "lo", 300)
                    tl = time.monotonic() - t
                except Exception as e:  # noqa: BLE001
                    self.stdout.write(f"  LibreOffice ўгира олмади: {e}")
                    continue
                try:
                    t = time.monotonic()
                    b = convert._convert_gnumeric(gn, f, d / "gn", 300)
                    tg = time.monotonic() - t
                except Exception as e:  # noqa: BLE001
                    self.stdout.write(f"  LibreOffice {tl:.1f} с · Gnumeric ўгира олмади: {e}")
                    total["gnumeric_failed"] += 1
                    continue
                t_lo += tl
                t_gn += tg
                r = convcompare.compare(a, b, samples)
                rows = self._rows_equal(a, b)
                same_rows += rows
                diff = {k: v for k, v in r["diff"].items() if v}
                total.update(r["diff"])
                total["files"] += 1
                sheets = "" if r["sheets"][0] == r["sheets"][1] else f" · листлар: {r['sheets'][0]} ≠ {r['sheets'][1]}"
                self.stdout.write(f"  LibreOffice {tl:.1f} с · Gnumeric {tg:.1f} с · {r['cells']} катак · "
                                  f"нарх базаси қаторлари {'бир хил' if rows else 'ФАРҚЛИ'}{sheets}")
                self.stdout.write("  фарқ: " + (", ".join(f"{k}={v}" for k, v in diff.items()) if diff else "йўқ ✓"))
                for k, items in r["samples"].items():
                    for sheet, ref, x, y in items:
                        self.stdout.write(f"    {k:7} «{sheet}»!{ref}: LO={x!r:.60} · GN={y!r:.60}")
        n = total.pop("files", 0)
        self.stdout.write(f"\nЖАМИ: {n} та файл · LibreOffice {t_lo:.1f} с · Gnumeric {t_gn:.1f} с · "
                          f"нарх базаси қаторлари бир хил: {same_rows}/{n}")
        self.stdout.write("Фарқлар: " + (", ".join(f"{k}={v}" for k, v in sorted(total.items())) or "йўқ"))

    def _rows_equal(self, a, b) -> bool:
        from narxbaza.services import file_rows

        def key(rows):
            out = []
            for r in rows:
                try:
                    p = round(float(r["price"]), 4)
                except (TypeError, ValueError):
                    p = r["price"]
                out.append((r["sheet"], r["row"], str(r["name"]).strip(), str(r["unit"]).strip(), p, r["category"]))
            return out
        try:
            return key(file_rows(a, "excel")) == key(file_rows(b, "excel"))
        except Exception:  # noqa: BLE001
            return False
