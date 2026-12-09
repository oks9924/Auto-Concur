"""조회 기간을 바꾸면 그 기간의 작업 폴더로 바뀐다.

2026-12 사용자 요청: 기간을 바꿔도 지난 작업지가 그대로 떴다 → 시작일_종료일
폴더를 만들어 거기서 작업하고, 같은 기간 폴더가 있으면 거기서 이어서 한다.
"""
import json
from datetime import date

from src.calendar_input import initial_period
from src.work_folder import resolve

NOV = (date(2026, 11, 1), date(2026, 11, 30))
DEC = (date(2026, 12, 1), date(2026, 12, 31))


def _manifest(folder, *dates):
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["파일명,거래일,금액"] + [f"x{i}.pdf,{d},1000" for i, d in enumerate(dates)]
    (folder / "manifest.csv").write_text("\n".join(lines), encoding="utf-8-sig")


def test_없으면_시작일_종료일_이름의_새_폴더(tmp_path):
    assert resolve(tmp_path, *NOV) == tmp_path / "2026-11-01_2026-11-30"


def test_같은_기간_폴더가_있으면_거기서_이어서(tmp_path):
    (tmp_path / "2026-11-01_2026-11-30").mkdir()
    assert resolve(tmp_path, *NOV) == tmp_path / "2026-11-01_2026-11-30"


def test_기간이_다르면_다른_폴더(tmp_path):
    (tmp_path / "2026-11-01_2026-11-30").mkdir()
    assert resolve(tmp_path, date(2026, 11, 28), date(2026, 12, 27)) == tmp_path / "2026-11-28_2026-12-27"
    assert resolve(tmp_path, *DEC) == tmp_path / "2026-12-01_2026-12-31"


def test_예전처럼_바로_쌓인_작업은_기간이_맞으면_그_자리에서(tmp_path):
    _manifest(tmp_path, "2026-11-03", "2026-11-20")
    assert resolve(tmp_path, *NOV) == tmp_path
    # 다른 기간은 섞지 않고 새 폴더로
    assert resolve(tmp_path, *DEC) == tmp_path / "2026-12-01_2026-12-31"


def test_기간_폴더가_생기면_그쪽이_먼저(tmp_path):
    _manifest(tmp_path, "2026-11-03")
    (tmp_path / "2026-11-01_2026-11-30").mkdir()
    assert resolve(tmp_path, *NOV) == tmp_path / "2026-11-01_2026-11-30"


def test_예전_달_폴더는_그_달_전체_기간일_때_연다(tmp_path):
    (tmp_path / "2026-11").mkdir()
    assert resolve(tmp_path, *NOV) == tmp_path / "2026-11"
    assert resolve(tmp_path, date(2026, 11, 1), date(2026, 11, 15)) == tmp_path / "2026-11-01_2026-11-15"


def test_마일리지만_있어도_그_기간으로_본다(tmp_path):
    (tmp_path / "mileage-workbook.json").write_text(
        json.dumps({"version": 1, "rows": [{"date": "2026-11-02"}]}), encoding="utf-8")
    assert resolve(tmp_path, *NOV) == tmp_path


def test_기간_폴더를_골라_두었으면_그_옆에(tmp_path):
    chosen = tmp_path / "2026-11-01_2026-11-30"
    chosen.mkdir()
    assert resolve(chosen, *NOV) == chosen
    assert resolve(chosen, *DEC) == tmp_path / "2026-12-01_2026-12-31"
    assert resolve(tmp_path / "2026-11", *DEC) == tmp_path / "2026-12-01_2026-12-31"


def test_깨진_목록은_무시한다(tmp_path):
    (tmp_path / "manifest.csv").write_bytes(b"\xff\xfe\x00garbage")
    assert resolve(tmp_path, *DEC) == tmp_path / "2026-12-01_2026-12-31"


def test_처음_여는_기간은_지난달():
    assert initial_period({}, date(2026, 12, 9)) == ("2026.11.01", "2026.11.30")
    assert initial_period({}, date(2027, 1, 3)) == ("2026.12.01", "2026.12.31")
    # 마지막에 쓴 기간을 되살리지 않는다
    assert initial_period({"period_from": "2026.08.01", "period_to": "2026.08.31"}, date(2026, 12, 9)) == ("2026.11.01", "2026.11.30")
