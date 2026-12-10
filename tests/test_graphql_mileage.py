"""마일리지 경비 생성. 이건 '고치기' 가 아니라 '만들기' 다.

틀리면 없던 재무 기록이 생기고 사람이 찾아 지워야 한다. 그래서 이 파일의 본문은
"하나라도 못 정하면 아무것도 보내지 않는다" 와 "보낸 뒤에는 화면으로 또 만들지 않는다" 다.

보내는 호출은 화면이 보내는 것 그대로다(2026-12-10 survey9 `mileage.test`). 아래 응답은 전부
지어낸 값이다 - 실측 값은 저장소에 두지 않는다(키 이름과 모양만 실측을 따른다).
"""
import hashlib
from datetime import date
from decimal import Decimal

import pytest

from src import concur_graphql as gq
from src import concur_mileage_save_document as save_doc
from src import concur_new_entry_document as new_doc


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    gq.forget()
    gq._TOLD.clear()
    monkeypatch.setitem(gq._POSTED, 'ok', None)   # 목록 질의 판 선택이 다른 테스트로 새지 않게
    monkeypatch.delenv('AUTO_CONCUR_NO_GRAPHQL', raising=False)


# survey9 의 화면 저장 요청 그대로(키 이름만).
CAPTURED_FIELDS = {
    'comment', 'countryCode', 'custom13', 'custom14', 'endLocation', 'exchangeRate', 'expenseTypeId',
    'hasCaravanAttached', 'hasDogIncluded', 'hasForestOrConstructionSiteRoadInRoute', 'hasForestRoadInRoute',
    'hasMachinery', 'hasMobileCanteenOrHeavyLoadAttached', 'hasPublicCharging', 'hasTrailerAttached',
    'isExpensePartOfTravelAllowance', 'isMarkedAsHigherRate', 'odometerEnd', 'odometerStart',
    'passengerCount', 'paymentTypeId', 'personalDistance', 'receiptImageId', 'receiptTypeId', 'routeId',
    'startLocation', 'taxRateLocation', 'totalDistance', 'transactionAmount', 'transactionDate', 'vehicleId'}
CAPTURED_VARIABLES = {
    'attendees', 'contextRole', 'expenseListDetailFormId', 'expenseTypeId', 'fields', 'policyId',
    'reportId', 'shouldIncludeRpeKey', 'showAttendeeField', 'taxFields', 'userId'}
CAPTURED_FORM_VARIABLES = {
    'reportId', 'userId', 'reportIdAsID', 'userIdAsID', 'expenseTypeId', 'contextRole',
    'shouldFetchExpenseForm', 'showAttendeeField', 'expenseTypeChangeContext'}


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
    """작전 이름으로 답을 고른다. 답이 함수면 변수를 받아 응답을 만든다."""
    url = 'https://eu2.concursolutions.com/nui/expense/reports/R1/expenses'

    def __init__(self, replies):
        sent = self.sent = []

        class Req:
            @staticmethod
            def post(url, **kw):
                sent.append(kw)
                name = (kw.get('data') or {}).get('operationName')
                reply = replies.get(name)
                if reply is None:
                    raise AssertionError(f'예상하지 않은 호출: {name}')
                if callable(reply):
                    reply = reply(kw['data']['variables'])
                return reply

        self.context = type('C', (), {'request': Req()})()

    def names(self):
        return [kw['data']['operationName'] for kw in self.sent]


def lv(id_, code=None, value='표시'):
    return {'__typename': 'ListValue', 'isValid': None,
            'listValue': {'id': id_, 'code': code, 'value': value}}


def field(id_, value=None, options=None, default=None):
    return {'id': id_, 'label': id_, 'value': value, 'options': options,
            'defaultValue': default, 'requiredForSave': True}


CARS = [{'id': '701', 'code': None, 'value': '12가3456'},
        {'id': '702', 'code': None, 'value': '34나5678'}]


def form_fields(**override):
    fields = {
        'expenseType': field('expenseType', lv('MILEG')),
        'transactionDate': field('transactionDate', {'dateValue': '2026-12-10'}),
        'ctryCode': field('ctryCode', lv('KR', 'KR', '대한민국')),
        'fromLocation': field('fromLocation', {'stringValue': None}),
        'toLocation': field('toLocation', {'stringValue': None}),
        'foreignOrDomestic': field('foreignOrDomestic', lv('DOM', 'DOM')),
        'transactionCurrencyName': field('transactionCurrencyName', lv('KRW', 'KRW', 'Korean Won')),
        'paymentType': field('paymentType', lv('PT01', 'CASH')),
        'exchangeRate': field('exchangeRate', {'__typename': 'ExchangeRateValue',
                                               'operation': 'MULTIPLY', 'value': 1}),
        'isPartOfTravelAllowance': field('isPartOfTravelAllowance', {'booleanValue': False}),
        'receiptType': field('receiptType', lv('RT01')),
        'comment': field('comment', {'stringValue': None}),
        'custom13': field('custom13', lv('abc123def', 'P1')),
        'custom14': field('custom14', None),
        'HIGHER_RATE': field('HIGHER_RATE', {'booleanValue': None}),
        'carKey': field('carKey', lv('701', None, '12가3456'), options=CARS),
        'distanceToDate': field('distanceToDate', {'integerValue': 1234}),
        'odometerStart': field('odometerStart', None),
        'totalDistance': field('totalDistance', {'integerValue': None}),
        'passengerCount': field('passengerCount', {'integerValue': None}),
        'TRAILER': field('TRAILER', {'booleanValue': False}),
        'DOG': field('DOG', {}),
        'transactionAmount': field('transactionAmount', {'amountValue': None}),
    }
    for key, value in override.items():
        if value is None:
            fields.pop(key, None)
        else:
            fields[key] = value
    return list(fields.values())


