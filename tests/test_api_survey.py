"""Concur API 조사: 쓰지 않고, 값을 남기지 않는다."""
import inspect
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import itertools

import pytest

from src import api_survey as s
from src import api_survey_testdata as td
from src import concur_graphql as gq
from src import console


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


def entry(eid, code, name, count=0, currency='KRW', value=5000, **meta):
    return {'expenseId': eid, 'summary': {
        'transactionAmount': {'value': value, 'currencyCode': currency}, 'transactionDate': '2026-11-20',
        'expenseType': {'code': code, 'name': name}, 'vendor': {'description': 'X'},
        'attendeeCount': count, 'meta': meta}}


def flat(*rows):
    return [dict(r['summary'], expenseId=r['expenseId']) for r in rows]


def test_picks_expense_with_attendees_first_then_meal_in_either_language():
    """2026-12-10 실측: 영어 계정은 MEALS · Individual Meals 로 온다. 한글만 찾아서 못 골랐다."""
    parking, meal = entry('P', 'OTHER', 'Parking'), entry('M', 'MEALS', 'Individual Meals')
    picked, rule = s.pick_attendee_expense(flat(parking, meal))
    assert picked['expenseId'] == 'M' and '식음료 유형' in rule
    for code, name in (('01182', 'Internal'), ('X', '내부 직원간 식음료'), ('X', 'Business MEAL - staff')):
        assert s.pick_attendee_expense(flat(parking, entry('K', code, name)))[0]['expenseId'] == 'K'
    # 참석자가 이미 있는 경비가 식음료보다 먼저다 (attendeeCount>0 또는 meta.hasAttendees)
    picked, rule = s.pick_attendee_expense(flat(meal, entry('A', 'OTHER', 'Gift', count=2)))
    assert picked['expenseId'] == 'A' and '참석자 있음' in rule
    assert s.pick_attendee_expense(flat(meal, entry('H', 'OTHER', 'Gift', hasAttendees=True)))[0]['expenseId'] == 'H'
    # 명세 자식 행은 고르지 않는다
    child = dict(flat(entry('C', 'MEALS', 'Individual Meals', count=3))[0], parentExpenseId='P')
    assert s.pick_attendee_expense([child])[0] is None
    picked, reason = s.pick_attendee_expense(flat(parking))
    assert picked is None and '없습니다' in reason


def test_captured_document_keeps_schema_and_drops_literals():
    doc = ('query Find($terms: String!, $n: Int = 25) {\n'
           '  search(terms: $terms, owner: "kim@x.com", limit: 48210, rate: -1.5e3, note: """홍길동\n 010-1234""") {\n'
           '    custom13 amount1 atnKey # 홍길동 48210\n  }\n}')
    out = s.strip_literals(doc)
    for secret in ('kim@x.com', '48210', '홍길동', '1234', '25', '1.5'):
        assert secret not in out
    for kept in ('query Find($terms: String!, $n: Int = 0)', 'custom13', 'amount1', 'atnKey', 'owner: "<str>"'):
        assert kept in out
    assert s.strip_literals(None) is None
    assert s._is_read(doc) and not s._is_read(doc.replace('query', 'mut' + 'ation', 1))


URL = 'https://eu2.concursolutions.com/nui/expense/reports/R1'
PAGE_SEARCH = ('query GetAttendeesByPredictiveSearch($searchTerms: String!, $loginId: String = "boss@x.com") {\n'
               '  attendeesByPredictiveSearch(searchTerms: $searchTerms, loginId: $loginId, max: 25) {\n'
               '    attendees { atnKey firstName lastName emailAddress }\n  }\n}')
EXISTING = 'query GetExpenseAttendees($entryId: ID!) { expenseAttendees(entryId: $entryId) { atnKey firstName } }'
PERSON = {'atnKey': 'K' * 20, 'firstName': 'Gildong', 'lastName': 'Hong', 'emailAddress': 'gildong.hong@x.com'}
BOX = {'selector': '[data-auto-attendee-panel="1"] [data-auto-target="1"]', 'how': '라벨이 이름·이메일 검색',
       'input': True, 'panel': 'attendee', 'title': '참석자'}
FOUND = {'found': True, 'route': '주소(modal=attendees)', 'panel': 'attendee', 'title': '참석자', 'how': BOX['how']}


