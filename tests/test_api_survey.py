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
REPORT_PAGE_DOC = 'query GetReportPageData($reportId: String) { report(reportId: $reportId) { reportDetails { meta { isSubmitted } approvalStatus } } }'
SAVE_DOC = 'mut' + 'ation SaveExpenseAttendees($params: P!) { saveAttendees(params: $params) { status } }'
PERSON = {'atnKey': 'K' * 20, 'firstName': 'Gildong', 'lastName': 'Hong', 'emailAddress': 'gildong.hong@x.com'}
BOX = {'selector': '[data-auto-attendee-panel="1"] [data-auto-target="1"]', 'how': '라벨이 이름·이메일 검색',
       'input': True, 'panel': 'attendee', 'title': '참석자'}
FOUND = {'found': True, 'route': '주소(modal=attendees)', 'panel': 'attendee', 'title': '참석자', 'how': BOX['how']}


class Concur:
    """가짜 Concur: 화면(page)과 API(call, request.post)가 같은 상태를 본다."""

    def __init__(self, monkeypatch, rows, our_search_works=True, search_box=BOX, submitted=False):
        self.rows, self.our_search_works = list(rows), our_search_works
        self.submitted, self.page_says_submitted = submitted, None      # None: 우리 질의가 거부된다
        self.search_name, self.search_doc = 'GetAttendeesByPredictiveSearch', PAGE_SEARCH
        self.link_mode = lambda expense_id: 'HIDDEN'                # 실측: 모든 유형이 HIDDEN 이다
        self.has_field = lambda expense_id: True                    # 폼에 attendees 칸이 있는가
        self.itemizations = None                                    # 숙박 명세 자식 행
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
            self.emit(gq.ENDPOINT, {'operationName': 'SaveExpenseAttendees', 'query': SAVE_DOC, 'variables': {
                'params': {'entryId': 'M1', 'attendees': [{'atnKey': PERSON['atnKey'], 'transactionAmount': 5000}]}}},
                {'data': {'saveAttendees': {'status': 'OK'}}})
        elif selector == 'OPTION':
            self.option_picked = True

    def press(self, selector, key):
        assert selector == BOX['selector']                    # 확인된 창 안의 입력창에만

    def type(self, selector, text, delay=0):
        assert selector == BOX['selector']
        self.typed.append(text)
        variables = ({'searchTerms': text, 'loginId': 'boss@x.com'} if self.search_doc is PAGE_SEARCH else {'q': text})
        self.emit(gq.ENDPOINT, {'operationName': self.search_name, 'query': self.search_doc, 'variables': variables},
                  {'data': {'attendeesByPredictiveSearch': {'attendees': [PERSON]}}})

    # --- API
    def call(self, ctx, name, query, variables):
        if name == 'GetExistingExpenseEntry' and query == s.ENTRY_LODGING:
            if self.itemizations is None:
                raise gq.GraphQLError('GetExistingExpenseEntry 호출이 HTTP 400 를 받았습니다')
            return {'employee': {'expenseReport': {'entry': {'itemizations': self.itemizations, 'travel': {
                'hotelCheckinDate': '2026-11-20', 'hotelCheckoutDate': '2026-11-22'}}}}}
        if name == 'GetExpenseProviderData':
            return {'empKey': 'EMP0000000000001'}
        if name == 'GetExistingExpenseEntry':
            eid = variables['expenseIdAsID']
            fields = [
                {'id': 'comment', 'label': '코멘트', 'value': {'__typename': 'StringValue', 'stringValue': '비밀 코멘트'}},
                {'id': 'custom10', 'label': '숙박 위치', 'options': [{'id': '1', 'value': '국내'}]}]
            if self.has_field(eid):
                count = next((r['summary'].get('attendeeCount') for r in self.rows if r['expenseId'] == eid), 0)
                fields.append({'id': 'attendees', 'label': 'Attendees', 'control': 'TEXT_AREA', 'dataType': 'STRING',
                               'isRequired': True, 'value': {'__typename': 'StringValue', 'stringValue':
                                                             '; '.join(['Hong Gildong', 'Kim Chulsoo'][:count or 0])}})
            return {'existingExpenseForm': {'mainForm': {
                'attendeesLinkAccessMode': self.link_mode(eid), 'fields': fields}}}
        if name == 'GetAttendeesByPredictiveSearch':
            if query == gq.SEARCH_ATTENDEES and not self.our_search_works:
                raise gq.GraphQLError(f'{name} 호출이 HTTP 400 를 받았습니다 — An error occurred {variables["searchTerms"]}')
            return {'attendeesByPredictiveSearch': {'attendees': [PERSON]}}
        if name == 'FindPeople':
            return {'people': {'attendees': [PERSON]}}
        if name == 'GetReportPageData':
            return {'report': {'reportDetails': {'meta': {'isSubmitted': self.page_says_submitted}, 'approvalStatus': 'A_NOTF'}}}
        if name == 'SurveyReportPage':
            details = {'id': 'D'}
            if 'isSubmitted' in query:
                if self.submitted is None:
                    raise gq.GraphQLError('SurveyReportPage 호출이 HTTP 400 를 받았습니다')
                details['meta'] = {'isSubmitted': self.submitted}
            if 'approvalStatus' in query:
                details['approvalStatus'] = 'A_NOTF'
            if 'expenseTypes' in query:
                details['expenseTypes'] = [{'name': 'Individual Meals', 'shouldAddUserAsDefaultAttendee': True,
                                            'allowEditAttendeeAmount': False, 'allowEditAttendeeCount': False,
                                            'shouldDisplayAttendeeAmounts': True}]
            return {'employee': {'expenseReport': {'reportId': 'R1', 'reportDetails': details}}}
        return {'reportEntriesDetails': {'reportId': 'R1', 'entries': self.rows}}

    def post(self, url, **kw):
        self.posts.append((url, kw))
        data = kw.get('data') or {}
        if url.endswith(gq.LEGACY_PATH):
            return SimpleNamespace(ok=True, json=lambda: {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}]}})
        body = {'data': {}}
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
    assert screen['expense']['picked_by'] == '참석자 있음 + 폼에 참석자 칸 있음'
    assert screen['attendees_field_by_type'] == {'01182 · 내부 직원간 식음료': True}
    assert page.typed == ['gildong.hong'] and td.SAVE_IN_PANEL not in page.clicked    # 치기만 하고 저장하지 않는다
    assert page.visited[-1] == URL
    box = dict(screen['search_box'])
    assert '저장을 누르지 않았습니다' in box.pop('save_call')
    assert box.pop('hooks_on_page') is None and box.pop('rows_shown') is None    # 가짜 화면에는 훅이 없다
    assert box == dict(FOUND, typed=True, search_request_seen=True)
    assert screen['leaving'] == {'form_changed': False, 'unsaved_prompt': False, 'browser_asked_on_leave': []}
    assert page.keys == ['Escape', 'Escape']                            # 친 뒤에는 Escape 로 닫고 나온다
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
    assert 'skipped' in out['test_data'] and page.writes() == []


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
    assert screen['search_box'] == {'found': False, 'hooks_on_page': None, 'url_route': '참석자 창이 열리지 않았습니다', 'openers_tried': [],
                                    'screen': {'dialogs': [], 'expenseFormVisible': True, 'hooks': []}}
    assert page.keys == [] and page.clicked == []           # 아무것도 누르지도 치지도 않았다
    assert [c['call'] for c in screen['calls']] == ['Attendee.GetAttendeeTypes', 'GetExpenseAttendees']
    assert 'skipped' in out['attendee_search_variants']['page_request_resent']
    assert out['test_data']['attendee']['reason'] == '설정에 기본 참석자가 없습니다'