def car_configs(details=None):
    if details is None:
        details = [{'CarKey': 701, 'VehicleId': '12가3456', 'DistanceToDate': 1234, 'IsPreferred': 'Y',
                    'IsDeleted': 'N'},
                   {'CarKey': 702, 'VehicleId': '34나5678', 'DistanceToDate': 50, 'IsPreferred': 'N',
                    'IsDeleted': 'N'}]
    return {'Car_GetCarConfigs': {'CarConfigs': {'CarConfig': {'CarDetails': {'CarDetail': details}}}}}


def new_form(fields=None, cars=None, policy=None):
    return Res({'data': {
        'employee': {'expenseReport': {'reportId': 'R1', 'reportDetails': {
            'id': 'R1', 'policy': policy if policy is not None else
            {'id': 'POL1', 'expenseListDetailFormId': None}}}},
        'newExpenseForm': {'mainForm': {'fields': fields if fields is not None else form_fields()},
                           'backendMileageConfigs': cars if cars is not None else car_configs()}}})


def created(expense_id='NEW1'):
    return Res({'data': {'createExpense': {
        'id': expense_id,
        'entry': {'id': expense_id, 'transactionAmount': {'value': 112000, 'currencyCode': 'KRW'}},
        'entryExceptions': {'countOfExceptions': 0, 'hasBlockingExceptions': False,
                            'entryExceptions': []}}}})


def stored(expense_id='NEW1', **change):
    """만든 경비를 다시 읽은 응답. 기본은 계획과 같은 값."""
    values = {'date': '2026-09-07', 'origin': '서울', 'destination': '부산', 'car': '701',
              'distance': 400, 'passengers': 1, 'amount': 112000}
    values.update(change)
    fields = [
        {'id': 'transactionDate', 'value': {'dateValue': values['date']}},
        {'id': 'fromLocation', 'value': {'stringValue': values['origin']}},
        {'id': 'toLocation', 'value': {'stringValue': values['destination']}},
        {'id': 'carKey', 'value': lv(values['car'])},
        {'id': 'totalDistance', 'value': {'integerValue': values['distance']}},
        {'id': 'passengerCount', 'value': {'integerValue': values['passengers']}},
        {'id': 'transactionAmount', 'value': {'amountValue': {'value': values['amount'],
                                                              'currencyCode': 'KRW'}}},
    ]
    return Res({'data': {
        'employee': {'expenseReport': {'reportId': 'R1', 'entry': {'id': expense_id}}},
        'existingExpenseForm': {'expenseId': expense_id, 'mainForm': {'fields': fields}}}})


def listing(*ids):
    return Res({'data': {'reportEntriesDetails': {'reportId': 'R1', 'entries': [
        {'expenseId': i, 'summary': {'id': i, 'transactionDate': '2026-09-01',
                                     'transactionAmount': {'value': 1000, 'currencyCode': 'KRW'}}}
        for i in ids]}}})


def listings(*answers):
    """경비 목록 질의가 부를 때마다 차례로 답한다(저장 전, 저장 실패 뒤)."""
    queue = list(answers)
    return lambda variables: queue.pop(0) if len(queue) > 1 else queue[0]


def wire(monkeypatch):
    monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))
    monkeypatch.setattr(gq, 'expense_type_id', lambda *a: 'MILEG')


def replies(**change):
    base = {'GetNewExpenseEntry': new_form(), 'SaveNewExpenseEntry': created(),
            'GetExistingExpenseEntry': stored(), 'GetExistingExpenseEntries': listing('OLD1', 'OLD2')}
    base.update(change)
    return base


def run(page, **kw):
    args = dict(type_name=gq.MILEAGE_TYPE_NAMES, vehicle='12가3456', when='2026-09-07',
                origin='서울', destination='부산', distance='400', passengers='1',
                description='고객사 방문', rate='280')
    args.update(kw)
    return gq.create_mileage(page, **args)


def save_call(page):
    hit = [kw['data'] for kw in page.sent if kw['data']['operationName'] == 'SaveNewExpenseEntry']
    assert len(hit) == 1
    return hit[0]


# --- 고정한 문서 ------------------------------------------------------------

def test_화면_문서는_한_글자도_바뀌지_않았다():
    assert hashlib.sha256(save_doc.DOCUMENT.encode()).hexdigest() == save_doc.SHA256
    assert hashlib.sha256(new_doc.DOCUMENT.encode()).hexdigest() == new_doc.SHA256
    assert save_doc.DOCUMENT.startswith('mutation SaveNewExpenseEntry(')
    assert 'CDS_addRecentExpenseTypes(policyId: $policyId, expenseTypeId: $expenseTypeId)' in save_doc.DOCUMENT
    assert 'query GetNewExpenseEntry(' in new_doc.DOCUMENT and 'backendMileageConfigs' in new_doc.DOCUMENT


