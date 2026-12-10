"""C단계 API 우선 드라이버. Concur 에 접속하지 않는다 - GraphQL 호출을 가짜로 바꾼다."""
from datetime import date, timedelta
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
        'businessPurpose': {'stringValue': ''}, 'attendees': {'stringValue': ''}, 'comment': {'stringValue': ''},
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


def test_attendees_saved_and_verified_by_api_count(api, monkeypatch):
    driver, state = api
    from src.concur_driver import Driver

    def by_api(self, plan):
        state.calls.append('attendees')
        self.saved_attendees = 2
        return '참석자 2명'
    monkeypatch.setattr(Driver, '_attendees_by_api', by_api)
    plan = fx.Plan(row(), None, '내부 직원간 식음료', comment='회의', attendee='me, kim')
    state.form['comment'] = {'stringValue': '회의'}
    state.form['attendees'] = {'stringValue': ''}             # 참석자를 넣을 수 있는 유형의 폼
    assert driver.verify_edit(plan) is False                  # 이번에 API로 보낸 적 없음 → 저장하게
    driver.apply_edit(plan)
    assert 'attendees' in state.calls
    state.entries[0].attendee_count = 2
    assert driver.verify_edit(plan) is True and state.screen == []
    state.entries[0].attendee_count = 1
    assert driver.verify_edit(plan) is False


def test_attendees_maybe_sent_stays_unverified(api, monkeypatch):
    """보낸 뒤 결과가 다르거나 모르면(AttendeeMismatch) 화면으로 또 넣지 않고, 확인도 '아직 안 됨' 이다 → 확인 필요."""
    driver, state = api
    from src.concur_driver import Driver

    def by_api(self, plan):
        raise gq.AttendeeMismatch(gq.ATTENDEE_HOLD)
    monkeypatch.setattr(Driver, '_attendees_by_api', by_api)
    plan = fx.Plan(row(), None, '내부 직원간 식음료', comment='회의', attendee='me')
    state.form['comment'] = {'stringValue': '회의'}
    state.form['attendees'] = {'stringValue': ''}
    with pytest.raises(gq.AttendeeMismatch):
        driver.apply_edit(plan)
    assert state.screen == []
    state.entries[0].attendee_count = 1                   # 실제로는 들어갔을 수도 있다
    assert driver.verify_edit(plan) is False and state.screen == []


def test_attendees_put_by_screen_are_checked_on_screen(api, monkeypatch):
    driver, state = api
    from src.concur_driver import Driver
    monkeypatch.setattr(Driver, '_attendees_by_api', lambda self, plan: (_ for _ in ()).throw(gq.NotSent('no')))
    plan = fx.Plan(row(), None, '내부 직원간 식음료', comment='회의', attendee='me')
    driver.apply_edit(plan)
    assert 'apply_plan' in state.screen
    state.form['comment'] = {'stringValue': '회의'}
    looked = []
    monkeypatch.setattr(Driver, '_screen_attendee_check', lambda self, p: looked.append(p) or True)
    assert driver.verify_edit(plan) is True and looked == [plan]
    assert 'verify' not in state.screen        # 유형·목적·코멘트는 API로 대조했다 - 화면 유형 콤보를 다시 열지 않는다


# --- 재실행 (2026-12-10): 이전 실행이 API로 참석자까지 저장한 경비 -----------------------------------

def done_meal(state, count, comment='회의'):
    """이전 실행에서 유형·코멘트·참석자 count 명까지 저장된 경비."""
    state.form['expenseType'] = {'code': 'MEALS', 'id': 'MEALS', 'listItemValue': 'Business Meals'}
    state.form['comment'] = {'stringValue': comment}
    state.entries[0].attendee_count = count


def no_attendee_writes(monkeypatch):
    from src.concur_driver import Driver
    sent = []
    monkeypatch.setattr(Driver, '_attendees_by_api', lambda self, plan: sent.append(plan) or '참석자')
    monkeypatch.setattr(Driver, '_screen_attendee_check', lambda self, plan: sent.append('screen') or True)
    return sent


