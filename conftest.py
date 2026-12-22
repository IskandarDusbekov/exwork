import pytest


@pytest.fixture(autouse=True)
def _staff_2fa_off(request):
    """Panel testlari xodimni ``force_login`` qiladi — ikki bosqichli kirish faqat ``@pytest.mark.staff_2fa`` testlarda."""
    if request.node.get_closest_marker("staff_2fa"):
        yield
        return
    from django.conf import settings
    old = getattr(settings, "NARXLASH_STAFF_2FA", True)
    settings.NARXLASH_STAFF_2FA = False
    yield
    settings.NARXLASH_STAFF_2FA = old


@pytest.fixture(autouse=True)
def _botcheck_off(request):
    """Ro'yxat formasini yuboradigan testlar sahifani ochmasdan POST qiladi — bot tekshiruvi faqat
    ``@pytest.mark.botcheck`` testlarda."""
    if request.node.get_closest_marker("botcheck"):
        yield
        return
    from django.conf import settings
    old = getattr(settings, "NARXLASH_FORM_BOTCHECK", True)
    settings.NARXLASH_FORM_BOTCHECK = False
    yield
    settings.NARXLASH_FORM_BOTCHECK = old


@pytest.fixture(autouse=True)
def _no_convert_cache(monkeypatch):
    """Testлар ўгириш кешини (``NARXLASH_CONVERT_CACHE``) ишлатмайди — бир тестнинг ўгиргани бошқасига ўтмасин.
    Кешнинг ўзи ``core/tests/test_convert.py`` да ``set_cache`` билан текширилади."""
    from core import convert
    monkeypatch.setattr(convert, "_CACHE_DIR", None)


@pytest.fixture(autouse=True)
def _recalc_inline(request, monkeypatch):
    """Testlarda smetani qayta hisoblash shu jarayonda, darhol (fondagi oqim test tranzaksiyasini ko'rmaydi).
    Navbatning o'zini tekshiradigan test ``@pytest.mark.recalc_queue`` bilan belgilanadi."""
    if request.node.get_closest_marker("recalc_queue"):
        return
    try:
        from jobs import recalc
    except Exception:  # noqa: BLE001 — Django sozlanmagan (core testlari)
        return
    monkeypatch.setattr(recalc, "start", recalc.run_now)
    from jobs import fastpatch
    monkeypatch.setattr(fastpatch, "start_warm", fastpatch.warm_now)  # ямашдан кейинги кўриниш ҳам шу ерда
    from jobs import pricing
    monkeypatch.setattr(pricing, "start", pricing.run_now)  # «Бошлаш» — testda shu so'rov ichida narxlanadi
    from texnazor import tasks as tn_tasks
    monkeypatch.setattr(tn_tasks, "start", lambda obj_id: None)  # ofyorta testda ``tasks.run_now`` bilan o'qiladi