class Concur:
    """가짜 Concur: 화면(page)과 API(call, request.post)가 같은 상태를 본다."""

    def __init__(self, monkeypatch, rows, our_search_works=True, search_box=BOX):
        self.rows, self.our_search_works = list(rows), our_search_works
        self.posts, self.clicked, self.typed, self.visited, self.handlers, self.keys = [], [], [], [], {}, []
        self.saved_attendee = self.option_picked = False
        self.context = SimpleNamespace(request=SimpleNamespace(post=self.post))
        self.url = URL
        self.keyboard = SimpleNamespace(press=self.keys.append)
        self.answers = {
            s.FIND_SEARCH_JS: lambda arg: search_box,
            s.FOCUS_OK_JS: lambda arg: search_box is not None,
            s.FORM_VALUES_JS: lambda arg: {'vendorName': 'X'},
            td.ROWS_IN_PANEL_JS: lambda arg: {'rows': int(self.option_picked), 'matching': int(self.option_picked)},
            td.COUNT_OPTIONS_JS: lambda arg: 1,
            td.SELECT_OPTION_JS: lambda arg: 'OPTION',
            td.SAVE_READY_JS: lambda arg: True,
            td.MODAL_GONE_JS: lambda arg: self.saved_attendee,
        }
        monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))
        monkeypatch.setattr(gq, 'call', self.call)
        monkeypatch.setattr(s.time, 'monotonic', itertools.count(0, 20).__next__)

    # --- 화면
    def on(self, name, fn):
        self.handlers[name] = fn

    def remove_listener(self, name, fn):
        self.handlers.pop(name, None)

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, script, arg=None):
        answer = self.answers.get(script)
        return answer(arg) if answer else None

    def emit(self, url, payload, body):
        req = SimpleNamespace(url=url, post_data_json=payload,
                              headers={'Content-Type': 'application/json', 'CamelCase': 'Y', 'Cookie': 'session-secret'})
        if 'request' in self.handlers:
            self.handlers['request'](req)
            self.handlers['response'](SimpleNamespace(url=url, request=req, json=lambda: body))

    def goto(self, url, **kw):
        self.visited.append(url)
        if 'modal=attendees' not in url:
            return
        self.emit('https://eu2.concursolutions.com' + gq.LEGACY_PATH,
                  {'action': 'Attendee', 'method': 'GetAttendeeTypes', 'data': {}},
                  {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}]}})
        self.emit(gq.ENDPOINT, {'operationName': 'GetExpenseAttendees', 'query': EXISTING,
                                'variables': {'entryId': url.split('/expenses/')[1].split('?')[0]}},
                  {'data': {'expenseAttendees': [PERSON] if self.saved_attendee else []}})

    def click(self, selector):
        self.clicked.append(selector)
        if selector == td.SAVE_IN_PANEL:
            self.saved_attendee = True
            self.rows[0]['summary']['attendeeCount'] = 1
        elif selector == 'OPTION':
            self.option_picked = True

    def press(self, selector, key):
        assert selector == BOX['selector']                    # 확인된 창 안의 입력창에만

    def type(self, selector, text, delay=0):
        assert selector == BOX['selector']
        self.typed.append(text)
        self.emit(gq.ENDPOINT, {'operationName': 'GetAttendeesByPredictiveSearch', 'query': PAGE_SEARCH,
                                'variables': {'searchTerms': text, 'loginId': 'boss@x.com'}},
                  {'data': {'attendeesByPredictiveSearch': {'attendees': [PERSON]}}})

    # --- API
    def call(self, ctx, name, query, variables):
        if name == 'GetExistingExpenseEntry':
            return {'existingExpenseForm': {'mainForm': {'fields': [
                {'id': 'comment', 'label': '코멘트', 'value': {'stringValue': '비밀 코멘트'}},
                {'id': 'custom10', 'label': '숙박 위치', 'options': [{'id': '1', 'value': '국내'}]}]}}}
        if name == 'GetAttendeesByPredictiveSearch':
            if query == gq.SEARCH_ATTENDEES and not self.our_search_works:
                raise gq.GraphQLError(f'{name} 호출이 HTTP 400 를 받았습니다 — An error occurred {variables["searchTerms"]}')
            return {'attendeesByPredictiveSearch': {'attendees': [PERSON]}}
        if name == 'GetReportIdAndKey':
            return {'employee': {'expenseReport': {'reportId': 'R1', 'reportDetails': {'id': 'D', 'policy': {'id': 'POL'}}}}}
        if name == 'GetExpenseTypesForReport':
            return {'expenseTypesForReport': [{'id': 'T-MEAL', 'code': 'MEALS', 'name': 'Individual Meals'},
                                              {'id': 'T-PARK', 'code': 'OTHER', 'name': 'Parking'}]}
        if name == 'GetNewExpenseEntry':
            return {'employee': {'expenseReport': {'newExpenseForm': {'mainForm': {'fields': [
                {'id': 'comment', 'label': 'Comment'}, {'id': 'vendorName', 'label': 'Vendor'},
                {'id': 'paymentTypeId', 'requiredForSave': True, 'value': {'listValue': {'id': 'CASH'}}},
                {'id': 'postedAmount', 'requiredForSave': True, 'value': {'amountValue': {'value': 0, 'currencyCode': 'KRW'}}},
                {'id': 'transactionAmount', 'requiredForSave': True}]}}}}}
        if name == 'SurveyReportStatus':
            raise gq.GraphQLError('Cannot query field')
        return {'reportEntriesDetails': {'reportId': 'R1', 'entries': self.rows}}

    def post(self, url, **kw):
        self.posts.append((url, kw))
        data = kw.get('data') or {}
        if url.endswith(gq.LEGACY_PATH):
            return SimpleNamespace(ok=True, json=lambda: {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}]}})
        body = {'data': {}}
        if (data.get('variables') or {}).get('skip') is False:
            self.rows.append(entry('NEW', 'OTHER', 'Parking', currency='THB', value=100))
            self.rows[-1]['summary']['postedAmount'] = {'value': 4300, 'currencyCode': 'KRW'}
            body = {'data': {'createExpense': {'id': 'NEW', 'entryExceptions': {'hasBlockingExceptions': False}}}}
        return SimpleNamespace(ok=True, json=lambda: body)

    def writes(self):
        return [kw['data'] for url, kw in self.posts if url == gq.ENDPOINT]


