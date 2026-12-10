"""참석자를 GraphQL로 저장한다. 전에 실제로 데이터를 날린 자리다.

`saveAttendeesLegacy` 는 목록을 **통째로 교체한다.** 그게 그 사고의 메커니즘이었다.
그래서 이 파일의 본문은 "한 명이라도 유일하게 못 고르면 아무것도 보내지 않는다" 다.
"""
import pytest

from src import concur_graphql as gq
from src.concur_driver import Driver


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    gq.forget()
    gq._TOLD.clear()
    gq._IDS.clear()
    gq._EMP_KEYS.clear()
    monkeypatch.delenv('AUTO_CONCUR_NO_GRAPHQL', raising=False)
    yield
    gq._JUST_WROTE.clear()   # 저장이 남긴 '방금 쓴 경비' 가 다른 파일의 시험에 새지 않게
    gq.forget()


def person(key, first, last, mail, version=3, code='EMPL', instances=1):
    return {'atnKey': key, 'atnTypeCode': code, 'versionNumber': version, 'instanceCount': instances,
            'firstName': first, 'lastName': last, 'preferredName': f'{last} {first}',
            'emailAddress': mail}


OH = person('K1', 'Kyungsik', 'Oh', 'kyungsik.oh@example.com')
HONG = person('K2', 'Gildong', 'Hong', 'hong.gildong@example.com')
OTHER_OH = person('K3', 'Kyungsoo', 'Oh', 'kyungsoo.oh@example.com')


# --- 고르기 ----------------------------------------------------------------

def test_메일_주소로_정확히_고른다():
    """'kyungsik.oh' 가 'Oh Kyungsik' 과 토막 대조로는 안 맞던 자리다."""
    assert gq.pick_attendee('kyungsik.oh', [OH, HONG, OTHER_OH]) is OH
    assert gq.pick_attendee('kyungsik.oh@example.com', [OH, HONG]) is OH


def test_도메인이_달라도_계정_이름으로_맞춘다():
    assert gq.pick_attendee('kyungsik.oh@other.com', [OH]) is OH


def test_이름으로도_고른다():
    assert gq.pick_attendee('Oh Kyungsik', [OH, HONG]) is OH


def test_여럿이면_고르지_않는다():
    """두 명이 맞으면 누구인지 모른다. 추측하면 엉뚱한 사람이 경비에 붙는다."""
    assert gq.pick_attendee('Oh', [OH, OTHER_OH]) is None


def test_아무도_안_맞으면_None():
    assert gq.pick_attendee('없는사람', [OH, HONG]) is None


# --- 저장 ------------------------------------------------------------------

class Res:
    def __init__(self, body, status=200):
        self._body, self.status = body, status

    @property
    def ok(self):
        return 200 <= self.status < 300

    def json(self):
        return self._body

    def text(self):
        return ''


class Page:
    url = 'https://eu2.concursolutions.com/nui/expense/reports/R1/expenses'

    def __init__(self, replies):
        sent = self.sent = []
        self.replies = replies

        class Req:
            @staticmethod
            def post(url, **kw):
                sent.append((url, kw))
                return replies.pop(0) if replies else Res({'data': {}})

        self.context = type('C', (), {'request': Req()})()


IDENTIFIED = Res({'data': {'employee': {
    'userId': 'U1', 'contextRole': 'TRAVELER',
    'expenseReport': {'reportId': 'R1', 'rptKey': 'K1'}}}})


def writes(page):
    return [kw for _, kw in page.sent
            if kw.get('data', {}).get('operationName') == 'SaveExpenseAttendees']


def listing(count, amount=17000, currency='KRW'):
    """GetExistingExpenseEntries 응답. 경비 E1 하나, 참석자 count 명."""
    return Res({'data': {'reportEntriesDetails': {'reportId': 'R1', 'entries': [{
        'expenseId': 'E1', 'summary': {
            'id': 'E1', 'transactionDate': '2026-11-20',
            'transactionAmount': {'value': amount, 'currencyCode': currency},
            'postedAmount': {'value': amount, 'currencyCode': 'KRW'},
            'attendeeCount': count, 'meta': {}}}]}}})