def test_rerun_completed_attendee_expense_is_already_applied_without_writes(api, monkeypatch):
    driver, state = api
    sent = no_attendee_writes(monkeypatch)
    done_meal(state, 2)
    plan = fx.Plan(row(), 'MEALS', '내부 직원간 식음료', comment='회의', attendee='me, kim')
    assert driver.verify_edit(plan) is True
    assert sent == [] and state.screen == []
    assert not [c for c in state.calls if isinstance(c, tuple)]   # 저장·첨부 호출 없음


def test_rerun_with_changed_comment_saves_fields_by_api_and_keeps_attendees(api, monkeypatch):
    driver, state = api
    sent = no_attendee_writes(monkeypatch)
    done_meal(state, 1, comment='예전')
    plan = fx.Plan(row(), 'MEALS', '내부 직원간 식음료', comment='회의', attendee='me')
    assert driver.verify_edit(plan) is False
    done = driver.apply_edit(plan)
    assert ('save', {'expenseTypeId': 'MEALS', 'comment': '회의'}) in state.calls
    assert '참석자 1명 유지' in done
    assert sent == [] and state.screen == []              # 참석자를 다시 보내거나 화면으로 맞추지 않는다
    assert driver.verify_edit(plan) is True


def test_rerun_with_different_attendee_count_is_held_not_edited_on_screen(api, monkeypatch):
    driver, state = api
    sent = no_attendee_writes(monkeypatch)
    done_meal(state, 3)
    plan = fx.Plan(row(), 'MEALS', '내부 직원간 식음료', comment='회의', attendee='me')
    assert driver.verify_edit(plan) is False
    with pytest.raises(ar.AttachError, match='이미 참석자 3명이 있고 작업지는 1명'):
        driver.apply_edit(plan)
    assert sent == [] and state.screen == []
    assert not [c for c in state.calls if isinstance(c, tuple)]   # 유형·코멘트는 이미 같아 보낼 것이 없다


def test_second_run_on_completed_report_is_all_already_applied(api, monkeypatch, tmp_path, capsys):
    """재실행: 이미 다 된 리포트 → 모든 작업 '이미 반영됨', 쓰기 0건, 화면 0번."""
    from src.execution import Task, Journal, execute
    driver, state = api
    sent = no_attendee_writes(monkeypatch)
    done_meal(state, 2)
    state.entries.append(entry(eid='E2', amount=18000))
    state.entries[1].attendee_count = 0
    meal = fx.Plan(row(), 'MEALS', '내부 직원간 식음료', comment='회의', attendee='me, kim')
    transit = fx.Plan(row(expense_id='E2', amount=18000), 'MEALS', '내부 직원간 식음료', comment='회의')
    tasks = [Task(f'k{i}', p.summary(), lambda p=p: driver.apply_edit(p), lambda p=p: driver.verify_edit(p),
                  idempotent=True) for i, p in enumerate((meal, transit))]
    journal = Journal(tmp_path / 'progress.json')
    assert execute(tasks, journal, lambda: None) == 0
    out = capsys.readouterr().out
    assert out.count('이미 반영됨') == 2 and '반영 중' not in out
    assert sent == [] and state.screen == []
    assert not [c for c in state.calls if isinstance(c, tuple)]


def stay(checkin, checkout, amounts):
    """gq.lodging_state 가 돌려주는 모양."""
    return {'checkin': checkin, 'checkout': checkout,
            'items': [{'amount': a, 'date': checkin + timedelta(days=i), 'type_code': 'LODNG'}
                      for i, a in enumerate(amounts)]}


def lodging_api(state, monkeypatch):
    monkeypatch.setattr(gq, 'lodging_fields', lambda page, eid, ci, co, loc, ch: {
        'hotelCheckinDate': ci.isoformat(), 'hotelCheckoutDate': co.isoformat(),
        'custom10': {'listItemId': 'L1', 'value': 'L1'}})
    made = []

    def itemize(page, eid, amounts):
        made.append(amounts)
        state.entries[0].has_itemizations = True
        if 'hotelCheckinDate' in state.form:                 # 앞 단계에서 저장한 날짜로 Concur 가 자식 행을 만든다
            state.lodging = stay(date.fromisoformat(state.form['hotelCheckinDate']['stringValue']),
                                 date.fromisoformat(state.form['hotelCheckoutDate']['stringValue']), amounts)
        return gq.Saved(eid, False, (), ())
    monkeypatch.setattr(gq, 'itemize', itemize)
    state.lodging = None
    monkeypatch.setattr(gq, 'lodging_state', lambda page, eid: state.calls.append('lodging_state') or state.lodging)
    monkeypatch.setattr(gq, 'itemized', lambda page, eid: state.entries[0].has_itemizations)
    state.entries[0].has_itemizations = False
    return made


