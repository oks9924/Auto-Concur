"""Concur API 조사 (변경 없음). 남은 문제를 실제 리포트에서 확인하고 결과를 파일 하나로 남긴다.

    survey.bat                          # 또는 python -m src.api_survey [작업 폴더]

일반 사용자가 쓰는 run.bat(프로그램 창)과는 분리돼 있다. 개발·조사용이다.

**아무것도 쓰지 않는다.** 읽기 질의만 보내고, 참석자 창은 열기만 하고 저장하지 않는다.
쓰기 작전(mutation)은 이 파일에 없다 - 테스트로 강제한다.

**값은 남기지 않는다.** 이름·메일·금액·ID 같은 실제 값 대신 '어떤 꼴인가'(str:len9-32,
date-iso, int …)와 '이미 아는 어느 ID와 같은가'(=userId, =expenseId …)만 적는다. 그래서 결과
파일을 그대로 보내도 된다. 남기는 글자는 칸 ID·화면 라벨·경비유형 코드/이름·통화 코드·
구형 라우터 스위치 헤더 값(Y/N)·숙박위치/Booking channel 선택지 이름뿐이다.

조사하는 것 (2026-12-10 기준 남은 문제):
  1. 목록 API에서 쓸 수 있는 필드(postedAmount 등)를 하나씩 시험 - 해외 결제, 참석자 수
  2. 해외 결제의 원화 금액이 카드 전표와 맞는지(맞음/아님만) - THB 경비 보류
  3. 숙박 명세 자식 행 합계가 원래 금액과 맞는지 - 명세 금액 확인을 API로
  4. 경비유형별 상세 폼 칸(참석자 칸 포함) - 결과 확인, 이미 들어간 참석자 읽기
  5. 참석자 유형(구형 라우터) 요청 모양·헤더를 여러 가지로 시험 - '유형 목록이 비어 있습니다'
  6. 식음료 경비의 참석자 창이 실제로 보내는 요청(사용자 키가 어느 ID인지, 헤더) - 참석자 저장
  7. 6에서 얻은 방법으로 기본 참석자를 검색(찾았나만) - 참석자 저장 경로 확정
  8. 가맹점이 빈 경비·음수 금액(취소) 경비 수 - 호텔 예약·취소 건
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import attach_receipts as ar
from . import concur_graphql as gq
from . import paths

OUT_DIR = paths.at('inspect-out')

# --- 값 가리기 -------------------------------------------------------------------
_KINDS = [
    (re.compile(r'^\d{4}-\d{2}-\d{2}$'), 'date-iso'),
    (re.compile(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}'), 'datetime-iso'),
    (re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$'), 'email'),
    (re.compile(r'^-?\d+$'), 'digits'),
    (re.compile(r'^-?\d+\.\d+$'), 'decimal'),
    (re.compile(r'^[0-9A-Fa-f]{16,}$'), 'hex-id'),
    (re.compile(r'^[A-Z]{2,3}$'), 'upper-code'),
    (re.compile(r'^\s*$'), 'blank'),
]


def _bucket(n: int) -> str:
    return '0' if n == 0 else '1-8' if n <= 8 else '9-32' if n <= 32 else '33-128' if n <= 128 else '128+'


def shape(value, known: dict | None = None, depth: int = 0):
    """값 대신 꼴. 이미 아는 ID와 같으면 그 이름(=userId 등)을 적는다."""
    known = known or {}
    if depth > 10:
        return '(깊음)'
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, (int, float)):
        rel = [name for name, k in known.items() if k is not None and str(k) == str(value)]
        return ('=' + '|'.join(rel)) if rel else ('int' if isinstance(value, int) else 'float')
    if isinstance(value, str):
        rel = [name for name, k in known.items() if k and str(k) == value]
        if rel:
            return '=' + '|'.join(sorted(rel))
        for pattern, name in _KINDS:
            if pattern.match(value):
                return f'str:{name}'
        return f'str:len{_bucket(len(value))}'
    if isinstance(value, list):
        if not value:
            return {'[n]': 0}
        merged = {}
        for item in value[:30]:
            one = shape(item, known, depth + 1)
            if isinstance(one, dict) and isinstance(merged, dict):
                for key, val in one.items():
                    merged.setdefault(key, val)
            elif not merged:
                merged = one
        return {'[n]': len(value), '[*]': merged}
    if isinstance(value, dict):
        return {str(k): shape(v, known, depth + 1) for k, v in list(value.items())[:80]}
    return type(value).__name__


def _clean_error(exc) -> str:
    """오류 문구에 섞인 긴 ID·메일·숫자를 가린다."""
    text = str(exc)[:400]
    text = re.sub(r'[0-9A-Fa-f]{16,}', '<hex>', text)
    text = re.sub(r'[^@\s]+@[^@\s]+', '<email>', text)
    return re.sub(r'\d{4,}', '<n>', text)


def _strings(value, path='', out=None):
    """응답 속 문자열 값과 그 경로. 사용자 키의 출처를 가르는 데만 쓰고 파일에는 경로만 남긴다."""
    out = {} if out is None else out
    if isinstance(value, dict):
        for k, v in value.items():
            _strings(v, f'{path}.{k}' if path else str(k), out)
    elif isinstance(value, list):
        for v in value[:20]:
            _strings(v, path + '[]', out)
    elif isinstance(value, (str, int)) and not isinstance(value, bool) and len(str(value)) >= 8:
        out.setdefault(str(value), path)
    return out


# --- 조사 -----------------------------------------------------------------------
PROBE_FIELDS = {
    'postedAmount': 'postedAmount { value currencyCode }',
    'approvedAmount': 'approvedAmount { value currencyCode }',
    'claimedAmount': 'claimedAmount { value currencyCode }',
    'attendeeCount': 'attendeeCount',
    'rpeKey': 'rpeKey',
    'meta.hasAttendees': 'meta { hasAttendees }',
    'vendor.name': 'vendor { description name }',
}
PROBE = '''query SurveyEntryField($userId: String!, $reportId: String!, $contextRole: ContextRoleType!) {
  reportEntriesDetails(userId: $userId, reportId: $reportId, contextRole: $contextRole) {
    reportId
    entries { expenseId summary { id %s } }
  }
}'''
FULL = '''query SurveyEntries($userId: String!, $reportId: String!, $contextRole: ContextRoleType!) {
  reportEntriesDetails(userId: $userId, reportId: $reportId, contextRole: $contextRole) {
    reportId
    entries {
      expenseId
      summary {
        id parentExpenseId transactionDate transactionAmount { value currencyCode }
        expenseType { id code name } receiptImageId
        meta { hasReceiptImage hasItemizations }
        %s
      }
    }
  }
}'''
FORM = gq.EXISTING_FORM


class Survey:
    def __init__(self, page, report_url: str, folder: Path | None, cfg: dict | None = None):
        self.page, self.report_url, self.folder = page, report_url, folder
        self.cfg = cfg or {}
        self.out: dict = {'version': 1, 'created': datetime.now().isoformat(timespec='seconds'),
                          'note': '값 없이 꼴·관계만 담았습니다. Concur 에는 아무것도 쓰지 않았습니다.'}
        self.known: dict = {}
        self.entries: list[dict] = []

    # 각 절은 실패해도 다음 절로 간다. 실패 사유가 곧 조사 결과다.
    def section(self, name: str, fn) -> None:
        print(f'  · {name} ...')
        try:
            self.out[name] = fn()
        except Exception as exc:
            self.out[name] = {'error': type(exc).__name__ + ': ' + _clean_error(exc)}
            print(f'    (실패: {self.out[name]["error"][:160]})')

    def run(self) -> dict:
        self.section('session', self.session)
        self.section('entry_fields', self.entry_fields)
        self.section('entries', self.entries_summary)
        self.section('forms', self.forms)
        self.section('attendee_types', self.attendee_types)
        self.section('attendee_screen_calls', self.attendee_screen_calls)
        self.section('attendee_search', self.attendee_search)
        return self.out

    def session(self):
        report_id, user_id, role = gq.ids(self.page)
        self.known.update(userId=user_id, reportId=report_id)
        self.vars = {'userId': user_id, 'reportId': report_id, 'contextRole': role}
        return {'contextRole': role, 'userId': shape(user_id), 'reportId': shape(report_id)}

    def entry_fields(self):
        result, self.ok_fields = {}, []
        for name, selection in PROBE_FIELDS.items():
            try:
                gq.call(self.page.context, 'SurveyEntryField', PROBE % selection, self.vars)
                result[name] = 'ok'
                self.ok_fields.append(selection)
            except gq.GraphQLError as exc:
                result[name] = 'error: ' + _clean_error(exc)
        return result

    def entries_summary(self):
        extra = ' '.join(s for s in self.ok_fields if not s.startswith('vendor'))
        vendor = 'vendor { description name }' if 'vendor { description name }' in self.ok_fields else 'vendor { description }'
        data = gq.call(self.page.context, 'SurveyEntries', FULL % (vendor + ' ' + extra), self.vars)
        raw = (data.get('reportEntriesDetails') or {}).get('entries') or []
        self.entries = [dict((x or {}).get('summary') or {}, expenseId=(x or {}).get('expenseId')) for x in raw]
        slips = self._slips()
        parents = [e for e in self.entries if not e.get('parentExpenseId')]
        children = [e for e in self.entries if e.get('parentExpenseId')]
        types = {}
        for e in parents:
            t = e.get('expenseType') or {}
            key = f"{t.get('code')} · {t.get('name')}"
            types[key] = types.get(key, 0) + 1
        foreign = []
        for e in parents:
            money = e.get('transactionAmount') or {}
            if money.get('currencyCode') in (None, 'KRW'):
                continue
            row = {'currency': money.get('currencyCode'), 'transactionAmount': shape(money.get('value'))}
            day = str(e.get('transactionDate') or '')[:10]
            for field in ('postedAmount', 'approvedAmount', 'claimedAmount'):
                m = e.get(field)
                if not isinstance(m, dict):
                    row[field] = shape(m)
                    continue
                row[field] = {'currencyCode': m.get('currencyCode'), 'value': shape(m.get('value'))}
                if m.get('currencyCode') == 'KRW' and isinstance(m.get('value'), (int, float)):
                    row[field]['matches_card_slip'] = self._slip_match(slips, day, m.get('value'))
            foreign.append(row)
        itemized = []
        for p in parents:
            if not (p.get('meta') or {}).get('hasItemizations'):
                continue
            kids = [c for c in children if c.get('parentExpenseId') == p.get('expenseId')]
            total = sum((c.get('transactionAmount') or {}).get('value') or 0 for c in kids)
            itemized.append({'children': len(kids),
                             'children_sum_equals_parent': total == (p.get('transactionAmount') or {}).get('value'),
                             'child_fields': shape(kids[0]) if kids else None})
        attendee = {}
        for e in parents:
            count = e.get('attendeeCount')
            key = f"count={count} · hasAttendees={(e.get('meta') or {}).get('hasAttendees')}"
            attendee[key] = attendee.get(key, 0) + 1
        return {
            'total': len(self.entries), 'top_level': len(parents), 'itemization_children': len(children),
            'expense_types': types,
            'currencies': sorted({(e.get('transactionAmount') or {}).get('currencyCode') for e in parents}),
            'foreign': foreign, 'itemized': itemized, 'attendee_counts': attendee,
            'blank_vendor': sum(not ((e.get('vendor') or {}).get('description') or '').strip() for e in parents),
            'negative_amount': sum(((e.get('transactionAmount') or {}).get('value') or 0) < 0 for e in parents),
            'card_slips_loaded': len(slips),
            'entry_shape': shape(parents[0]) if parents else None,
        }

    def _slips(self):
        if not self.folder:
            return []
        try:
            return ar.load_manifest(self.folder)
        except Exception:
            return []

    @staticmethod
    def _slip_match(slips, day: str, amount) -> str:
        from datetime import date
        try:
            when = date.fromisoformat(day)
        except ValueError:
            return '날짜 없음'
        same = [s for s in slips if s.amount == amount and abs((s.when - when).days) <= 1]
        amount_only = [s for s in slips if s.amount == amount]
        if len(same) == 1:
            return '금액·날짜(±1일) 일치 1건'
        if same:
            return f'금액·날짜 일치 {len(same)}건(구별 필요)'
        return '금액만 일치(날짜 다름)' if amount_only else '일치 없음'

    def forms(self):
        """경비유형마다 한 건씩 상세 폼을 읽는다. 참석자 칸은 showAttendeeField 를 켜고 끈 둘 다."""
        seen, result = set(), {}
        for e in self.entries:
            if e.get('parentExpenseId'):
                continue
            t = e.get('expenseType') or {}
            key = f"{t.get('code')} · {t.get('name')}"
            if key in seen or len(seen) >= 8:
                continue
            seen.add(key)
            self.known['expenseId'] = e.get('expenseId')
            one = {}
            for flag in (False, True):
                try:
                    data = gq.call(self.page.context, 'GetExistingExpenseEntry', FORM, {
                        'expenseIdAsID': e.get('expenseId'), 'reportIdAsID': self.vars['reportId'],
                        'userIdAsID': self.vars['userId'], 'contextRole': self.vars['contextRole'],
                        'showAttendeeField': flag})
                    fields = (((data.get('existingExpenseForm') or {}).get('mainForm') or {}).get('fields')) or []
                    one[f'showAttendeeField={flag}'] = [self._field(f) for f in fields if isinstance(f, dict)]
                except Exception as exc:
                    one[f'showAttendeeField={flag}'] = 'error: ' + _clean_error(exc)
            one['attendeeCount'] = e.get('attendeeCount')
            result[key] = one
        return result

    def _field(self, f: dict) -> dict:
        row = {'id': f.get('id'), 'label': f.get('label'), 'control': f.get('control'),
               'dataType': f.get('dataType'), 'isRequired': f.get('isRequired'),
               'value': shape(f.get('value'), self.known), 'options': len(f.get('options') or [])}
        if f.get('id') in ('custom10', 'custom16'):
            row['option_labels'] = [o.get('value') for o in (f.get('options') or []) if isinstance(o, dict)]
        return row

    def attendee_types(self):
        result = {}
        plain = {'content-type': 'application/json'}
        shapes = [('forEmpKey=userId', {'forEmpKey': self.vars['userId']}), ('data 비움', {}),
                  ('forEmpKey=null', {'forEmpKey': None})]
        for header_name, headers in (('스위치 헤더 있음', gq.LEGACY_HEADERS), ('스위치 헤더 없음', plain)):
            for label, data in shapes:
                key = f'{header_name} · {label}'
                try:
                    body = self._legacy('Attendee', 'GetAttendeeTypes', data, headers)
                    records = ((body.get('attendee_GetAttendeeTypes') or {}).get('records'))
                    result[key] = {'records': len(records) if isinstance(records, list) else shape(records),
                                   'top_keys': list(body)[:10]}
                except Exception as exc:
                    result[key] = 'error: ' + _clean_error(exc)
        return result

    def _legacy(self, action, method, data, headers):
        from urllib.parse import urlsplit
        host = urlsplit(self.page.url).netloc
        res = self.page.context.request.post(f'https://{host}{gq.LEGACY_PATH}',
                                              data={'action': action, 'method': method, 'data': data},
                                              headers=headers, timeout=30000)
        if not res.ok:
            raise gq.GraphQLError(f'HTTP {res.status}')
        return res.json() or {}

    def attendee_screen_calls(self):
        """식음료 경비 하나의 참석자 창을 열기만 하고, 화면이 보내는 요청을 기록한다. 저장하지 않는다."""
        meal = next((e for e in self.entries if not e.get('parentExpenseId')
                     and ((e.get('expenseType') or {}).get('code') == '01182'
                          or '식음료' in str((e.get('expenseType') or {}).get('name') or ''))
                     and (e.get('attendeeCount') or 0) > 0), None)
        meal = meal or next((e for e in self.entries if not e.get('parentExpenseId')
                             and '식음료' in str((e.get('expenseType') or {}).get('name') or '')), None)
        if meal is None:
            return {'skipped': '식음료 경비가 없습니다'}
        self.known['expenseId'] = meal.get('expenseId')
        captured, bodies = [], []

        def on_request(req):
            url = req.url
            if 'expenseRouter.ashx' not in url and 'graphql' not in url:
                return
            try:
                payload = req.post_data_json
            except Exception:
                payload = None
            captured.append({'req': req, 'payload': payload,
                             'headers': {k.lower(): v for k, v in (req.headers or {}).items()}})

        responses = []

        def on_response(res):
            if 'expenseRouter.ashx' in res.url or 'graphql' in res.url:
                responses.append(res)  # 본문은 기다림이 끝난 뒤에 읽는다(이벤트 안에서 읽지 않는다)
        self.page.on('request', on_request)
        self.page.on('response', on_response)
        try:
            self.page.goto(ar.expense_url(self.report_url, meal['expenseId']) + '?modal=attendees&context=entry',
                           wait_until='domcontentloaded')
            start = time.monotonic()
            while time.monotonic() - start < 15:
                self.page.wait_for_timeout(500)
                seen = any('GetAttendeeTypes' in json.dumps(c['payload'] or {}, default=str) for c in captured)
                if seen and time.monotonic() - start > 6:
                    break
        finally:
            self.page.remove_listener('request', on_request)
            self.page.remove_listener('response', on_response)
        for res in responses:
            try:
                bodies.append((res.request, res.json()))
            except Exception:
                pass
        self.page.goto(self.report_url, wait_until='domcontentloaded')  # 저장하지 않고 목록으로
        # 응답 속 문자열을 출처 후보로 둔다 (사용자 키가 어디서 오는지)
        sources = {}
        for _, body in bodies:
            _strings(body, '', sources)
        rows = []
        for c in captured:
            payload, headers = c['payload'] or {}, c['headers']
            row = {'kind': 'legacy' if 'expenseRouter.ashx' in c['req'].url else 'graphql'}
            if row['kind'] == 'legacy':
                row['call'] = f"{payload.get('action')}.{payload.get('method')}"
                row['switch_headers'] = {k: headers.get(k) for k in ('camelcase', 'fixjson', 'x-nui', 'content-type')}
                row['header_names'] = sorted(h for h in headers if not h.startswith(':'))[:40]
                data = payload.get('data')
                row['data'] = shape(data, self.known)
                if isinstance(data, dict):
                    row['data_sources'] = {k: sources.get(str(v), '모름') for k, v in data.items()
                                           if isinstance(v, (str, int)) and len(str(v)) >= 8}
            else:
                row['call'] = payload.get('operationName') if isinstance(payload, dict) else None
                variables = payload.get('variables') if isinstance(payload, dict) else None
                row['variables'] = shape(variables, self.known)
                if isinstance(variables, dict) and isinstance(variables.get('includeAtnTypeKeys'), list):
                    self.atn_keys = [k for k in variables['includeAtnTypeKeys'] if isinstance(k, int)]
                    row['includeAtnTypeKeys_count'] = len(self.atn_keys)
            match = next((b for r, b in bodies if r is c['req']), None)
            row['response'] = shape(match, self.known) if match is not None else None
            rows.append(row)
        return {'expense': '식음료 · attendeeCount=' + str(meal.get('attendeeCount')), 'calls': rows}

    def attendee_search(self):
        """기본 참석자(설정)로 검색해 본다. 찾았는지·유일한지만 남긴다."""
        who = [x.strip() for x in str(self.cfg.get('attendee_default') or '').split(',') if x.strip()]
        if not who:
            return {'skipped': '설정에 기본 참석자가 없습니다'}
        keys = getattr(self, 'atn_keys', None)
        source = '참석자 창이 보낸 includeAtnTypeKeys'
        if not keys:
            try:
                keys, source = gq.attendee_type_keys(self.page, self.vars['userId']), 'GetAttendeeTypes'
            except gq.GraphQLError as exc:
                return {'skipped': '유형 키를 얻지 못했습니다: ' + _clean_error(exc)}
        result = {'type_keys_from': source, 'type_keys': len(keys), 'people': []}
        for name in who[:3]:
            found = gq.search_attendees(self.page, name, keys)
            result['people'].append({'candidates': len(found),
                                     'picked_uniquely': gq.pick_attendee(name, found) is not None,
                                     'candidate_shape': shape(found[0]) if found else None})
        return result


def save(out: dict) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"api-survey-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def run_in_browser(folder: Path | None = None, cfg: dict | None = None) -> int:
    """브라우저를 열고 사람이 로그인·리포트 목록을 열면 조사한다. Concur 에는 쓰지 않는다."""
    from . import settings
    cfg = dict(settings.load() if cfg is None else cfg)
    print('Concur API 조사 (변경 없음) · 로그인한 뒤 조사할 리포트의 경비 목록을 열어 주세요.')
    pw, ctx, page, report = ar.open_report(automatic=True)
    try:
        out = Survey(page, report.url, folder, cfg).run()
        path = save(out)
        print(f'\n조사 결과를 저장했습니다: {path}\n이 파일을 보내 주세요. 실제 값(이름·금액·ID)은 담지 않았습니다.')
        return 0
    finally:
        ctx.close()
        pw.stop()


def _last_work_folder(cfg: dict) -> Path | None:
    """첫 화면에 마지막으로 쓴 전표 폴더·조회 기간의 작업 폴더. 해외 결제를 전표와 견줄 때 쓴다."""
    try:
        from .date_input import parse_date
        from .work_folder import resolve
        first, last = parse_date(cfg.get('period_from', '')), parse_date(cfg.get('period_to', ''))
        if not (first and last):
            return None
        folder = resolve(paths.folder(cfg.get('downloads_dir') or ''), first, last)
        return folder if folder.is_dir() else None
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    """survey.bat 이 부른다. 인수로 작업 폴더를 주면 그 폴더의 전표와 견준다."""
    import sys
    from . import console, settings
    console.setup()
    argv = list(sys.argv[1:] if argv is None else argv)
    cfg = settings.load()
    folder = Path(argv[0]) if argv else _last_work_folder(cfg)
    print(f'전표와 견줄 작업 폴더: {folder or "(없음 - 해외 결제 금액 비교는 건너뜁니다)"}')
    return run_in_browser(folder, cfg)


if __name__ == '__main__':
    raise SystemExit(main())
