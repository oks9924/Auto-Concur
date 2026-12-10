"""Concur API 조사 (변경 없음). 남은 문제를 실제 리포트에서 확인하고 결과를 파일 하나로 남긴다.

    survey.bat                          # 또는 python -m src.api_survey [작업 폴더]

일반 사용자가 쓰는 run.bat(프로그램 창)과는 분리돼 있다. 개발·조사용이다.

**이 파일은 아무것도 쓰지 않는다.** 읽기 질의만 보내고, 참석자 창은 열어서 검색어만 쳐 보고
저장하지 않는다. 치는 곳은 확인된 참석자 창 안의 검색창뿐이다 - 경비 상세 폼에는 손대지 않는다. 쓰기 작전(mutation)은 이 파일에 없다 - 테스트로 강제한다.
필요한 자료가 리포트에 없을 때 시험 자료를 만드는 일은 `api_survey_testdata` 가 따로 하고,
콘솔에서 START 를 받은 뒤에만 한다(기본은 아무것도 안 함).

**값은 남기지 않는다.** 이름·메일·금액·ID 같은 실제 값 대신 '어떤 꼴인가'(str:len9-32,
date-iso, int …)와 '이미 아는 어느 ID와 같은가'(=userId, =expenseId …)만 적는다. 그래서 결과
파일을 그대로 보내도 된다. 남기는 글자는 칸 ID·화면 라벨·경비유형 코드/이름·통화 코드·
구형 라우터 스위치 헤더 값(Y/N)·숙박위치/Booking channel 선택지 이름, 그리고 화면이 보낸
GraphQL 문서(문자열·숫자 리터럴을 지운 것 - 문서는 스키마이지 자료가 아니다)뿐이다.

조사하는 것 (2026-12-10 기준 남은 문제):
  1. 목록 API에서 쓸 수 있는 필드(postedAmount 등)를 하나씩 시험 - 해외 결제, 참석자 수
  2. 해외 결제의 원화 금액이 카드 전표와 맞는지(맞음/아님만) - THB 경비 보류
  3. 숙박 명세 자식 행 합계가 원래 금액과 맞는지 - 명세 금액 확인을 API로
  4. 경비유형별 상세 폼 칸(참석자 칸 포함) - 결과 확인, 이미 들어간 참석자 읽기
  5. 참석자 유형(구형 라우터) 요청 모양·헤더를 여러 가지로 시험 - '유형 목록이 비어 있습니다'
  6. 참석자 창이 실제로 보내는 요청 - 창을 열 때(이미 들어간 참석자를 읽는 호출)와 검색창에
     검색어를 쳤을 때(GetAttendeesByPredictiveSearch 의 문서·변수 꼴). 2026-12-10 실측에서
     우리가 저장해 둔 검색 문서는 HTTP 400 이었다
  7. 6에서 얻은 방법으로 기본 참석자를 검색(찾았나만) - 우리 문서와 화면 문서를 나란히
  8. 가맹점이 빈 경비·음수 금액(취소) 경비 수 - 호텔 예약·취소 건
  9. (START 를 받았을 때만) 시험 자료: 참석자 0명인 Business Meals 경비 한 건에 참석자 한 명을 화면으로
     저장하고(저장 호출을 잡는다), API 로 1명인지 확인한 뒤 다시 빼고 저장한다(빼는 호출도 잡는다)
 10. 리포트가 제출됐는지(meta.isSubmitted), 경비유형별 참석자 설정, 폼의 attendeesLinkAccessMode
 11. 폼의 attendees 칸: 어느 유형에 있는지, 참석자가 든 경비에서 그 값이 어떤 꼴인지(읽는 길이 되는가)
 12. 숙박: 명세 자식 행을 상세 질의(entry.itemizations)로 읽어 박 수·합계와 맞는지, 날짜(travel)
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import attach_receipts as ar
from . import concur_graphql as gq
from . import fix_expenses as fe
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


# --- 화면이 보낸 문서 ------------------------------------------------------------
_LITERALS = re.compile(
    r'"{3}.*?"{3}|"(?:\\.|[^"\\\n])*"|#[^\n]*'
    r'|(?<![A-Za-z0-9_$])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![A-Za-z0-9_])', re.S)


def strip_literals(document):
    """GraphQL 문서에서 문자열·숫자 리터럴과 주석을 지운다. 남는 것은 스키마(필드·변수 이름)뿐이다.

    지운 자리에 `"<str>"`·`0` 을 둬서 문서가 문법상 그대로 남는다 - 복사해 쓸 수 있다.
    """
    if not isinstance(document, str):
        return None

    def swap(match):
        token = match.group(0)
        return '"<str>"' if token.startswith('"') else '#' if token.startswith('#') else '0'
    return _LITERALS.sub(swap, document)


def _top_level_words(text: str) -> list[str]:
    """중괄호·괄호 밖(맨 바깥)의 낱말. 작전 종류(query 등)와 fragment 정의가 여기 있다."""
    depth, out = 0, []
    for m in re.finditer(r'[{}()]|[A-Za-z_]\w*', text):
        token = m.group(0)
        if token in '{(':
            depth += 1
        elif token in '})':
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(token)
    return out


WRITE_OPERATIONS = {'mut' + 'ation', 'subscription'}


def _is_read(document) -> bool:
    """읽기 질의인가. 다시 보내도 되는 것은 이것뿐이다.

    2026-12-10 여섯 번째 실측: 화면의 GetAttendeesByPredictiveSearch 문서는 `fragment ...` 로 시작한다.
    맨 앞 낱말만 보고 읽기 질의가 아니라고 판단해 검색 요청을 잡고도 다시 보내지 못했다.
    이제 맨 바깥의 작전 종류를 모두 본다: 쓰기 작전이 하나도 없고 query 가 있어야 한다.
    """
    head = strip_literals(document)
    if not head:
        return False
    words = _top_level_words(head)
    if WRITE_OPERATIONS & set(words):
        return False
    return 'query' in words or head.lstrip().startswith('{')


# --- 참석자 창을 열 경비 고르기 ---------------------------------------------------
# 2026-12-10 실측: 이 계정은 경비유형이 영어로 온다(목록: 코드 MEALS · Individual Meals).
# 한글 '식음료' 와 코드 01182 만 찾아서 한 건도 못 골랐다.
MEAL_WORDS = ('식음료', 'meal')
MEAL_CODES = ('01182', 'MEALS')
FALLBACK_TERM = 'ki'  # 기본 참석자가 없을 때 칠 두 글자. 누구의 이름도 아니다


def is_meal(entry: dict) -> bool:
    kind = entry.get('expenseType') or {}
    code, name = str(kind.get('code') or ''), str(kind.get('name') or '')
    return code.upper() in MEAL_CODES or any(w in name.casefold() or w in code.casefold() for w in MEAL_WORDS)


def has_attendees(entry: dict) -> bool:
    count = entry.get('attendeeCount')
    return (isinstance(count, int) and count > 0) or bool((entry.get('meta') or {}).get('hasAttendees'))


def pick_attendee_expense(entries: list[dict]):
    """(경비, 고른 규칙). 참석자가 이미 있는 것이 먼저다 - 읽는 호출을 보려는 것이라서."""
    tops = [e for e in entries if not e.get('parentExpenseId')]
    rules = (('참석자 있음 + 식음료 유형', lambda e: has_attendees(e) and is_meal(e)),
             ('참석자 있음(attendeeCount>0 또는 hasAttendees)', has_attendees),
             ('식음료 유형(이름·코드에 식음료/meal/MEALS/01182)', is_meal))
    for label, rule in rules:
        hit = next((e for e in tops if rule(e)), None)
        if hit is not None:
            return hit, label
    return None, '참석자가 있는 경비도, 식음료(meal) 유형 경비도 없습니다'


# --- 참석자 검색창 ---------------------------------------------------------------
# 2026-12-10 실사고: 영어 화면·Individual Meals 에서 `?modal=attendees` 가 참석자 창을 열지
# 않았는데, 경비 상세(옆 패널)를 '창'으로 보고 그 안의 첫 콤보박스(Expense Type)에 이름을 쳤다.
# 그래서 이제는 **확인된 참석자 창 안의 입력창에만** 친다.
#   - 창: 보이는 role=dialog (또는 attendees-dialog 훅) 이고, 경비 상세 폼의 칸을 품고 있지 않을 것
#   - 참석자 창: 그 창의 제목·aria-label 에 참석자/Attendee 가 있거나 attendees-dialog 훅일 것
#   - 참석자 버튼·링크를 눌러 연 창: 누르기 전에는 없던 창이고, 이름/이메일 검색 입력이 있을 것
#   - 입력창: 그 창 안에 있고, 라벨이 Expense Type·Vendor·Amount·Date·City·Payment 류가 아닐 것
# 하나라도 확실하지 않으면 치지 않고, 화면에 무엇이 있었는지(제목·라벨·훅)만 남긴다.
PANEL_FN = fe.FIND_COMBO_FN + fe.MARK_FN + r"""
  const cut = (t, n) => (t || '').replace(/\s+/g, ' ').trim().slice(0, n || 60);
  const ATT = /참석자|attendee/i;
  const NAME = /이름|성명|name|e-?mail|이메일/i;
  const BAD = new RegExp('expense\\s*type|경비\\s*유형|vendor|가맹점|공급|merchant|amount|금액|date|날짜|일자|city|도시'
    + '|payment|지급|결제|currency|통화|comment|코멘트|purpose|목적|location|위치|country|국가|receipt|영수증'
    + '|report|리포트|project|프로젝트|cost|비용|department|부서', 'i');
  const FORM = '#businessPurpose, #comment, #vendorName, [name="businessPurpose"], [name="comment"], '
    + '[name="vendorName"], [name="transactionAmount"], [name="expenseType"], [name="paymentType"], '
    + '[name="transactionCurrencyName"], [data-nuiexp="exp-allocate-link"]';
  const isForm = (p) => !!p.querySelector(FORM);
  const hint = (el) => cut([labelOf(el), el.getAttribute('placeholder'), el.getAttribute('aria-label'),
    el.getAttribute('title')].filter(Boolean).join(' | '), 120);
  const typable = (x) => {
    if (!x || x.tagName !== 'INPUT' || x.disabled || x.readOnly || !visible(x)) return false;
    return ['text', 'search', 'email'].includes((x.getAttribute('type') || 'text').toLowerCase());
  };
  const titleOf = (p) => {
    const by = (p.getAttribute('aria-labelledby') || '').split(/\s+/)
      .map(id => (document.getElementById(id) || {}).innerText || '').join(' ');
    const head = p.querySelector('h1, h2, h3, h4, [class*="modal-title"], [class*="dialog-title"], [class*="header__title"]');
    return cut([p.getAttribute('aria-label'), by, head && head.innerText].filter(Boolean).join(' | '), 80);
  };
  const dialogs = () => [...document.querySelectorAll(
    '[role="dialog"], [role="alertdialog"], [data-nuiexp="attendees-dialog"]')].filter(visible);
  const kindOf = (p) => {
    if (isForm(p)) return null;                       // 경비 상세를 품은 창은 참석자 창이 아니다
    if (p.getAttribute('data-nuiexp') === 'attendees-dialog' || ATT.test(titleOf(p))) return 'attendee';
    return p.hasAttribute('data-auto-old') ? null : 'new';
  };
  const PANEL = '[data-auto-attendee-panel="1"]';
  const panel = () => { const p = document.querySelector(PANEL); return p && visible(p) ? p : null; };
  const inPanel = (el) => PANEL + ' ' + mark(el);
