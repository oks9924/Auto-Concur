"""C단계 API 우선 드라이버. Concur 에 접속하지 않는다 - GraphQL 호출을 가짜로 바꾼다."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import attach_receipts as ar, concur_graphql as gq, fix_expenses as fx
from src import api_driver
from src.concur_detail import DetailDriver

URL = 'https://eu2.concursolutions.com/nui/expense/reports/R1'
DAY = date(2026, 11, 3)


def entry(eid='E1', when=DAY, amount=9600, vendor='Shop', receipt=False, image='', note=''):
    return gq.Entry(expense_id=eid, when=when, amount=amount, vendor=vendor, expense_type='기타',
                    has_receipt=receipt, receipt_image_id=image, raw_date=str(when), raw_amount=str(amount), note=note)


@pytest.fixture
def api(monkeypatch, tmp_path):
    """가짜 Concur: 목록·상세 폼·쓰기 호출을 기록한다."""
    state = SimpleNamespace(entries=[entry()], calls=[], fail=None, form={
        'businessPurpose': {'stringValue': ''}, 'comment': {'stringValue': ''},
        'expenseType': {'code': 'OTHER', 'id': 'OTHER', 'listItemValue': '기타'}})
    monkeypatch.setattr(gq, '_report_id_of', lambda page: 'R1')
    monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))

    def entries(ctx, rid, uid, role):
        state.calls.append('entries')
        if state.fail == 'read':
            raise gq.GraphQLError('down')
        return list(state.entries)
    monkeypatch.setattr(gq, 'entries', entries)

    def attach(page, eid, path):
        state.calls.append(('attach', eid))
        if state.fail == 'attach-notsent':
            raise gq.NotSent('upload blocked')
        if state.fail == 'attach-maybesent':
            raise gq.MaybeSent('timeout')
        state.entries = [replace_receipt(e, eid) for e in state.entries]
        return 'IMG1'

    def replace_receipt(e, eid):
        if e.expense_id != eid:
            return e
        e.has_receipt, e.receipt_image_id = True, 'IMG1'
        return e
    monkeypatch.setattr(gq, 'attach_receipt', attach)

    def form(page, eid):
        state.calls.append('form')
        return [{'id': k, 'value': v} for k, v in state.form.items()]
    monkeypatch.setattr(gq, 'existing_form_fields', form)

    def save(page, eid, fields):
        state.calls.append(('save', dict(fields)))
        for key, value in fields.items():
            if key == 'expenseTypeId':
                state.form['expenseType'] = {'code': value, 'id': value, 'listItemValue': 'x'}
            else:
                state.form[key] = {'stringValue': value}
        return gq.Saved(eid, False, (), ())
    monkeypatch.setattr(gq, 'save_fields', save)
    page = Mock()
    page.url = URL
    driver = api_driver.ApiDetailDriver(page, URL, tmp_path)
    driver.guard = lambda: None
    # 화면 경로로 갔는지 잡는다
    screen = []
    monkeypatch.setattr(DetailDriver, 'inspect', lambda self, row, reuse=False: screen.append('inspect') or row)
    monkeypatch.setattr(DetailDriver, 'attach', lambda self, s, r: screen.append('attach'))
    monkeypatch.setattr(DetailDriver, 'verify_edit', lambda self, p: screen.append('verify') or True)
    monkeypatch.setattr(fx, 'apply_plan', lambda *a, **k: screen.append('apply_plan') or 'screen')
    state.screen = screen
    return driver, state


def row(**kw):
    base = dict(index=0, when=DAY, amount=9600, text='', expense_id='E1', expense_type='기타', vendor='Shop')
    base.update(kw)
    return ar.Row(**base)


def slip(tmp_path):
    p = tmp_path / 'a.pdf'
    p.write_bytes(b'%PDF')
    return ar.Slip(p, DAY, 9600, 'Shop', 'A')


def test_inspect_reads_api_not_screen(api):
    driver, state = api
    got = driver.inspect(row(when=None, amount=None, vendor=''))
    assert (got.when, got.amount, got.vendor) == (DAY, 9600, 'Shop')
    assert state.screen == []


def test_non_krw_is_held_not_guessed(api):
    driver, state = api
    state.entries = [entry(amount=None, note='KRW가 아님: USD')]
    with pytest.raises(ar.AttachError, match='USD'):
        driver.inspect(row())


def test_read_failure_falls_back_to_screen(api):
    driver, state = api
    state.fail = 'read'
    driver.inspect(row())
    assert state.screen == ['inspect'] and driver.fallbacks == 1


def test_attach_by_api_and_verify_by_image_id(api, tmp_path):
    driver, state = api
    s = slip(tmp_path)
    assert driver.receipt_row(row()).has_receipt is False
    assert driver.receipt_present(row(), s) is False        # 방금 읽은 '없음'
    driver.attach(s, row())
    assert ('attach', 'E1') in state.calls and state.screen == []
    assert driver.receipt_present(row(), s) is True          # 우리가 붙인 IMG1


def test_someone_elses_receipt_is_not_counted_as_ours(api, tmp_path):
    driver, state = api
    state.entries = [entry(receipt=True, image='OTHER')]
    assert driver.receipt_present(row(), slip(tmp_path)) is None


def test_attach_not_sent_falls_back_but_maybe_sent_does_not(api, tmp_path):
    driver, state = api
    state.fail = 'attach-notsent'
    driver.attach(slip(tmp_path), row())
    assert state.screen == ['attach']
    state.screen.clear()
    state.fail = 'attach-maybesent'
    driver._receipt_seen = None
    with pytest.raises(gq.MaybeSent):
        driver.attach(slip(tmp_path), row())
    assert state.screen == []                                # 화면으로 또 하지 않는다


def test_changed_expense_is_not_written(api, tmp_path):
    driver, state = api
    state.entries = [entry(amount=9700)]
    with pytest.raises(ar.AttachError, match='변경'):
        driver.apply_edit(fx.Plan(row(), None, '기타', comment='x'))
    assert not any(isinstance(c, tuple) and c[0] == 'save' for c in state.calls)


def test_edit_saved_and_verified_by_api(api):
    driver, state = api
    plan = fx.Plan(row(), 'PARKG', '주차비', comment='외근 주차')
    assert driver.verify_edit(plan) is False                 # 아직 반영 전
    driver.apply_edit(plan)
    assert ('save', {'expenseTypeId': 'PARKG', 'comment': '외근 주차'}) in state.calls
    assert driver.verify_edit(plan) is True
    assert state.screen == []


def test_attendee_plan_checks_names_on_screen_after_api_fields(api):
    driver, state = api
    plan = fx.Plan(row(), None, '내부 직원간 식음료', comment='회의', attendee='me')
    state.form['comment'] = {'stringValue': '다른 값'}
    assert driver.verify_edit(plan) is False and state.screen == []   # 필드가 다르면 화면까지 안 간다
    state.form['comment'] = {'stringValue': '회의'}
    assert driver.verify_edit(plan) is True and state.screen == ['verify']


def test_missing_form_field_falls_back_to_screen(api):
    driver, state = api
    state.form = {}                                          # 상세 폼에 comment 칸이 없다
    assert driver.verify_edit(fx.Plan(row(), None, '기타', comment='x')) is True
    assert state.screen == ['verify'] and driver.fallbacks == 1


def test_lodging_without_dates_still_held(api):
    driver, state = api
    with pytest.raises(ar.AttachError, match='입실·퇴실'):
        driver.apply_edit(fx.Plan(row(), 'LODNG', '숙박비', comment='x'))
    assert state.calls == []


def test_ids_are_asked_once_per_session(monkeypatch):
    calls = []
    monkeypatch.setattr(gq, '_report_id_of', lambda page: 'R9')
    monkeypatch.setattr(gq, 'identify', lambda ctx, rid: calls.append(rid) or ('U', 'TRAVELER'))
    page = SimpleNamespace(context=object())
    assert gq.ids(page) == gq.ids(page) == ('R9', 'U', 'TRAVELER')
    assert calls == ['R9']


def test_switch_off_uses_screen_driver(monkeypatch):
    monkeypatch.setenv('AUTO_CONCUR_NO_GRAPHQL', '1')
    assert gq.disabled()
