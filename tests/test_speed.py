"""속도 개선(2026-12-09)이 확인 단계를 빼먹지 않는지 본다.

줄인 것은 '방금 같은 경비에서 읽은 것을 다시 읽는 화면 이동' 뿐이다.
쓰기 뒤의 확인과, 시간이 지났거나 '있음'·모름 이었던 상태는 그대로 다시 읽는다.
"""
import os
from datetime import date
from unittest.mock import Mock

import pytest
from playwright.sync_api import Error, sync_playwright

from src import attach_receipts as ar, fix_expenses as fx
from src import concur_detail as cd
from src.timing import RunClock, TimedDriver

URL = 'https://eu2.concursolutions.com/nui/expense/reports/TEST'


def row():
    return ar.Row(0, date(2026, 11, 3), 9600, '', 'E1', '기타', 'Shop')


def driver(monkeypatch, receipts):
    """receipt_row 가 차례로 돌려줄 영수증 유무. 화면 이동은 세기만 한다."""
    d = cd.DetailDriver(Mock(), URL, None)
    calls = []
    states = iter(receipts)

    def receipt_row(r, tries=30):
        calls.append('list')
        found = ar.Row(0, r.when, r.amount, '', r.expense_id, has_receipt=next(states), receipt_file='a.pdf')
        d._receipt_seen = (r.expense_id, found.has_receipt, cd.time.monotonic())
        return found
    monkeypatch.setattr(d, 'receipt_row', receipt_row)
    monkeypatch.setattr(d, 'open_for_verification', lambda r, reuse=False: calls.append(('detail', reuse)))
    monkeypatch.setattr(cd, 'guard_expense', lambda *a: None)
    monkeypatch.setattr(cd, 'wait_upload_shown', lambda page: None)
    monkeypatch.setattr(fx, '_save_expense', lambda *a, **k: calls.append('save'))
    return d, calls


def test_방금_없음을_읽었으면_첨부_전_확인과_재확인을_건너뛴다(monkeypatch):
    d, calls = driver(monkeypatch, [False, True])
    slip = ar.Slip(Mock(name='a.pdf'), date(2026, 11, 3), 9600, '', 'A')
    slip.path.name = 'a.pdf'
    d.receipt_row(row())                      # _walk 가 먼저 읽는다
    assert d.receipt_present(row(), slip) is False
    d.attach(slip, row())
    assert calls == ['list', ('detail', False), 'save']   # 목록 1번 + 상세 1번
    # 첨부 뒤 확인은 생략하지 않는다: 상세(동일성)와 목록을 새로 읽는다
    assert d.receipt_present(row(), slip) is True
    assert calls[-2:] == [('detail', False), 'list']


def test_오래됐거나_있음이었으면_다시_읽는다(monkeypatch):
    d, calls = driver(monkeypatch, [True, True, True])
    slip = ar.Slip(Mock(), date(2026, 11, 3), 9600, '', 'A')
    slip.path.name = 'a.pdf'
    d.receipt_row(row())
    d.receipt_present(row(), slip)
    assert calls == ['list', ('detail', False), 'list']
    d._receipt_seen = ('E1', False, cd.time.monotonic() - cd.FRESH_SECONDS - 1)
    with pytest.raises(ar.AttachError):         # 오래된 '없음' 은 믿지 않고 다시 읽는다
        d.attach(slip, row())


def test_다른_경비의_값은_쓰지_않는다(monkeypatch):
    d, calls = driver(monkeypatch, [False])
    d._receipt_seen = ('OTHER', False, cd.time.monotonic())
    assert d._fresh_receipt(row()) is None


def test_입력_반영은_방금_읽은_상세_화면을_다시_열지_않는다(monkeypatch):
    d, calls = driver(monkeypatch, [])
    plan = fx.Plan(row(), None, '기타', comment='x')
    monkeypatch.setattr(cd.Driver, 'verify_edit', lambda self, p: False)
    monkeypatch.setattr(cd, '_on_expense', lambda page, url, eid: True)
    monkeypatch.setattr(fx, 'apply_plan', lambda *a, **k: 'ok')
    assert d.verify_edit(plan) is False
    d.apply_edit(plan)
    assert calls == [('detail', True)]
    d.apply_edit(plan)                           # 쓴 뒤에는 다시 연다
    assert calls[-1] == ('detail', False)


def test_화면을_떠났으면_다시_연다(monkeypatch):
    d, calls = driver(monkeypatch, [])
    plan = fx.Plan(row(), None, '기타', comment='x')
    monkeypatch.setattr(cd.Driver, 'verify_edit', lambda self, p: False)
    monkeypatch.setattr(cd, '_on_expense', lambda page, url, eid: False)
    monkeypatch.setattr(fx, 'apply_plan', lambda *a, **k: 'ok')
    d.verify_edit(plan)
    d.apply_edit(plan)
    assert calls == [('detail', False)]


def test_경비별_소요_시간을_찍는다(capsys):
    now = [0.0]
    inner = Mock()
    inner.inspect.side_effect = lambda *a: now.__setitem__(0, now[0] + 2.0)
    inner.attach.side_effect = lambda *a: now.__setitem__(0, now[0] + 5.0)
    timed = TimedDriver(inner, clock=lambda: now[0])
    clock = RunClock(timed, clock=lambda: now[0])
    clock.begin()
    timed.inspect('r')
    timed.attach('s', 'r')
    now[0] += 1.0
    clock.finish()
    out = capsys.readouterr().out
    assert '(걸린 시간 8.0초 · 첨부 5.0 · 상세 확인 2.0)' in out
    assert '경비 1건 · 1건당 8.0초' in out
    assert timed.guard is inner.guard            # 재지 않는 호출은 그대로 넘긴다


# --- 합성 화면 ---------------------------------------------------------------
@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch(headless=True, executable_path=os.getenv('AUTO_CONCUR_TEST_BROWSER'))
        except Error as exc:
            if os.getenv('CI'):
                raise
            pytest.skip(str(exc))
        yield b
        b.close()


@pytest.fixture
def page(browser):
    p = browser.new_page()
    yield p
    p.close()


DETAIL = '''<input id="transactionDate-input" value="2026-11-03" placeholder="YYYY-MM-DD">
<input id="transactionAmount" value="9600"><input id="vendorName" value="Shop">
<input name="transactionCurrencyName" value="KRW">'''


def test_같은_상세_화면이면_다시_불러오지_않는다(page):
    loads = []

    def serve(route):
        loads.append(route.request.url)
        route.fulfill(status=200, content_type='text/html', body=DETAIL)
    page.route('**/*', serve)
    page.goto(URL)
    loads.clear()
    seed = ar.Row(0, None, None, '', 'E1')
    cd.read_detail(page, URL, seed, timeout_ms=2500)
    cd.read_detail(page, URL, seed, timeout_ms=2500, reuse=True)
    assert len(loads) == 1
    cd.read_detail(page, URL, seed, timeout_ms=2500)
    assert len(loads) == 2


def test_업로드가_보이면_바로_넘어간다(page):
    page.set_content('<div></div><script>setTimeout(() => document.body.insertAdjacentHTML('
                     '"beforeend", \'<button data-nuiexp="receipt-viewer__open">열기</button>\'), 200)</script>')
    start = cd.time.monotonic()
    cd.wait_upload_shown(page)
    assert cd.time.monotonic() - start < 2.0


def test_업로드가_안_보이면_예전처럼_최대_3초(page):
    page.set_content('<div></div>')
    start = cd.time.monotonic()
    cd.wait_upload_shown(page, cap_ms=600)
    assert 0.5 < cd.time.monotonic() - start < 2.0