"""

# 확인된 창과 그 안의 검색 입력(또는 눌러야 입력창이 나오는 콤보박스). 없으면 null.
FIND_SEARCH_JS = "(opt) => {" + PANEL_FN + """
  for (const p of dialogs()) {
    const kind = kindOf(p);
    if (!kind || (kind === 'new' && !opt.allowNew)) continue;
    const all = [...p.querySelectorAll('input, [role="combobox"]')]
      .filter(el => visible(el) && (el.tagName !== 'INPUT' || typable(el)));
    const ok = all.filter(el => !BAD.test(hint(el)));
    let el = ok.find(x => NAME.test(hint(x)) || (kind === 'attendee' && ATT.test(hint(x))));
    let how = '라벨이 이름·이메일 검색';
    if (!el && kind === 'attendee' && all.length === ok.length && ok.filter(typable).length === 1) {
      el = ok.find(typable);
      how = '참석자 창의 하나뿐인 입력창';
    }
    if (!el) continue;
    document.querySelectorAll(PANEL).forEach(e => e.removeAttribute('data-auto-attendee-panel'));
    p.setAttribute('data-auto-attendee-panel', '1');
    return {selector: inPanel(el), input: typable(el), how, panel: kind, title: titleOf(p)};
  }
  return null;
}"""

# 콤보박스를 누른 뒤 나온 입력창. 확인된 창 안에 있을 때만.
INNER_INPUT_JS = "() => {" + PANEL_FN + """
  const p = panel();
  if (!p) return null;
  const ok = (x) => typable(x) && p.contains(x) && !BAD.test(hint(x));
  const a = document.activeElement;
  if (ok(a)) return inPanel(a);
  const free = [...p.querySelectorAll('input')].filter(x => ok(x) && !x.getAttribute('name'));
  return free.length === 1 ? inPanel(free[0]) : null;
}"""

# 치기 직전의 마지막 확인: 초점이 확인된 창 안의, 칠 수 있는, 엉뚱한 라벨이 아닌 입력창에 있는가.
FOCUS_OK_JS = "() => {" + PANEL_FN + """
  const p = panel(), a = document.activeElement;
  const pop = document.querySelector('[data-auto-attendee-popover="1"]');
  const inside = !!p && (p.contains(a) || (!!pop && visible(pop) && !isForm(pop) && pop.contains(a)));
  return inside && typable(a) && !BAD.test(hint(a)) && !a.matches(FORM) && !isForm(p);
}"""

# 2026-12-10 다섯 번째 실측: 참석자 창의 검색은 DIV 콤보박스('이름 또는 기업 이메일로 검색')이고, 누르면
# 입력창이 창 안이 아니라 **새로 뜬 다른 창(제목·훅 없는 팝오버)** 안에 생긴다. 그 팝오버가 우리가 누른
# 콤보박스의 것이라고 확인될 때만 그 입력창을 받는다.
#   반드시: 누른 뒤에 생긴 것이고, 경비 상세 폼의 칸을 품지 않고, 다른 종류의 제목 있는 창이 아닐 것
#   그리고 다음 중 하나: 콤보박스의 aria-controls/aria-owns 가 그 안을 가리킨다 / 누른 직후 초점이 그 안의
#   입력창으로 갔다 / 목록(listbox·menu)을 품은 그릇이고 입력창에 aria-autocomplete 가 있다
POPOVER = '[role="dialog"], [role="listbox"], [role="menu"], [role="tooltip"], [class*="popper"], [class*="popover"], [data-nuiexp^="popper"]'
MARK_BEFORE_COMBO_JS = "(sel) => {" + PANEL_FN + """
  document.querySelectorAll(POPOVER_SEL).forEach(e => e.setAttribute('data-auto-old', '1'));
  document.querySelectorAll('[data-auto-combo]').forEach(e => e.removeAttribute('data-auto-combo'));
  const combo = document.querySelector(sel);
  if (combo) combo.setAttribute('data-auto-combo', '1');
  return !!combo;
}""".replace('POPOVER_SEL', repr(POPOVER))
POPOVER_INPUT_JS = "() => {" + PANEL_FN + """
  const p = panel(), combo = document.querySelector('[data-auto-combo="1"]');
  if (!p || !combo || !p.contains(combo)) return null;
  const ids = ((combo.getAttribute('aria-controls') || '') + ' ' + (combo.getAttribute('aria-owns') || ''))
    .split(/\\s+/).filter(Boolean).map(id => document.getElementById(id)).filter(Boolean);
  const a = document.activeElement;
  for (const x of [...document.querySelectorAll('input')].filter(typable)) {
    if (p.contains(x) || x.matches(FORM) || BAD.test(hint(x))) continue;
    const box = x.closest(POPOVER_SEL);
    if (!box || !visible(box) || box.hasAttribute('data-auto-old') || isForm(box) || box.contains(p)) continue;
    const title = titleOf(box);
    if (title && !ATT.test(title) && !NAME.test(title)) continue;      // 다른 종류의 제목 있는 창
    let signal = null;
    if (ids.some(el => el === box || box.contains(el) || el.contains(x))) signal = 'aria-controls/owns 가 가리킴';
    else if (a === x) signal = '누른 뒤 초점이 그 입력창으로 감';
    else if (x.getAttribute('aria-autocomplete') && (/listbox|menu/.test(box.getAttribute('role') || '')
             || box.querySelector('[role="listbox"], [role="menu"], [role="option"]'))) signal = '목록 그릇의 자동완성 입력창';
    if (!signal) continue;
    document.querySelectorAll('[data-auto-attendee-popover]').forEach(e => e.removeAttribute('data-auto-attendee-popover'));
    box.setAttribute('data-auto-attendee-popover', '1');
    return {selector: '[data-auto-attendee-popover="1"] ' + mark(x), signal};
  }
  return null;
}""".replace('POPOVER_SEL', repr(POPOVER))

# 주소로 참석자 창이 안 열릴 때 경비 상세에서 누를 것. n 번째 후보.
# **참석자라고 말하는 것만** 누른다: 폼의 참석자 칸 자체(id attendees, 라벨이 정확히 Attendees/참석자),
# 글자·aria-label·훅이 참석자/attendee 인 버튼. 그 칸에 글자를 치지는 않는다 - 누르기만 한다.
# '할당'(exp-allocate-link)은 비용 할당이다 - 2026-12-10 실측에서 누르자
# GetAllocation* 만 나갔고 창도 뜨지 않았다. 참석자 길이 아니므로 누르지 않는다.
OPENER_JS = "(n) => {" + PANEL_FN + """
  const text = (el) => cut(el.innerText, 40);
  const hook = (el) => el.getAttribute('data-nuiexp') || '';
  const mine = (el) => visible(el) && !/^sal-/.test(hook(el)) && !/allocat/i.test(hook(el))
    && !dialogs().some(d => !isForm(d) && d.contains(el)) && !el.disabled;
  const clickable = [...document.querySelectorAll('button, a, [role="button"], [role="link"]')].filter(mine);
  const found = [];
  const add = (el, what) => { if (el && !found.some(f => f.el === el)) found.push({el, what}); };
  // 폼의 참석자 칸 자체(라벨이 정확히 Attendees/참석자). 누르기만 한다 - 그 칸에 치지 않는다.
  const exact = (t) => /^(참석자|attendees?)$/i.test(cut(t, 40).replace(/[*:]|\\(\\d+\\)|\\(required\\)|필수/gi, '').trim());
  const fieldish = [...document.querySelectorAll('textarea, input, button, a, [role="button"], [role="combobox"], [tabindex]')].filter(mine);
  add(fieldish.find(el => el.id === 'attendees' || el.getAttribute('name') === 'attendees'), '폼의 참석자 칸(id attendees)');
  add(fieldish.find(el => exact(labelOf(el))), '폼의 참석자 칸(라벨)');
  add(clickable.find(el => /^(참석자|attendees?)\\s*(\\(\\d+\\))?$/i.test(text(el))), '참석자 버튼(글자)');
  add(clickable.find(el => ATT.test(el.getAttribute('aria-label') || '')), '참석자 버튼(aria-label)');
  add(clickable.find(el => /attend/i.test(hook(el))), '참석자 훅(data-nuiexp)');
  const one = found[n];
  if (!one) return null;
  document.querySelectorAll('[data-auto-opener]').forEach(e => e.removeAttribute('data-auto-opener'));
  one.el.setAttribute('data-auto-opener', '1');
  return {selector: '[data-auto-opener="1"]', what: one.what};
}"""

# 화면에 있는 참석자 관련 훅 전부(보이든 안 보이든)와, 할당 링크가 있는지. 누르지 않고 보기만 한다.
ATTEND_HOOKS_JS = "() => {" + PANEL_FN + """
  const all = [...document.querySelectorAll('[data-nuiexp]')];
  const pick = (re) => [...new Set(all.filter(el => re.test(el.getAttribute('data-nuiexp')))
    .map(el => el.getAttribute('data-nuiexp') + (visible(el) ? '' : ' (안 보임)')))].slice(0, 40);
  return {attend: pick(/attend/i), allocation: pick(/allocat/i)};
}"""

# 확인된 참석자 창의 표에 올라와 있는 사람 수. 이름은 읽지 않는다.
ROWS_SHOWN_JS = "() => {" + PANEL_FN + """
  const p = panel();
  return p ? p.querySelectorAll('[role="row"][data-testid="data-row"]').length : null;
}"""

# 누르기 전에 떠 있던 창을 표시한다. 그 뒤에 새로 뜬 창만 '할당 길로 연 창'으로 본다.
MARK_OLD_JS = "() => {" + PANEL_FN + """
  dialogs().forEach(d => d.setAttribute('data-auto-old', '1'));
  return true;
}"""

# 못 찾았을 때 다음에 고칠 근거. 제목·라벨·placeholder·훅만 남긴다(입력된 값은 남기지 않는다).
SCREEN_DUMP_JS = "() => {" + PANEL_FN + """
  const hooks = (root) => [...new Set([...root.querySelectorAll('button, a, [role="button"], [role="link"]')]
    .filter(visible).map(el => el.getAttribute('data-nuiexp')).filter(Boolean))].slice(0, 60);
  const fields = (root) => [...root.querySelectorAll('input, [role="combobox"]')].filter(visible).slice(0, 30)
    .map(el => ({tag: el.tagName.toLowerCase(), type: el.getAttribute('type'), label: hint(el) || null,
                 hasName: !!el.getAttribute('name')}));
  return {
    dialogs: dialogs().slice(0, 8).map(d => ({title: titleOf(d) || null, hook: d.getAttribute('data-nuiexp'),
      holdsExpenseForm: isForm(d), kind: kindOf(d), fields: fields(d), hooks: hooks(d)})),
    expenseFormVisible: [...document.querySelectorAll(FORM)].some(visible),
    hooks: hooks(document),
  };
}"""

# 경비 상세 폼의 값(메모리에서만 견준다). 확인된 창과 다른 창 안의 것은 뺀다.
# 이름·id 없는 칸은 처음 볼 때 단 표시(data-auto-fv)로 부른다. 자리 번호로 부르면 칸이 새로 끼어들 때
# 다른 칸끼리 견주게 된다(2026-12-10 열 번째 실측의 '(이름 없는 칸)'이 그것인지 가리려고도).
FORM_VALUES_JS = "() => {" + PANEL_FN + """
  const out = {};
  window.__autoFv = window.__autoFv || 0;
  [...document.querySelectorAll('input, textarea, select, [role="combobox"]')].forEach((el) => {
    const d = el.closest('[role="dialog"], [role="alertdialog"], [data-nuiexp="attendees-dialog"]');
    if (d && !isForm(d)) return;
    if (!el.hasAttribute('data-auto-fv')) el.setAttribute('data-auto-fv', String(++window.__autoFv));
    const key = el.getAttribute('name') || el.id || ('#' + el.getAttribute('data-auto-fv'));
    const box = el.tagName === 'INPUT' && ['checkbox', 'radio'].includes(el.type);
    out[key] = box ? String(el.checked) : ('value' in el ? String(el.value) : cut(el.innerText, 200));
  });
  return out;
}"""

# 바뀐 칸이 무엇인지(값 없이): 태그·형·role·이름/id 가 있는지·훅·조상 훅(3개까지)·참석자 창 안인지·
# 자기 훅/id/name/aria-label 에 참석자(attendee) 가 있는지·가장 가까운 칸 틀(field-*) 훅에 있는지.
FIELD_INFO_JS = "(keys) => {" + PANEL_FN + r"""
  const ATTN = /attendee|참석자/i;
  const all = [...document.querySelectorAll('input, textarea, select, [role="combobox"]')];
  const find = (k) => k.startsWith('#') ? document.querySelector('[data-auto-fv="' + k.slice(1) + '"]')
    : (all.find(el => el.getAttribute('name') === k) || all.find(el => el.id === k));
  return keys.map(k => {
    const el = find(k);
    if (!el) return {found: false};
    const up = [];
    for (let n = el.parentElement; n && n !== document.body && up.length < 3; n = n.parentElement) {
      const v = n.getAttribute('data-nuiexp');
      if (v) up.push(v);
    }
    const field = el.parentElement && el.parentElement.closest('[data-nuiexp^="field-"]');
    const own = [el.getAttribute('data-nuiexp'), el.id, el.getAttribute('name'), el.getAttribute('aria-label')];
    return {found: true, tag: el.tagName.toLowerCase(), type: el.getAttribute('type'), role: el.getAttribute('role'),
      has_name: !!el.getAttribute('name'), has_id: !!el.id, hook: el.getAttribute('data-nuiexp'),
      ancestor_hooks: up, field_hook: field ? field.getAttribute('data-nuiexp') : null,
      in_attendees_dialog: !!el.closest('[data-nuiexp="attendees-dialog"]'),
      attendee_named: own.some(x => !!x && ATTN.test(x)),
      attendee_field: !!field && ATTN.test(field.getAttribute('data-nuiexp'))};
  });
}"""

# 저장하지 않은 변경을 묻는 창이 떴는가.
UNSAVED_JS = "() => {" + PANEL_FN + """
  return dialogs().some(d => /저장되지 않|저장하지 않|unsaved|discard|변경 내용|변경사항|변경 사항/i.test(d.innerText || ''));
}"""


def _is_typed(value, term) -> bool:
    """친 검색어(또는 치는 도중의 앞부분)인가."""
    return (isinstance(value, str) and isinstance(term, str) and len(value) >= 2
            and term.casefold().startswith(value.casefold()))


def _has_term(value, term, depth: int = 0) -> bool:
    if depth > 6:
        return False
    if isinstance(value, dict):
        return any(_has_term(v, term, depth + 1) for v in value.values())
    if isinstance(value, list):
        return any(_has_term(v, term, depth + 1) for v in value[:30])
    return _is_typed(value, term)


def _with_term(value, term: str, typed=None):
    """잡은 변수에서 검색어 자리(searchTerms, 또는 그때 친 글자가 든 자리)만 바꾼 사본."""
    if isinstance(value, dict):
        return {k: term if isinstance(v, str) and (k == 'searchTerms' or _is_typed(v, typed))
                else _with_term(v, term, typed) for k, v in value.items()}
    if isinstance(value, list):
        return [_with_term(v, term, typed) for v in value]
    return value


def _find_key(value, key: str, depth: int = 0):
    """응답 어디에 있든 그 키의 dict."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        if isinstance(value.get(key), dict):
            return value[key]
        for inner in value.values():
            hit = _find_key(inner, key, depth + 1)
            if hit is not None:
                return hit
    elif isinstance(value, list):
        for inner in value[:20]:
            hit = _find_key(inner, key, depth + 1)
            if hit is not None:
                return hit
    return None