# --- 보내는 내용 ------------------------------------------------------------

def test_저장_입력_키는_화면이_보낸_것과_정확히_같다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies())
    saved = run(page)
    sent = save_call(page)
    assert set(sent['variables']['fields']) == CAPTURED_FIELDS
    assert set(sent['variables']) == CAPTURED_VARIABLES          # `skip` 을 덧붙이지 않는다
    assert sent['query'] == save_doc.DOCUMENT
    assert saved.expense_id == 'NEW1'


def test_보내는_값의_출처(monkeypatch):
    wire(monkeypatch)
    page = Page(replies())
    run(page)
    sent = save_call(page)['variables']
    f = sent['fields']
    # 우리 값
    assert f['transactionDate'] == '2026-09-07'
    assert (f['startLocation'], f['endLocation']) == ('서울', '부산')
    assert f['totalDistance'] == 400 and f['passengerCount'] == 1 and f['comment'] == '고객사 방문'
    assert f['vehicleId'] == '701'                                          # carKey 선택지 id
    assert f['transactionAmount'] == {'value': 112000, 'currencyCode': 'KRW'}  # 400 x 280
    # 폼 값
    assert f['countryCode'] == 'KR' and f['taxRateLocation'] == 'DOM'
    assert f['paymentTypeId'] == 'PT01' and f['receiptTypeId'] == 'RT01'
    assert f['exchangeRate'] == {'operation': 'MULTIPLY', 'value': 1}
    assert f['custom13'] == {'value': 'abc123def'}
    assert f['custom14'] == {'listItemId': None, 'value': None}
    assert f['odometerStart'] == 1234                                       # 고른 차의 DistanceToDate
    # 고정 값
    assert f['personalDistance'] == 0
    assert f['odometerEnd'] is None and f['routeId'] is None and f['receiptImageId'] is None
    assert f['expenseTypeId'] == 'MILEG'
    flags = [k for k in CAPTURED_FIELDS if k.startswith('has')] + [
        'isExpensePartOfTravelAllowance', 'isMarkedAsHigherRate']
    assert all(f[k] is False for k in flags)
    # 변수
    assert sent['policyId'] == 'POL1' and sent['expenseTypeId'] == 'MILEG'
    assert sent['reportId'] == 'R1' and sent['userId'] == 'U1' and sent['contextRole'] == 'TRAVELER'
    assert sent['attendees'] is None and sent['taxFields'] is None
    assert sent['expenseListDetailFormId'] is None
    assert sent['shouldIncludeRpeKey'] is False and sent['showAttendeeField'] is False


def test_새_폼은_화면_문서와_변수로_읽는다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies())
    run(page)
    form = page.sent[0]['data']
    assert form['operationName'] == 'GetNewExpenseEntry' and form['query'] == new_doc.DOCUMENT
    assert set(form['variables']) == CAPTURED_FORM_VARIABLES
    assert form['variables']['expenseTypeId'] == 'MILEG'
    assert form['variables']['shouldFetchExpenseForm'] is True


def test_화면이_저장_뒤에_보내는_호출은_보내지_않는다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies())
    run(page)
    assert page.names() == ['GetNewExpenseEntry', 'GetExistingExpenseEntries', 'SaveNewExpenseEntry',
                            'GetExistingExpenseEntry']


def test_다시_읽기는_고정한_문서로_폼까지_읽는다(monkeypatch):
    from src.concur_entry_document import DOCUMENT
    wire(monkeypatch)
    page = Page(replies())
    run(page)
    back = page.sent[-1]['data']
    assert back['query'] == DOCUMENT
    assert back['variables']['expenseId'] == 'NEW1' and back['variables']['expenseIdAsID'] == 'NEW1'
    assert back['variables']['shouldFetchExpenseForm'] is True


def test_긴_차량_요율(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetExistingExpenseEntry=stored(distance=1, amount=470)))
    run(page, distance='1', rate='470')
    assert save_call(page)['variables']['fields']['transactionAmount']['value'] == 470


def test_차량_설정은_문자열_JSON이나_한_대짜리여도_읽는다():
    import json
    one = {'CarKey': 9, 'DistanceToDate': 3, 'IsDeleted': 'N'}
    assert gq.car_details(json.dumps(car_configs(one))) == [one]
    assert gq.car_details(car_configs([one, dict(one, CarKey=8, IsDeleted='Y')])) == [one]
    assert gq.car_details(None) == [] and gq.car_details('not json') == []


# --- 못 정하면 아무것도 안 보낸다 ---------------------------------------------

def no_write(page):
    assert 'SaveNewExpenseEntry' not in page.names()


def test_차량이_애매하면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    twins = [{'id': '701', 'value': '12가3456'}, {'id': '709', 'value': '12가3456'}]
    fields = form_fields(carKey=field('carKey', lv('701'), options=twins))
    page = Page(replies(GetNewExpenseEntry=new_form(fields)))
    with pytest.raises(gq.NotSent, match='유일하게 고르지 못했습니다'):
        run(page)
    no_write(page)


