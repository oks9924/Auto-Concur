"""조회 기간을 바꾸면 그 달의 작업 폴더로 바뀐다 (2026-12 사용자 보고:
기간을 12월로 바꿔도 11월 작업지가 그대로 떴다)."""
import json
from datetime import date

from src.work_folder import resolve


def _manifest(folder, *dates):
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["파일명,거래일,금액"] + [f"x{i}.pdf,{d},1000" for i, d in enumerate(dates)]
    (folder / "manifest.csv").write_text("\n".join(lines), encoding="utf-8-sig")


def test_새_달은_하위_폴더(tmp_path):
    assert resolve(tmp_path, date(2026, 12, 8)) == tmp_path / "2026-12"


def test_달마다_다른_폴더(tmp_path):
    (tmp_path / "2026-11").mkdir()
    (tmp_path / "2026-12").mkdir()
    assert resolve(tmp_path, date(2026, 11, 30)) == tmp_path / "2026-11"
    assert resolve(tmp_path, date(2026, 12, 31)) == tmp_path / "2026-12"


def test_종료일의_달을_따른다(tmp_path):
    # 11/28~12/27 처럼 걸친 기간은 12월분
    assert resolve(tmp_path, date(2026, 12, 27)) == tmp_path / "2026-12"


def test_예전처럼_바로_쌓인_그_달_작업은_그_자리에서(tmp_path):
    _manifest(tmp_path, "2026-11-03", "2026-11-20")
    assert resolve(tmp_path, date(2026, 11, 30)) == tmp_path
    # 다른 달은 섞지 않고 하위 폴더로
    assert resolve(tmp_path, date(2026, 12, 8)) == tmp_path / "2026-12"


def test_하위_폴더가_생기면_그쪽이_먼저(tmp_path):
    _manifest(tmp_path, "2026-11-03")
    (tmp_path / "2026-11").mkdir()
    assert resolve(tmp_path, date(2026, 11, 30)) == tmp_path / "2026-11"


def test_마일리지만_있어도_그_달로_본다(tmp_path):
    (tmp_path / "mileage-workbook.json").write_text(
        json.dumps({"version": 1, "rows": [{"date": "2026-11-02"}]}), encoding="utf-8")
    assert resolve(tmp_path, date(2026, 11, 30)) == tmp_path


def test_월_폴더를_골라_두었으면_그_옆에(tmp_path):
    month = tmp_path / "2026-11"
    _manifest(month, "2026-11-03")
    assert resolve(month, date(2026, 11, 30)) == month
    assert resolve(month, date(2026, 12, 8)) == tmp_path / "2026-12"


def test_깨진_목록은_무시한다(tmp_path):
    (tmp_path / "manifest.csv").write_bytes(b"\xff\xfe\x00garbage")
    assert resolve(tmp_path, date(2026, 12, 8)) == tmp_path / "2026-12"