def _loose_json(text: str):
    """엄격하지 않은 JSON(따옴표 없는 키, 작은따옴표)을 읽어 본다. 안 되면 None."""
    fixed = re.sub(r'([{,]\s*)([A-Za-z_$][\w$]*)\s*:', r'\1"\2":', text or '')
    for candidate in (fixed, fixed.replace("'", '"')):
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


def _attendees_in(value, depth: int = 0) -> list[dict]:
    """응답 어디에 있든 `attendees` 목록."""
    if depth > 6 or not isinstance(value, dict):
        return []
    found = value.get('attendees')
    if isinstance(found, list):
        return [a for a in found if isinstance(a, dict)]
    for inner in value.values():
        hit = _attendees_in(inner, depth + 1)
        if hit:
            return hit
    return []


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
# 2026-12-10 실측: mainForm 은 showAttendeeField 를 켜도 꺼도 칸이 같고 참석자 칸이 없다. 대신
# mainForm 에 attendeesLinkAccessMode(짧은 문자열)가 있다 - 참석자/할당 링크를 쓸 수 있는지로 보인다.
FORM_LINK = FORM.replace('mainForm(showAttendeeField: $showAttendeeField) {',
                         'mainForm(showAttendeeField: $showAttendeeField) {\n      attendeesLinkAccessMode')
assert FORM_LINK != FORM
# 값이 어느 형(StringValue, ListValue …)인지도 받는다. 우리 질의가 모르는 형이면 값이 빈 채로 온다.
FORM_TYPED = FORM.replace('        value {\n', '        value {\n          __typename\n')
assert FORM_TYPED != FORM

# 2026-12-10 네 번째 실측: attendeesLinkAccessMode 는 참석자가 2명 든 경비에서도 "HIDDEN" 이었다(모든
# 유형이 HIDDEN). 참석자를 넣을 수 있는가는 **폼에 attendees 칸이 있는가**로 가른다. Business Meals
# (Staff Only) 폼에는 {id: attendees, label: Attendees, TEXT_AREA, 필수} 가 있고 다른 유형에는 없다.
NO_ATTENDEE_FIELD = '폼에 참석자 칸(attendees)이 있는 경비가 없습니다'
PREP_STEPS = (
    '제출하지 않은 리포트에서 경비 하나의 유형을 "Business Meals (Staff Only) (taxable)" 로 바꿉니다'
    '(폼에 Attendees 칸이 생기는 유형)',
    '그 경비에 참석자를 손으로 추가하고 저장합니다',
    'survey.bat 을 다시 돌립니다',
    '끝나면 그 경비의 유형과 참석자를 원래대로 되돌립니다',
)

# 숙박: 목록 질의는 명세 자식 행을 주지 않는다(실측: 2박·2줄로 나눈 Hotel 이 children 0).
# 화면은 GetExistingExpenseEntry 의 entry.itemizations 와 travel 로 읽는다. 선택 모양은 추정이라
# 하나씩 시험하고, 화면이 보낸 그 문서를 잡았으면 그것도 다시 보낸다.
# 다섯 번째 실측: 자식 행과 날짜는 폼이 아니라 employee.expenseReport.entry 아래에 있었다(우리가 폼 아래에
# 넣어 본 선택 셋은 모두 400). 화면의 GetExistingExpenseEntry 문서(실측, 12976자)에서 그 부분만 남긴
# 질의로 읽는다. 변수도 폼 쪽(ID!)과 달리 String! 이다. (실제 경로의 숙박 확인은 따로 작업한다.)
ENTRY_LODGING = '''query GetExistingExpenseEntry($expenseId: String!, $reportId: String!, $userId: String!, $contextRole: ContextRoleType!) {
  employee(userId: $userId, contextRole: $contextRole) {
    expenseReport(reportId: $reportId) {
      reportId
      entry(expenseId: $expenseId) {
        travel { hotelCheckinDate hotelCheckoutDate }
        itemizations {
          id
          transactionDate
          attendeeCount
          transactionAmount { value currencyCode }
          expenseType { id code name }
        }
      }
    }
  }
}'''

# 화면은 참석자 유형을 {forEmpKey: empKey} 로, x-nui 헤더 없이 묻는다(다섯 번째 실측). empKey 는
# GetExpenseProviderData 문서의 인자 없는 최상위 필드다. 조사는 그 방식도 시험해 본다.
EMP_KEY = '''query GetExpenseProviderData {
  empKey
}'''
LEGACY_HEADERS_NO_NUI = {k: v for k, v in gq.LEGACY_HEADERS.items() if k != 'x-nui'}
HOTEL_RE = re.compile(r'hotel|lodg|숙박', re.I)