def test_lodging_all_by_api(api, monkeypatch):
    driver, state = api
    made = lodging_api(state, monkeypatch)
    lodging = fx.Lodging(date(2026, 11, 12), date(2026, 11, 15), '국내', '')
    plan = fx.Plan(row(amount=9600), 'LODNG', '숙박비', comment='출장', lodging=lodging)
    assert driver.verify_edit(plan) is False and state.screen == []   # 유형이 아직 아님 → 숙박 칸 없이도 판정
    driver.apply_edit(plan)
    saves = [c[1] for c in state.calls if isinstance(c, tuple) and c[0] == 'save']
    assert saves[0] == {'expenseTypeId': 'LODNG', 'comment': '출장'}
    assert saves[1]['hotelCheckinDate'] == '2026-11-12' and made == [[3200, 3200, 3200]]
    state.form['custom10'] = {'code': '국내', 'id': 'L1', 'listItemValue': '국내'}
    assert driver.verify_edit(plan) is True and state.screen == []


CHECKIN, CHECKOUT = date(2026, 11, 12), date(2026, 11, 14)   # 2박


def saved_lodging(api, monkeypatch, amount=9601):
    """유형·코멘트·날짜가 이미 저장된 2박 숙박. 명세(state.lodging)만 시험마다 바꾼다."""
    driver, state = api
    lodging_api(state, monkeypatch)
    state.entries[0].amount, state.entries[0].has_itemizations = amount, True
    state.form.update(expenseType={'code': 'LODNG', 'id': 'LODNG', 'listItemValue': '숙박비'},
                      comment={'stringValue': '출장'},
                      hotelCheckinDate={'dateValue': '2026-11-12'}, hotelCheckoutDate={'dateValue': '2026-11-14'})
    plan = fx.Plan(row(amount=amount), 'LODNG', '숙박비', comment='출장', lodging=fx.Lodging(CHECKIN, CHECKOUT, '', ''))
    return driver, state, plan


def test_lodging_verify_reads_children_and_dates_by_api(api, monkeypatch):
    driver, state, plan = saved_lodging(api, monkeypatch)
    assert fx.nightly_split(9601, 2) == [4801, 4800]
    state.lodging = stay(CHECKIN, CHECKOUT, [4801, 4800])
    assert driver.verify_edit(plan) is True and state.screen == []
    assert state.calls.count('lodging_state') == 1
    state.lodging = stay(CHECKIN, CHECKOUT, [4800, 4801])           # 순서만 다른 같은 분할
    assert driver.verify_edit(plan) is True


@pytest.mark.parametrize('amounts', [[9601], [3201, 3200, 3200], []])
def test_lodging_verify_wrong_child_count_is_false(api, monkeypatch, amounts):
    driver, state, plan = saved_lodging(api, monkeypatch)
    state.lodging = stay(CHECKIN, CHECKOUT, amounts)
    assert driver.verify_edit(plan) is False and state.screen == []


@pytest.mark.parametrize('amounts', [[4800, 4800], [5000, 4601], [9600, 1]])
def test_lodging_verify_wrong_split_is_false(api, monkeypatch, amounts):
    driver, state, plan = saved_lodging(api, monkeypatch)
    state.lodging = stay(CHECKIN, CHECKOUT, amounts)
    assert driver.verify_edit(plan) is False


@pytest.mark.parametrize('checkin, checkout', [(date(2026, 11, 11), CHECKOUT), (CHECKIN, date(2026, 11, 15))])
def test_lodging_verify_wrong_dates_is_false(api, monkeypatch, checkin, checkout):
    driver, state, plan = saved_lodging(api, monkeypatch)
    state.lodging = stay(checkin, checkout, [4801, 4800])
    assert driver.verify_edit(plan) is False