SECRETS = ('비밀 코멘트', 'gildong', 'Gildong', 'Hong', 'boss@x.com', 'session-secret', 'K' * 20, '5000', '4300')


def run(page, cfg=None):
    out = s.Survey(page, page.url, None, {'attendee_default': 'gildong.hong@x.com'} if cfg is None else cfg).run()
    text = json.dumps(out, ensure_ascii=False)
    assert {k: v for k, v in out.items() if isinstance(v, dict) and 'error' in v} == {}
    for secret in SECRETS:
        assert secret not in text
    return out


def test_full_run_against_fake_concur(monkeypatch):
    """모든 절이 예외 없이 도는지(가짜 Concur). 실제 응답 모양은 회사 PC에서 확인한다."""
    page = Concur(monkeypatch, [entry('M1', '01182', '내부 직원간 식음료', count=1)])
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page)
    assert out['forms']['01182 · 내부 직원간 식음료']['showAttendeeField=True'][1]['option_labels'] == ['국내']
    assert out['attendee_search']['people'][0]['picked_uniquely'] is True
    screen = out['attendee_screen_calls']
    assert screen['expense']['picked_by'] == '참석자 있음 + 식음료 유형'
    assert page.typed == ['gildong.hong'] and td.SAVE_IN_PANEL not in page.clicked    # 치기만 하고 저장하지 않는다
    assert page.visited[-1] == URL
    assert screen['search_box'] == dict(FOUND, typed=True, search_request_seen=True)
    assert screen['leaving'] == {'form_changed': False, 'unsaved_prompt': False, 'browser_asked_on_leave': []}
    assert page.keys == ['Escape']                            # 친 뒤에는 Escape 로 닫고 나온다
    calls = {c['call']: c for c in screen['calls']}
    assert calls['Attendee.GetAttendeeTypes']['switch_headers']['camelcase'] == 'Y'      # 구형 라우터는 전과 같이
    search = calls['GetAttendeesByPredictiveSearch']
    assert search['phase'] == 'search' and search['is_search'] and search['same_endpoint_as_ours']
    assert search['variables'] == {'searchTerms': '=searchTerm', 'loginId': 'str:email'}
    assert 'cookie' in search['header_names']                                            # 이름만. 값은 없다
    assert search['response']['data']['attendeesByPredictiveSearch']['attendees']['[n]'] == 1
    assert screen['documents']['GetAttendeesByPredictiveSearch'] == s.strip_literals(PAGE_SEARCH)
    assert '$loginId: String = "<str>"' in screen['documents']['GetAttendeesByPredictiveSearch']
    # 창을 열 때 이미 들어간 참석자를 읽는 호출
    assert calls['GetExpenseAttendees']['phase'] == 'open' and calls['GetExpenseAttendees']['variables'] == {'entryId': '=expenseId'}
    assert screen['attendee_calls_on_open'] == ['Attendee.GetAttendeeTypes', 'GetExpenseAttendees']
    variants = out['attendee_search_variants']
    assert variants['our_saved_query']['ok'] and variants['our_saved_query']['type_keys'] == 1
    resent = variants['page_request_resent']
    assert resent['ok'] and resent['candidates'] == 1 and resent['picked_uniquely'] is True
    assert resent['document_differs_from_ours'] and resent['variable_names'] == ['loginId', 'searchTerms']
    assert out['test_data']['confirmed'] is False and page.writes() == []


