"""gq.lodging_state: 화면의 GetExistingExpenseEntry 문서를 그대로 보내 숙박 명세·날짜를 읽는다.

Concur 에 접속하지 않는다. 응답 모양은 2026-12-10 다섯 번째 실측(response_paths)이다.
"""
import hashlib
import re
from datetime import date
from types import SimpleNamespace

import pytest

from src import concur_graphql as gq
from src import concur_entry_document as doc

# 실측에서 화면이 보낸 변수 12개 (inspect-out/survey5-documents.json 의 variables).
CAPTURED = {'shouldFetchExpenseForm': bool, 'shouldFetchReportExceptions': bool, 'isBondUser': bool,
            'showAttendeeField': bool, 'contextRole': str, 'expenseTypeChangeContext': type(None),
            'userId': str, 'userIdAsID': str, 'reportId': str, 'expenseId': str,
            'reportIdAsID': str, 'expenseIdAsID': str}


def child(value, day, code='LODNG', currency='KRW'):
    return {'id': 'C' + day, 'transactionAmount': {'value': value, 'currencyCode': currency},
            'transactionDate': day, 'expenseType': {'id': 'T1', 'code': code, 'name': 'Hotel'},
            'approvedAmount': None, 'rpeKey': 'k', 'attendeeCount': 0, 'meta': {}}


def answer(items, travel, report_id='R1'):
    return {'employee': {'userId': 'U1', 'contextRole': 'TRAVELER', 'expenseReport': {
        'reportId': report_id, 'entry': {'id': 'E1', 'itemizations': items, 'travel': travel}}}}


TWO_NIGHTS = answer([child(4801, '2026-11-12'), child(4800, '2026-11-13')],
                    {'hotelCheckinDate': '2026-11-12', 'hotelCheckoutDate': '2026-11-14'})
PAGE = SimpleNamespace(context=object())


def _raise(exc):
    raise exc


@pytest.fixture
def sent(monkeypatch):
    box = SimpleNamespace(calls=[], data=TWO_NIGHTS)
    monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))

    def call(ctx, name, query, variables):
        box.calls.append((name, query, variables))
        if isinstance(box.data, Exception):
            raise box.data
        return box.data
    monkeypatch.setattr(gq, 'call', call)
    monkeypatch.setattr(gq, '_TOLD', set())
    return box


def test_document_is_the_captured_one_untouched():
    digest = hashlib.sha256(doc.DOCUMENT.encode()).hexdigest()
    assert digest == doc.SHA256 == 'ce8ca3fd23c2c52b00546626c656a244888ae1a511c867b061093252988226c8'
    assert len(doc.DOCUMENT) == 12976
    assert doc.DOCUMENT.startswith('query GetExistingExpenseEntry($expenseId: String!')


def test_reads_children_and_dates(sent):
    assert gq.lodging_state(PAGE, 'E1') == {
        'checkin': date(2026, 11, 12), 'checkout': date(2026, 11, 14),
        'items': [{'amount': 4801, 'date': date(2026, 11, 12), 'type_code': 'LODNG'},
                  {'amount': 4800, 'date': date(2026, 11, 13), 'type_code': 'LODNG'}]}


def test_sends_the_page_document_with_the_captured_variables(sent):
    gq.lodging_state(PAGE, 'E1')
    (name, query, variables), = sent.calls
    assert name == 'GetExistingExpenseEntry' and query is doc.DOCUMENT
    assert {k: type(v) for k, v in variables.items()} == CAPTURED
    assert variables == {
        'expenseId': 'E1', 'expenseIdAsID': 'E1', 'reportId': 'R1', 'reportIdAsID': 'R1',
        'userId': 'U1', 'userIdAsID': 'U1', 'contextRole': 'TRAVELER',
        'shouldFetchExpenseForm': False, 'shouldFetchReportExceptions': False,
        'isBondUser': False, 'showAttendeeField': False, 'expenseTypeChangeContext': None}
    # 문서가 선언한 변수와 보낸 변수가 같다 - 남거나 빠지는 이름이 없다.
    declared = set(re.findall(r'\$(\w+):', doc.DOCUMENT.split(') {', 1)[0]))
    assert declared == set(variables)


def test_no_itemizations_is_an_empty_list_not_unreadable(sent):
    sent.data = answer([], {'hotelCheckinDate': '2026-11-12', 'hotelCheckoutDate': '2026-11-14'})
    assert gq.lodging_state(PAGE, 'E1')['items'] == []
    sent.data = answer(None, None)                               # 숙박이 아닌 경비: travel null
    assert gq.lodging_state(PAGE, 'E1') == {'checkin': None, 'checkout': None, 'items': []}


def test_values_it_cannot_read_are_none_not_guessed(sent):
    sent.data = answer([child(12.5, '2026-11-12'), child(40, '12/11/2026', currency='THB')],
                       {'hotelCheckinDate': '2026-11-12T00:00:00.000Z', 'hotelCheckoutDate': 'Nov 14'})
    got = gq.lodging_state(PAGE, 'E1')
    assert got['checkin'] == date(2026, 11, 12) and got['checkout'] is None
    assert [(i['amount'], i['date']) for i in got['items']] == [(None, date(2026, 11, 12)), (None, None)]


@pytest.mark.parametrize('data', [
    gq.GraphQLError('GetExistingExpenseEntry 호출이 HTTP 400 를 받았습니다'),
    {}, {'employee': None}, {'employee': {'expenseReport': None}},
    {'employee': {'expenseReport': {'reportId': 'R1', 'entry': None}}},
    answer('x', None), answer([None], None), answer([], None, report_id='R2')])
def test_unreadable_is_none(sent, data):
    sent.data = data
    assert gq.lodging_state(PAGE, 'E1') is None


def test_unknown_session_is_none_and_nothing_is_sent(sent, monkeypatch):
    monkeypatch.setattr(gq, 'ids', lambda page: _raise(gq.NotSent('리포트 ID 없음')))
    assert gq.lodging_state(PAGE, 'E1') is None and gq.lodging_state(PAGE, '') is None
    assert sent.calls == []