def test_없는_차량이면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies())
    with pytest.raises(gq.NotSent, match='유일하게 고르지 못했습니다'):
        run(page, vehicle='없는차량')
    no_write(page)


def test_차량_설정에_고른_차가_없으면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=new_form(cars=car_configs([{'CarKey': 702, 'DistanceToDate': 5}]))))
    with pytest.raises(gq.NotSent, match='backendMileageConfigs'):
        run(page)
    no_write(page)


def test_누적거리가_폼과_다르면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    fields = form_fields(distanceToDate=field('distanceToDate', {'integerValue': 99}))
    page = Page(replies(GetNewExpenseEntry=new_form(fields)))
    with pytest.raises(gq.NotSent, match='누적 거리'):
        run(page)
    no_write(page)


@pytest.mark.parametrize('missing', ['paymentType', 'receiptType', 'ctryCode', 'foreignOrDomestic',
                                     'custom13', 'transactionCurrencyName', 'exchangeRate'])
def test_폼_기본값이_없으면_안_보낸다(monkeypatch, missing):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=new_form(form_fields(**{missing: field(missing, {})}))))
    with pytest.raises(gq.NotSent, match=missing):
        run(page)
    no_write(page)


def test_폼에_칸이_없어도_안_보낸다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=new_form(form_fields(paymentType=None))))
    with pytest.raises(gq.NotSent, match='paymentType'):
        run(page)
    no_write(page)


def test_현재값이_없으면_기본값의_선택지_id를_쓴다(monkeypatch):
    wire(monkeypatch)
    fields = form_fields(paymentType=field('paymentType', {}, default={'listItemId': 'PT09', 'value': '현금'}))
    page = Page(replies(GetNewExpenseEntry=new_form(fields)))
    run(page)
    assert save_call(page)['variables']['fields']['paymentTypeId'] == 'PT09'


@pytest.mark.parametrize('change, why', [
    (dict(distance='12.5'), '정수가 아닙니다'),
    (dict(passengers=None), '탑승자 수'),
    (dict(rate=None), '요율'),
    (dict(rate='280.5', distance='1'), '양의 정수 원'),
])
def test_우리_값을_못_정하면_안_보낸다(monkeypatch, change, why):
    wire(monkeypatch)
    page = Page(replies())
    with pytest.raises(gq.NotSent, match=why):
        run(page, **change)
    no_write(page)


def test_원화가_아니면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    fields = form_fields(transactionCurrencyName=field('transactionCurrencyName', lv('USD', 'USD')))
    page = Page(replies(GetNewExpenseEntry=new_form(fields)))
    with pytest.raises(gq.NotSent, match='KRW'):
        run(page)
    no_write(page)


def test_환율이_1이_아니면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    fields = form_fields(exchangeRate=field('exchangeRate', {'operation': 'MULTIPLY', 'value': 1300}))
    page = Page(replies(GetNewExpenseEntry=new_form(fields)))
    with pytest.raises(gq.NotSent, match='환율'):
        run(page)
    no_write(page)


def test_custom14_에_값이_있으면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=new_form(form_fields(custom14=field('custom14', lv('X1'))))))
    with pytest.raises(gq.NotSent, match='custom14'):
        run(page)
    no_write(page)


def test_정책_ID가_없으면_안_보낸다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=new_form(policy={})))
    with pytest.raises(gq.NotSent, match='정책 ID'):
        run(page)
    no_write(page)


def test_새_폼이_HTTP_오류면_NotSent(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=Res({}, status=400)))
    with pytest.raises(gq.NotSent, match='HTTP 400'):
        run(page)
    no_write(page)


def test_준비_중의_어떤_예외도_NotSent(monkeypatch):
    """보내기 전이면 무엇이 터졌든 화면으로 넘어가도 안전하다 - 그래서 NotSent 로 바꾼다."""
    wire(monkeypatch)
    monkeypatch.setattr(gq, 'mileage_fields', lambda *a, **k: {}['x'])
    page = Page(replies())
    with pytest.raises(gq.NotSent, match='KeyError'):
        run(page)
    no_write(page)


# --- 보낸 뒤 ---------------------------------------------------------------

def test_저장이_HTTP_오류면_MaybeSent(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=Res({}, status=500)))
    with pytest.raises(gq.MaybeSent):
        run(page)


def test_저장_전_목록을_못_읽으면_안_보낸다(monkeypatch):
    """검증 거절을 확인할 기준이 없다. 아직 안 보냈으니 화면으로 간다."""
    wire(monkeypatch)
    page = Page(replies(GetExistingExpenseEntries=Res({}, status=500)))
    with pytest.raises(gq.NotSent, match='경비 목록'):
        run(page)
    no_write(page)


def refused(**body):
    return Res(body, status=400)


VALIDATION = {'message': 'Variable "$fields" got invalid value 1; Expected type "String".',
              'extensions': {'code': 'BAD_USER_INPUT'}}