SAVED = Res({'data': {'employee': {'saveAttendeesLegacy': {'status': 'SUCCESS', '__typename': 'S'},
                                   '__typename': 'E'}}})


@pytest.fixture
def no_wait(monkeypatch):
    waited = []
    monkeypatch.setattr(gq, '_pause', waited.append)
    return waited


def test_저장_문서는_화면_문서_그대로다():
    import hashlib
    from src import concur_attendee_save_document as doc
    assert hashlib.sha256(doc.DOCUMENT.encode()).hexdigest() == doc.SHA256
    assert gq.SAVE_ATTENDEES_DOCUMENT is doc.DOCUMENT
    assert '$skip' not in doc.DOCUMENT and 'saveAttendeesLegacy(params: $params)' in doc.DOCUMENT


def test_0명일_때_새_참석자만_통째로_보낸다(no_wait):
    """통째 교체다. 0명이라고 읽힌 경비라서 보내는 목록이 곧 결과다 - 지워질 사람이 없다."""
    page = Page([IDENTIFIED, listing(0), SAVED, listing(2)])
    gq.save_attendees(page, 'E1', [OH, HONG])
    sent = writes(page)
    assert len(sent) == 1
    data = sent[0]['data']
    assert data['query'] == gq.SAVE_ATTENDEES_DOCUMENT
    assert data['variables'] == {'userId': 'U1', 'contextRole': 'TRAVELER', 'params': {
        'reportId': 'R1', 'entryId': 'E1', 'attendees': [
            {'atnKey': 'K1', 'atnTypeCode': 'EMPL', 'versionNumber': 3, 'instanceCount': 1, 'transactionAmount': 8500},
            {'atnKey': 'K2', 'atnTypeCode': 'EMPL', 'versionNumber': 3, 'instanceCount': 1, 'transactionAmount': 8500}]}}
    assert 'skip' not in data['variables']          # 화면 문서에는 $skip 이 없다 - 사전검증 없이 한 번
    assert no_wait == []                            # 바로 2명으로 읽혔다


def test_금액은_경비_금액을_똑같이_나누고_합이_맞는다(no_wait):
    page = Page([IDENTIFIED, listing(0, amount=10000), SAVED, listing(3)])
    gq.save_attendees(page, 'E1', [OH, HONG, OTHER_OH])
    amounts = [a['transactionAmount'] for a in writes(page)[0]['data']['variables']['params']['attendees']]
    assert amounts == [3334, 3333, 3333] and sum(amounts) == 10000
    assert gq.attendee_amounts(17000, 1) == [17000]


def test_이미_참석자가_있으면_보내지_않는다(no_wait):
    """있는 참석자를 API로 읽을 길이 아직 없다. 통째 교체로 그 사람들을 지우지 않게 화면에 맡긴다."""
    page = Page([IDENTIFIED, listing(1)])
    with pytest.raises(gq.NotSent, match='이미 참석자 1명'):
        gq.save_attendees(page, 'E1', [OH])
    assert writes(page) == []


@pytest.mark.parametrize('reply', [listing(None), listing(0, currency='USD'), Res({}, 500)])
def test_지금_상태를_모르면_보내지_않는다(reply, no_wait):
    page = Page([IDENTIFIED, reply, reply])
    with pytest.raises(gq.NotSent):
        gq.save_attendees(page, 'E1', [OH])
    assert writes(page) == []


def test_후보에_정수_칸이_없으면_지어내지_않는다(no_wait):
    broken = dict(OH, instanceCount=None)
    page = Page([IDENTIFIED, listing(0)])
    with pytest.raises(gq.NotSent, match='instanceCount'):
        gq.save_attendees(page, 'E1', [broken])
    assert writes(page) == []


def test_같은_사람이_두_번이면_보내지_않는다():
    page = Page([])
    with pytest.raises(gq.NotSent, match='두 번'):
        gq.save_attendees(page, 'E1', [OH, OH])
    assert page.sent == []


def test_참석자가_없으면_아무것도_보내지_않는다():
    page = Page([])
    with pytest.raises(gq.NotSent):
        gq.save_attendees(page, 'E1', [])
    assert page.sent == []


