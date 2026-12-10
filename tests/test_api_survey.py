"""Concur API 조사: 쓰지 않고, 값을 남기지 않는다."""
import inspect
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from src import api_survey as s
from src import concur_graphql as gq


def test_survey_never_writes():
    source = Path(s.__file__).read_text(encoding='utf-8')
    assert 'mutation' not in source.split('"""', 2)[2]          # 설명문 밖에 쓰기 작전이 없다
    for name in ('save_fields', 'attach_receipt', 'save_attendees', 'itemize', 'create_mileage', '_write'):
        assert f'gq.{name}' not in source


def test_shape_hides_values_and_shows_relations():
    known = {'userId': 'U' * 40, 'expenseId': 'ABCDEF0123456789ABCD'}
    out = s.shape({'forEmpKey': 'U' * 40, 'name': '홍길동', 'mail': 'a@b.com', 'amount': 48210,
                   'day': '2026-11-20', 'eid': 'ABCDEF0123456789ABCD', 'list': [1, 2]}, known)
    text = json.dumps(out, ensure_ascii=False)
    assert out['forEmpKey'] == '=userId' and out['eid'] == '=expenseId'
    assert '홍길동' not in text and 'a@b.com' not in text and '48210' not in text
    assert out['mail'] == 'str:email' and out['day'] == 'str:date-iso' and out['amount'] == 'int'


def test_error_text_is_scrubbed():
    text = s._clean_error(Exception('bad key 0123456789ABCDEF0123 for kim@x.com amount 48210'))
    assert '0123456789ABCDEF' not in text and 'kim@x.com' not in text and '48210' not in text


def test_slip_match_reports_relation_only():
    slips = [SimpleNamespace(amount=48210, when=date(2026, 11, 20)),
             SimpleNamespace(amount=9000, when=date(2026, 11, 21))]
    assert s.Survey._slip_match(slips, '2026-11-21', 48210) == '금액·날짜(±1일) 일치 1건'
    assert s.Survey._slip_match(slips, '2026-11-25', 48210) == '금액만 일치(날짜 다름)'
    assert s.Survey._slip_match(slips, '2026-11-25', 1) == '일치 없음'


def test_entries_summary_with_fake_api(monkeypatch, tmp_path):
    page = SimpleNamespace(context=None, url='https://eu2.concursolutions.com/nui/expense/reports/R1')
    survey = s.Survey(page, page.url, None, {})
    survey.vars = {'userId': 'U1', 'reportId': 'R1', 'contextRole': 'TRAVELER'}
    survey.ok_fields = ['postedAmount { value currencyCode }', 'attendeeCount']
    entries = [
        {'expenseId': 'P1', 'summary': {'transactionAmount': {'value': 300, 'currencyCode': 'THB'},
                                        'postedAmount': {'value': 11000, 'currencyCode': 'KRW'},
                                        'transactionDate': '2026-11-20', 'expenseType': {'code': 'X', 'name': '식대'},
                                        'vendor': {'description': ''}, 'attendeeCount': 2,
                                        'meta': {'hasItemizations': True}}},
        {'expenseId': 'C1', 'summary': {'parentExpenseId': 'P1', 'transactionAmount': {'value': 300, 'currencyCode': 'THB'}}},
    ]
    monkeypatch.setattr(gq, 'call', lambda ctx, name, q, v: {'reportEntriesDetails': {'reportId': 'R1', 'entries': entries}})
    out = survey.entries_summary()
    assert out['foreign'][0]['postedAmount']['currencyCode'] == 'KRW'
    assert out['blank_vendor'] == 1 and out['itemized'][0]['children'] == 1
    assert '11000' not in json.dumps(out)


def test_survey_is_separate_from_the_program_window():
    """일반 사용자는 run.bat(프로그램 창)만 쓴다. 조사는 survey.bat 으로만 돈다."""
    from src.qt import main_window
    assert 'api_survey' not in inspect.getsource(main_window)
    bat = Path('survey.bat').read_text(encoding='ascii')
    assert '-m src.api_survey' in bat and 'src.qt' not in bat


def test_full_run_against_fake_concur(monkeypatch):
    """모든 절이 예외 없이 도는지(가짜 Concur). 실제 응답 모양은 회사 PC에서 확인한다."""
    monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))
    entries = [{'expenseId': 'M1', 'summary': {
        'transactionAmount': {'value': 5000, 'currencyCode': 'KRW'}, 'transactionDate': '2026-11-20',
        'expenseType': {'code': '01182', 'name': '내부 직원간 식음료'}, 'vendor': {'description': 'X'},
        'attendeeCount': 1, 'meta': {}}}]

    def call(ctx, name, query, variables):
        if name == 'GetExistingExpenseEntry':
            return {'existingExpenseForm': {'mainForm': {'fields': [
                {'id': 'comment', 'label': '코멘트', 'value': {'stringValue': '비밀 코멘트'}},
                {'id': 'custom10', 'label': '숙박 위치', 'options': [{'id': '1', 'value': '국내'}]}]}}}
        if name == 'GetAttendeesByPredictiveSearch':
            return {'attendeesByPredictiveSearch': {'attendees': [{'atnKey': 'K', 'emailAddress': 'me@x.com'}]}}
        return {'reportEntriesDetails': {'reportId': 'R1', 'entries': entries}}
    monkeypatch.setattr(gq, 'call', call)
    response = SimpleNamespace(ok=True, json=lambda: {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}]}})
    ctx = SimpleNamespace(request=SimpleNamespace(post=lambda *a, **k: response))
    page = SimpleNamespace(context=ctx, url='https://eu2.concursolutions.com/nui/expense/reports/R1',
                           on=lambda *a: None, remove_listener=lambda *a: None,
                           goto=lambda *a, **k: None, wait_for_timeout=lambda ms: None)
    monkeypatch.setattr(s.time, 'monotonic', iter(range(0, 10000, 20)).__next__)
    out = s.Survey(page, page.url, None, {'attendee_default': 'me'}).run()
    errors = {k: v for k, v in out.items() if isinstance(v, dict) and 'error' in v}
    assert errors == {}
    assert '비밀 코멘트' not in json.dumps(out, ensure_ascii=False)
    assert out['forms']['01182 · 내부 직원간 식음료']['showAttendeeField=True'][1]['option_labels'] == ['국내']
    assert out['attendee_search']['people'][0]['picked_uniquely'] is True