def test_no_screen_route_when_no_form_has_an_attendees_field(monkeypatch, capsys):
    """참석자 칸이 없는 유형에는 넣을 자리가 없다. 그런 경비뿐이면 화면을 열지 않고 준비 순서를 알려 준다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking')])
    page.has_field = lambda expense_id: False
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물을 것이 없다'))
    out = run(page)
    screen = out['attendee_screen_calls']
    assert screen['skipped'] == s.NO_ATTENDEE_FIELD and screen['manual_steps'] == list(s.PREP_STEPS)
    assert screen['attendees_field_by_type'] == {'MEALS · Individual Meals': False, 'OTHER · Parking': False}
    assert not any('/expenses/' in url for url in page.visited) and page.clicked == [] and page.typed == []
    assert 'Business Meals (Staff Only) (taxable)' in capsys.readouterr().out
    attendee = out['test_data']['attendee']
    assert attendee['ready'] is False and attendee['reason'] == s.NO_ATTENDEE_FIELD and page.writes() == []


def test_picks_the_expense_whose_form_has_an_attendees_field_even_when_link_mode_is_hidden(monkeypatch):
    """네 번째 실측: 참석자가 2명 든 Business Meals 도 attendeesLinkAccessMode 는 HIDDEN 이었다.
    고르는 기준은 폼의 attendees 칸이다. 그 칸의 값이 어떤 꼴인지도 남긴다(글자는 남기지 않는다)."""
    rows = [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking'),
            entry('B1', 'BMEAL', 'Business Meals (Staff Only) (taxable)', count=2, hasAttendees=True)]
    page = Concur(monkeypatch, rows)
    page.has_field = lambda expense_id: expense_id == 'B1'
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page)
    screen = out['attendee_screen_calls']
    assert screen['expense']['type'] == 'BMEAL · Business Meals (Staff Only) (taxable)'
    assert screen['expense']['picked_by'] == '참석자 있음 + 폼에 참석자 칸 있음'
    assert [u for u in page.visited if '/expenses/' in u] == [URL + '/expenses/B1?modal=attendees&context=entry']
    forms = out['forms']
    assert forms['OTHER · Parking']['has_attendees_field'] is False
    meal = forms['BMEAL · Business Meals (Staff Only) (taxable)']
    assert meal['has_attendees_field'] is True and meal['attendeesLinkAccessMode'] == 'HIDDEN'
    field = meal['attendees_field']
    assert field['control'] == 'TEXT_AREA' and field['isRequired'] is True and field['position'] == 3
    assert field['value_type'] == 'StringValue' and field['kind'] == '글자(이름일 수 있음)'
    assert field['parts'] == {'lines': 1, 'comma': 1, 'semicolon': 2} and field['parts_equal_attendeeCount'] == ['semicolon']


def test_form_that_cannot_be_read_is_not_picked(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')])
    real = page.call

    def call(ctx, name, query, variables):
        if name == 'GetExistingExpenseEntry':
            raise gq.GraphQLError('GetExistingExpenseEntry 호출이 HTTP 400 를 받았습니다')
        return real(ctx, name, query, variables)
    monkeypatch.setattr(gq, 'call', call)
    out = run(page)
    assert out['attendee_screen_calls']['attendees_field_by_type'] == {'MEALS · Individual Meals': None}
    assert not any('/expenses/' in url for url in page.visited)


def test_lodging_children_are_read_from_the_entry_not_the_list(monkeypatch):
    """실측: 2박으로 나눈 Hotel 이 목록에서는 children 0 이었다. 상세 질의의 entry.itemizations 로 읽는다."""
    hotel = entry('H1', 'LODNG', 'Hotel', value=200000, hasItemizations=True)
    page = Concur(monkeypatch, [hotel])
    page.has_field = lambda expense_id: False
    night = {'id': 'C', 'transactionDate': '2026-11-20', 'attendeeCount': 0,
             'transactionAmount': {'value': 100000, 'currencyCode': 'KRW'}, 'expenseType': {'code': 'ROOM', 'name': 'Room Rate'}}
    page.itemizations = [night, dict(night, transactionDate='2026-11-21')]
    out = run(page)
    assert out['entries']['itemized'][0]['children'] == 0                # 목록은 자식 행을 주지 않는다
    one = out['lodging']['hotels'][0]
    assert one['probes'] == {'화면 문서의 부분(entry.travel·itemizations)': 'ok'}
    assert one['itemizations'] == 2 and one['nights'] == 2 and one['children_equal_nights'] is True
    assert one['children_sum_equals_parent'] is True and one['children_equal_nightly_split'] is True
    assert one['child_types'] == ['Room Rate']
    assert one['dates'] == {'hotelCheckinDate': 'str:date-iso', 'hotelCheckoutDate': 'str:date-iso'}
    assert one['option_labels']['custom10'] == ['국내'] and one['configured_labels_missing_in_form']['custom10'] == ['해외']
    assert '100000' not in json.dumps(out) and '200000' not in json.dumps(out)
    page.itemizations = None                                             # 선택 모양이 틀려 거부되면 그렇다고 남긴다
    one = run(page)['lodging']['hotels'][0]
    assert one['itemizations'] == '읽지 못함' and one['probes']['화면 문서의 부분(entry.travel·itemizations)'].startswith('error')


# --- 2026-12-10 조사 결과에서 나온 것 ---------------------------------------------

def test_report_page_records_status_and_attendee_settings(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    out = run(page)
    report = out['report_page']
    assert report['status']['state'] == 'unsubmitted' and report['status']['isSubmitted'] is False
    assert report['status']['approvalStatusValue'] == 'A_NOTF'             # 개인 자료가 아닌 짧은 코드는 그대로
    assert report['expense_types']['Individual Meals'] == {
        'shouldAddUserAsDefaultAttendee': True, 'allowEditAttendeeAmount': False,
        'allowEditAttendeeCount': False, 'shouldDisplayAttendeeAmounts': True}
    assert out['forms']['MEALS · Individual Meals']['attendeesLinkAccessMode'] == 'HIDDEN'   # 기록만 한다


def test_report_state_falls_back_to_the_page_document(monkeypatch):
    """우리 질의가 거부되면 화면이 보낸 GetReportPageData 를 그대로 다시 보내 읽는다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')], submitted=None)
    survey = s.Survey(page, page.url, None, {})
    survey.vars = {'userId': 'U1', 'reportId': 'R1', 'contextRole': 'TRAVELER'}
    assert survey.report_state()['state'] == 'unknown'                     # 아직 화면 문서를 못 잡았다
    survey.page_reads['GetReportPageData'] = {'operationName': 'GetReportPageData', 'query': REPORT_PAGE_DOC,
                                              'variables': {'reportId': 'R1'}}
    page.page_says_submitted = False
    state = survey.report_state()
    assert state['state'] == 'unsubmitted' and 'GetReportPageData' in state['source']
    page.page_says_submitted = True
    assert survey.report_state()['state'] == 'submitted'