def test_검증_거절이고_참석자가_그대로_0명이면_NotSent(no_wait):
    page = Page([IDENTIFIED, listing(0), Res({}, 400), listing(0)])
    with pytest.raises(gq.NotSent, match='참석자 수 변화 없음'):
        gq.save_attendees(page, 'E1', [OH])
    assert len(writes(page)) == 1


def test_보냈는데_결과를_모르면_MaybeSent_재시도_없음(no_wait):
    page = Page([IDENTIFIED, listing(0), Res({}, 502)])
    with pytest.raises(gq.MaybeSent) as caught:
        gq.save_attendees(page, 'E1', [OH])
    assert not isinstance(caught.value, gq.NotSent)
    assert len(writes(page)) == 1


def test_검증_거절로_보여도_참석자가_생겼으면_MaybeSent(no_wait):
    page = Page([IDENTIFIED, listing(0), Res({}, 400), listing(1)])
    with pytest.raises(gq.MaybeSent, match='0 -> 1') as caught:
        gq.save_attendees(page, 'E1', [OH])
    assert not isinstance(caught.value, gq.NotSent)


def test_다시_읽은_참석자_수가_다르면_확인_필요(no_wait):
    """보낸 2명이 끝내 2명으로 안 읽히면 멈춘다. 다시 보내지도 화면으로 또 하지도 않는다."""
    page = Page([IDENTIFIED, listing(0), SAVED] + [listing(1) for _ in gq.ATTENDEE_READBACK_WAITS])
    with pytest.raises(gq.AttendeeMismatch, match='보낸 2명 / 다시 읽은 참석자 수 1명') as caught:
        gq.save_attendees(page, 'E1', [OH, HONG])
    assert gq.ATTENDEE_HOLD in str(caught.value) and isinstance(caught.value, gq.MaybeSent)
    assert len(writes(page)) == 1
    assert no_wait == [w for w in gq.ATTENDEE_READBACK_WAITS if w]


def test_늦게_따라오면_기다렸다가_맞으면_끝(no_wait):
    page = Page([IDENTIFIED, listing(0), SAVED, listing(0), listing(1)])
    gq.save_attendees(page, 'E1', [OH])
    assert len(writes(page)) == 1 and len(no_wait) == 1


def test_응답에_status_가_없으면_확인_필요(no_wait):
    page = Page([IDENTIFIED, listing(0), Res({'data': {'employee': None}})])
    with pytest.raises(gq.AttendeeMismatch, match='status'):
        gq.save_attendees(page, 'E1', [OH])


def no_emp_key(monkeypatch):
    def fail(page):
        raise gq.NotSent('empKey 를 읽지 못했습니다')
    monkeypatch.setattr(gq, 'emp_key', fail)


EMP = Res({'data': {'empKey': 'EK1'}})
TYPES = {'attendee_GetAttendeeTypes': {'records': [
    {'atnTypeKey': 11, 'isDeleted': 'N'}, {'atnTypeKey': 22, 'isDeleted': 'Y'}]}}


def test_유형_키가_비면_멈춘다():
    """빈 목록으로 검색하면 후보가 안 나와서 참석자를 못 찾는다. 조용히 넘기지 않는다."""
    page = Page([EMP, Res({'attendee_GetAttendeeTypes': {'records': []}})])
    with pytest.raises(gq.NotSent, match='forEmpKey=empKey: 0건 / forEmpKey 없이: 0건'):
        gq.attendee_type_keys(page, 'U1')


def test_화면처럼_empKey_를_넣고_x_nui_없이_먼저_부른다():
    """2026-12-10 실측: GetExpenseProviderData 의 empKey -> forEmpKey, x-nui 없음 -> 10건."""
    page = Page([EMP, Res(TYPES)])
    assert gq.attendee_type_keys(page, 'U1') == [11]     # 지워진 유형은 뺀다
    assert len(page.sent) == 2                           # 되면 뒤의 모양은 묻지 않는다
    url, kw = page.sent[0]
    assert url == gq.ENDPOINT
    assert kw['data'] == {'operationName': 'GetExpenseProviderData', 'query': gq.EMP_KEY, 'variables': {}}
    url, kw = page.sent[1]
    assert url.endswith(gq.LEGACY_PATH)
    assert kw['data'] == {'action': 'Attendee', 'method': 'GetAttendeeTypes', 'data': {'forEmpKey': 'EK1'}}
    assert kw['headers'] == {'content-type': 'application/json', 'camelcase': 'Y', 'fixjson': 'Y'}