def test_HTTP_400_검증_거절이고_목록이_그대로면_NotSent(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=refused(errors=[VALIDATION])))
    with pytest.raises(gq.NotSent, match='실행 전에 거절'):
        run(page)
    assert page.names().count('GetExistingExpenseEntries') == 2   # 저장 전·실패 뒤


def test_HTTP_400_은_본문을_못_읽어도_검증_거절이다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=Res(None, status=400)))
    with pytest.raises(gq.NotSent):
        run(page)


@pytest.mark.parametrize('data', [None, {'createExpense': None}, {}])
def test_errors_와_빈_createExpense_검증_코드면_NotSent(monkeypatch, data):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=Res({'errors': [
        {'message': 'x', 'extensions': {'code': 'GRAPHQL_VALIDATION_FAILED'}}], 'data': data})))
    with pytest.raises(gq.NotSent, match='실행 전에 거절'):
        run(page)


def test_HTTP_400_이어도_목록이_바뀌었으면_MaybeSent(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=refused(errors=[VALIDATION]),
                        GetExistingExpenseEntries=listings(listing('OLD1', 'OLD2'),
                                                           listing('OLD1', 'OLD2', 'NEW9'))))
    with pytest.raises(gq.MaybeSent, match='2건 -> 3건') as caught:
        run(page)
    assert not isinstance(caught.value, gq.NotSent)


def test_HTTP_400_이어도_목록을_다시_못_읽으면_MaybeSent(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=refused(errors=[VALIDATION]),
                        GetExistingExpenseEntries=listings(listing('OLD1'), Res({}, status=500))))
    with pytest.raises(gq.MaybeSent, match='다시 읽지 못했습니다'):
        run(page)


@pytest.mark.parametrize('reply', [
    Res({}, status=500),
    Res({}, status=504),
    Res({'errors': [{'message': 'Internal error', 'extensions': {'code': 'INTERNAL_SERVER_ERROR'}}], 'data': None}),
    Res({'errors': [{'message': 'x', 'extensions': {'code': 'GRAPHQL_VALIDATION_FAILED'}},
                    {'message': 'Downstream timeout'}], 'data': None}),          # 애매한 오류가 섞였다
    Res({'errors': [{'message': 'x', 'extensions': {'code': 'BAD_USER_INPUT'}}],
         'data': {'createExpense': {'id': 'NEW1'}}}),                            # id 가 왔다
    Res({'errors': [{'message': 'y'}],
         'data': {'createExpense': {'id': 'NEW1'}}}, status=400),                # 400 이어도 id 가 왔다
])
def test_검증_거절이_아니면_MaybeSent(monkeypatch, reply):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=reply))
    with pytest.raises(gq.MaybeSent) as caught:
        run(page)
    assert not isinstance(caught.value, gq.NotSent)


def test_네트워크_오류는_MaybeSent(monkeypatch):
    wire(monkeypatch)

    def boom(variables):
        raise TimeoutError('timeout')
    page = Page(replies(SaveNewExpenseEntry=boom))
    with pytest.raises(gq.MaybeSent, match='TimeoutError'):
        run(page)


def test_생성_응답에_id_가_없으면_성공으로_치지_않는다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(SaveNewExpenseEntry=Res({'data': {'createExpense': {}}})))
    with pytest.raises(gq.MaybeSent, match='createExpense.id'):
        run(page)


@pytest.mark.parametrize('change, label', [
    (dict(date='2026-09-08'), '날짜'), (dict(origin='대전'), '출발지'), (dict(destination='대구'), '도착지'),
    (dict(car='702'), '차량'), (dict(distance=40), '거리'), (dict(passengers=2), '탑승자 수'),
    (dict(amount=188000), '금액'),
])
def test_다시_읽은_값이_다르면_보류한다(monkeypatch, change, label):
    wire(monkeypatch)
    page = Page(replies(GetExistingExpenseEntry=stored(**change)))
    with pytest.raises(gq.MileageMismatch, match=gq.HOLD_MESSAGE) as caught:
        run(page)
    assert caught.value.expense_id == 'NEW1'
    assert label in str(caught.value) and 'NEW1' in str(caught.value)


def test_다시_읽지_못해도_보류한다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetExistingExpenseEntry=Res({}, status=500)))
    with pytest.raises(gq.MileageMismatch, match='다시 읽지 못했습니다') as caught:
        run(page)
    assert caught.value.expense_id == 'NEW1'


# --- 경비유형 고르기 --------------------------------------------------------

def types_page(*types):
    return Page({'GetReportIdAndKey': Res({'data': {'employee': {'expenseReport': {
                     'reportId': 'R1', 'reportDetails': {'id': 'R1', 'policy': {'id': 'P1'}}}}}}),
                 'GetExpenseTypesForReport': Res({'data': {'expenseTypesForReport': list(types)}})})


def test_경비유형은_유일할_때만_고른다():
    page = types_page({'id': 'M1', 'code': 'MILEG', 'name': '자동차 마일리지', 'text': '자동차 마일리지'},
                      {'id': 'M2', 'code': 'MILE2', 'name': '회사차 마일리지', 'text': '회사차 마일리지'})
    assert gq.expense_type_id(page, '자동차 마일리지', 'R1', 'U1', 'TRAVELER') == 'M1'