def test_legacy_answer_without_fixjson_is_read_loosely(monkeypatch):
    """실측: 스위치 헤더 없이 부른 한 가지가 'Expecting property name enclosed in double quotes' 로 죽었다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    real = page.post

    def post(url, **kw):
        if url.endswith(gq.LEGACY_PATH) and 'fixjson' not in kw['headers']:
            def strict():
                raise ValueError('Expecting property name enclosed in double quotes')
            return SimpleNamespace(ok=True, json=strict, text=lambda: "{Attendee_GetAttendeeTypes:{records:null}}")
        return real(url, **kw)
    page.context.request.post = post
    types = run(page)['attendee_types']
    assert types['스위치 헤더 없음 · data 비움'] == {'records': 'null', 'top_keys': ['Attendee_GetAttendeeTypes'],
                                              'strict_json': False}
    assert types['empKey'] == 'str:len9-32'                                # 값은 남기지 않는다
    assert types['x-nui 없이(화면 방식) · forEmpKey=empKey']['records'] == 1   # 화면이 부르는 방식도 시험한다
    assert types['스위치 헤더 있음 · data 비움'] == {'records': 1, 'top_keys': ['attendee_GetAttendeeTypes'],
                                              'strict_json': True}
    assert s._loose_json('not json at all') is None


def test_search_request_is_recognised_by_the_typed_term_not_only_by_name(monkeypatch):
    """실제 참석자 창의 검색이 다른 이름일 수 있다. 친 글자를 실은 읽기 질의면 검색으로 본다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    page.search_name, page.search_doc = 'FindPeople', 'query FindPeople($q: String!) { people(q: $q) { attendees { atnKey emailAddress } } }'
    out = run(page)
    calls = {c['call']: c for c in out['attendee_screen_calls']['calls']}
    assert calls['FindPeople']['is_search'] and calls['FindPeople']['variables'] == {'q': '=searchTerm'}
    assert out['attendee_screen_calls']['calls_after_typing'] == ['FindPeople']
    assert out['attendee_search_variants']['page_request_resent']['ok'] is True


