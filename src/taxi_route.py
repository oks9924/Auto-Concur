"""택시 경비의 이동 구간(집·호텔·출장지)을 정해 코멘트를 쓴다.

카드 전표에는 출발지·도착지가 없고 날짜·시각뿐이다. 그래서 섞는다
(2026-12 사용자 결정):
- 프로그램이 사실을 정리한다: 전날 밤·오늘 밤 호텔에서 자는지(숙박비의
  입실·퇴실), 그날 몇 번째 택시인지, 출장지 이름, 아래 규칙대로의 구간.
- AI가 그걸 보고 출발·도착을 고른다(하루 여러 번 탄 날처럼 애매한 경우).
- 프로그램이 확인한다: 집·호텔·출장지가 아닌 곳이거나 출발=도착이면 버린다.
  코멘트 문구는 프로그램이 같은 모양으로 쓴다.
요청 사항: 집↔출장지 / 호텔↔출장지 구분, 방향 구분, 출장지 이름, 사무실은 안 본다.

규칙(AI에게 '규칙대로라면'으로 함께 준다):
- 오후 2시 전 = 가는 길(→ 출장지), 그 뒤 = 오는 길(출장지 →)
- 가는 길의 출발: 그날 아침 호텔에 있었으면(숙박 중간날·퇴실날) 호텔, 아니면 집
- 오는 길의 도착: 그날 밤 호텔에 묵으면(입실날·숙박 중간날) 호텔, 아니면 집
- 출장지: 그 줄의 프로젝트에 적어 둔 출장지, 없으면 '출장지'
- 시각이 없으면 규칙으로는 정하지 않는다(사진 영수증 등).
"""
from __future__ import annotations

from datetime import date

from .date_input import parse_date
from .expense_policy import LODGING_TYPE

TURN = "14:00"   # 이 시각 전이면 가는 길
HOME, HOTEL, SITE = "집", "호텔", "출장지"
# 카드 전표의 택시 가맹점 이름에 흔히 들어가는 말
TAXI_WORDS = ("택시", "카카오모빌리티", "카카오T", "카카오 T", "우티", "타다", "운수")


def is_taxi(row: dict) -> bool:
    kind = str(row.get("경비유형", "")).strip()
    if kind and not (kind.startswith("대중교통") or "택시" in kind):
        return False
    name = f"{row.get('가맹점명', '')} {row.get('매장명', '')}"
    return any(word in name for word in TAXI_WORDS)


def stays(rows: list[dict]) -> list[tuple[date, date]]:
    """작업지의 숙박비 줄에서 (입실, 퇴실). 날짜가 비었으면 뺀다."""
    out = []
    for row in rows:
        if LODGING_TYPE not in str(row.get("경비유형", "")):
            continue
        year = parse_date(row.get("거래일"))
        year = year.year if year else None
        first, last = parse_date(row.get("입실날짜"), year), parse_date(row.get("퇴실날짜"), year)
        if first and last and first < last:
            out.append((first, last))
    return out


def lodging_without_dates(rows: list[dict]) -> int:
    """입실·퇴실이 비어 있는 숙박비 줄 수. 그 숙박은 택시 판단에 못 쓴다."""
    return sum(1 for r in rows if LODGING_TYPE in str(r.get("경비유형", ""))
               and not (parse_date(r.get("입실날짜")) and parse_date(r.get("퇴실날짜"))))


def route(row: dict, stayed: list[tuple[date, date]], site: str = "") -> tuple[str, str] | None:
    """(출발, 도착). 정할 수 없으면 None."""
    when = parse_date(row.get("거래일"))
    clock = str(row.get("거래시각", "")).strip()[:5]
    if not when or len(clock) < 4:
        return None
    site = site.strip() or SITE
    if clock.zfill(5) < TURN:
        slept_there = any(first < when <= last for first, last in stayed)   # 어젯밤 호텔
        return (HOTEL if slept_there else HOME), site
    sleeps_there = any(first <= when < last for first, last in stayed)      # 오늘 밤 호텔
    return site, (HOTEL if sleeps_there else HOME)


def comment(origin: str, destination: str) -> str:
    return f"택시 ({origin} → {destination})"


def facts(rows: list[dict], index: int, stayed, site: str) -> dict:
    """AI에게 넘길 그 택시의 사실. 판단(구간 고르기)은 AI가, 사실 정리는 프로그램이."""
    row = rows[index]
    when = parse_date(row.get("거래일"))
    same_day = sorted((str(r.get("거래시각", ""))[:5], i) for i, r in enumerate(rows)
                      if is_taxi(r) and parse_date(r.get("거래일")) == when)
    order = next((n for n, (_, i) in enumerate(same_day, 1) if i == index), 1)
    rule = route(row, stayed, site)
    return {
        "전날밤_호텔에서_잠": bool(when and any(first < when <= last for first, last in stayed)),
        "오늘밤_호텔에서_잠": bool(when and any(first <= when < last for first, last in stayed)),
        "그날_택시": f"{len(same_day)}번 중 {order}번째",
        "고를_수_있는_장소": [HOME, HOTEL, site.strip() or SITE],
        "규칙대로라면": f"{rule[0]} → {rule[1]}" if rule else "시각이 없어 모름",
    }


def check(origin, destination, site: str) -> str | None:
    """AI가 고른 구간이 허용된 장소끼리면 코멘트, 아니면 None."""
    allowed = {HOME, HOTEL, site.strip() or SITE}
    origin, destination = str(origin or "").strip(), str(destination or "").strip()
    if origin in allowed and destination in allowed and origin != destination:
        return comment(origin, destination)
    return None