def _find_any(value, key: str, depth: int = 0):
    """응답 어디에 있든 그 키의 (None 이 아닌) 값."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        if value.get(key) is not None:
            return value[key]
        for inner in value.values():
            hit = _find_any(inner, key, depth + 1)
            if hit is not None:
                return hit
    elif isinstance(value, list):
        for inner in value[:20]:
            hit = _find_any(inner, key, depth + 1)
            if hit is not None:
                return hit
    return None


def _same_value(known, text: str) -> bool:
    """아는 값과 같은가. 숫자는 문자열로 와도 같은 수면 같다('0087' = 87)."""
    if known in (None, '') or isinstance(known, bool):
        return False
    if str(known) == text:
        return True
    digits = re.compile(r'-?\d{1,18}')
    return bool(digits.fullmatch(text) and digits.fullmatch(str(known))) and int(text) == int(str(known))


def describe_arg(value, known: dict) -> dict:
    """자리로 넘기는 인자 하나: 형, 길이, 아는 ID 와 같은가. 3글자 이하의 코드(Y/N/숫자)는 그대로 남긴다."""
    if value is None or isinstance(value, bool):
        return {'type': 'null' if value is None else 'bool', 'literal': value}
    if isinstance(value, (list, dict)):
        return {'type': type(value).__name__, 'shape': shape(value, known)}
    text = str(value)
    out = {'type': 'int' if isinstance(value, int) else 'float' if isinstance(value, float) else 'str',
           'length': len(text)}
    same = sorted(name for name, k in known.items() if _same_value(k, text))
    if same:
        out['relation'] = '=' + '|'.join(same)
    elif len(text) <= 3 and re.fullmatch(r'[A-Za-z0-9_-]*', text):
        out['literal'] = value
    else:
        out['kind'] = shape(value)
    return out


# 구형 라우터 자리 인자와 견줄 설정 키(여섯 번째 실측: GetAttendeesForProdCode 의 3번 자리 4자리 문자열,
# 12번 자리 6글자 문자열이 무엇인지 모른다). 화면이 받은 응답 어디에 있든 모은다. 이름은 '키(그 부모)'.
RELATION_KEYS = ('crnKey', 'crnCode', 'policyKey', 'polKey', 'currencyKey', 'atnListFormKey', 'formKey',
                 'itemizeFormKey', 'expKey', 'expCode', 'rpeKey', 'rptKey', 'empKey', 'areKey', 'uiParentRpeKey',
                 'ledgerKey', 'countryCode')


def relation_keys(bodies: list, wanted: set) -> dict:
    """응답 속 설정 키(이름 -> 값). 긴 목록(경비유형 목록 등)에서는 이 경비유형의 항목만 본다.

    `wanted` 는 이 경비유형의 id·code·name 문자열. 값은 메모리에만 두고 파일에는 이름만 남는다.
    """
    found: dict = {}

    def walk(value, parent: str, depth: int) -> None:
        if depth > 10:
            return
        if isinstance(value, dict):
            for key, inner in value.items():
                if (key in RELATION_KEYS and isinstance(inner, (str, int)) and not isinstance(inner, bool)
                        and str(inner) != ''):
                    bucket = found.setdefault(f'{key}({parent})', [])
                    if inner not in bucket and len(bucket) < 5:
                        bucket.append(inner)
                walk(inner, str(key), depth + 1)
        elif isinstance(value, list):
            items = value[:300]
            if len(items) <= 3:
                for inner in items:
                    walk(inner, parent, depth + 1)
                return
            for inner in items:  # 긴 목록: 이 경비유형을 가리키는 항목만
                if isinstance(inner, dict) and wanted & {str(v) for v in inner.values() if isinstance(v, (str, int))}:
                    walk(inner, parent + '[이 경비유형]', depth + 1)
    for body in bodies:
        walk(body, '', 0)
    out = {}
    for name, values in found.items():
        if len(values) == 1:
            out[name] = values[0]
        else:
            out.update({f'{name}#{n}': v for n, v in enumerate(values, 1)})
    return out


# 이 경비유형의 정책 항목에서 자리 인자와 견줄 키(일곱 번째 실측: 12번 자리 6글자 문자열이 아직 모른다).
POLICY_TYPE_KEYS = ('code', 'expKey', 'expCode', 'atnListFormKey', 'formKey', 'itemizeFormKey')

# 자리 인자 가운데 뜻을 확인한 자리(일곱 번째 실측). 결과 파일에 `known_as` 로 붙인다.
KNOWN_ARGS = {'Attendee.GetAttendeesForProdCode': {3: 'policyKey(legacyReportDetails)'}}


def policy_types(value) -> list[dict]:
    """`policyExpenseTypes` 의 항목들. 목록으로 오거나 `{expenseTypesList: [...]}`
    (legacyReportDetails.policyExpenseTypes.expenseTypesList, 일곱 번째 실측)로 온다."""
    found = _find_any(value, 'policyExpenseTypes')
    if isinstance(found, dict):
        found = found.get('expenseTypesList')
    return [t for t in found if isinstance(t, dict)] if isinstance(found, list) else []


def _is_this_type(item: dict, wanted: set) -> bool:
    values = [str(v) for v in item.values() if isinstance(v, (str, int)) and not isinstance(v, bool)]
    return any(_same_value(w, v) for w in wanted for v in values)


def policy_type_keys(bodies: list, wanted: set) -> dict:
    """이 경비유형의 정책 항목(code·expKey·expCode·참석자 목록 폼 키 …). 이름은 '키(policyExpenseTypes)'.

    값은 메모리에만 두고 자리 인자와 문자열로 견준다(`_same_value`). 파일에는 이름만 남는다.
    """
    out: dict = {}
    for body in bodies:
        mine = [t for t in policy_types(body) if _is_this_type(t, wanted)][:3]
        for n, item in enumerate(mine, 1):
            for key in POLICY_TYPE_KEYS:
                value = item.get(key)
                if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value) != '':
                    name = f'{key}(policyExpenseTypes)' + (f'#{n}' if len(mine) > 1 else '')
                    out.setdefault(name, value)
    return out


TYPE_RECORD_FIELDS = ('atnTypeKey', 'atnTypeCode', 'isIncluded', 'isPublic', 'permitAdds', 'systemRecord', 'name')


def type_records(records) -> list[dict]:
    """GetAttendeeTypes 의 행. 설정값이지 개인 자료가 아니라 그대로 남긴다(이름은 60자까지)."""
    rows = []
    for r in records if isinstance(records, list) else []:
        if not isinstance(r, dict):
            continue
        row = {}
        for key in TYPE_RECORD_FIELDS:
            value = r.get(key)
            if isinstance(value, str):
                value = value[:60]
            elif not (value is None or isinstance(value, (bool, int, float))):
                value = shape(value)
            row[key] = value
        rows.append(row)
    return rows


def _truthy_flag(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().upper() in ('Y', 'TRUE', '1'))


def keys_where(records: list[dict], sent: list) -> dict:
    """화면이 보낸 유형 키가 '어느 깃발이 켜진 유형'과 같은가(왜 [2, 2001] 인가)."""
    out = {}
    for flag in ('isIncluded', 'isPublic', 'permitAdds', 'systemRecord'):
        on = sorted(r['atnTypeKey'] for r in records if isinstance(r.get('atnTypeKey'), int) and _truthy_flag(r.get(flag)))
        out[flag] = {'keys_on': on, 'sent_equals': sorted(sent) == on}
    return out


def describe_attendees_value(field: dict, count) -> dict:
    """폼의 attendees 칸 값이 어떤 꼴인가. 글자는 남기지 않는다.

    알고 싶은 것: 참석자가 든 경비에서 이 값이 참석자 키·이름을 싣고 있는가(그러면 읽는 길이 된다).
    """
    value = field.get('value') if isinstance(field.get('value'), dict) else {}
    out = {'value': shape(field.get('value')), 'value_type': _plain(value.get('__typename')), 'attendeeCount': count}
    text = next((v for k, v in value.items() if k != '__typename' and isinstance(v, str)), None)
    if text is None:
        out['kind'] = '문자열 값 없음'
        return out
    parts = {'lines': len([x for x in text.splitlines() if x.strip()]),
             'comma': len([x for x in text.split(',') if x.strip()]),
             'semicolon': len([x for x in text.split(';') if x.strip()])}
    out['parts'] = parts
    if isinstance(count, int) and count > 0:
        out['parts_equal_attendeeCount'] = [k for k, n in parts.items() if n == count]
    out['has_email'] = '@' in text
    out['has_long_id'] = bool(re.search(r'[0-9A-Fa-f]{16,}', text))
    if not text.strip():
        out['kind'] = '빈 문자열'
    elif re.fullmatch(r'[\d\s,;|]+', text):
        out['kind'] = '숫자와 구분자뿐(키 목록일 수 있음)'
    else:
        try:
            out['json'] = shape(json.loads(text))
            out['kind'] = 'JSON'
        except ValueError:
            out['kind'] = '글자(이름일 수 있음)'
    return out


# 리포트 화면(GetReportPageData)의 reportDetails 에서 읽는 것. 제출 여부와 경비유형별 참석자 설정.
REPORT_PAGE = '''query SurveyReportPage($userId: String, $contextRole: ContextRoleType, $reportId: String) {
  employee(userId: $userId, contextRole: $contextRole) {
    expenseReport(reportId: $reportId) { reportId reportDetails { id %s } }
  }
}'''
TYPE_FLAGS = ('shouldAddUserAsDefaultAttendee', 'allowEditAttendeeAmount', 'allowEditAttendeeCount',
              'shouldDisplayAttendeeAmounts')


def _plain(value):
    """개인 자료가 아닌 짧은 코드·불리언은 그대로, 나머지는 꼴."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z_ ]{1,40}', value):
        return value
    return shape(value)