def test_positional_legacy_args_and_type_key_relations_are_recorded(monkeypatch):
    """다섯 번째 실측: 창을 열 때 Attendee.GetAttendeesForProdCode(자리 인자 23개)로 이미 든 참석자를 읽는다.
    자리마다 무엇인지(형·길이·아는 ID 와 같은가)와, 최근 참석자에 넘긴 유형 키가 어디서 오는지 남긴다."""
    page = Concur(monkeypatch, [entry('M1', 'BMEAL', 'Business Meals', count=1)])
    real = page.goto

    def goto(url, **kw):
        real(url, **kw)
        if 'modal=attendees' not in url:
            return
        legacy = 'https://eu2.concursolutions.com' + gq.LEGACY_PATH
        page.emit(gq.ENDPOINT, {'operationName': 'GetAttendeesMeta', 'query': 'query GetAttendeesMeta($expenseId: ID!) { meta(expenseId: $expenseId) { rpeKey crnKey } }',
                                'variables': {'expenseId': 'M1'}}, {'data': {'meta': {'rpeKey': 'RPE0000000000001', 'crnKey': 87}}})
        page.emit(gq.ENDPOINT, {'operationName': 'GetExpenseProviderData', 'query': 'query GetExpenseProviderData { empKey policyExpenseTypes { expKey unallowAtnTypeKeys defaultAtnTypeKey } }',
                                'variables': {}}, {'data': {'empKey': 'EMP0000000000001', 'policyExpenseTypes': [
                                    {'expKey': 'BMEAL', 'unallowAtnTypeKeys': [9], 'defaultAtnTypeKey': 3},
                                    {'expKey': 'OTHER', 'unallowAtnTypeKeys': [], 'defaultAtnTypeKey': None}]}})
        page.emit(legacy, {'action': 'Attendee', 'method': 'GetAttendeeTypes', 'data': {'forEmpKey': 'EMP0000000000001'}},
                  {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}, {'atnTypeKey': 7}, {'atnTypeKey': 9}]}})
        page.emit(gq.ENDPOINT, {'operationName': 'GetMRUAttendees', 'query': 'query GetMRUAttendees($includeAtnTypeKeys: [Int!]!) { mru(keys: $includeAtnTypeKeys) { atnKey } }',
                                'variables': {'includeAtnTypeKeys': [3, 7], 'excludeKeys': []}}, {'data': {'mru': [PERSON]}})
        page.emit(legacy, {'action': 'Attendee', 'method': 'GetAttendeesForProdCode',
                           'data': ['RPE0000000000001', '', 'Y', 87, 'EMP0000000000001', 'gildong.hong@x.com', None]},
                  {'attendee_GetAttendeesForProdCode': {'records': [PERSON]}})
    page.goto = goto
    out = run(page)
    screen = out['attendee_screen_calls']
    call = next(c for c in screen['calls'] if c['call'] == 'Attendee.GetAttendeesForProdCode')
    assert call['args'] == [
        {'type': 'str', 'length': 16, 'relation': '=rpeKey'}, {'type': 'str', 'length': 0, 'literal': ''},
        {'type': 'str', 'length': 1, 'literal': 'Y'}, {'type': 'int', 'length': 2, 'relation': '=crnKey'},
        {'type': 'str', 'length': 16, 'relation': '=empKey'}, {'type': 'str', 'length': 18, 'kind': 'str:email'},
        {'type': 'null', 'literal': None}]
    types = next(c for c in screen['calls'] if c['call'] == 'Attendee.GetAttendeeTypes' and c['data'] != {})
    assert types['data'] == {'forEmpKey': '=empKey'}                       # userId 가 아니라 empKey 였다
    assert screen['type_key_relations'] == {
        'includeAtnTypeKeys': [3, 7], 'GetAttendeeTypes_keys': [3, 7, 9], 'sent_is_subset_of_types': True,
        'sent_equals_types': False, 'policy_types_matching_this_expense': 1, 'unallowAtnTypeKeys': [9],
        'defaultAtnTypeKey': 3, 'sent_excludes_unallowed': True, 'sent_has_default': True,
        'sent_equals_types_minus_unallowed': True}


