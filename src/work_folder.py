"""조회 기간에 맞는 작업 폴더를 고른다.

전에는 조회 기간이 전표 다운로드에만 쓰이고, 작업지·마일리지·Concur 반영·
검증 기록은 전표 폴더를 그대로 읽었다. 그래서 기간을 12월로 바꿔도 같은
폴더에 있는 11월 작업지가 그대로 떴고, 12월 전표를 받으면 11월 전표와 한
폴더에 섞여 작업지 생성이 둘을 합쳐 읽었다. (2026-12 사용자 보고)

이제 전표 폴더는 '상위 폴더'이고, 실제 작업은 조회 기간 종료일이 속한 달의
하위 폴더(예: 2026-12)에서 한다. 종료일 기준인 까닭: 카드 결제 주기처럼
11/28~12/27 을 12월분으로 올리는 경우에도 12월 폴더로 가야 한다.

파일은 옮기지 않는다. 예전처럼 전표 폴더에 바로 쌓아 둔 달의 작업이 있으면
(그 달 하위 폴더가 아직 없을 때) 전표 폴더 자체를 그 달의 작업 폴더로 쓴다.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import date
from pathlib import Path

MONTH = re.compile(r"\d{4}-\d{2}")


def month_key(last: date) -> str:
    return f"{last.year:04d}-{last.month:02d}"


def _months_in(folder: Path) -> set[str]:
    """그 폴더에 바로 들어 있는 작업(전표 목록·마일리지)이 어느 달 것인지."""
    months: set[str] = set()
    manifest = folder / "manifest.csv"
    if manifest.is_file():
        try:
            with manifest.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    when = (row.get("거래일") or "").strip()
                    if MONTH.match(when):
                        months.add(when[:7])
        except (OSError, csv.Error, UnicodeDecodeError):
            pass
    mileage = folder / "mileage-workbook.json"
    if mileage.is_file():
        try:
            rows = json.loads(mileage.read_text(encoding="utf-8-sig")).get("rows", [])
            months.update(str(r.get("date", ""))[:7] for r in rows if MONTH.match(str(r.get("date", ""))))
        except (OSError, ValueError, AttributeError):
            pass
    return months


def resolve(base: Path, last: date) -> Path:
    """조회 기간 종료일 `last` 의 작업 폴더."""
    base = Path(base)
    key = month_key(last)
    if MONTH.fullmatch(base.name):
        # 이미 월 폴더(…\\2026-11)를 전표 폴더로 골라 둔 경우: 그 옆에 만든다.
        base = base.parent
    target = base / key
    if target.is_dir():
        return target
    if key in _months_in(base):
        return base
    return target