def test_lodging_verify_unreadable_is_never_true_by_api(api, monkeypatch):
    """못 읽으면 API 는 '맞다' 고 하지 않는다. 명세가 없으면 반영 전(False), 있으면 화면이 판정한다."""
    driver, state, plan = saved_lodging(api, monkeypatch)
    monkeypatch.setattr(DetailDriver, 'verify_edit', lambda self, p: state.screen.append('verify'))   # 화면도 모름 → None
    state.lodging = None                                             # 상세 질의를 못 읽음, 목록은 '명세 있음'
    assert driver.verify_edit(plan) is None and state.screen == ['verify']
    good = stay(CHECKIN, CHECKOUT, [4801, 4800])
    state.lodging = dict(good, items=[dict(good['items'][0], amount=None), good['items'][1]])   # KRW 아님 등
    assert driver.verify_edit(plan) is None and state.screen == ['verify', 'verify']
    state.lodging = dict(good, checkin=None, items=good['items'][:1])   # 못 읽은 것이 있어도 틀린 것이 있으면 False
    assert driver.verify_edit(plan) is False and len(state.screen) == 2


def test_lodging_verify_unreadable_before_apply_does_not_block_apply(api, monkeypatch):
    """execution 은 반영 전 확인이 None 이면 반영하지 않는다. 명세가 없는 새 숙박은 False 여야 한다."""
    driver, state, plan = saved_lodging(api, monkeypatch)
    state.lodging, state.entries[0].has_itemizations = None, False
    assert driver.verify_edit(plan) is False and state.screen == []
    state.fail = 'read'                                              # 목록도 못 읽으면 화면으로
    monkeypatch.setattr(driver, '_same_expense', lambda row: None)
    assert driver.verify_edit(plan) is True and state.screen == ['verify']


def test_lodging_travel_dates_unreadable_rely_on_the_form_dates(api, monkeypatch):
    driver, state, plan = saved_lodging(api, monkeypatch)
    state.lodging = dict(stay(CHECKIN, CHECKOUT, [4801, 4800]), checkin=None, checkout=None)
    assert driver.verify_edit(plan) is True                          # 날짜는 상세 폼 대조가 이미 맞았다
    state.form['hotelCheckoutDate'] = {'dateValue': '2026-11-15'}
    assert driver.verify_edit(plan) is False


@pytest.mark.parametrize('amounts, shown', [([4800, 4800], '기존 명세(2건)'), ([3201, 3200, 3200], '기존 명세(3건)'),
                                             ([9601], '기존 명세(1건)')])
def test_lodging_existing_itemization_that_differs_is_held_before_any_write(api, monkeypatch, amounts, shown):
    driver, state, plan = saved_lodging(api, monkeypatch)
    made = lodging_api(state, monkeypatch)
    state.entries[0].has_itemizations = True
    state.lodging = stay(CHECKIN, CHECKOUT, amounts)                 # 사람이 다르게 나눠 둔 명세
    assert driver.verify_edit(plan) is False
    state.calls.clear()
    with pytest.raises(ar.AttachError) as held:
        driver.apply_edit(plan)
    assert str(held.value) == f'{shown}가 계획(1박 4,801원·4,800원 × 2박)과 다릅니다 - 직접 확인해 주세요'
    assert made == [] and not [c for c in state.calls if isinstance(c, tuple)] and state.screen == []


def test_lodging_existing_itemization_that_matches_is_kept_and_verified(api, monkeypatch):
    driver, state, plan = saved_lodging(api, monkeypatch)
    made = lodging_api(state, monkeypatch)
    state.entries[0].has_itemizations = True
    state.lodging = stay(CHECKIN, CHECKOUT, [4800, 4801])
    assert '기존 항목별 명세 유지' in driver.apply_edit(plan) and made == []
    assert driver.verify_edit(plan) is True and state.screen == []


def test_lodging_existing_itemization_unreadable_is_not_held(api, monkeypatch):
    driver, state, plan = saved_lodging(api, monkeypatch)
    made = lodging_api(state, monkeypatch)
    state.entries[0].has_itemizations = True
    state.lodging = None
    assert '기존 항목별 명세 유지' in driver.apply_edit(plan) and made == []


