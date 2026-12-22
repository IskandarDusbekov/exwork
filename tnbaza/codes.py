"""Шифрни солиштириш: TN каталогидаги жадвал коди ва сметадаги норма шифри бир хил кўринишга келтирилади.

Бир жадвал турли ёзилади:
* TN каталогида — ``E8-3-1`` (лотин «E», ноллар йўқ);
* сметада — ``Е08-03-001-07``, ``Е0803-001-07`` (кирилл «Е», ноллар билан, охирида — жадвалдаги қатор).

Иккаласи ҳам калитга айланади: ``Е8-3-1``. Сметадаги шифрнинг охирги рақами (қатор) ташлаб юборилади — каталогда
жадвал даражаси бор, қатор йўқ.
"""
import re
from typing import Optional

LETTERS = {"E": "Е", "C": "Ц", "Y": "У"}  # лотин → кирилл (кўриниши бир хил)
_CODE = re.compile(r"^\s*([ЕЦУECY])\s?(\d{1,4})((?:\s*-\s*\d+)*)", re.I)


def numbers(raw) -> Optional[tuple]:
    """«Е0803-001-07» → ("Е", 8, 3, 1, 7). Тўрт хонали бош (0803) — тўплам ва бўлим. Шифр бўлмаса None."""
    m = _CODE.match(str(raw or "").upper())
    if not m:
        return None
    letter = LETTERS.get(m.group(1), m.group(1))
    head = m.group(2)
    rest = [int(x) for x in re.findall(r"\d+", m.group(3))]
    nums = [int(head[:2]), int(head[2:])] if len(head) == 4 else [int(head)]
    return (letter, *nums, *rest)


def key(nums) -> str:
    return nums[0] + "-".join(str(n) for n in nums[1:]) if nums else ""


def table_key(code) -> str:
    """Каталогдаги жадвал коди → калит: «E8-3-1» → «Е8-3-1»."""
    return key(numbers(code))


def rate_table_key(shifr) -> str:
    """Сметадаги шифр → жадвал калити (охирги рақам — қатор, ташланади): «Е08-03-001-07» → «Е8-3-1».
    Жадвалга етмайдиган қисқа шифр (тўплам ва битта рақам) — бўш."""
    nums = numbers(shifr)
    if not nums or len(nums) < 4:
        return ""
    return key(nums[:-1])


def book_key(raw) -> str:
    """Тўплам коди: «E08», «E8», «Ц41», «У1» → «Е08», «Ц41», «У01» (Расценка базасидаги ``Rate.book`` каби)."""
    m = re.match(r"^\s*([ЕЦУECY])\s?(\d{1,3})", str(raw or "").upper())
    if not m:
        return ""
    return LETTERS.get(m.group(1), m.group(1)) + m.group(2).zfill(2)


def res_key(code, name="", category="") -> str:
    """Ресурсни солиштириш калити (ДОПОЛНЕНИЕ ва сметадаги код турлича ёзилади):
    «01940» = «1940», «С 2263» = «2263», «М 45049» = «45049». Меҳнат — номидан: ҳужжатда машинистлар «2»,
    сметада «3» (дастурнинг ўз коди)."""
    up = str(name or "").upper()
    if category == "I" or "ЗАТРАТЫ ТРУДА" in up:
        return "L:3" if "МАШИНИСТ" in up else "L:1"
    digits = re.sub(r"\D", "", str(code or "")).lstrip("0")
    return f"R:{digits}" if digits else "N:" + " ".join(up.split())[:60]
