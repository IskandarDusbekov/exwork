"""Fondagi ishchi: navbatdagi papkalarni ochadi va narxlaydi, smetalarni qayta hisoblaydi, нарх базасига
юкланган файлларни ўқийди.

    python manage.py run_worker              # 2 ta oqim, to'xtatilguncha
    python manage.py run_worker --threads 4
    python manage.py run_worker --once       # navbat bo'shaguncha ishlaydi va chiqadi (cron / test uchun)

Bir nechta worker (bir nechta serverda ham) bir vaqtda ishlashi mumkin — har bir loyihani faqat bittasi oladi.
Sayt ``NARXLASH_TASKS=worker`` bilan ishga tushirilishi kerak (aks holda sayt o'zi oqimda ishlaydi).
Ctrl+C — yangi ish olinmaydi, boshlanganlari tugatiladi; ikkinchi Ctrl+C — darhol chiqish
(tugallanmagan ish 5 daqiqadan keyin boshqa worker tomonidan davom ettiriladi)."""
import logging
import os
import signal
import socket
import threading
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.db.models import F
from django.utils import timezone

from jobs import folders, preview, pricing, recalc
from jobs.models import Worker
from narxbaza import intake as narx_intake
from katalog import services as katalog
from rassenka import uploads as rassenka_up
from texnazor import tasks as tn_tasks
from tgbot import smeta as tg_smeta

log = logging.getLogger("jobs.worker")