def test_lodging_verify_without_nights_does_not_read_children(api, monkeypatch):
    driver, state = api
    lodging_api(state, monkeypatch)
    state.form.update(comment={'stringValue': '출장'}, custom10={'code': '국내', 'id': 'L1', 'listItemValue': '국내'})
    plan = fx.Plan(row(), None, '숙박비', comment='출장', lodging=fx.Lodging(None, None, '국내', ''))
    assert driver.verify_edit(plan) is True and 'lodging_state' not in state.calls


def test_lodging_existing_itemization_is_kept(api, monkeypatch):
    driver, state = api
    made = lodging_api(state, monkeypatch)
    state.entries[0].has_itemizations = True
    lodging = fx.Lodging(date(2026, 11, 12), date(2026, 11, 13), '', '')
    driver.apply_edit(fx.Plan(row(), None, '숙박비', comment='출장', lodging=lodging))
    assert made == []


def test_lodging_partial_failure_is_not_retried_on_screen(api, monkeypatch):
    driver, state = api
    lodging_api(state, monkeypatch)
    monkeypatch.setattr(gq, 'lodging_fields', lambda *a: (_ for _ in ()).throw(gq.NotSent('no custom10')))
    lodging = fx.Lodging(date(2026, 11, 12), date(2026, 11, 13), '국내', '')
    with pytest.raises(ar.AttachError, match='일부만'):
        driver.apply_edit(fx.Plan(row(), 'LODNG', '숙박비', comment='출장', lodging=lodging))
    assert 'apply_plan' not in state.screen


def test_lodging_unknown_itemization_is_not_created(api, monkeypatch):
    driver, state = api
    made = lodging_api(state, monkeypatch)
    monkeypatch.setattr(gq, 'itemized', lambda page, eid: None)
    lodging = fx.Lodging(date(2026, 11, 12), date(2026, 11, 13), '', '')
    with pytest.raises(ar.AttachError, match='명세'):
        driver.apply_edit(fx.Plan(row(), None, '숙박비', lodging=lodging))
    assert made == []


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
    # 다른 세션이 같은 주소를 물려받아도 예전 세션 값을 쓰지 않는다
    other = SimpleNamespace(context=object())
    gq._IDS[(id(other.context), 'R9')] = (object(), 'STALE', 'X')
    assert gq.ids(other) == ('R9', 'U', 'TRAVELER') and calls == ['R9', 'R9']


def test_switch_off_uses_screen_driver(monkeypatch):
    monkeypatch.setenv('AUTO_CONCUR_NO_GRAPHQL', '1')
    assert gq.disabled()


# --- 2026-12-10 실사용 로그 -----------------------------------------------------
def test_foreign_expense_uses_krw_posted_amount(monkeypatch):
    """THB 경비는 transactionAmount 가 현지 통화다. 원화 환산 금액으로 전표와 맞춘다."""
    gq._POSTED['ok'] = None
    item = {'expenseId': 'E1', 'summary': {
        'transactionDate': '2026-11-20', 'transactionAmount': {'value': 1250, 'currencyCode': 'THB'},
        'postedAmount': {'value': 48210, 'currencyCode': 'KRW'}, 'meta': {'hasReceiptImage': False}}}
    sent = []
    monkeypatch.setattr(gq, 'call', lambda ctx, name, query, v: sent.append(query) or
                        {'reportEntriesDetails': {'reportId': 'R1', 'entries': [item]}})
    found = gq.entries(None, 'R1', 'U1', 'TRAVELER')
    assert found[0].amount == 48210 and found[0].foreign == 'THB 1250' and 'postedAmount' in sent[0]


def test_posted_amount_query_refused_falls_back_to_base(monkeypatch, capsys):
    gq._POSTED['ok'] = None
    item = {'expenseId': 'E1', 'summary': {
        'transactionDate': '2026-11-20', 'transactionAmount': {'value': 1250, 'currencyCode': 'THB'}}}

    def call(ctx, name, query, v):
        if 'postedAmount' in query:
            raise gq.GraphQLError('Cannot query field postedAmount')
        return {'reportEntriesDetails': {'reportId': 'R1', 'entries': [item]}}
    monkeypatch.setattr(gq, 'call', call)
    found = gq.entries(None, 'R1', 'U1', 'TRAVELER')
    assert found[0].amount is None and 'KRW가 아님' in found[0].note     # 예전처럼 보류
    assert gq._POSTED['ok'] is False
    gq._POSTED['ok'] = None


