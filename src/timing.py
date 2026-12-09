"""경비별 소요 시간. 어디가 느린지 추측하지 않고 로그로 본다. 동작은 바꾸지 않는다."""
from __future__ import annotations

import time
from collections import defaultdict

STEP_NAMES = {
    'inspect': '상세 확인',
    'receipt_row': '영수증 목록',
    'receipt_present': '영수증 확인',
    'attach': '첨부',
    'verify_edit': '입력 확인',
    'apply_edit': '입력 반영',
}


class TimedDriver:
    """드라이버 호출을 그대로 넘기면서 걸린 시간만 단계별로 더한다."""

    def __init__(self, inner, clock=time.monotonic) -> None:
        self._inner, self._clock = inner, clock
        self.spent: dict[str, float] = defaultdict(float)

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if name not in STEP_NAMES or not callable(attr):
            return attr

        def timed(*args, **kwargs):
            start = self._clock()
            try:
                return attr(*args, **kwargs)
            finally:
                self.spent[name] += self._clock() - start
        return timed


class RunClock:
    """경비 하나가 끝날 때마다 한 줄, 실행이 끝나면 합계 한 줄."""

    def __init__(self, driver: TimedDriver, clock=time.monotonic) -> None:
        self.driver, self._clock = driver, clock
        self.started = clock()
        self.current: float | None = None
        self.expenses = 0
        self.totals: dict[str, float] = defaultdict(float)

    def begin(self) -> None:
        self.end()
        self.current = self._clock()
        self.driver.spent.clear()

    def end(self) -> None:
        if self.current is None:
            return
        took = self._clock() - self.current
        self.current = None
        self.expenses += 1
        for name, seconds in self.driver.spent.items():
            self.totals[name] += seconds
        print(f'   (걸린 시간 {took:.1f}초{_parts(self.driver.spent)})')

    def finish(self) -> None:
        self.end()
        took = self._clock() - self.started
        if self.expenses:
            print(f'소요 시간: 전체 {took / 60:.1f}분 · 경비 {self.expenses}건 · 1건당 {took / self.expenses:.1f}초'
                  + _parts(self.totals))


def _parts(spent) -> str:
    parts = [f'{STEP_NAMES[name]} {seconds:.1f}' for name, seconds in
             sorted(spent.items(), key=lambda item: -item[1]) if seconds >= 0.05]
    return (' · ' + ' · '.join(parts)) if parts else ''