def test_다른_호출은_x_nui_를_그대로_보낸다():
    page = Page([Res({})])
    gq.legacy(page, 'Attendee', 'GetAttendeeData', {})
    assert page.sent[0][1]['headers'] == gq.LEGACY_HEADERS and gq.LEGACY_HEADERS['x-nui'] == 'Y'


def test_empKey_를_못_읽으면_전의_모양으로_물러선다(monkeypatch):
    no_emp_key(monkeypatch)
    page = Page([Res(TYPES)])
    assert gq.attendee_type_keys(page, 'U1') == [11]
    url, kw = page.sent[0]
    assert url.endswith(gq.LEGACY_PATH)
    assert kw['headers']['camelcase'] == 'Y' and kw['headers']['fixjson'] == 'Y'
    assert kw['headers']['x-nui'] == 'Y'              # 물러선 호출은 전과 같은 헤더
    assert kw['data'] == {'action': 'Attendee', 'method': 'GetAttendeeTypes',
                          'data': {}}                 # 2026-12-10 실측: 빈 요청이 된다


def test_empKey_호출이_비면_전의_모양으로_물러선다():
    page = Page([EMP, Res({'attendee_GetAttendeeTypes': {'records': None}}), Res(TYPES)])
    assert gq.attendee_type_keys(page, 'U1') == [11]
    asked = [(kw['data']['data'], 'x-nui' in kw['headers']) for _, kw in page.sent[1:]]
    assert asked == [({'forEmpKey': 'EK1'}, False), ({}, True)]


def test_짧은_문서가_거절되면_화면_문서로_empKey_를_묻는다():
    page = Page([Res({}, 400), IDENTIFIED, Res({'data': {'empKey': 'EK2'}})])
    assert gq.emp_key(page) == 'EK2'
    sent = page.sent[2][1]['data']
    assert sent['query'] == gq.EXPENSE_PROVIDER_DATA and sent['query'].lstrip().startswith(
        'query GetExpenseProviderData($reportId: String!')
    assert sent['variables'] == {'reportId': 'R1', 'userId': 'U1', 'contextRole': 'TRAVELER',
                                 'includeCXP': False, 'includeAttendeeTypes': False}


def test_두_문서_다_안_되면_NotSent():
    page = Page([Res({'errors': [{'message': 'no'}]}), IDENTIFIED, Res({'data': {'empKey': None}})])
    with pytest.raises(gq.NotSent, match='empKey'):
        gq.emp_key(page)
    assert gq._EMP_KEYS == {}                          # 못 읽은 것은 기억하지 않는다


def test_empKey_는_세션마다_한_번만_묻는다():
    page = Page([EMP, Res(TYPES), Res(TYPES)])
    assert gq.attendee_type_keys(page, 'U1') == [11]
    assert gq.attendee_type_keys(page, 'U1') == [11]
    assert gq.emp_key(page) == 'EK1'
    assert [url for url, _ in page.sent].count(gq.ENDPOINT) == 1
    other = Page([Res({'data': {'empKey': 'EK9'}})])   # 다른 세션은 다시 묻는다
    assert gq.emp_key(other) == 'EK9'
    # 닫힌 세션의 주소를 물려받은 새 세션이 남의 값을 꺼내면 안 된다
    gq._EMP_KEYS[id(other.context)] = (object(), 'STALE')
    other.replies.append(Res({'data': {'empKey': 'EK10'}}))
    assert gq.emp_key(other) == 'EK10'


# --- 드라이버: 한 명이라도 못 고르면 아무것도 안 보낸다 ----------------------

def driver(monkeypatch, found_for, amount=17000):
    from src.attach_receipts import Row
    from src.fix_expenses import Plan
    sent = []
    monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))
    monkeypatch.setattr(gq, 'attendee_type_keys', lambda page, uid: [11, 22])
    monkeypatch.setattr(gq, 'search_attendees',
                        lambda page, terms, keys: found_for.get(terms, []))
    monkeypatch.setattr(gq, 'save_attendees',
                        lambda page, eid, chosen: sent.append(chosen))
    row = Row(index=0, when=None, amount=amount, text='', expense_id='E1')
    d = Driver(Page([]), 'https://eu2.concursolutions.com/nui/expense/reports/R1', None)
    d.guard = lambda: None
    return d, row, sent, Plan