def test_attendee_types_try_other_request_shapes(monkeypatch):
    """2026-12-10 실측 순서: {} 10건 -> {forEmpKey: null} 10건 -> {forEmpKey: userId} null."""
    asked = []

    def legacy(page, action, method, data):
        asked.append(data)
        if data.get('forEmpKey'):                  # forEmpKey=userId 를 주면 records 가 null (실측)
            return {'attendee_GetAttendeeTypes': {'records': None}}
        return {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}, {'atnTypeKey': 7, 'isDeleted': 'Y'}]}}
    monkeypatch.setattr(gq, 'legacy', legacy)
    assert gq.attendee_type_keys(None, 'U1') == [3]
    assert asked == [{}]                           # 처음 것이 되면 뒤는 묻지 않는다
    assert [data for _, data in gq._ATTENDEE_TYPE_REQUESTS('U1')] == [{}, {'forEmpKey': None}, {'forEmpKey': 'U1'}]
    asked.clear()
    monkeypatch.setattr(gq, 'legacy', lambda page, action, method, data: (
        asked.append(data), {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 5}] if data else None}})[1])
    assert gq.attendee_type_keys(None, 'U1') == [5]
    assert asked == [{}, {'forEmpKey': None}]      # 빈 요청이 비면 다음 모양으로
    monkeypatch.setattr(gq, 'legacy', lambda *a: {'attendee_GetAttendeeTypes': {'records': []}})
    with pytest.raises(gq.NotSent, match='forEmpKey 없이: 0건 / forEmpKey=null: 0건 / forEmpKey=userId: 0건'):
        gq.attendee_type_keys(None, 'U1')


def test_idempotent_edit_retries_after_needs_review_but_receipt_does_not(tmp_path, capsys):
    from src.execution import Journal, Task, execute
    journal = Journal(tmp_path / 'p.json')
    applied = []
    state = {'done': False}

    def apply_():
        applied.append(1)
        state['done'] = True
    edit = Task('R|E|edit|h', '입력', apply_, lambda: state['done'], idempotent=True)
    receipt = Task('R|E|receipt|h', '영수증', lambda: applied.append('r'), lambda: False)
    journal.set(edit, 'needs_review', '오전 화면 실행 실패')
    journal.set(receipt, 'needs_review', '오전 화면 실행 실패')
    assert execute([edit], journal, lambda: None) == 0 and applied == [1]
    assert journal.state(edit.key) == 'verified'
    assert execute([receipt], journal, lambda: None) == 1 and 'r' not in applied


ATTENDEES = {'id': 'attendees', 'label': 'Attendees', 'control': 'TEXT_AREA', 'dataType': 'STRING', 'isRequired': True}


def test_attendee_plan_is_held_before_any_write_when_form_has_no_attendee_field(api):
    """2026-12-10 실측: 참석자를 넣을 수 있는 유형의 폼에는 `attendees` 칸이 있다. 없으면 쓰기 전에 보류한다."""
    driver, state = api
    del state.form['attendees']                                # 이 유형의 폼에는 참석자 칸이 없다
    with pytest.raises(ar.AttachError, match='이 경비 유형은 참석자 입력란이 없습니다'):
        driver.apply_edit(fx.Plan(row(), None, 'Individual Meals', comment='회의', attendee='me'))
    assert not any(isinstance(c, tuple) and c[0] == 'save' for c in state.calls) and state.screen == []
    # 참석자가 없는 계획은 막지 않는다
    driver.apply_edit(fx.Plan(row(), None, '기타', comment='x'))
    assert ('save', {'comment': 'x'}) in state.calls