def test_경비유형이_애매하면_멈춘다():
    page = types_page({'id': 'M1', 'code': 'A', 'name': '마일리지', 'text': '마일리지'},
                      {'id': 'M2', 'code': 'B', 'name': '마일리지', 'text': '마일리지'})
    with pytest.raises(gq.NotSent, match='유일하게 고르지 못했습니다'):
        gq.expense_type_id(page, '마일리지', 'R1', 'U1', 'TRAVELER')


def test_영어_이름도_찾는다():
    """2026-12-10: API 의 유형 이름이 'Personal Car Mileage' 였다."""
    page = types_page({'id': 'M1', 'code': 'X', 'name': 'Personal Car Mileage', 'text': 'Personal Car Mileage'},
                      {'id': 'M2', 'code': 'Y', 'name': 'Company Car Mileage', 'text': 'Company Car Mileage'})
    assert gq.expense_type_id(page, gq.MILEAGE_TYPE_NAMES, 'R1', 'U1', 'TRAVELER') == 'M1'


def test_이름_여럿이_다른_유형에_맞으면_멈춘다():
    page = types_page({'id': 'M1', 'code': 'X', 'name': 'Personal Car Mileage', 'text': 'Personal Car Mileage'},
                      {'id': 'M2', 'code': 'Y', 'name': '자동차 마일리지', 'text': '자동차 마일리지'})
    with pytest.raises(gq.NotSent, match='유일하게 고르지 못했습니다'):
        gq.expense_type_id(page, gq.MILEAGE_TYPE_NAMES, 'R1', 'U1', 'TRAVELER')


def test_경비유형_이름이_조금_달라도_포함으로_찾는다():
    """2026-11-06 실측: '자동차 마일리지' 가 40개 중 정확히 맞는 것이 없었다."""
    page = types_page({'id': 'M1', 'code': 'CARML', 'name': '자동차 마일리지 (개인차량)',
                       'text': '자동차 마일리지 (개인차량)'},
                      {'id': 'X1', 'code': 'MEAL', 'name': '식음료', 'text': '식음료'})
    assert gq.expense_type_id(page, '자동차 마일리지', 'R1', 'U1', 'TRAVELER') == 'M1'


def test_포함으로도_여럿이면_후보를_알려준다():
    page = types_page({'id': 'M1', 'code': 'A', 'name': '자동차 마일리지 (개인)', 'text': '자동차 마일리지 (개인)'},
                      {'id': 'M2', 'code': 'B', 'name': '자동차 마일리지 (법인)', 'text': '자동차 마일리지 (법인)'})
    with pytest.raises(gq.NotSent, match='후보:'):
        gq.expense_type_id(page, '자동차 마일리지', 'R1', 'U1', 'TRAVELER')


# --- 마일리지 흐름에 끼워진 자리 --------------------------------------------

URL = 'https://eu2.concursolutions.com/nui/expense/reports/R1'
ROW = {'vehicle': '12가3456', 'date': '2026-09-07', 'origin': '서울', 'destination': '부산',
       'distance': '400', 'passengers': '1', 'description': '고객사 방문', 'rate': '280'}


class FlowPage(Page):
    def goto(self, *a, **k):
        return None

    def wait_for_timeout(self, n):
        return None


def screen_spy(monkeypatch, mc):
    went = []
    monkeypatch.setattr(mc, '_report_ids', lambda page, *a, **k: set())
    monkeypatch.setattr(mc.ui, 'click_target', lambda *a, **k: went.append('click'))
    monkeypatch.setattr(mc, '_click_unique_text',
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError('화면 경로')))
    return went


def test_흐름_API로_만들면_화면_경로로_안_간다(monkeypatch):
    from src import mileage_concur as mc
    wire(monkeypatch)
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    went = screen_spy(monkeypatch, mc)
    page = FlowPage(replies())
    assert mc.create_one(page, URL, dict(ROW), None) == 'NEW1'
    assert went == []
    assert set(save_call(page)['variables']['fields']) == CAPTURED_FIELDS


def test_흐름_보내기_전_HTTP_오류면_화면으로_만든다(monkeypatch, capsys):
    from src import mileage_concur as mc
    wire(monkeypatch)
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    went = screen_spy(monkeypatch, mc)
    page = FlowPage(replies(GetNewExpenseEntry=Res({}, status=503)))
    with pytest.raises(RuntimeError, match='화면 경로'):
        mc.create_one(page, URL, dict(ROW), None)
    assert went == ['click']
    no_write(page)
    assert '화면으로 만듭니다' in capsys.readouterr().out


def test_흐름_다시_읽은_값이_다르면_보류하고_화면으로_안_만든다(monkeypatch, capsys):
    from src import mileage_concur as mc
    wire(monkeypatch)
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    went = screen_spy(monkeypatch, mc)
    page = FlowPage(replies(GetExistingExpenseEntry=stored(amount=1)))
    with pytest.raises(mc.UncertainMileageCreate, match=gq.HOLD_MESSAGE) as caught:
        mc.create_one(page, URL, dict(ROW), None)
    assert caught.value.expense_id == 'NEW1'
    assert went == []
    assert gq.HOLD_MESSAGE in capsys.readouterr().out