def test_둘_다_고르면_둘을_보낸다(monkeypatch):
    d, row, sent, Plan = driver(monkeypatch, {'kyungsik.oh': [OH], 'hong.gildong': [HONG]})
    plan = Plan(row=row, type_code=None, type_label='식음료',
                attendee='kyungsik.oh@example.com, hong.gildong@example.com')
    assert d._attendees_by_api(plan) == '참석자 2명'
    assert [a['atnKey'] for a in sent[0]] == ['K1', 'K2']


def test_한_명이라도_애매하면_아무도_안_보낸다(monkeypatch):
    """반쯤 고른 목록을 보내면 나머지가 지워진다. 전에 낸 사고가 그 모양이었다."""
    d, row, sent, Plan = driver(monkeypatch,
                                {'kyungsik.oh': [OH], 'oh': [OH, OTHER_OH]})
    plan = Plan(row=row, type_code=None, type_label='식음료',
                attendee='kyungsik.oh, oh')
    with pytest.raises(gq.NotSent, match='유일하게 고르지 못했습니다'):
        d._attendees_by_api(plan)
    assert sent == []


def test_아무도_못_찾아도_아무도_안_보낸다(monkeypatch):
    d, row, sent, Plan = driver(monkeypatch, {})
    plan = Plan(row=row, type_code=None, type_label='식음료', attendee='없는사람')
    with pytest.raises(gq.NotSent):
        d._attendees_by_api(plan)
    assert sent == []


def test_같은_사람을_두_번_적어도_한_번만(monkeypatch):
    d, row, sent, Plan = driver(monkeypatch,
                                {'kyungsik.oh': [OH], 'Oh Kyungsik': [OH]})
    plan = Plan(row=row, type_code=None, type_label='식음료',
                attendee='kyungsik.oh@example.com, Oh Kyungsik')
    assert d._attendees_by_api(plan) == '참석자 1명'
    assert len(sent[0]) == 1


def test_참석자가_애매하면_화면_경로로_간다(monkeypatch):
    """NotSent 다 - 아무것도 안 보냈으므로 화면으로 넘어가도 안전하다."""
    d, row, sent, Plan = driver(monkeypatch, {})
    went = []
    monkeypatch.setattr('src.fix_expenses.apply_plan',
                        lambda *a, **k: went.append(1) or 'ok')
    plan = Plan(row=row, type_code=None, type_label='식음료', attendee='없는사람')
    d.apply_edit(plan)
    assert went == [1] and sent == []


def _raise(exc):
    def go(*a, **k):
        raise exc
    return go


def test_이미_참석자가_있어_못_보내면_화면이_맞춘다(monkeypatch):
    """save_attendees 의 NotSent(이미 참석자 있음)는 화면 경로로 넘어간다 - 아무것도 안 보냈다."""
    d, row, _, Plan = driver(monkeypatch, {'kyungsik.oh': [OH]})
    monkeypatch.setattr(gq, 'save_attendees', _raise(gq.NotSent('이미 참석자 1명이 있습니다')))
    went = []
    monkeypatch.setattr('src.fix_expenses.apply_plan', lambda *a, **k: went.append(1) or 'ok')
    d.apply_edit(Plan(row=row, type_code=None, type_label='식음료', attendee='kyungsik.oh'))
    assert went == [1]


def test_보낸_뒤_결과가_다르면_화면으로_가지_않는다(monkeypatch):
    d, row, _, Plan = driver(monkeypatch, {'kyungsik.oh': [OH]})
    monkeypatch.setattr(gq, 'save_attendees', _raise(gq.AttendeeMismatch(gq.ATTENDEE_HOLD)))
    went = []
    monkeypatch.setattr('src.fix_expenses.apply_plan', lambda *a, **k: went.append(1) or 'ok')
    with pytest.raises(gq.AttendeeMismatch):
        d.apply_edit(Plan(row=row, type_code=None, type_label='식음료', attendee='kyungsik.oh'))
    assert went == []