def test_attendee_field_present_is_not_held_even_when_link_mode_is_hidden(api, monkeypatch):
    """회귀(fbd4701): attendeesLinkAccessMode 는 참석자가 2명 든 Business Meals 에서도 HIDDEN 이었다.
    그 값으로 막으면 안 된다 - 폼에 attendees 칸이 있으면 참석자를 넣는다."""
    driver, state = api
    from src.concur_driver import Driver
    monkeypatch.setattr(Driver, '_attendees_by_api',
                        lambda self, plan: state.calls.append('attendees') or setattr(self, 'saved_attendees', 1) or '참석자 1명')
    state.form['attendees'] = {'stringValue': ''}
    state.form['attendeesLinkAccessMode'] = 'HIDDEN'           # 있어도 보지 않는다
    assert not hasattr(gq, 'attendees_link_mode') and not hasattr(gq, 'EXISTING_FORM_LINK')
    driver.apply_edit(fx.Plan(row(), None, 'Business Meals (Staff Only) (taxable)', comment='회의', attendee='me'))
    assert 'attendees' in state.calls
    assert gq.has_attendee_field([ATTENDEES]) and not gq.has_attendee_field([{'id': 'comment'}])


@pytest.mark.parametrize('problem', ['unreadable', 'empty'])
def test_attendee_plan_proceeds_when_the_form_cannot_be_read(api, monkeypatch, problem):
    driver, state = api
    from src.concur_driver import Driver
    monkeypatch.setattr(Driver, '_attendees_by_api',
                        lambda self, plan: state.calls.append('attendees') or setattr(self, 'saved_attendees', 1) or '참석자 1명')
    real = gq.existing_form_fields
    asked = []

    def form(page, eid):
        asked.append(eid)
        if len(asked) > 1:
            return real(page, eid)                            # 보류 판단 뒤의 읽기는 평소대로
        if problem == 'unreadable':
            raise gq.NotSent('경비 상세 폼의 입력 칸을 받지 못했습니다')
        return []
    monkeypatch.setattr(gq, 'existing_form_fields', form)
    driver.apply_edit(fx.Plan(row(), None, '기타', comment='회의', attendee='me'))
    assert asked and 'attendees' in state.calls              # 못 읽었으면 전과 같이 진행한다


def test_type_changing_plan_is_not_checked_for_attendee_field(api, monkeypatch):
    """유형을 함께 바꾸는 계획은 바꾼 뒤의 폼을 아직 읽을 수 없다. 지금 폼에 칸이 없다고 막지 않는다."""
    driver, state = api
    from src.concur_driver import Driver
    monkeypatch.setattr(Driver, '_attendees_by_api',
                        lambda self, plan: state.calls.append('attendees') or setattr(self, 'saved_attendees', 1) or '참석자 1명')
    del state.form['attendees']
    driver.apply_edit(fx.Plan(row(), '01182', '내부 직원간 식음료', comment='회의', attendee='me'))
    assert 'attendees' in state.calls


def test_lodging_location_matches_english_option_names(monkeypatch):
    """실측(영어 화면): 숙박 위치 선택지가 Domestic/International 이다. 설정의 국내/해외와 같은 뜻으로 고른다."""
    fields = [{'id': 'custom10', 'label': 'Accommodation Location',
               'options': [{'id': 'D1', 'value': 'Domestic'}, {'id': 'I1', 'value': 'International'}]},
              {'id': 'custom16', 'label': 'Booking channel',
               'options': [{'id': 'H1', 'value': 'Concur (HRS)'}, {'id': 'O1', 'value': 'Others'}]}]
    monkeypatch.setattr(gq, 'existing_form_fields', lambda page, eid: fields)
    got = gq.lodging_fields(None, 'E1', DAY, DAY, '국내', 'Others')
    assert got['custom10'] == {'listItemId': 'D1', 'value': 'D1'} and got['custom16'] == {'listItemId': 'O1', 'value': 'O1'}
    assert gq.lodging_fields(None, 'E1', None, None, '해외')['custom10']['value'] == 'I1'
    assert gq.lodging_fields(None, 'E1', None, None, 'International')['custom10']['value'] == 'I1'
    with pytest.raises(gq.NotSent):
        gq.lodging_fields(None, 'E1', None, None, '화성')            # 모르는 이름은 여전히 멈춘다
    with pytest.raises(gq.NotSent):
        gq.lodging_fields(None, 'E1', None, None, '', '국내')        # 채널에는 그 바꿔 읽기를 쓰지 않는다