def test_흐름_검증_거절이면_화면으로_만든다(monkeypatch):
    from src import mileage_concur as mc
    wire(monkeypatch)
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    went = screen_spy(monkeypatch, mc)
    page = FlowPage(replies(SaveNewExpenseEntry=refused(errors=[VALIDATION])))
    with pytest.raises(RuntimeError, match='화면 경로'):
        mc.create_one(page, URL, dict(ROW), None)
    assert went == ['click']


def test_흐름_검증_거절인데_목록이_바뀌면_보류한다(monkeypatch):
    from src import mileage_concur as mc
    wire(monkeypatch)
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    went = screen_spy(monkeypatch, mc)
    page = FlowPage(replies(SaveNewExpenseEntry=refused(errors=[VALIDATION]),
                            GetExistingExpenseEntries=listings(listing('OLD1'), listing('OLD1'),  # 중복 확인, 저장 전
                                                                   listing('OLD1', 'NEW9'))))
    with pytest.raises(mc.UncertainMileageCreate):
        mc.create_one(page, URL, dict(ROW), None)
    assert went == []


def test_흐름_보낸_뒤_모르면_화면으로_또_만들지_않는다(monkeypatch):
    from src import mileage_concur as mc
    wire(monkeypatch)
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    went = screen_spy(monkeypatch, mc)
    page = FlowPage(replies(SaveNewExpenseEntry=Res({}, status=502)))
    with pytest.raises(mc.UncertainMileageCreate):
        mc.create_one(page, URL, dict(ROW), None)
    assert went == []


def test_흐름_보류는_needs_review_로_남고_다시_만들지_않는다(monkeypatch, tmp_path):
    from src import mileage_concur as mc
    seen = {}

    def hold(page, url, row, image):
        seen['row'] = row
        raise mc.UncertainMileageCreate(gq.HOLD_MESSAGE + ' (경비 NEW1: 금액 ...)', 'NEW1')

    class Book:
        dirty = False

        def __init__(self, folder):
            self.rows = [dict(ROW, id='L1', kind='short', map='m.png', map_sha256='x')]

        def check_image(self, row):
            return 'm.png'

        def validate_rows(self, rows):
            return rows

        def save(self):
            seen['saved'] = [dict(r) for r in self.rows]
    monkeypatch.setattr(mc, 'MileageBook', Book)
    monkeypatch.setattr(mc, 'checked_row', lambda r: dict(r))
    monkeypatch.setattr(mc, 'create_one', hold)
    result = mc.run_in_session(object(), URL, tmp_path)
    assert result == 1
    row = seen['saved'][0]
    assert row['concur_state'] == 'needs_review' and row['concur_expense_id'] == 'NEW1'
    assert gq.HOLD_MESSAGE in row['concur_note']


def test_지도가_실패해도_경비는_남는다(monkeypatch, capsys):
    from src import mileage_concur as mc
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    monkeypatch.setattr(gq, 'create_mileage',
                        lambda page, *a, **k: gq.Saved('NEW1', False, (), ()))
    monkeypatch.setattr(gq, 'attach_receipt',
                        lambda *a, **k: (_ for _ in ()).throw(gq.NotSent('파일 없음')))
    page = type('P', (), {'goto': lambda s, *a, **k: None})()
    assert mc._create_by_api(page, URL, dict(ROW), 'map.png') == 'NEW1'
    assert '지도 첨부는 못 했습니다' in capsys.readouterr().out


def test_요율을_넘긴다(monkeypatch):
    from src import mileage_concur as mc
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    got = {}
    monkeypatch.setattr(gq, 'create_mileage',
                        lambda page, *a, **k: got.update(k, names=a[0]) or gq.Saved('NEW1', False, (), ()))
    page = type('P', (), {'goto': lambda s, *a, **k: None})()
    mc._create_by_api(page, URL, dict(ROW, rate='470'), None)
    assert got['rate'] == '470' and 'Personal Car Mileage' in got['names']


def test_어떤_예외도_화면_경로를_막지_않는다(capsys):
    """page 가 예상한 모양이 아니어도 지금까지 되던 것은 그대로 돼야 한다."""
    from src import mileage_concur as mc
    assert mc._create_by_api(object(), 'https://eu2.concursolutions.com/x', dict(ROW), None) is None
    assert '화면으로 만듭니다' in capsys.readouterr().out


# --- Concur 차량 요율 대조 (2026-12-10 실측: 계획 470원/km, Concur 280원/km 로 만들어졌다) ---------
# CarRateTypes 의 실측 모양은 '(깊음)' 으로만 남았다. 아래 모양은 지어낸 것이고,
# 해석은 '키 이름이 정확히 Rate 인 숫자' 만 본다 - 모양이 달라도 그 키만 있으면 읽힌다.

def rated(rate_types, key=701):
    cars = car_configs()['Car_GetCarConfigs']['CarConfigs']['CarConfig']['CarDetails']['CarDetail']
    for car in cars:
        if car['CarKey'] == key:
            car['CarRateTypes'] = rate_types
    return car_configs(cars)