# --- 시험 자료 (쓰기). START 를 받았을 때만 ---------------------------------------

def test_test_data_is_the_only_place_that_writes():
    survey_source = Path(s.__file__).read_text(encoding='utf-8')
    assert survey_source.count('api_survey_testdata.run(') == 1
    source = inspect.getsource(td.run)
    assert source.index("status['state'] != 'unsubmitted'") < source.index('confirm_action') < source.index('add_attendee(')
    whole = Path(td.__file__).read_text(encoding='utf-8')
    for name in ('_write', 'save_fields', 'create_mileage', 'save_attendees', 'CREATE_EXPENSE'):
        assert f'gq.{name}' not in whole                    # API 로는 쓰지 않는다. 화면의 참석자 저장 하나뿐이다


def test_declined_confirmation_writes_nothing(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking')])
    asked = []
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: asked.append((message, action)) and False)
    out = run(page)
    data = out['test_data']
    assert data['confirmed'] is False and len(asked) == 1 and asked[0][1] == td.ACTION
    message = asked[0][0]
    assert "'gildong.hong'" in message and '2026-11-20 · 5,000 KRW' in message      # 어느 경비를 바꿀지 (콘솔에만)
    assert '제출 전으로 읽혔습니다' in message and 'THB' not in message
    assert page.writes() == [] and td.SAVE_IN_PANEL not in page.clicked
    assert sum('modal=attendees' in url for url in page.visited) == 1   # 조사가 연 한 번뿐
    assert data['report_status']['state'] == 'unsubmitted'