class Survey:
    def __init__(self, page, report_url: str, folder: Path | None, cfg: dict | None = None):
        self.page, self.report_url, self.folder = page, report_url, folder
        self.cfg = cfg or {}
        self.out: dict = {'version': 1, 'created': datetime.now().isoformat(timespec='seconds'),
                          'note': '값 없이 꼴·관계만 담았습니다. Concur 에는 아무것도 쓰지 않았습니다.'}
        self.known: dict = {}
        self.entries: list[dict] = []
        self.patience = 1.0  # 기다림 배율. 시험에서만 줄인다
        self.phase = 'open'
        self.page_reads: dict = {}  # 화면이 보낸 읽기 질의(작전 이름 -> 요청). 메모리에만 둔다
        self.link_modes: dict = {}  # 경비 ID -> attendeesLinkAccessMode (메모리에만)
        self.entry_forms: dict = {}  # 경비 ID -> 상세 폼의 칸 목록 또는 오류 문구 (메모리에만)
        self.type_fields: dict = {}  # '코드 · 이름' -> 폼에 attendees 칸이 있는가
        self.page_legacy: dict = {}  # 화면이 보낸 구형 라우터 Get* 요청(호출 이름 -> 본문·헤더). 메모리에만
        self.atn_type_records: list = []  # GetAttendeeTypes 의 행(설정값)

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
        self.section('report_page', self.report_page)
        self.section('entry_fields', self.entry_fields)
        self.section('entries', self.entries_summary)
        self.section('forms', self.forms)
        self.section('attendee_types', self.attendee_types)
        self.section('attendee_screen_calls', self.attendee_screen_calls)
        self.section('lodging', self.lodging)
        self.section('attendee_search', self.attendee_search)
        self.section('attendee_search_variants', self.attendee_search_variants)
        self.section('test_data', self.test_data)
        self.section('mileage', self.mileage)
        return self.out

    def session(self):
        report_id, user_id, role = gq.ids(self.page)
        self.known.update(userId=user_id, reportId=report_id)
        self.vars = {'userId': user_id, 'reportId': report_id, 'contextRole': role}
        return {'contextRole': role, 'userId': shape(user_id), 'reportId': shape(report_id)}

    def report_state(self) -> dict:
        """제출됐는지. `state` 는 unsubmitted / submitted / unknown. 읽기 질의뿐이다.

        2026-12-10 실측: reportDetails 의 isSubmitted·approvalStatusCode·approvalStatusName 은 400 이고
        approvalStatus 만 된다. 화면(GetReportPageData)은 reportDetails.meta.isSubmitted 를 읽는다.
        우리 질의로 못 읽으면 화면이 보낸 그 문서를 그대로 다시 보내서 읽는다.
        """
        out, details = {'state': 'unknown'}, {}
        for name, part in (('meta.isSubmitted', 'meta { isSubmitted }'), ('approvalStatus', 'approvalStatus')):
            try:
                data = gq.call(self.page.context, 'SurveyReportPage', REPORT_PAGE % part,
                               {k: self.vars[k] for k in ('userId', 'contextRole', 'reportId')})
                found = _find_key(data, 'reportDetails') or {}
                details.update({k: v for k, v in found.items() if k != 'id'})
                out[name] = 'ok'
            except gq.GraphQLError as exc:
                out[name] = 'error: ' + _clean_error(exc)
        source = '우리 질의'
        if not isinstance((details.get('meta') or {}).get('isSubmitted'), bool) and self.page_reads.get('GetReportPageData'):
            sent = self.page_reads['GetReportPageData']
            try:
                data = gq.call(self.page.context, 'GetReportPageData', sent['query'], sent.get('variables') or {})
                details, source = _find_key(data, 'reportDetails') or {}, '화면이 보낸 GetReportPageData 를 다시 보냄'
            except gq.GraphQLError as exc:
                out['GetReportPageData'] = 'error: ' + _clean_error(exc)
        submitted = (details.get('meta') or {}).get('isSubmitted') if isinstance(details.get('meta'), dict) else None
        out.update(source=source, isSubmitted=_plain(submitted), approvalStatusValue=_plain(details.get('approvalStatus')))
        if isinstance(submitted, bool):
            out['state'] = 'submitted' if submitted else 'unsubmitted'
        return out

    def report_page(self):
        """리포트 상태와, 경비유형별 참석자 설정(reportDetails.expenseTypes)."""
        result = {'status': self.report_state()}
        args = {k: self.vars[k] for k in ('userId', 'contextRole', 'reportId')}

        def ask(fields):
            data = gq.call(self.page.context, 'SurveyReportPage',
                           REPORT_PAGE % ('expenseTypes { name ' + ' '.join(fields) + ' }'), args)
            return (_find_key(data, 'reportDetails') or {}).get('expenseTypes') or []
        try:
            rows, errors = ask(TYPE_FLAGS), {}
        except gq.GraphQLError:
            rows, errors = {}, {}
            for flag in TYPE_FLAGS:  # 하나가 틀려도 나머지는 받는다
                try:
                    for row in ask((flag,)):
                        if isinstance(row, dict):
                            rows.setdefault(str(row.get('name')), {'name': row.get('name')})[flag] = row.get(flag)
                except gq.GraphQLError as exc:
                    errors[flag] = _clean_error(exc)
            rows = list(rows.values())
        result['expense_types'] = {str(r.get('name')): {f: _plain(r.get(f)) for f in TYPE_FLAGS if f in r}
                                   for r in rows if isinstance(r, dict)}
        if errors:
            result['expense_type_errors'] = errors
        return result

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

    def load_entries(self) -> list[dict]:
        """목록을 읽는다(entry_fields 에서 된 필드까지)."""
        ok = getattr(self, 'ok_fields', [])
        extra = ' '.join(s for s in ok if not s.startswith('vendor'))
        vendor = 'vendor { description name }' if 'vendor { description name }' in ok else 'vendor { description }'
        data = gq.call(self.page.context, 'SurveyEntries', FULL % (vendor + ' ' + extra), self.vars)
        raw = (data.get('reportEntriesDetails') or {}).get('entries') or []
        return [dict((x or {}).get('summary') or {}, expenseId=(x or {}).get('expenseId')) for x in raw]

    def entries_summary(self):
        self.entries = self.load_entries()
        slips = self._slips()
        parents = [e for e in self.entries if not e.get('parentExpenseId')]
        children = [e for e in self.entries if e.get('parentExpenseId')]
        types = {}
        for e in parents:
            t = e.get('expenseType') or {}
            key = f"{t.get('code')} · {t.get('name')}"
            types[key] = types.get(key, 0) + 1
        foreign = [self.foreign_row(e, slips) for e in parents
                   if (e.get('transactionAmount') or {}).get('currencyCode') not in (None, 'KRW')]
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

    def foreign_row(self, e: dict, slips) -> dict:
        """해외 결제 한 건의 금액 필드 꼴. 통화 코드와 '전표와 맞는가'만 남긴다."""
        money = e.get('transactionAmount') or {}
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
        return row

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

    def _form_args(self, e: dict) -> dict:
        return {'expenseIdAsID': e.get('expenseId'), 'reportIdAsID': self.vars['reportId'],
                'userIdAsID': self.vars['userId'], 'contextRole': self.vars['contextRole']}

    @staticmethod
    def _type_key(e: dict) -> str:
        t = e.get('expenseType') or {}
        return f"{t.get('code')} · {t.get('name')}"

    def link_mode(self, e: dict):
        """이 경비의 attendeesLinkAccessMode. 기록만 한다 - 참석자 UI 가 있는지는 이 값으로 알 수 없다."""
        eid = e.get('expenseId')
        if eid not in self.link_modes:
            try:
                data = gq.call(self.page.context, 'GetExistingExpenseEntry', FORM_LINK,
                               dict(self._form_args(e), showAttendeeField=True))
                form = (data.get('existingExpenseForm') or {}).get('mainForm') or {}
                self.link_modes[eid] = _plain(form.get('attendeesLinkAccessMode'))
            except Exception as exc:
                self.link_modes[eid] = 'error: ' + _clean_error(exc)
        return self.link_modes[eid]

    def entry_form(self, e: dict, flag: bool = True):
        """이 경비의 상세 폼 칸 목록. 못 읽으면 오류 문구(str). showAttendeeField=True 것은 한 번만 묻는다."""
        eid = e.get('expenseId')
        if flag and eid in self.entry_forms:
            return self.entry_forms[eid]
        try:
            data = gq.call(self.page.context, 'GetExistingExpenseEntry', FORM_TYPED,
                           dict(self._form_args(e), showAttendeeField=flag))
            fields = (((data.get('existingExpenseForm') or {}).get('mainForm') or {}).get('fields')) or []
            found = [f for f in fields if isinstance(f, dict)]
        except Exception as exc:
            found = 'error: ' + _clean_error(exc)
        if flag:
            self.entry_forms[eid] = found
        return found

    def attendee_field(self, e: dict):
        """이 경비의 폼에 있는 attendees 칸. 없으면 None, 폼을 못 읽었으면 False."""
        fields = self.entry_form(e)
        if not isinstance(fields, list):
            return False
        return next((f for f in fields if f.get('id') == gq.ATTENDEES_FIELD), None)

    def forms(self):
        """경비유형마다 한 건씩 상세 폼을 읽는다. 참석자 칸·링크 상태는 모든 유형, 칸 목록은 앞의 8개 유형."""
        seen, result = set(), {}
        for e in self.entries:
            if e.get('parentExpenseId'):
                continue
            key = self._type_key(e)
            if key in seen or len(seen) >= 60:
                continue
            seen.add(key)
            self.known['expenseId'] = e.get('expenseId')
            one = {}
            fields = self.entry_form(e)
            if len(seen) <= 8:
                for flag in (False, True):
                    got = fields if flag else self.entry_form(e, False)
                    one[f'showAttendeeField={flag}'] = [self._field(f) for f in got] if isinstance(got, list) else got
            elif isinstance(fields, list):
                one['field_ids'] = [f.get('id') for f in fields]
            else:
                one['field_ids'] = fields
            field = self.attendee_field(e)
            one['has_attendees_field'] = self.type_fields[key] = None if field is False else field is not None
            if field:
                one['attendees_field'] = dict(self._field(field), position=fields.index(field) + 1,
                                              **describe_attendees_value(field, e.get('attendeeCount')))
            one['attendeesLinkAccessMode'] = self.link_mode(e)
            one['attendeeCount'] = e.get('attendeeCount')
            result[key] = one
        return result

    def pick_with_attendee_field(self):
        """폼에 참석자 칸이 있는 경비. (경비 또는 None, 고른 규칙, 유형별 '칸이 있는가').

        참석자가 이미 든 경비가 먼저, 다음은 식음료, 그 다음은 나머지 - 유형마다 한 건씩 묻는다.
        폼을 못 읽은 경비는 고르지 않는다.
        """
        tops = [e for e in self.entries if not e.get('parentExpenseId')]
        ordered = ([(e, '참석자 있음') for e in tops if has_attendees(e)]
                   + [(e, '식음료 유형') for e in tops if is_meal(e) and not has_attendees(e)]
                   + [(e, '그 밖의 유형') for e in tops if not is_meal(e) and not has_attendees(e)])
        asked, picked, rule = set(), None, NO_ATTENDEE_FIELD
        for e, label in ordered[:200]:
            key = self._type_key(e)
            if label != '참석자 있음' and key in asked:
                continue
            if len(asked) >= 60 and key not in asked:
                break
            asked.add(key)
            field = self.attendee_field(e)
            self.type_fields[key] = None if field is False else (field is not None or bool(self.type_fields.get(key)))
            if picked is None and field:
                picked, rule = e, f'{label} + 폼에 참석자 칸 있음'
        return picked, rule, dict(self.type_fields)

    @staticmethod
    def _equals_split(kids: list[dict], parent: dict, nights):
        """자식 행 금액이 프로그램의 1박 요금 배분(nightly_split)과 같은가(순서 무시)."""
        from .sheet import nightly_split
        amount = (parent.get('transactionAmount') or {}).get('value')
        if not nights or not isinstance(amount, int) or isinstance(amount, bool):
            return None
        got = [(k.get('transactionAmount') or {}).get('value') for k in kids]
        return sorted(got, key=str) == sorted(nightly_split(amount, nights), key=str)

    def lodging(self):
        """숙박 경비의 명세 자식 행과 날짜를 상세 질의로 읽는다. 박 수·합계와 맞는지만 남긴다."""
        tops = [e for e in self.entries if not e.get('parentExpenseId')]
        hotels = [e for e in tops if (e.get('meta') or {}).get('hasItemizations')
                  or HOTEL_RE.search(self._type_key(e))]
        if not hotels:
            return {'skipped': '숙박(또는 명세가 있는) 경비가 없습니다'}
        from . import settings
        rows = []
        for e in hotels[:3]:
            self.known['expenseId'] = e.get('expenseId')
            row = {'type': self._type_key(e), 'list_hasItemizations': (e.get('meta') or {}).get('hasItemizations'),
                   'probes': {}}
            answers = []
            try:
                answers.append(gq.call(self.page.context, 'GetExistingExpenseEntry', ENTRY_LODGING, {
                    'expenseId': e.get('expenseId'), 'reportId': self.vars['reportId'],
                    'userId': self.vars['userId'], 'contextRole': self.vars['contextRole']}))
                row['probes']['화면 문서의 부분(entry.travel·itemizations)'] = 'ok'
            except gq.GraphQLError as exc:
                row['probes']['화면 문서의 부분(entry.travel·itemizations)'] = 'error: ' + _clean_error(exc)
            sent = self.page_reads.get('GetExistingExpenseEntry')
            if sent:  # 화면이 보낸 문서를 이 경비의 ID 로 다시 보낸다(읽기 질의)
                variables = {k: (e.get('expenseId') if isinstance(v, str) and 'expenseid' in k.casefold() else v)
                             for k, v in (sent.get('variables') or {}).items()}
                try:
                    answers.append(gq.call(self.page.context, 'GetExistingExpenseEntry', sent['query'], variables))
                    row['probes']['화면 문서 다시 보냄'] = 'ok'
                except gq.GraphQLError as exc:
                    row['probes']['화면 문서 다시 보냄'] = 'error: ' + _clean_error(exc)
            items = next((x for x in (_find_any(a, 'itemizations') for a in answers) if isinstance(x, list)), None)
            checkin = next((x for x in (_find_any(a, 'hotelCheckinDate') for a in answers) if x), None)
            checkout = next((x for x in (_find_any(a, 'hotelCheckoutDate') for a in answers) if x), None)
            row['dates'] = {'hotelCheckinDate': shape(checkin), 'hotelCheckoutDate': shape(checkout)}
            nights = None
            try:
                from datetime import date
                nights = (date.fromisoformat(str(checkout)[:10]) - date.fromisoformat(str(checkin)[:10])).days
            except ValueError:
                pass
            row['nights'] = nights
            if items is None:
                row['itemizations'] = '읽지 못함'
            else:
                kids = [x for x in items if isinstance(x, dict)]
                total = sum((k.get('transactionAmount') or {}).get('value') or 0 for k in kids)
                row.update(itemizations=len(kids), item_shape=shape(kids[0], self.known) if kids else None,
                           children_equal_nights=None if nights is None else len(kids) == nights,
                           children_sum_equals_parent=total == (e.get('transactionAmount') or {}).get('value'),
                           children_equal_nightly_split=self._equals_split(kids, e, nights),
                           child_types=sorted({str((k.get('expenseType') or {}).get('name')) for k in kids}))
            fields = self.entry_form(e)
            if isinstance(fields, list):
                by_id = {f.get('id'): f for f in fields}
                row['form'] = {k: (by_id[k].get('control') if k in by_id else '없음')
                               for k in ('hotelCheckinDate', 'hotelCheckoutDate', 'custom10', 'custom16')}
                # 프로그램 설정의 선택지 이름이 폼의 선택지에 있는가(이름은 개인 자료가 아니다)
                missing = {}
                for field_id, key, default in (('custom10', 'lodging_locations', settings.LODGING_LOCATIONS),
                                               ('custom16', 'booking_channels', settings.BOOKING_CHANNELS)):
                    options = {str(o.get('value') or '').strip().casefold()
                               for o in ((by_id.get(field_id) or {}).get('options') or []) if isinstance(o, dict)}
                    wanted = self.cfg.get(key) or default
                    missing[field_id] = [w for w in wanted if str(w).strip().casefold() not in options]
                    row.setdefault('option_labels', {})[field_id] = [
                        o.get('value') for o in ((by_id.get(field_id) or {}).get('options') or []) if isinstance(o, dict)]
                row['configured_labels_missing_in_form'] = missing
            rows.append(row)
        return {'hotels': rows}

    def _field(self, f: dict) -> dict:
        row = {'id': f.get('id'), 'label': f.get('label'), 'control': f.get('control'),
               'dataType': f.get('dataType'), 'isRequired': f.get('isRequired'),
               'value': shape(f.get('value'), self.known), 'options': len(f.get('options') or [])}
        if isinstance(f.get('value'), dict) and f['value'].get('__typename'):
            row['value_type'] = _plain(f['value']['__typename'])
        if f.get('id') in ('custom10', 'custom16'):
            row['option_labels'] = [o.get('value') for o in (f.get('options') or []) if isinstance(o, dict)]
        return row

    def attendee_types(self):
        result = {}
        plain = {'content-type': 'application/json'}
        shapes = [('forEmpKey=userId', {'forEmpKey': self.vars['userId']}), ('data 비움', {}),
                  ('forEmpKey=null', {'forEmpKey': None})]
        try:  # 화면은 forEmpKey 에 empKey 를 넣고 x-nui 없이 부른다(다섯 번째 실측)
            own = gq.call(self.page.context, 'GetExpenseProviderData', EMP_KEY, {}).get('empKey')
            result['empKey'] = shape(own, self.known)
        except gq.GraphQLError as exc:
            own, result['empKey'] = None, 'error: ' + _clean_error(exc)
        own = own if isinstance(own, str) and own else None
        if own:
            self.known['empKey'] = own
            shapes.insert(0, ('forEmpKey=empKey', {'forEmpKey': own}))
        for header_name, headers in (('x-nui 없이(화면 방식)', LEGACY_HEADERS_NO_NUI),
                                     ('스위치 헤더 있음', gq.LEGACY_HEADERS), ('스위치 헤더 없음', plain)):
            for label, data in shapes:
                key = f'{header_name} · {label}'
                try:
                    body = self._legacy('Attendee', 'GetAttendeeTypes', data, headers)
                    found = body.get('attendee_GetAttendeeTypes') or body.get('Attendee_GetAttendeeTypes') or {}
                    records = found.get('records') if isinstance(found, dict) else None
                    result[key] = {'records': len(records) if isinstance(records, list) else shape(records),
                                   'top_keys': [k for k in body if not k.startswith('(')][:10],
                                   'strict_json': '(엄격한 JSON 아님)' not in body}
                    if records and 'type_records' not in result:  # 유형의 설정값(왜 화면이 [2, 2001] 을 보내는가)
                        result['type_records'] = type_records(records)
                        self.atn_type_records = self.atn_type_records or result['type_records']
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
        try:
            return res.json() or {}
        except Exception:
            # 2026-12-10 실측: 스위치 헤더(fixjson) 없이 부른 한 가지가 'Expecting property name enclosed
            # in double quotes' 로 죽었다. 보낸 요청이 아니라 **받은 답**이 엄격한 JSON 이 아니었던 것이다
            # (키에 따옴표가 없다). fixjson 헤더가 바로 그 스위치다. 느슨하게 읽어 보고 그 사실을 남긴다.
            body = _loose_json(res.text())
            if not isinstance(body, dict):
                raise gq.GraphQLError('응답이 엄격한 JSON 이 아니고 느슨하게도 읽지 못했습니다') from None
            body['(엄격한 JSON 아님)'] = True
            return body

    def resend_page_legacy(self, call: str) -> dict:
        """화면이 보낸 구형 라우터 읽기 호출(Get*)을 같은 본문·스위치 헤더로 다시 보낸다. records 수만 남긴다."""
        from urllib.parse import urlsplit
        sent = self.page_legacy.get(call)
        if not sent:
            return {'skipped': f'화면이 보낸 {call} 을(를) 잡지 못했습니다'}
        payload = sent['payload']
        if not str(payload.get('method') or '').startswith('Get'):
            return {'skipped': '읽기(Get*) 호출이 아니라 보내지 않았습니다'}
        host = urlsplit(self.page.url).netloc
        if not host.endswith('.concursolutions.com'):
            return {'skipped': '예상 밖의 호스트라 보내지 않았습니다'}
        headers = {k: v for k, v in sent['headers'].items() if v is not None}
        try:
            res = self.page.context.request.post(f'https://{host}{gq.LEGACY_PATH}', data=payload,
                                                  headers=headers, timeout=30000)
            if not res.ok:
                return {'ok': False, 'error': f'HTTP {res.status}'}
            body = res.json() or {}
        except Exception as exc:
            return {'ok': False, 'error': type(exc).__name__}
        found = _find_any(body, 'records')
        return {'ok': True, 'records': len(found) if isinstance(found, list) else shape(found)}

    # --- 참석자 창 ---------------------------------------------------------------
    def search_term(self) -> tuple[str, str]:
        """(검색창에 칠 글자, 그 출처). 글자 자체는 파일에 남기지 않는다."""
        who = fe.parse_attendees(str(self.cfg.get('attendee_default') or ''))
        return (who[0], '설정의 기본 참석자 첫 항목') if who else (FALLBACK_TERM, f'기본값({FALLBACK_TERM})')

    def _js(self, script: str, arg=None):
        try:
            return self.page.evaluate(script, arg)
        except Exception:
            return None  # 화면이 다시 그려지는 중이다. 다음 번에 다시 본다

    def _until(self, seconds: float, check, step: int = 300):
        """check 가 참을 줄 때까지 기다린다. 적어도 한 번은 본다."""
        end = time.monotonic() + seconds * self.patience
        while True:
            found = check()
            if found or time.monotonic() >= end:
                return found
            self.page.wait_for_timeout(step)

    def pause(self, ms: int) -> None:
        self.page.wait_for_timeout(max(1, int(ms * self.patience)))

    def open_search_box(self, seconds: float = 20):
        """확인된 참석자 창의 검색창을 눌러서 연다. (셀렉터 또는 None, 어떻게 열고 찾았나).

        경비 상세 폼에는 아무것도 하지 않는다. 주소로 참석자 창이 안 열리면 경비 상세에서
        폼의 참석자 칸과 참석자라고 적힌 버튼·링크(글자 -> aria-label -> 훅)를 차례로 눌러 보고, 새로 뜬 창에
        이름·이메일 검색 입력이 있을 때만 받는다. 확실하지 않으면 None 이고 치지 않는다.
        '할당' 링크는 비용 할당이라 누르지 않는다(있는지만 남긴다).
        """
        self.form_before = self._js(FORM_VALUES_JS)
        self.typed = False
        info = {'found': False, 'hooks_on_page': self._js(ATTEND_HOOKS_JS)}
        target = self._until(seconds, lambda: self._js(FIND_SEARCH_JS, {'allowNew': False}))
        route = '주소(modal=attendees)'
        if not target:
            info['url_route'] = '참석자 창이 열리지 않았습니다'
            tried = info['openers_tried'] = []
            for n in range(5):
                self._js(MARK_OLD_JS)
                opener = self._js(OPENER_JS, n)
                if not opener:
                    break
                tried.append(opener['what'])
                self.phase = 'route'  # 여기서부터 나가는 요청이 그 창이 여는 순간의 것이다
                self.page.click(opener['selector'])
                target = self._until(10, lambda: self._js(FIND_SEARCH_JS, {'allowNew': True}))
                if target:
                    route = opener['what']
                    break
                self.page.keyboard.press('Escape')  # 확인되지 않은 창은 닫고 다음 길로
                self.pause(500)
        if not target:
            info['screen'] = self._js(SCREEN_DUMP_JS)
            return None, info
        info.update(route=route, panel=target.get('panel'), title=target.get('title'))
        selector, how = target['selector'], str(target.get('how'))
        if not target.get('input'):
            self._js(MARK_BEFORE_COMBO_JS, selector)  # 지금 떠 있는 것들을 표시한다. 누른 뒤 생긴 것만 팝오버로 본다
        self.page.click(selector)  # 실제 마우스로 누른다. JS click 은 React 가 안 듣는다
        if not target.get('input'):
            def inner():
                inside = self._js(INNER_INPUT_JS)
                return {'selector': inside} if inside else self._js(POPOVER_INPUT_JS)
            found = self._until(10, inner)
            if not found:
                info.update(how=how, reason='콤보박스를 눌렀지만 참석자 창 안에도, 그 콤보박스의 팝오버에도 입력창이 없습니다',
                            screen=self._js(SCREEN_DUMP_JS))
                return None, info
            selector = found['selector']
            if found.get('signal'):
                how += ' → 그 콤보박스의 팝오버 입력창'
                info['popover_signal'] = found['signal']
            else:
                how += ' → 누른 뒤 나온 입력창'
            self.page.click(selector)
        if not self._js(FOCUS_OK_JS):
            info.update(how=how, reason='초점이 참석자 창 안의 입력창에 있지 않습니다',
                        screen=self._js(SCREEN_DUMP_JS))
            return None, info
        info.update(found=True, how=how, rows_shown=self._js(ROWS_SHOWN_JS))  # 이미 든 참석자 수(이름은 안 읽는다)
        return selector, info

    def type_search(self, selector: str, term: str) -> bool:
        """확인된 입력창에만 친다. 치기 직전에 초점을 다시 확인하고, 아니면 치지 않는다."""
        if not self._js(FOCUS_OK_JS):
            return False
        self.typed = True
        self.page.press(selector, 'Control+A')  # 앞 검색어를 지운다. 대상은 그 입력창이다
        self.page.press(selector, 'Delete')
        self.page.type(selector, term, delay=120)  # fill 은 자동완성이 검색을 보내지 않는다
        return True

    def form_changed(self) -> list[str] | None:
        """경비 상세 폼에서 값이 바뀐 칸. 못 읽으면 None. 값은 남기지 않고 칸 이름만 준다."""
        check = self.form_change_check()
        return None if check is None else [f['field'] for f in check['changed']]

    def form_change_check(self) -> dict | None:
        """바뀐 칸마다 무엇인지(값 없이)와, 참석자를 넣고 빼면 바뀌는 칸이라 봐줄 수 있는지. 못 읽으면 None.

        봐주는 것은 **바뀐 칸이 모두** 다음 가운데 하나일 때뿐이다(`ok`):
          - inside_attendees_dialog: 참석자 창(attendees-dialog) 안의 칸
          - attendee_named: 칸 자신의 훅·id·name·aria-label 에 attendee/참석자 가 있다
          - attendee_field: 가장 가까운 칸 틀(field-*) 훅에 attendee/참석자 가 있다(예: field-attendees)
        그 밖의 칸이 하나라도 바뀌었으면(이름 없는 칸으로 단서가 없는 것 포함) ok 가 아니다.
        """
        before, after = getattr(self, 'form_before', None), self._js(FORM_VALUES_JS)
        if not isinstance(before, dict) or not isinstance(after, dict):
            return None
        keys = [k for k in before if k in after and before[k] != after[k]]
        info = self._js(FIELD_INFO_JS, keys) if keys else []
        if not isinstance(info, list) or len(info) != len(keys):
            info = [{'found': False}] * len(keys)
        changed = []
        for key, meta in zip(keys, info):
            meta = meta if isinstance(meta, dict) else {'found': False}
            rule = ('inside_attendees_dialog' if meta.get('in_attendees_dialog') is True
                    else 'attendee_named' if meta.get('attendee_named') is True
                    else 'attendee_field' if meta.get('attendee_field') is True else None)
            name = key if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,39}', key) else '(이름 없는 칸)'
            changed.append(dict({'field': name}, **meta, tolerated_by=rule))
        return {'changed': changed, 'ok': all(f['tolerated_by'] for f in changed),
                'rules': sorted({f['tolerated_by'] for f in changed if f['tolerated_by']})}

    def leave_expense(self) -> dict:
        """저장하지 않고 목록으로 돌아간다. 뭔가 쳤으면 Escape 로 닫고, 폼이 바뀌었는지 남긴다."""
        out = {}
        try:
            check = self.form_change_check()
            changed = None if check is None else [f['field'] for f in check['changed']]
            out['form_changed'] = None if changed is None else bool(changed)
            if changed:
                out['changed_fields'] = sorted(set(changed))[:20]
                out['changed_detail'] = check['changed'][:20]  # 값 없이 칸의 꼴만
            if getattr(self, 'typed', False):
                for _ in range(2):  # 팝오버를 닫고, 한 번 더 눌러 창을 닫는다. 아무것도 고르지 않는다
                    self.page.keyboard.press('Escape')
                    self.pause(400)
            out['unsaved_prompt'] = bool(self._js(UNSAVED_JS))
        except Exception as exc:
            out['error'] = type(exc).__name__
        asked = []

        def on_dialog(dialog):  # 브라우저가 '나가시겠습니까'를 물으면 나간다(저장하지 않는다)
            asked.append(dialog.type)
            dialog.accept()
        self.page.on('dialog', on_dialog)
        try:
            self.page.goto(self.report_url, wait_until='domcontentloaded')
        finally:
            self.page.remove_listener('dialog', on_dialog)
        out['browser_asked_on_leave'] = asked
        self.typed = False
        return out

    # --- 화면이 보내는 요청 잡기 --------------------------------------------------
    def start_capture(self) -> None:
        """지금부터 화면이 보내는 GraphQL·구형 라우터 요청을 모은다. `self.phase` 로 언제 것인지 가른다."""
        cap = self._cap = {'captured': [], 'responses': []}
        self.phase = 'open'

        def on_request(req):
            url = req.url
            if 'expenseRouter.ashx' not in url and 'graphql' not in url:
                return
            try:
                payload = req.post_data_json
            except Exception:
                payload = None
            cap['captured'].append({'req': req, 'payload': payload, 'phase': self.phase,
                                    'headers': {k.lower(): v for k, v in (req.headers or {}).items()}})

        def on_response(res):
            if 'expenseRouter.ashx' in res.url or 'graphql' in res.url:
                cap['responses'].append(res)  # 본문은 기다림이 끝난 뒤에 읽는다(이벤트 안에서 읽지 않는다)
        cap['handlers'] = (on_request, on_response)
        self.page.on('request', on_request)
        self.page.on('response', on_response)

    def stop_capture(self) -> dict:
        """모으기를 끝내고 꼴로 바꿔 준다."""
        cap, self._cap = getattr(self, '_cap', None), None
        if not cap:
            return {'calls': [], 'documents': {}}
        self.page.remove_listener('request', cap['handlers'][0])
        self.page.remove_listener('response', cap['handlers'][1])
        bodies = []
        for res in cap['responses']:
            try:
                bodies.append((res.request, res.json()))
            except Exception:
                pass
        return self._describe(cap['captured'], bodies)

    def _answered(self, phase: str) -> bool:
        cap = getattr(self, '_cap', None) or {'captured': [], 'responses': []}
        return any(c['phase'] == phase and any(r.request is c['req'] for r in cap['responses'])
                   for c in cap['captured'])

    def watch_modal(self, expense: dict, term: str | None = None) -> dict:
        """경비의 참석자 창을 열고 화면이 보내는 요청을 기록한다. 저장하지 않고 목록으로 돌아온다.

        `term` 을 주면 확인된 참석자 창의 검색창에 쳐서 화면이 직접 검색 요청을 보내게 한다.
        저장 호출은 여기서는 잡히지 않는다 - 저장을 누르지 않기 때문이다.
        """
        box = None
        self.typed, self.form_before = False, None
        self.current_expense = expense
        self.start_capture()
        try:
            self.page.goto(ar.expense_url(self.report_url, expense['expenseId']) + '?modal=attendees&context=entry',
                           wait_until='domcontentloaded')
            start = time.monotonic()
            cap = self._cap['captured']
            self._until(15, lambda: time.monotonic() - start > 6 and any(
                'GetAttendeeTypes' in json.dumps(c['payload'], default=str)[:400] for c in cap), step=500)
            if term:
                try:
                    selector, box = self.open_search_box()
                    if selector:
                        self.phase = 'search'
                        box['typed'] = self.type_search(selector, term)
                        if box['typed']:
                            box['search_request_seen'] = bool(self._until(20, lambda: self._answered('search')))
                            self.pause(1500)  # 마지막 글자까지의 검색이 돌아오게
                        box['save_call'] = '읽기 전용이라 저장을 누르지 않았습니다(시험 자료에서 START 를 받았을 때만 잡힙니다)'
                except Exception as exc:  # 못 쳐도 창을 열 때의 요청은 남긴다
                    first = (str(exc).splitlines() or [''])[0]
                    box = dict(box or {}, error=type(exc).__name__ + ': ' + _clean_error(first).replace(term, '<term>'))
        finally:
            out = self.stop_capture()
        out['search_box'] = box
        out['leaving'] = self.leave_expense()  # 저장하지 않고 목록으로
        return out

    def _describe(self, captured: list[dict], bodies: list) -> dict:
        """잡은 요청을 꼴로 바꾼다. GraphQL 문서는 리터럴을 지워 `documents` 에 한 번씩만 둔다."""
        sources = {}  # 응답 속 문자열을 출처 후보로 둔다 (사용자 키가 어디서 오는지)
        for _, body in bodies:
            _strings(body, '', sources)
        term = self.known.get('searchTerm')
        # 응답에서 나온 키들을 '아는 ID'에 더한다 - 다른 호출의 인자가 이 중 무엇과 같은지 가리려고
        for key in ('rptKey', 'rpeKey', 'crnKey', 'empKey'):
            found = next((x for x in (_find_any(b, key) for _, b in bodies) if isinstance(x, (str, int))), None)
            if found not in (None, ''):
                self.known.setdefault(key, found)
        kind = (getattr(self, 'current_expense', None) or {}).get('expenseType') or {}
        wanted = {str(v) for v in (kind.get('id'), kind.get('code'), kind.get('name')) if v}
        # 자리 인자는 아는 ID 와 더불어 응답 속 설정 키(crnKey·policyKey·formKey …)와 경비유형 id·code 와도 견준다
        arg_known = dict(relation_keys([b for _, b in bodies], wanted), **self.known)
        arg_known.update(policy_type_keys([b for _, b in bodies], wanted))
        arg_known.update({'expenseType.id': kind.get('id'), 'expenseType.code': kind.get('code')})
        rows, documents = [], {}
        for c in captured:
            headers = c['headers']
            match = next((b for r, b in bodies if r is c['req']), None)
            batched = isinstance(c['payload'], list)
            for n, payload in enumerate(c['payload'] if batched else [c['payload']]):
                payload = payload if isinstance(payload, dict) else {}
                row = {'kind': 'legacy' if 'expenseRouter.ashx' in c['req'].url else 'graphql', 'phase': c['phase']}
                text = ''
                if row['kind'] == 'legacy':
                    row['call'] = f"{payload.get('action')}.{payload.get('method')}"
                    row['switch_headers'] = {k: headers.get(k) for k in ('camelcase', 'fixjson', 'x-nui', 'content-type')}
                    row['header_names'] = sorted(h for h in headers if not h.startswith(':'))[:40]
                    data = payload.get('data')
                    row['data'] = shape(data, self.known)
                    if isinstance(data, list):  # 자리로 넘기는 인자: 자리마다 무엇인지
                        row['args'] = [describe_arg(v, arg_known) for v in data[:60]]
                        for at, meaning in KNOWN_ARGS.get(row['call'], {}).items():
                            if at < len(row['args']) and len(data) >= 20:  # 23개짜리 그 모양에서만
                                row['args'][at]['known_as'] = meaning
                    if str(payload.get('method') or '').startswith('Get'):  # 읽기 호출만. 같은 모양으로 다시 물을 때 쓴다
                        self.page_legacy[row['call']] = {'payload': payload, 'headers': dict(row['switch_headers'])}
                    if isinstance(data, dict):
                        row['data_sources'] = {k: sources.get(str(v), '모름') for k, v in data.items()
                                               if isinstance(v, (str, int)) and len(str(v)) >= 8}
                    if c['phase'] == 'search' and _has_term(data, term):
                        row['is_search'] = True  # 검색이 구형 라우터로 나간다
                else:
                    name, document = payload.get('operationName'), payload.get('query')
                    text = strip_literals(document) or ''
                    row['call'] = name if isinstance(name, str) else None
                    row['document'] = self._keep_document(documents, row['call'], text) if text else None
                    if not text:
                        row['extensions'] = shape(payload.get('extensions'), self.known)
                    variables = payload.get('variables')
                    row['variables'] = shape(variables, self.known)
                    row['header_names'] = sorted(h for h in headers if not h.startswith(':'))[:40]
                    row['same_endpoint_as_ours'] = c['req'].url.split('?')[0] == gq.ENDPOINT
                    row['is_read'] = _is_read(document)
                    if isinstance(variables, dict) and isinstance(variables.get('includeAtnTypeKeys'), list):
                        self.atn_keys = [k for k in variables['includeAtnTypeKeys'] if isinstance(k, int)]
                        row['includeAtnTypeKeys_count'] = len(self.atn_keys)
                    if row['is_read'] and row['call']:
                        self.page_reads[row['call']] = payload  # 값은 메모리에만. 같은 문서로 다시 물을 때 쓴다
                    # 검색 요청: 이름이 PredictiveSearch 이거나, 검색어를 친 뒤 나간 읽기 질의가 그 글자를 싣고 있다
                    if row['is_read'] and ('PredictiveSearch' in str(name) + text
                                           or (c['phase'] == 'search' and _has_term(variables, term))):
                        self.page_search = payload
                        row['is_search'] = True
                one = match[n] if batched and isinstance(match, list) and n < len(match) else match
                row['response'] = shape(one, self.known) if one is not None else None
                seen = (str(row.get('call')) + text + json.dumps(row['response'], ensure_ascii=False)).casefold()
                row['mentions_attendee'] = 'attendee' in seen
                rows.append(row)

        def named(phase):
            return sorted({str(r['call']) for r in rows if r['phase'] == phase and r['mentions_attendee']})
        return {'calls': rows, 'documents': documents, 'type_key_relations': self._type_key_relations(captured, bodies),
                'attendee_calls_on_open': named('open'),
                'attendee_calls_after_route': named('route'),
                'calls_after_typing': sorted({str(r['call']) for r in rows if r['phase'] == 'search'}),
                'calls_after_save': sorted({str(r['call']) for r in rows if r['phase'] == 'save'}),
                'calls_after_remove': sorted({str(r['call']) for r in rows if r['phase'] == 'remove'})}

    def _type_key_relations(self, captured: list[dict], bodies: list):
        """화면이 최근 참석자(GetMRUAttendees)에 넘긴 유형 키가 어디서 오는가.

        GetAttendeeTypes 의 키 전부인가, 이 경비유형의 unallowAtnTypeKeys 를 뺀 것인가, defaultAtnTypeKey 인가.
        유형 키는 설정값(작은 정수)이라 그대로 남긴다.
        """
        def keys_of(value):
            return sorted({k for k in (value or []) if isinstance(k, int) and not isinstance(k, bool)})
        sent = None
        for c in captured:
            for payload in (c['payload'] if isinstance(c['payload'], list) else [c['payload']]):
                variables = payload.get('variables') if isinstance(payload, dict) else None
                if isinstance(variables, dict) and isinstance(variables.get('includeAtnTypeKeys'), list):
                    sent = keys_of(variables['includeAtnTypeKeys'])
        if sent is None:
            return None
        out = {'includeAtnTypeKeys': sent}
        answers = [x for x in (_find_any(b, 'attendee_GetAttendeeTypes') for _, b in bodies) if isinstance(x, dict)]
        records = max(([r for r in (a.get('records') or []) if isinstance(r, dict)] for a in answers),
                      key=len, default=[])  # 여러 번 불렀으면 가장 많이 받은 것
        types = keys_of([r.get('atnTypeKey') for r in records])
        if types:
            out.update(GetAttendeeTypes_keys=types, sent_is_subset_of_types=set(sent) <= set(types),
                       sent_equals_types=sent == types)
            detail = type_records(records)
            self.atn_type_records = self.atn_type_records or detail
            out.update(type_records=detail, sent_equals_types_where=keys_where(detail, sent))
        kind = (getattr(self, 'current_expense', None) or {}).get('expenseType') or {}
        wanted = {str(v) for v in (kind.get('id'), kind.get('code'), kind.get('name')) if v}
        policies = next((x for x in (policy_types(b) for _, b in bodies) if x), [])
        mine = [t for t in policies if isinstance(t, dict) and wanted & {str(v) for v in t.values() if isinstance(v, (str, int))}]
        out['policy_types_matching_this_expense'] = len(mine)
        if len(mine) == 1:
            unallow, default = keys_of(mine[0].get('unallowAtnTypeKeys')), mine[0].get('defaultAtnTypeKey')
            out.update(unallowAtnTypeKeys=unallow, defaultAtnTypeKey=default if isinstance(default, int) else shape(default),
                       sent_excludes_unallowed=not (set(sent) & set(unallow)),
                       sent_has_default=default in sent if isinstance(default, int) else None)
            if types:
                out['sent_equals_types_minus_unallowed'] = sent == sorted(set(types) - set(unallow))
        return out

    @staticmethod
    def _keep_document(documents: dict, name, text: str) -> str:
        base = str(name or '(이름 없음)')
        key, n = base, 1
        while key in documents and documents[key] != text:
            n += 1
            key = f'{base}#{n}'
        documents[key] = text
        return key

    def attendee_screen_calls(self):
        """폼에 참석자 칸이 있는 경비 하나의 참석자 창을 열고 검색어를 쳐서, 화면이 보내는 요청을 기록한다.

        그런 경비가 없으면 **화면을 열지 않는다** - 참석자 칸이 없는 유형에는 넣을 자리가 없다
        (2026-12-10 실측). 손으로 준비하는 순서를 알려 준다. 저장하지 않는다.
        """
        expense, rule, fields = self.pick_with_attendee_field()
        if expense is None:
            print('    ' + NO_ATTENDEE_FIELD)
            print('    조사하려면 이렇게 준비해 주세요:')
            for n, line in enumerate(PREP_STEPS, 1):
                print(f'      {n}. {line}')
            return {'skipped': rule, 'attendees_field_by_type': fields, 'manual_steps': list(PREP_STEPS)}
        self.known['expenseId'] = expense.get('expenseId')
        term, origin = self.search_term()
        self.known['searchTerm'] = term
        picked = {'picked_by': rule, 'type': self._type_key(expense),
                  'attendeeCount': expense.get('attendeeCount'),
                  'hasAttendees': (expense.get('meta') or {}).get('hasAttendees')}
        return {'expense': picked, 'attendees_field_by_type': fields, 'search_term': origin,
                **self.watch_modal(expense, term)}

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
            try:
                result['people'].append(self._found(name, gq.search_attendees(self.page, name, keys)))
            except gq.GraphQLError as exc:  # 2026-12-10 실측: 우리 문서는 HTTP 400. 사유가 곧 결과다
                result['people'].append({'error': _clean_error(exc).replace(name, '<term>')})
        return result

    def _found(self, term: str, found: list[dict]) -> dict:
        return {'candidates': len(found), 'picked_uniquely': gq.pick_attendee(term, found) is not None,
                'candidate_shape': shape(found[0]) if found else None}

    def attendee_search_variants(self):
        """같은 검색어를 우리 문서와 화면이 보낸 문서로 각각 보낸다. 읽기 질의뿐이다."""
        term, origin = self.search_term()

        def scrub(exc):
            return _clean_error(exc).replace(term, '<term>')
        ours = {}
        try:
            body = gq.legacy(self.page, 'Attendee', 'GetAttendeeTypes', {})
            records = ((body.get('attendee_GetAttendeeTypes') or {}).get('records')) or []
            keys = [r['atnTypeKey'] for r in records if isinstance(r, dict) and isinstance(r.get('atnTypeKey'), int)]
            ours['type_keys'] = len(keys)
            ours.update(ok=True, **self._found(term, gq.search_attendees(self.page, term, keys)))
        except gq.GraphQLError as exc:
            ours.update(ok=False, error=scrub(exc))
        sent = getattr(self, 'page_search', None)
        if not sent:
            page = {'skipped': '참석자 창이 보낸 검색 요청을 잡지 못했습니다'}
        else:
            variables = sent.get('variables') if isinstance(sent.get('variables'), dict) else {}
            page = {'variable_names': sorted(variables),
                    'document_differs_from_ours': strip_literals(sent['query']) != strip_literals(gq.SEARCH_ATTENDEES)}
            same = _with_term(variables, term, self.known.get('searchTerm'))
            every = sorted({r['atnTypeKey'] for r in self.atn_type_records if isinstance(r.get('atnTypeKey'), int)})
            lists = ('includeAtnTypeKeys', 'allowedAtnTypeKeys')
            tries = [('same_type_keys', same, {k: len(v) for k, v in same.items() if k in lists and isinstance(v, list)})]
            if every:
                widened = dict(same, **{k: every for k in lists if k in same})
                tries.append(('all_GetAttendeeTypes_keys', widened, {'type_keys': len(every)}))
            else:
                page['all_GetAttendeeTypes_keys'] = {'skipped': 'GetAttendeeTypes 의 행을 받지 못했습니다'}
            for label, values, info in tries:  # 결과 수만 남긴다
                one = dict(info)
                try:
                    data = gq.call(self.page.context, sent.get('operationName'), sent['query'], values)
                    found = [a for a in _attendees_in(data) if a.get('atnKey')]
                    one.update(ok=True, candidates=len(found), picked_uniquely=gq.pick_attendee(term, found) is not None)
                except gq.GraphQLError as exc:
                    one.update(ok=False, error=scrub(exc))
                page[label] = one
        return {'search_term': origin, 'our_saved_query': ours, 'page_request_resent': page}

    def test_data(self):
        """리포트에 없는 자료를 시험용으로 만든다. 물어서 START 를 받았을 때만 - 쓰는 코드는 저 모듈에 있다."""
        from . import api_survey_testdata
        return api_survey_testdata.run(self)

    def mileage(self):
        """새 마일리지 폼의 요청(읽기)과, START 를 받았을 때만 시험 경비 만들기·지우기 - 코드는 저 모듈에 있다."""
        from . import api_survey_mileage
        return api_survey_mileage.run(self)


def save(out: dict) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"api-survey-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def run_in_browser(folder: Path | None = None, cfg: dict | None = None) -> int:
    """브라우저를 열고 사람이 로그인·리포트 목록을 열면 조사한다. Concur 에는 쓰지 않는다."""
    from . import settings
    cfg = dict(settings.load() if cfg is None else cfg)
    print('Concur API 조사 · 로그인한 뒤 조사할 리포트의 경비 목록을 열어 주세요.\n'
          '  읽기만 합니다. 시험 자료가 필요하면 만들기 전에 따로 묻습니다(START 를 쳐야만 만듭니다).')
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