def one_rate(rate, **extra):
    return {'CarRateType': {'CarRateTypeKey': 1, 'CarRates': {'CarRate': dict({'Rate': rate}, **extra)}}}


def test_차량_요율을_읽는다():
    car = {'CarRateTypes': one_rate('280.00000000')}
    assert gq.car_rates(car) == [Decimal('280')]
    assert gq.car_rates({'CarRateTypes': {'CarRateType': [one_rate(280)['CarRateType'],
                                                          one_rate('280')['CarRateType']]}}) == [Decimal('280')]
    # 기간이 있으면 거래 날짜에 맞는 것만
    periods = {'CarRateType': {'CarRates': {'CarRate': [
        {'Rate': '470', 'StartDate': '2025-01-01T00:00:00', 'EndDate': '2025-12-31T00:00:00'},
        {'Rate': '280', 'StartDate': '2026-01-01T00:00:00', 'EndDate': None}]}}}
    assert gq.car_rates({'CarRateTypes': periods}, date(2026, 11, 5)) == [Decimal('280')]
    assert gq.car_rates({'CarRateTypes': periods}) == [Decimal('280'), Decimal('470')]
    # JSON 문자열로 와도
    import json
    assert gq.car_rates({'CarRateTypes': json.dumps(one_rate(280))}) == [Decimal('280')]
    # 지운 기록은 뺀다
    assert gq.car_rates({'CarRateTypes': one_rate('470', IsDeleted='Y')}) is None


def test_차량_요율을_못_읽으면_모름이다():
    assert gq.car_rates({}) is None
    assert gq.car_rates({'CarRateTypes': {'CarRateType': '(깊음)'}}) is None
    assert gq.car_rates({'CarRateTypes': one_rate('n/a')}) is None
    assert gq.car_rates({'CarRateTypes': one_rate('280', StartDate='05/11/2026')}) is None
    assert gq.car_rates({'CarRateTypes': one_rate('0')}) is None
    assert gq.check_car_rate({}, None, Decimal('470')) == 'unknown'


def test_차량_요율이_계획과_다르면_보내지_않는다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=new_form(cars=rated(one_rate('280')))))
    with pytest.raises(gq.MileageRateMismatch, match=r'Concur 차량 환급률\(280원/km\)이 계획\(470원/km\)과 다릅니다'):
        run(page, rate='470')
    assert 'SaveNewExpenseEntry' not in page.names()
    assert issubclass(gq.MileageRateMismatch, gq.NotSent)


def test_차량_요율이_계획과_같으면_보낸다(monkeypatch):
    wire(monkeypatch)
    page = Page(replies(GetNewExpenseEntry=new_form(cars=rated(one_rate('280.0')))))
    saved = run(page, rate='280')
    assert saved.expense_id == 'NEW1'
    assert save_call(page)['variables']['fields']['transactionAmount']['value'] == 112000


def test_다른_차량의_요율은_보지_않는다(monkeypatch):
    """고른 차량(701)만 본다. 다른 차량(702)이 470 이어도 701 이 280 이면 280 계획은 보낸다."""
    wire(monkeypatch)
    cars = rated(one_rate('280'))
    cars['Car_GetCarConfigs']['CarConfigs']['CarConfig']['CarDetails']['CarDetail'][1]['CarRateTypes'] = one_rate('470')
    page = Page(replies(GetNewExpenseEntry=new_form(cars=cars)))
    assert run(page, rate='280').expense_id == 'NEW1'
    page = Page(replies(GetNewExpenseEntry=new_form(cars=cars)))
    with pytest.raises(gq.MileageRateMismatch):
        run(page, rate='470')
    assert 'SaveNewExpenseEntry' not in page.names()


def test_요율_후보가_여럿이면_계획이_그_가운데_있을_때만_보낸다(monkeypatch):
    wire(monkeypatch)
    both = {'CarRateType': [one_rate('280')['CarRateType'], one_rate('470')['CarRateType']]}
    page = Page(replies(GetNewExpenseEntry=new_form(cars=rated(both))))
    assert run(page, rate='280').expense_id == 'NEW1'   # 모름 - 만든 뒤 다시 읽은 금액으로 막는다
    other = {'CarRateType': [one_rate('300')['CarRateType'], one_rate('350')['CarRateType']]}
    page = Page(replies(GetNewExpenseEntry=new_form(cars=rated(other))))
    with pytest.raises(gq.MileageRateMismatch, match='300/350'):
        run(page, rate='280')
    assert 'SaveNewExpenseEntry' not in page.names()


def test_요율_불일치는_화면_경로로_넘기지_않는다(monkeypatch, capsys):
    from src import mileage_concur as mc
    monkeypatch.setattr(mc, 'check_context', lambda *a: None)
    monkeypatch.setattr(gq, 'create_mileage', lambda *a, **k: (_ for _ in ()).throw(
        gq.MileageRateMismatch('Concur 차량 환급률(280원/km)이 계획(470원/km)과 다릅니다')))
    page = type('P', (), {'goto': lambda s, *a, **k: None})()
    with pytest.raises(mc.MileageRateHold, match='280원/km'):
        mc._create_by_api(page, URL, dict(ROW), None)
    assert '화면으로 만듭니다' not in capsys.readouterr().out
