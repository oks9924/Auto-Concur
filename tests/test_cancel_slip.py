"""취소 전표: 거래일시에 날짜만 있고, 당초거래일이 있고, 금액이 음수다 (2026-12 실측).

실제 전표는 올리지 않으므로 pdfplumber 가 돌려줄 글자 위치를 흉내 낸다.
"""
from datetime import date, datetime

import pytest

from src import slip_parser as sp

LEFT, RIGHT = 100.0, 400.0


def _words(cells, amounts):
    words = []
    for i, (left, right) in enumerate(sp.ROWS):
        top = sp.ROW0_TOP + i * sp.ROW_HEIGHT
        for label, x in ((left, LEFT), (right, RIGHT)):
            if label and cells.get(label):
                words.append({"text": cells[label], "top": top, "x0": x})
    for n, value in enumerate(amounts):
        words.append({"text": value, "top": 500.0 + n * 20, "x0": RIGHT})
    return words


@pytest.fixture
def fake_pdf(monkeypatch):
    def use(cells, amounts):
        page = type("Page", (), {"extract_words": lambda self: _words(cells, amounts)})()
        pdf = type("Pdf", (), {"pages": [page], "__enter__": lambda self: self, "__exit__": lambda self, *a: None})()
        monkeypatch.setattr(sp.pdfplumber, "open", lambda path: pdf)
    return use


CANCEL = {"거래일시": "2026/11/11", "취소시당초거래일": "2026/11/10", "승인번호": "00512722",
          "가맹점명": "샘플 호텔예약"}


def test_취소_전표는_날짜만으로_읽는다(fake_pdf):
    fake_pdf(CANCEL, ["-158,560", "0", "0", "-158,560"])
    slip = sp.parse_slip("x.pdf")
    assert slip.transacted_at == datetime(2026, 11, 11) and not slip.has_time
    assert slip.cancelled_from == date(2026, 11, 10) and slip.total == -158560
    assert slip.key == "00512722-취소"           # 원거래와 승인번호가 같아 열쇠를 따로
    assert slip.filename() == "20261111_-158560_00512722.pdf"


def test_보통_전표는_그대로(fake_pdf):
    fake_pdf({"거래일시": "2026/11/10 14:03:22", "승인번호": "00512722"}, ["158,560", "0", "0", "158,560"])
    slip = sp.parse_slip("x.pdf")
    assert slip.transacted_at == datetime(2026, 11, 10, 14, 3, 22) and slip.has_time
    assert slip.cancelled_from is None and slip.key == "00512722"


@pytest.mark.parametrize("cells, amounts", [
    ({**CANCEL, "취소시당초거래일": ""}, ["-1,000", "0", "0", "-1,000"]),   # 당초거래일 없음
    (CANCEL, ["1,000", "0", "0", "1,000"]),                               # 금액이 양수
])
def test_취소가_확실하지_않으면_시각_없이_읽지_않는다(fake_pdf, cells, amounts):
    fake_pdf(cells, amounts)
    with pytest.raises(sp.SlipParseError, match="거래일시"):
        sp.parse_slip("x.pdf")


OVERSEAS = {"거래일시": "2026/11/14", "승인번호": "654448", "가맹점명": "SAMPLE* SUBSCRIPTION",
            "가맹점주소": "UnitedStates"}


def test_해외_결제는_날짜만으로_읽는다(fake_pdf):
    """2026-12-09 실측: 해외 결제 전표는 시각 없이 날짜만 있고 사업자등록번호가 없다."""
    fake_pdf(OVERSEAS, ["30,151", "0", "0", "30,151"])
    slip = sp.parse_slip("x.pdf")
    assert slip.transacted_at == datetime(2026, 11, 14) and not slip.has_time
    assert slip.cancelled_from is None and slip.key == "654448" and slip.total == 30151
    assert slip.filename() == "20261114_30151_654448.pdf"


@pytest.mark.parametrize("cells, amounts", [
    ({**OVERSEAS, "사업자등록번호": "123-45-67890"}, ["30,151", "0", "0", "30,151"]),  # 국내 가맹점
    (OVERSEAS, ["-30,151", "0", "0", "-30,151"]),                                   # 당초거래일 없는 음수
])
def test_해외_결제가_확실하지_않으면_읽지_않는다(fake_pdf, cells, amounts):
    fake_pdf(cells, amounts)
    with pytest.raises(sp.SlipParseError, match="거래일시"):
        sp.parse_slip("x.pdf")


def test_작업지에는_시각_없이_취소로_들어간다(fake_pdf):
    from src import organize
    fake_pdf(CANCEL, ["-158,560", "0", "0", "-158,560"])
    row = organize._row(sp.parse_slip("x.pdf"), "f.pdf")
    assert row["거래시각"] == "" and row["승인번호"] == "00512722-취소"
    assert row["거래유형"] == "취소 (당초 2026-11-10)" and row["금액"] == "-158560"
