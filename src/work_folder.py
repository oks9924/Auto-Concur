"""조회 기간에 맞는 작업 폴더를 고른다.

전표 폴더는 상위 폴더이고, 실제 작업은 조회 기간 '시작일_종료일' 이름의 하위
폴더(예: 2026-11-01_2026-11-30)에서 한다. 같은 이름의 폴더가 있으면 거기서
이어서 하고, 없으면 전표 다운로드 때 새로 만든다. (2026-12 사용자 요청)

그 전 방식으로 해 둔 작업은 옮기지 않고 그대로 연다:
- 전표 폴더에 바로 쌓인 작업(manifest·마일리지): 그 거래일이 모두 조회 기간
  안에 있으면 전표 폴더 자체를 쓴다.
- 달 이름 폴더(2026-11): 조회 기간이 그 달 1일~말일이면 그 폴더를 쓴다.
"""
from __future__ import annotations

import csv
import json
import re
from calendar import monthrange
from datetime import date
from pathlib import Path

MONTH = re.compile(r"\d{4}-\d{2}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
PERIOD = re.compile(r"\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2}")


def period_name(first: date, last: date) -> str:
    return f"{first.isoformat()}_{last.isoformat()}"


def _dates_in(folder: Path) -> set[str]:
    """그 폴더에 바로 들어 있는 작업(전표 목록·마일리지)의 거래일."""
    days: set[str] = set()
    manifest = folder / "manifest.csv"
    if manifest.is_file():
        try:
            with manifest.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    when = (row.get("거래일") or "").strip()[:10]
                    if DAY.fullmatch(when):
                        days.add(when)
        except (OSError, csv.Error, UnicodeDecodeError):
            pass
    mileage = folder / "mileage-workbook.json"
    if mileage.is_file():
        try:
            rows = json.loads(mileage.read_text(encoding="utf-8-sig")).get("rows", [])
            days.update(str(r.get("date", ""))[:10] for r in rows if DAY.fullmatch(str(r.get("date", ""))[:10]))
        except (OSError, ValueError, AttributeError):
            pass
    return days


def _whole_month(first: date, last: date) -> bool:
    return (first.day == 1 and (first.year, first.month) == (last.year, last.month)
            and last.day == monthrange(last.year, last.month)[1])


def resolve(base: Path, first: date, last: date) -> Path:
    """조회 기간 first~last 의 작업 폴더. 아직 없을 수도 있다(다운로드 때 만든다)."""
    base = Path(base)
    if PERIOD.fullmatch(base.name) or MONTH.fullmatch(base.name):
        # 이미 기간·달 폴더를 전표 폴더로 골라 둔 경우: 그 옆에 만든다.
        base = base.parent
    target = base / period_name(first, last)
    if target.is_dir():
        return target
    if _whole_month(first, last):
        month = base / f"{last.year:04d}-{last.month:02d}"
        if month.is_dir():
            return month
    days = _dates_in(base)
    if days and all(first.isoformat() <= d <= last.isoformat() for d in days):
        return base
    return target