def test_accepted_confirmation_adds_one_attendee_and_records_the_save_call(monkeypatch, capsys):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking')])
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    out = run(page)
    data = out['test_data']
    assert page.writes() == []                                             # API 로는 아무것도 쓰지 않는다
    # 참석자: 검색 -> 유일한 결과 -> 저장 -> 목록 API 확인 -> 창을 다시 열어 읽기 호출 기록
    assert page.typed == ['gildong.hong', 'gildong.hong'] and page.clicked[-1] == td.SAVE_IN_PANEL
    attendee = data['attendee']
    assert attendee['saved'] and attendee['attendeeCount_before'] == 0 and attendee['attendeeCount_after'] == 1
    assert attendee['list_api_shows_attendee'] is True
    # 저장을 누를 때 화면이 보낸 호출: 이름·문서·변수 꼴 (값은 없다)
    assert attendee['calls']['calls_after_save'] == ['SaveExpenseAttendees']
    save = next(c for c in attendee['calls']['calls'] if c['call'] == 'SaveExpenseAttendees')
    assert save['is_read'] is False and 'is_search' not in save
    assert save['variables']['params']['entryId'] == '=expenseId'
    assert save['variables']['params']['attendees']['[*]'] == {'atnKey': 'str:len9-32', 'transactionAmount': 'int'}
    assert attendee['calls']['documents']['SaveExpenseAttendees'].startswith('mut')
    reopened = {c['call']: c for c in attendee['reopen']['calls']}
    assert reopened['GetExpenseAttendees']['response']['data']['expenseAttendees']['[n]'] == 1
    assert 'GetExpenseAttendees' in attendee['reopen']['documents']
    assert len(data['cleanup']) == 1
    shown = capsys.readouterr().out
    assert '2026-11-20 · 5,000 KRW' in shown                               # 되돌릴 것을 콘솔에 알린다


def test_foreign_expense_is_never_created_only_explained(monkeypatch, capsys):
    """실측: 새 경비 폼 질의가 HTTP 400. 추측으로 만들지 않고 손으로 만드는 순서를 알려 준다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물을 것이 없다'))
    data = run(page)['test_data']
    assert data['foreign']['needed'] and data['foreign']['ready'] is False
    assert data['foreign']['manual_steps'] == list(td.FOREIGN_STEPS) and page.writes() == []
    assert 'THB' in capsys.readouterr().out
    page = Concur(monkeypatch, [entry('F1', 'OTHER', 'Parking', currency='THB', value=300, count=1)])
    assert run(page)['test_data']['foreign'] == {'needed': False, 'reason': '해외 통화 경비가 이미 있습니다'}


def test_attendee_is_not_saved_when_result_is_not_unique(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')])
    page.answers[td.COUNT_OPTIONS_JS] = lambda arg: 2
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    data = run(page)['test_data']
    assert data['attendee']['saved'] is False and '유일하지 않습니다(2건)' in data['attendee']['reason']
    assert td.SAVE_IN_PANEL not in page.clicked and data['cleanup'] == []
    assert data['attendee']['calls']['calls_after_save'] == []


@pytest.mark.parametrize('submitted, word', [(True, '제출된 것으로'), (None, '확인하지 못해')])
def test_writes_are_refused_unless_the_report_reads_as_unsubmitted(monkeypatch, submitted, word):
    """제출된 리포트는 물론이고, 상태를 읽지 못해도 묻지 않고 그만둔다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')], submitted=submitted)
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물으면 안 된다'))
    data = run(page)['test_data']
    assert data['report_status']['state'] == ('submitted' if submitted else 'unknown') and word in data['skipped']
    assert page.writes() == [] and td.SAVE_IN_PANEL not in page.clicked
