"""Ўлчам ва тиниш белгиси бошқача ёзилган ном — аниқ мослик; ўлчами бошқа — йўқ."""
import pytest

from core.matcher import AMBIGUOUS, EXACT, FUZZY, NOT_FOUND, ResourceIndex
from core.normalize import norm_name, norm_unit


def _match(res, name, unit="м", fold=True):
    by_unit = {}
    for n, u, p in res:
        by_unit.setdefault(norm_unit(u), {})[norm_name(n)] = p
    index = ResourceIndex(by_unit)
    index.fold = fold
    return index.match(norm_name(name), norm_unit(unit), 0.95)


@pytest.mark.parametrize("name", ["КАБЕЛЬ-КАНАЛ 60*20", "КАБЕЛЬ-КАНАЛ 60/20", "КАБЕЛЬ-КАНАЛ 60 х 20", "Кабель канал 60×20"])
def test_size_sign_is_the_same_resource(name):
    m = _match([("КАБЕЛЬ-КАНАЛ 60X20", "М", 100), ("КАБЕЛЬ-КАНАЛ 60X25", "М", 200)], name)
    assert (m.status, m.price) == (EXACT, 100)


def test_brackets_and_slashes():
    assert _match([("КРЕПЛЕНИЕ ТРУБ (КЛИПСЫ) Д-15ММ", "ШТ", 5)], "КРЕПЛЕНИЕ ТРУБ /КЛИПСЫ/ Д-15ММ", "шт").status == EXACT


def test_other_size_unit_or_two_prices_stay_for_the_user():
    res = [("КОРОБ 60X20", "М", 100)]
    assert _match(res, "КОРОБ 60*25").status in (FUZZY, NOT_FOUND)
    assert _match(res, "КОРОБ 60*20", "шт").status != EXACT  # бирлиги бошқа
    assert _match(res, "КОРОБ 60*20", fold=False).status != EXACT  # эски (compat) режим ўзгармаган
    two = [("КОРОБ 60X20", "М", 100), ("КОРОБ 60-20", "М", 150)]
    assert _match(two, "КОРОБ 60*20").status in (FUZZY, AMBIGUOUS, NOT_FOUND)
    assert _match([(n, u, 100) for n, u, _p in two], "КОРОБ 60*20").status == EXACT  # нархи бир хил — фарқи йўқ