def test_our_search_error_is_recorded_and_page_document_is_resent(monkeypatch):
    """2026-12-10 실측: 우리 문서는 HTTP 400. 화면이 보낸 문서로 다시 물으면 되는지 본다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)], our_search_works=False)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page)
    assert 'HTTP 400' in out['attendee_search']['people'][0]['error']
    ours = out['attendee_search_variants']['our_saved_query']
    assert ours['ok'] is False and 'An error occurred' in ours['error'] and '<term>' in ours['error']
    assert out['attendee_search_variants']['page_request_resent']['ok'] is True


def test_screen_calls_survive_when_search_box_is_missing(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')], search_box=None)
    page.answers[s.SCREEN_DUMP_JS] = lambda arg: {'dialogs': [], 'expenseFormVisible': True, 'hooks': []}
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page, {})                                     # 기본 참석자도 없다 -> 'ki'
    screen = out['attendee_screen_calls']
    assert screen['search_term'] == '기본값(ki)' and page.typed == []
    assert screen['search_box'] == {'found': False, 'url_route': '참석자 창이 열리지 않았습니다', 'openers_tried': [],
                                    'screen': {'dialogs': [], 'expenseFormVisible': True, 'hooks': []}}
    assert page.keys == [] and page.clicked == []           # 아무것도 누르지도 치지도 않았다
    assert [c['call'] for c in screen['calls']] == ['Attendee.GetAttendeeTypes', 'GetExpenseAttendees']
    assert 'skipped' in out['attendee_search_variants']['page_request_resent']
    assert out['test_data']['attendee']['reason'] == '설정에 기본 참석자가 없습니다'


def test_skips_when_no_meal_and_no_attendees(monkeypatch):
    page = Concur(monkeypatch, [entry('P1', 'OTHER', 'Parking')])
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page)
    assert '없습니다' in out['attendee_screen_calls']['skipped']
    assert not any('modal=attendees' in url for url in page.visited)


# --- 시험 자료 (쓰기). START 를 받았을 때만 ---------------------------------------

def test_test_data_is_the_only_place_that_writes():
    survey_source = Path(s.__file__).read_text(encoding='utf-8')
    assert survey_source.count('api_survey_testdata.run(') == 1 and 'confirm_action' in inspect.getsource(td.run)
    source = inspect.getsource(td.run)
    assert source.index('confirm_action') < source.index('create_foreign(') < source.index('add_attendee(')


def test_declined_confirmation_writes_nothing(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking')])
    asked = []
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: asked.append((message, action)) and False)
    out = run(page)
    data = out['test_data']
    assert data['confirmed'] is False and len(asked) == 1 and asked[0][1] == td.ACTION
    message = asked[0][0]
    assert "Parking 유형, 100 THB" in message and td.MARK in message and "'gildong.hong'" in message
    assert '2026-11-20 · 5,000 KRW' in message                   # 어느 경비를 바꿀지 (콘솔에만)
    assert '제출하지 않은 리포트에서만 실행하세요' in message      # 상태를 읽지 못했다
    assert page.writes() == [] and td.SAVE_IN_PANEL not in page.clicked
    assert sum('modal=attendees' in url for url in page.visited) == 1   # 조사가 연 한 번뿐
    assert data['report_status']['state'] == 'unknown'


def test_accepted_confirmation_creates_thb_expense_and_adds_one_attendee(monkeypatch, capsys):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking')])
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    out = run(page)
    data = out['test_data']
    # 해외 경비: 사전검증(@skip) 한 번, 실제 쓰기 한 번
    writes = page.writes()
    assert [w['operationName'] for w in writes] == ['SaveNewExpenseEntry'] * 2
    assert [w['variables']['skip'] for w in writes] == [True, False]
    fields = writes[1]['variables']['fields']
    assert fields['transactionAmount'] == {'value': 100, 'currencyCode': 'THB'} and fields['comment'] == td.MARK
    assert fields['expenseTypeId'] == 'T-PARK' and fields['paymentTypeId'] == 'CASH' and fields['vendorName'] == td.TEST_VENDOR
    assert 'postedAmount' not in fields                                   # 환산 금액은 Concur 가 계산한다
    foreign = data['foreign']
    assert foreign['created'] and foreign['in_list'] and foreign['posted_is_krw_int'] is True
    assert foreign['amounts']['postedAmount'] == {'currencyCode': 'KRW', 'value': 'int', 'matches_card_slip': '일치 없음'}
    assert foreign['amount'] == '100 THB' and foreign['comment'] == td.MARK
    # 참석자: 검색 -> 유일한 결과 -> 저장 -> 목록 API 확인 -> 창을 다시 열어 읽기 호출 기록
    assert page.typed == ['gildong.hong', 'gildong.hong'] and page.clicked[-1] == td.SAVE_IN_PANEL
    attendee = data['attendee']
    assert attendee['saved'] and attendee['attendeeCount_before'] == 0 and attendee['attendeeCount_after'] == 1
    assert attendee['list_api_shows_attendee'] is True
    reopened = {c['call']: c for c in attendee['reopen']['calls']}
    assert reopened['GetExpenseAttendees']['response']['data']['expenseAttendees']['[n]'] == 1
    assert 'GetExpenseAttendees' in attendee['reopen']['documents']
    assert len(data['cleanup']) == 2 and td.MARK in data['cleanup'][0]
    shown = capsys.readouterr().out
    assert '2026-11-20 · 5,000 KRW' in shown and td.MARK in shown           # 되돌릴 것을 콘솔에 알린다


def test_attendee_is_not_saved_when_result_is_not_unique(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals'),
                                entry('F1', 'OTHER', 'Parking', currency='THB', value=300)])
    page.answers[td.COUNT_OPTIONS_JS] = lambda arg: 2
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    data = run(page)['test_data']
    assert data['foreign'] == {'needed': False, 'reason': '해외 통화 경비가 이미 있습니다'} and page.writes() == []
    assert data['attendee']['saved'] is False and '유일하지 않습니다(2건)' in data['attendee']['reason']
    assert td.SAVE_IN_PANEL not in page.clicked and data['cleanup'] == []


def test_submitted_report_is_refused_without_asking(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')])
    real = page.call

    def call(ctx, name, query, variables):
        if name == 'SurveyReportStatus' and 'isSubmitted' in query:
            return {'employee': {'expenseReport': {'reportDetails': {'id': 'D', 'isSubmitted': True}}}}
        return real(ctx, name, query, variables)
    monkeypatch.setattr(gq, 'call', call)
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물으면 안 된다'))
    data = run(page)['test_data']
    assert data['report_status']['state'] == 'submitted' and '제출' in data['skipped']
    assert page.writes() == [] and td.SAVE_IN_PANEL not in page.clicked


def test_required_form_field_without_value_stops_before_asking(monkeypatch):
    form = [{'id': 'comment'}, {'id': 'custom13', 'label': 'Project', 'requiredForSave': True}]
    with pytest.raises(gq.NotSent, match='custom13'):
        td.build_fields('T', form, date(2026, 12, 10))
    assert td.pick_type([{'id': 'm', 'code': 'MEALS', 'name': 'Meals incl. parking'}]) is None   # 식음료는 쓰지 않는다
    assert td._submitted('approvalStatusCode', 'A_NOTF') is False and td._submitted('approvalStatusCode', 'A_PEND') is True