class Command(BaseCommand):
    help = "Fondagi ishchi: navbatdagi papkalarni ochadi va narxlaydi"

    def add_arguments(self, parser):
        parser.add_argument("--threads", type=int, default=2, help="bir vaqtda nechta loyiha (standart 2)")
        parser.add_argument("--poll", type=float, default=1.0, help="navbat bo'sh bo'lsa necha soniyada tekshiriladi")
        parser.add_argument("--once", action="store_true", help="navbat bo'shaguncha ishlab, chiqadi")

    def handle(self, *args, threads, poll, once, **opts):
        threads = max(1, min(threads, 16))
        self.name = f"{socket.gethostname()}:{os.getpid()}"
        self.stopping = threading.Event()
        self.idle = [False] * threads
        Worker.objects.update_or_create(name=self.name, defaults={
            "last_seen": timezone.now(), "threads": threads, "busy": 0, "done": 0})
        self._install_signals()
        self.stdout.write(f"Worker {self.name}: {threads} та оқим, навбат кутиляпти…")

        pool = [threading.Thread(target=self._loop, args=(i, poll, once), name=f"worker-{i}") for i in range(threads)]
        for t in pool:
            t.start()
        next_check = time.monotonic() + 600  # захира нусха ҳолати — ишга тушгандан 10 дақиқа ўтиб, кейин соатда
        try:
            while any(t.is_alive() for t in pool):
                self._count(last_seen=timezone.now())
                if not once and time.monotonic() >= next_check:
                    next_check = time.monotonic() + 3600
                    self._backup_check()
                close_old_connections()
                for t in pool:
                    t.join(timeout=5)
        finally:
            Worker.objects.filter(name=self.name).delete()
            self.stdout.write(f"Worker {self.name}: тўхтади")

    def _backup_check(self):
        """Нусха эски / синалмаган / бошқа жойда йўқ бўлса — суперфойдаланувчиларга хат (кунига бир марта).
        cron умуман ўрнатилмаган бўлса ҳам хабар келади — worker доим ишлайди."""
        try:
            from panel import backup
            backup.alert()
        except Exception:  # noqa: BLE001 — worker ишдан тўхтамасин
            log.exception("захира нусха текширувида хато")

    def _install_signals(self):
        def on_signal(signum, frame):
            if self.stopping.is_set():
                self.stderr.write("Дарҳол чиқиш")
                os._exit(1)
            self.stdout.write("Тўхтатиляпти: бошланган ишлар тугатилади (яна бир марта — дарҳол чиқиш)")
            self.stopping.set()
        signal.signal(signal.SIGINT, on_signal)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, on_signal)

    def _loop(self, i, poll, once):
        me = f"{self.name}#{i}"
        try:
            while not self.stopping.is_set():
                try:
                    # smetachi ekranda kutayotgan qayta hisob — papkalardan oldin
                    jid = recalc.claim_next(me)
                    if jid is not None:
                        self.idle[i] = False
                        self._recalc(me, jid)
                        continue
                    bid = pricing.claim_next(me)  # «Бошлаш»: smetachi ekranda natijani kutmoqda
                    if bid is not None:
                        self.idle[i] = False
                        self._count(busy=F("busy") + 1)
                        try:
                            pricing.run(bid, me)
                        finally:
                            self._count(busy=F("busy") - 1, done=F("done") + 1)
                        continue
                    sid = tg_smeta.claim_next(me)  # ботга ташланган смета: ўқиш ёки Excel юбориш
                    if sid is not None:
                        self.idle[i] = False
                        self._count(busy=F("busy") + 1)
                        try:
                            tg_smeta.run(sid, me)
                        finally:
                            self._count(busy=F("busy") - 1, done=F("done") + 1)
                        continue
                    oid = tn_tasks.claim_next(me)  # texnazor: yuklangan ofyortani o'qish
                    if oid is not None:
                        self.idle[i] = False
                        self._count(busy=F("busy") + 1)
                        try:
                            tn_tasks.run(oid, me)
                        finally:
                            self._count(busy=F("busy") - 1, done=F("done") + 1)
                        continue
                    iid = narx_intake.claim_next(me)  # нарх базаси: юкланган файл / архивни ўқиш
                    if iid is not None:
                        self.idle[i] = False
                        self._count(busy=F("busy") + 1)
                        try:
                            narx_intake.read_upload(iid, me)
                        finally:
                            self._count(busy=F("busy") - 1, done=F("done") + 1)
                        continue
                    kid = katalog.claim_next(me)  # завод нархлари каталоги: юкланган файлни ўқиш
                    if kid is not None:
                        self.idle[i] = False
                        self._count(busy=F("busy") + 1)
                        try:
                            katalog.read_upload(kid, me)
                        finally:
                            self._count(busy=F("busy") - 1, done=F("done") + 1)
                        continue
                    rid = rassenka_up.claim_next(me)  # расценка базаси: юкланган сметаларни ўқиш
                    if rid is not None:
                        self.idle[i] = False
                        self._count(busy=F("busy") + 1)
                        try:
                            rassenka_up.read_upload(rid, me)
                        finally:
                            self._count(busy=F("busy") - 1, done=F("done") + 1)
                        continue
                    pid = folders.claim_next(me)
                except Exception:  # noqa: BLE001 — база вақтинча банд/узилган: оқим ўлмасин, кейинроқ
                    log.exception("[%s] навбатни олиб бўлмади", me)
                    close_old_connections()
                    self.stopping.wait(max(poll, 1.0))
                    continue
                if pid is None and not once and self._warm():
                    continue  # bo'sh payt: tayyor smetaning ko'rinishi oldindan (ochilganda kutilmasin)
                if pid is None:
                    self.idle[i] = True
                    if once and all(self.idle):
                        return
                    self.stopping.wait(poll)
                    continue
                self.idle[i] = False
                self._count(busy=F("busy") + 1)
                started = time.monotonic()
                self.stdout.write(f"[{me}] {pid} — бошланди")
                try:
                    folders._run(pid, worker=me)
                except Exception:  # noqa: BLE001 — битта иш хатоси worker'ни тўхтатмасин
                    log.exception("[%s] %s — хато", me, pid)
                finally:
                    self._count(busy=F("busy") - 1, done=F("done") + 1)
                self.stdout.write(f"[{me}] {pid} — тугади ({time.monotonic() - started:.1f} с)")
        finally:
            self.idle[i] = True  # чиққан оқим бошқаларнинг «--once» тугашига халал бермасин
            close_old_connections()

    def _warm(self) -> bool:
        try:
            return preview.warm_next()
        except Exception:  # noqa: BLE001 — oqim o'lmasin
            log.exception("кўринишни олдиндан тайёрлаш")
            close_old_connections()
            return False

    def _recalc(self, me, jid):
        self._count(busy=F("busy") + 1)
        started = time.monotonic()
        try:
            recalc.run(jid, me)
        except Exception:  # noqa: BLE001
            log.exception("[%s] қайта ҳисоб %s — хато", me, jid)
        finally:
            self._count(busy=F("busy") - 1, done=F("done") + 1)
        self.stdout.write(f"[{me}] смета {jid} қайта ҳисобланди ({time.monotonic() - started:.1f} с)")

    def _count(self, **fields):
        """Панел учун ҳисоблагич — ёзилмаса ҳам иш тўхтамайди."""
        try:
            Worker.objects.filter(name=self.name).update(**fields)
        except Exception:  # noqa: BLE001
            close_old_connections()
