"""어느 경비가 어느 프로젝트인지 — AI가 아니라 프로그램이 정한다.

정하는 순서 (2026-12 사용자 요청):
1. 표의 [프로젝트] 칸에서 사람이 직접 고른 값
2. 날짜를 넣은 일정(시작일~종료일)에 드는 날이면 그 일정의 프로젝트
3. 날짜 없이 넣은 '기본 프로젝트' — 하나만 넣으면 기간 전체가 그 프로젝트
4. 아무것도 없으면 프로젝트 없음 (AI는 프로젝트명을 쓰지 않는다)

AI는 이렇게 정해진 이름을 받아 문장만 쓴다. 그래서 프로젝트가 틀렸다면
일정이나 표의 칸이 틀린 것이고, 원인이 화면에 보인다.

작업지(workbook.json)에는 넣지 않는다. Concur로 가는 칸이 아니기 때문이다.
그 기간 작업 폴더의 ai-plan.json 에 둔다. 줄은 전표 파일명으로 찾는다.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

NAME = "ai-plan.json"
NONE = "(없음)"  # 표에서 '이 줄은 프로젝트 없음'으로 직접 고른 값

SOURCE_LABEL = {"row": "직접 지정", "period": "일정", "default": "기본", "none": "없음"}


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


class Plan:
    def __init__(self, default: str = "", periods=None, rows=None):
        self.default = default.strip()
        self.periods = list(periods or [])   # [{"start","end","project"}], 날짜순
        self.rows = dict(rows or {})         # {전표 파일명: 프로젝트 또는 NONE}

    # --- 파일 ---------------------------------------------------------------
    @classmethod
    def load(cls, folder: Path) -> "Plan":
        try:
            data = json.loads((Path(folder) / NAME).read_text(encoding="utf-8-sig"))
            return cls(str(data.get("default", "")), data.get("periods"), data.get("rows"))
        except (OSError, ValueError, AttributeError):
            return cls()

    def save(self, folder: Path) -> None:
        path = Path(folder) / NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"version": 1, "default": self.default, "periods": self.periods,
                                         "rows": self.rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    # --- 일정 ---------------------------------------------------------------
    def add_period(self, start: str, end: str, project: str) -> None:
        first, last = _day(start), _day(end)
        if not first or not last:
            raise ValueError("시작일과 종료일을 넣어 주세요. 예: 2026-11-03")
        if first > last:
            raise ValueError("종료일은 시작일과 같거나 뒤여야 합니다.")
        if not project.strip():
            raise ValueError("프로젝트를 골라 주세요.")
        for p in self.periods:
            if not (last < _day(p["start"]) or first > _day(p["end"])):
                raise ValueError(f"{p['start']} ~ {p['end']} ({p['project']}) 일정과 날짜가 겹칩니다. "
                                 "먼저 그 일정을 지우거나 날짜를 바꿔 주세요.")
        self.periods.append({"start": first.isoformat(), "end": last.isoformat(), "project": project.strip()})
        self.periods.sort(key=lambda p: p["start"])

    def remove_period(self, index: int) -> None:
        del self.periods[index]

    # --- 줄마다 ---------------------------------------------------------------
    def set_row(self, key: str, value: str) -> None:
        """표에서 고른 값. 빈 값이면 직접 지정을 풀고 일정·기본으로 돌아간다."""
        value = (value or "").strip()
        if value:
            self.rows[key] = value
        else:
            self.rows.pop(key, None)

    def project_for(self, row: dict) -> tuple[str, str]:
        """(프로젝트명 또는 '', 출처: row/period/default/none)."""
        chosen = self.rows.get(str(row.get("파일명", "")))
        if chosen:
            return ("", "row") if chosen == NONE else (chosen, "row")
        when = _day(row.get("거래일"))
        if when:
            for p in self.periods:
                if _day(p["start"]) <= when <= _day(p["end"]):
                    return p["project"], "period"
        if self.default:
            return self.default, "default"
        return "", "none"


def counts(rows: list[dict], plan: Plan, indexes=None) -> dict[str, int]:
    """{프로젝트명: 줄 수}. 프로젝트 없는 줄은 '' 로 센다. 많은 순."""
    indexes = range(len(rows)) if indexes is None else indexes
    out: dict[str, int] = {}
    for i in indexes:
        name = plan.project_for(rows[i])[0]
        out[name] = out.get(name, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def describe(rows: list[dict], plan: Plan, indexes=None) -> str:
    """'모두 A' / 'A 4줄 · B 3줄 · 프로젝트 없음 1줄' 처럼 사람이 읽을 말."""
    found = counts(rows, plan, indexes)
    if not found:
        return ""
    if len(found) == 1:
        (name, _), = found.items()
        return f"모두 '{name}'" if name else "모두 없음"
    return " · ".join(f"'{name}' {n}줄" if name else f"프로젝트 없음 {n}줄" for name, n in found.items())
