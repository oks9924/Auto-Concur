"""Concur API 조사 · 마일리지 절. 화면이 새 마일리지 경비를 **어떻게 읽고 저장하고 지우는지** 기록한다.

왜: `concur_graphql.create_mileage` 는 우리가 짐작한 문서(GetExpenseTypesForReport ·
GetNewExpenseEntry · SaveNewExpenseEntry)를 쓴다. 2026-12-10 실측에서 새 경비 폼 질의가 HTTP 400 이라
마일리지는 늘 느린 화면 경로로 넘어간다. 입력 키(vehicleId/startLocation/endLocation)도 기존 경비 폼의
칸 ID(carKey/fromLocation/toLocation)와 다르다. **문서를 짐작하지 않는다** - 화면이 보내는 것을 잡는다.

  1. 읽기(늘 한다). 저장하지 않는다.
     - 리포트 화면에서 경비 추가(`add-expense-menu-button`) → 새 경비 → Personal Car Mileage 를 골라
       새 경비 폼이 뜨는 동안 화면이 보내는 GraphQL·구형 라우터 요청을 전부 잡는다(문서와 변수 꼴).
     - 아무것도 치지 않고 리포트로 돌아간다(브라우저가 '나가시겠습니까'를 물으면 나간다 - 저장 안 함).
     - 앞뒤로 리포트의 경비 수를 API 로 센다. 바뀌었으면 멈추고 손으로 확인하는 순서를 알려 준다.
     - 사람이 만든 마일리지 경비 하나를 화면의 GetExistingExpenseEntry 문서(숙박 확인이 쓰는 그 문서)로
       다시 읽어 칸 ID·값의 형을 남긴다(값은 꼴만).
  2. 시험(START 를 받았을 때만, 리포트가 제출 전으로 읽혔을 때만).
     - 화면으로 시험 경비 **한 건**을 만든다: 설정의 기본 차량(폼의 선택지와 유일하게 맞을 때만), 오늘,
       TEST A → TEST B, 1 km, 1명, 코멘트 MARK. 저장할 때 화면이 보내는 요청(`fields` 의 입력 키까지)을 잡는다.
     - API 로 새 경비가 정확히 한 건이고 코멘트가 MARK 인지 확인한다.
     - 리포트 목록에서 그 경비의 체크박스 **하나만** 체크하고(라벨에 유형 이름·'KRW 280' 꼴 금액·날짜가 모두 든
       것이 딱 하나일 때만) 목록의 삭제(`delete-expense`, 하나일 때만)로 지운다. 확인 단추는 **확인된 삭제 확인 창
       안의 것만** 누른다.
       그때 화면이 보내는 삭제 요청도 잡는다. 경비 수가 처음과 같아졌는지 API 로 확인한다.
     - 하나라도 확실하지 않으면 멈추고 손으로 지우는 순서를 콘솔과 결과 파일에 남긴다.
     - 지난 시험 경비가 **딱 한 건** 남아 있으면(API 로 유형 코드 PCARMILE · 코멘트가 MARK 와 정확히 같음 · 같은
       날짜·금액의 다른 마일리지가 없음) START 뒤에 같은 목록 체크박스 순서로 그것부터 지우고(`leftover_cleanup`),
       지워진 것을 API 로 확인한 뒤에만 새로 만든다. 둘 이상이거나 하나라도 확실하지 않으면 지우지 않고 멈춘다.

**API 로는 쓰지 않는다.** 만들기·지우기는 화면의 단추로만 하고, 우리는 화면이 보낸 것을 기록할 뿐이다.
결과 파일에는 값을 남기지 않는다(`api_survey.shape`). 차량 이름·날짜·금액은 콘솔에만 쓴다.
"""
from __future__ import annotations

import re
import time
from datetime import date

from . import api_survey as s
from . import attach_receipts as ar
from . import concur_entry_document as entry_doc
from . import concur_graphql as gq
from . import console

MARK = 'Auto-Concur 시험용 - 삭제하세요'
ACTION = '마일리지 시험 경비 만들기·지우기'
TEST_TYPE_CODE = 'PCARMILE'   # 지난 시험 경비를 스스로 지울 때는 유형 코드가 정확히 이것일 때만(실측)
LEFTOVER_SCAN = 20            # 코멘트를 읽어 보는 마일리지 경비 수. 더 많으면 스스로 지우지 않는다
TEST_ORIGIN, TEST_DESTINATION, TEST_DISTANCE, TEST_PASSENGERS = 'TEST A', 'TEST B', 1, 1

# 이 계정은 영어 화면이다(2026-12-10: 'Personal Car Mileage'). 한글 화면 이름도 둔다.
TYPE_NAMES = ('Personal Car Mileage', '자동차 마일리지', '개인 차량 마일리지', '차량 마일리지')
MILEAGE_RE = re.compile(r'mileage|마일리지', re.I)
NEW_EXPENSE_TEXTS = ('Create New Expense', 'New Expense', 'Create Expense Manually', 'Create Manually',
                     '수동으로 경비 생성', '새 경비', '새 경비 생성')
VEHICLE_FIELDS = ('carKey', 'vehicleId')  # 기존 경비 폼은 carKey(실측), 우리 짐작은 vehicleId

# 시험 경비 입력칸: 새 경비 화면의 훅(2026-12-10 일곱 번째 실측). 훅이 정확히 하나이고 그 안의 입력칸이 하나일
# 때만 친다. (훅, 입력칸 id, 무엇) - id 는 그 훅 안에서 먼저 찾는다.
DATE_HOOK = ('field-transactionDate', 'transactionDate-date-input-field-input', '거래 날짜')
ORIGIN_HOOK = ('field-fromLocation', None, '출발지')
DESTINATION_HOOK = ('field-toLocation', None, '도착지')
DISTANCE_HOOK = ('field-businessDistance', None, '거리')
PASSENGER_HOOK = ('field-passengerCount', None, '탑승자 수')
COMMENT_HOOK = ('field-comment', None, '설명(코멘트)')
VEHICLE_HOOKS = ('field-carKey__input', 'field-carKey')   # 앞의 것부터. 차량 선택칸(콤보박스)
VEHICLE_POPPER = 'popper-carKey'
SAVE_HOOK = 'exp-save-expense'
# 결제수단(field-paymentType__input)은 건드리지 않는다 - 화면의 기본값 그대로 둔다.

# 화면이 리포트를 열 때마다 스스로 보내는 쓰기(일곱 번째 실측: 지난 조사의 열기 단계마다 있었다). 우리는 보내지 않는다.
# 이 이름 **하나만**, 그리고 우리가 아무것도 치지 않은 이동 단계에서 화면이 보냈을 때만 읽기 단계의 쓰기로 보지 않는다.
PAGE_AUTO_WRITES = ('MatchAvailableExpensesToReport',)
NAVIGATION_PHASES = ('open', 'menu', 'type_list', 'form_load', 'leave')

COUNT_CHANGED_STEPS = (
    '리포트를 새로 고쳐 경비 목록을 봅니다',
    '오늘 날짜의 마일리지(Personal Car Mileage) 경비 가운데 직접 만들지 않은 것이 있는지 봅니다',
    '있으면 그 경비를 열어 Delete(삭제)를 누르고 확인합니다',
    '이 결과 파일을 보내 주세요 - 그동안 화면이 보낸 요청이 mileage.read_only.calls 에 남아 있습니다',
)
CLEANUP_STEPS = (
    '제출하지 않은 그 리포트를 엽니다',
    f"코멘트가 '{MARK}' 인 마일리지 경비(오늘 날짜, {TEST_ORIGIN} → {TEST_DESTINATION}, 1 km)를 찾습니다",
    '그 줄 하나만 체크하고 목록 위의 삭제(Delete)를 누른 뒤 확인합니다',
    '리포트에 그 경비가 남아 있지 않은지 확인합니다',
)
LEFTOVER_STEPS = (
    f"리포트에 코멘트가 '{MARK}' 인 마일리지 경비가 이미 있습니다(지난 시험의 것)",
    '그 줄 하나만 체크하고 목록 위의 삭제(Delete)를 누른 뒤 확인합니다',
    'survey.bat 을 다시 돌립니다',
)

# --- 화면 ----------------------------------------------------------------------
_HELPERS = s.PANEL_FN + r"""
  const norm = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const usable = (el) => visible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true';
  const onlyText = (el, want) => norm(el.innerText) === want
    && ![...el.children].some(c => visible(c) && norm(c.innerText) === want);
  const inList = (el) => !!el.closest('[role="row"], tr, [role="grid"], table');
"""

# 경비 추가 단추: 훅이 정확히 하나 보일 때만.
ADD_BUTTON_JS = "() => {" + _HELPERS + """
  const hits = [...document.querySelectorAll('[data-nuiexp="add-expense-menu-button"]')].filter(usable);
  if (hits.length !== 1) return null;
  document.querySelectorAll('[data-auto-m-add]').forEach(e => e.removeAttribute('data-auto-m-add'));
  hits[0].setAttribute('data-auto-m-add', '1');
  return '[data-auto-m-add="1"]';
}"""

# 지금 보이는 '그 글자'의 요소를 표시한다. 누른 뒤에 새로 생긴 것만 받는다 - 목록의 기존 경비 행
# ('Personal Car Mileage' 라고 적힌 행)을 누르면 기존 경비가 열린다.
MARK_OLD_TEXT_JS = "(names) => {" + _HELPERS + """
  [...document.querySelectorAll('*')].filter(e => names.some(n => onlyText(e, n)))
    .forEach(e => e.setAttribute('data-auto-m-old', '1'));
  return true;
}"""

# 새로 나타난, 그 글자가 정확히 하나인 누를 것. 목록의 행·표 안의 것과 경비 상세 폼 안의 것은 받지 않는다.
# names 는 앞의 것부터 본다. 그 이름이 정확히 하나일 때만 고른다(여럿이면 고르지 않고 다음 이름도 보지 않는다).
# many=true(경비유형): 같은 글자가 여럿이면(최근 사용 + 전체 목록) 모두 같은 유형이라 첫 것을 고른다.
PICK_TEXT_JS = "(opt) => {" + _HELPERS + """
  const names = opt.names, many = !!opt.many;
  const clickable = (e) => e.closest('button, a, [role="button"], [role="menuitem"], [role="option"], li') || e;
  for (const name of names) {
    const found = [...document.querySelectorAll('*')].filter(e => visible(e) && onlyText(e, name));
    const fresh = found.filter(e => !e.hasAttribute('data-auto-m-old') && !inList(e)
      && !e.closest('[data-auto-m-old]'));
    const targets = [...new Set(fresh.map(clickable))].filter(t => usable(t) && !inList(t)
      && ![...document.querySelectorAll(FORM)].some(f => t.contains(f)));
    if (!targets.length) continue;
    if (targets.length !== 1 && !many) return {ambiguous: name, count: targets.length};
    document.querySelectorAll('[data-auto-m-pick]').forEach(e => e.removeAttribute('data-auto-m-pick'));
    targets[0].setAttribute('data-auto-m-pick', '1');
    return {selector: '[data-auto-m-pick="1"]', name, count: targets.length};
  }
  return null;
}"""

# 새 마일리지 폼이 떴는가: 차량·거리·출발/도착 라벨 가운데 둘 이상과 입력칸 둘 이상.
FORM_READY_JS = "() => {" + _HELPERS + """
  const text = norm(document.body.innerText).toLowerCase();
  const labels = ['vehicle id', '차량', 'distance', '거리', 'from location', '출발', 'to location', '도착'];
  const hits = labels.filter(x => text.includes(x)).length;
  const controls = [...document.querySelectorAll('input, textarea, [role="combobox"]')].filter(visible);
  return hits >= 2 && controls.length >= 2;
}"""

# 폼에 무엇이 있었는지(라벨·ID·훅만, 값은 남기지 않는다). 다음에 화면 경로를 고칠 근거.
FORM_DUMP_JS = "() => {" + _HELPERS + """
  const fields = [...document.querySelectorAll('input, textarea, select, [role="combobox"]')].filter(visible)
    .slice(0, 60).map(el => ({tag: el.tagName.toLowerCase(), type: el.getAttribute('type'), id: el.id || null,
      name: el.getAttribute('name'), hook: el.getAttribute('data-nuiexp'), label: cut(labelOf(el), 60) || null,
      required: el.required || el.getAttribute('aria-required') === 'true'}));
  const hooks = [...new Set([...document.querySelectorAll('[data-nuiexp]')].filter(visible)
    .map(el => el.getAttribute('data-nuiexp')))].slice(0, 80);
  const errors = [...document.querySelectorAll('[role="alert"], [class*="error"], [class*="invalid"]')]
    .filter(visible).map(el => cut(el.innerText, 120)).filter(Boolean).slice(0, 10);
  return {path: location.pathname.replace(/[0-9A-Za-z$]{16,}/g, '<id>'), fields, hooks, errors};
}"""

# 지우기 단추: 훅이 정확히 하나 보일 때만.
DELETE_BUTTON_JS = "() => {" + _HELPERS + """
  const hits = [...document.querySelectorAll('[data-nuiexp="delete-expense"]')].filter(usable);
  if (hits.length !== 1) return {count: hits.length};
  document.querySelectorAll('[data-auto-m-del]').forEach(e => e.removeAttribute('data-auto-m-del'));
  hits[0].setAttribute('data-auto-m-del', '1');
  return {selector: '[data-auto-m-del="1"]', count: 1};
}"""

# 리포트 목록의 경비 체크박스. 2026-12-10 아홉 번째 실측: 저장하면 화면은 리포트 목록으로 돌아오고, 지우기 단추
# (delete-expense)는 경비 상세가 아니라 목록 도구줄(entries-toolbar)에 있다 - 줄을 체크해야 쓸 수 있다.
# 열 번째 실측: 행(role=row/tr)으로는 0줄이었다. 그래서 **체크박스**로 고른다: 목록 표(report-entries-table, 보이는 것
# 하나) 안의 체크박스 가운데 모두 선택(exp-chk-all-entries · '모든 행 선택' 라벨)을 뺀 것. 체크박스의 접근 라벨이
# '경비, 자동차 마일리지, KRW 280, 날짜, 2026-12-10 선택' 꼴이다(유형 이름은 화면 말로 나온다).
_BOXES = _HELPERS + r"""
  const ALL = '[data-nuiexp="exp-chk-all-entries"]';
  const ALL_LABEL = /^(모든 행 선택|전체 선택|select all( rows)?)$/i;
  const BOX = 'input[type="checkbox"], [role="checkbox"]';
  const tables = () => [...document.querySelectorAll('[data-nuiexp="report-entries-table"]')].filter(visible);
  const labelText = (b) => norm(labelOf(b) || b.getAttribute('aria-label') || '');
  const isAll = (b) => b.matches(ALL) || !!b.closest(ALL) || ALL_LABEL.test(labelText(b));
  const boxesIn = (root) => [...root.querySelectorAll(BOX)].filter(b => !isAll(b));
  const isOn = (b) => !!b && (b.checked === true || b.getAttribute('aria-checked') === 'true');
  const allOn = () => [...document.querySelectorAll(BOX)].filter(isAll).some(isOn);
"""
# 지울 체크박스 고르기: 라벨에 그 유형 이름(새 경비의 expenseType 이름 또는 메뉴에서 고른 화면 이름) 가운데 하나,
# 'KRW 280'(통화 + 천 단위 쉼표 금액, 뒤에 숫자가 이어지지 않을 것), 그 날짜(ISO)가 모두 든 것이 **딱 하나**일 때만.
# 이미 체크된 것(모두 선택 포함)이 있으면 고르지 않는다. 고른 체크박스(숨었으면 그 겉)를 표시한다.
# 진단(값 없이): 표 수, 체크박스 수, 유형·금액·날짜가 각각 맞는 수, 모두 맞는 수, 표 밖까지 센 수.
ROW_PICK_JS = "(q) => {" + _BOXES + r"""
  const low = (x) => norm(x).toLowerCase();
  const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const amounts = (q.amounts || []).map(a => new RegExp('(^|[^\\w.,])' + esc(a) + '(?![\\d]|[.,]\\d)'));
  const types = (q.types || []).map(low).filter(Boolean);
  const isType = (b) => types.some(x => low(labelText(b)).includes(x));
  const isAmount = (b) => amounts.some(re => re.test(labelText(b)));
  const isDate = (b) => !!q.date && labelText(b).includes(q.date);
  const hits = (bs) => bs.filter(b => isType(b) && isAmount(b) && isDate(b));
  const page = boxesIn(document);
  const ts = tables();
  const out = {tables: ts.length, page_checkboxes: page.length, page_matching: hits(page).length};
  if (ts.length !== 1) return out;
  const boxes = boxesIn(ts[0]);
  const mine = hits(boxes);
  Object.assign(out, {checkboxes: boxes.length, labelled: boxes.filter(b => !!labelText(b)).length,
    type_match: boxes.filter(isType).length, amount_match: boxes.filter(isAmount).length,
    date_match: boxes.filter(isDate).length, matching: mine.length,
    checked_before: boxes.filter(isOn).length + (allOn() ? 1 : 0), how: 'checkbox_label'});
  if (mine.length !== 1 || out.checked_before) return out;
  const b = mine[0];
  const target = visible(b) ? b : (b.closest('label') || b.parentElement);
  if (!target || !ts[0].contains(target) || !visible(target)) return Object.assign(out, {target: 'not_visible'});
  document.querySelectorAll('[data-auto-m-box]').forEach(e => e.removeAttribute('data-auto-m-box'));
  document.querySelectorAll('[data-auto-m-tick]').forEach(e => e.removeAttribute('data-auto-m-tick'));
  b.setAttribute('data-auto-m-box', '1');
  target.setAttribute('data-auto-m-tick', '1');
  return Object.assign(out, {selector: '[data-auto-m-tick="1"]'});
}"""
# 체크된 것이 표시한 그 체크박스 하나뿐이고 모두 선택은 꺼져 있는가(표 밖의 체크박스까지 센다).
ROW_CHECKED_JS = "() => {" + _BOXES + r"""
  const ts = tables();
  if (ts.length !== 1) return {ok: false, tables: ts.length};
  const on = boxesIn(document).filter(isOn);
  const ours = on.length === 1 && on[0].getAttribute('data-auto-m-box') === '1' && ts[0].contains(on[0]);
  return {ok: ours && !allOn(), checked: on.length, ours, all: allOn()};
}"""

# 훅이 정확히 하나 보이고, 그것이(또는 그 안의 것이) 칠 수 있는 입력칸 하나일 때만 표시한다.
HOOK_INPUT_JS = "(opt) => {" + _HELPERS + """
  const editable = (el) => !!el && ['INPUT', 'TEXTAREA'].includes(el.tagName) && usable(el) && !el.readOnly
    && !['hidden', 'file', 'checkbox', 'radio'].includes((el.getAttribute('type') || '').toLowerCase());
  const hosts = [...document.querySelectorAll('[data-nuiexp="' + opt.hook + '"]')].filter(visible);
  if (hosts.length !== 1) return {hooks: hosts.length};
  const h = hosts[0];
  let found = [];
  if (opt.id) {
    const el = document.getElementById(opt.id);
    if (editable(el) && (h === el || h.contains(el))) found = [el];
  }
  if (!found.length) found = editable(h) ? [h] : [...h.querySelectorAll('input, textarea')].filter(editable);
  if (found.length !== 1) return {hooks: 1, inputs: found.length};
  if (found[0].closest('[data-nuiexp="attendees-dialog"]')) return {hooks: 1, inputs: 0};
  document.querySelectorAll('[data-auto-m-field]').forEach(e => e.removeAttribute('data-auto-m-field'));
  found[0].setAttribute('data-auto-m-field', '1');
  return {selector: '[data-auto-m-field="1"]', tag: found[0].tagName.toLowerCase()};
}"""

# 차량 선택칸: 앞의 훅부터, 보이는 것이 정확히 하나일 때만.
VEHICLE_BOX_JS = "(hooks) => {" + _HELPERS + """
  for (const hook of hooks) {
    const hits = [...document.querySelectorAll('[data-nuiexp="' + hook + '"]')].filter(usable);
    if (!hits.length) continue;
    if (hits.length !== 1) return {hook, count: hits.length};
    document.querySelectorAll('[data-auto-m-car]').forEach(e => e.removeAttribute('data-auto-m-car'));
    hits[0].setAttribute('data-auto-m-car', '1');
    return {selector: '[data-auto-m-car="1"]', hook, count: 1};
  }
  return null;
}"""

# 차량 선택지: 차량 팝퍼(popper-carKey) 안이나, 차량 칸이 aria 로 가리키는 목록 안의 것만. 글자가 차량 이름과
# 정확히 같은 것이 하나 - 정확히 같은 것이 없으면 '이름 + 공백' 으로 시작하는 것이 하나일 때만. 아니면 고르지 않는다.
VEHICLE_OPTION_JS = "(opt) => {" + _HELPERS + """
  const box = document.querySelector('[data-auto-m-car="1"]');
  const roots = [...document.querySelectorAll('[data-nuiexp="' + opt.popper + '"]')].filter(visible);
  const from = [box, ...(box ? [...box.querySelectorAll('input, [role="combobox"]')] : [])].filter(Boolean);
  for (const el of from) for (const k of ['aria-controls', 'aria-owns'])
    for (const id of (el.getAttribute(k) || '').split(/\\s+/).filter(Boolean)) {
      const r = document.getElementById(id);
      if (r && visible(r)) roots.push(r);
    }
  let found = [...new Set(roots.flatMap(r => [...r.querySelectorAll('[role="option"], li')]))].filter(usable);
  found = found.filter(o => !found.some(x => x !== o && o.contains(x)));
  const want = norm(opt.name).toLowerCase();
  const exact = found.filter(o => norm(o.innerText).toLowerCase() === want);
  const prefix = found.filter(o => norm(o.innerText).toLowerCase().startsWith(want + ' '));
  const hits = exact.length ? exact : prefix;
  const out = {options: found.length, exact: exact.length, prefix: prefix.length};
  if (!want || hits.length !== 1) return out;
  document.querySelectorAll('[data-auto-m-car-opt]').forEach(e => e.removeAttribute('data-auto-m-car-opt'));
  hits[0].setAttribute('data-auto-m-car-opt', '1');
  return Object.assign(out, {selector: '[data-auto-m-car-opt="1"]'});
}"""

# 고른 뒤 차량 칸이 그 차량을 보이는가(값이나 글자). 팝퍼가 아직 보이는가.
VEHICLE_SHOWN_JS = "(opt) => {" + _HELPERS + """
  const box = document.querySelector('[data-auto-m-car="1"]');
  const want = norm(opt.name).toLowerCase();
  const text = box ? norm([box.value, box.innerText, ...[...box.querySelectorAll('input')].map(x => x.value)]
    .filter(Boolean).join(' ')).toLowerCase() : '';
  const open = [...document.querySelectorAll('[data-nuiexp="' + opt.popper + '"]')].some(visible);
  return {shown: !!want && text.includes(want), popper_open: open};
}"""

# 저장 단추: 훅이 정확히 하나 보이고 누를 수 있을 때만.
SAVE_BUTTON_JS = "(hook) => {" + _HELPERS + """
  const hits = [...document.querySelectorAll('[data-nuiexp="' + hook + '"]')].filter(usable);
  if (hits.length !== 1) return {count: hits.length};
  document.querySelectorAll('[data-auto-m-save]').forEach(e => e.removeAttribute('data-auto-m-save'));
  hits[0].setAttribute('data-auto-m-save', '1');
  return {selector: '[data-auto-m-save="1"]', count: 1};
}"""

MARK_OLD_DIALOGS_JS = "() => {" + _HELPERS + """
  dialogs().forEach(d => d.setAttribute('data-auto-m-old-dialog', '1'));
  return true;
}"""

# 확인된 삭제 확인 창과 그 안의 확인 단추. 아니면 null 이고 누르지 않는다.
#   창: 지우기를 누른 뒤 새로 뜬 role=dialog/alertdialog 하나, 경비 상세 폼의 칸을 품지 않을 것,
#       글(제목·본문)에 삭제/delete 가 있을 것
#   단추: 그 창 **안의** 보이는 단추 가운데 글자가 정확히 삭제/Delete 류인 것이 하나(없으면 예/OK 류가 하나)
CONFIRM_JS = "() => {" + _HELPERS + """
  const fresh = dialogs().filter(d => !d.hasAttribute('data-auto-m-old-dialog'));
  if (fresh.length !== 1) return null;
  const d = fresh[0];
  if (isForm(d) || !/삭제|delete|remove|제거/i.test(norm(d.innerText))) return null;
  const buttons = [...d.querySelectorAll('button, [role="button"]')].filter(usable);
  const pick = (re) => buttons.filter(b => re.test(norm(b.innerText)) || re.test(norm(b.getAttribute('aria-label'))));
  let hit = pick(/^(삭제|delete|delete expense|경비 삭제|yes, delete|remove|제거)$/i);
  if (hit.length === 0) hit = pick(/^(예|yes|확인|ok)$/i);
  if (hit.length !== 1) return null;
  document.querySelectorAll('[data-auto-m-confirm]').forEach(e => e.removeAttribute('data-auto-m-confirm'));
  document.querySelectorAll('[data-auto-m-confirm-btn]').forEach(e => e.removeAttribute('data-auto-m-confirm-btn'));
  d.setAttribute('data-auto-m-confirm', '1');
  hit[0].setAttribute('data-auto-m-confirm-btn', '1');
  return {selector: '[data-auto-m-confirm="1"] [data-auto-m-confirm-btn="1"]', title: titleOf(d) || null,
          button: cut(hit[0].innerText, 30)};
}"""


class Stop(Exception):
    """확실하지 않아 멈춘다. 문구가 곧 결과다."""


def _say(text: str) -> None:
    print('    ' + text)


def _steps(title: str, steps) -> None:
    _say(title)
    for n, line in enumerate(steps, 1):
        _say(f'  {n}. {line}')


# --- 자료 -----------------------------------------------------------------------
def is_mileage(entry: dict) -> bool:
    kind = entry.get('expenseType') or {}
    return bool(MILEAGE_RE.search(f"{kind.get('code') or ''} {kind.get('name') or ''}"))


def expense_ids(survey) -> set:
    """지금 리포트의 경비 ID 전부(명세 자식 행 포함). API 읽기 질의."""
    return {e.get('expenseId') for e in survey.load_entries() if e.get('expenseId')}


def registered_vehicles() -> list[str]:
    from .mileage import vehicles_store
    return [r['vehicle'] for r in vehicles_store().rows]


def choose_vehicle(cfg: dict, options: list[dict]) -> tuple[dict | None, str | None, str, str]:
    """시험에 쓸 차량을 정해진 규칙으로 고른다: (선택지, 이름, 어떤 규칙으로, 맞춤 결과). 못 고르면 선택지 None.

    시험 경비는 만들고 바로 지우므로 묻지 않고 정한다. 설정(mileage_default_vehicle)이 있으면 그것만 본다.
    없으면 등록 차량을 파일 순서대로 보며 폼의 차량 선택지 **하나와만** 맞는 첫 차량을 쓴다.
    기록에는 이름 대신 몇 번째인지만 남긴다.
    """
    explicit = str(cfg.get('mileage_default_vehicle') or '').strip()
    if explicit:
        option, why = match_vehicle(explicit, options)
        return option, explicit, '설정(mileage_default_vehicle)', why
    try:
        names = [n for n in (str(x or '').strip() for x in registered_vehicles()) if n]
    except (ValueError, OSError) as exc:
        why = '차량 목록(mileage-vehicles.json)을 읽지 못했습니다: ' + s._clean_error(exc)
        return None, None, why, why
    if not names:
        return None, None, '등록된 차량이 없습니다', '등록된 차량이 없습니다'
    reasons = []
    for index, name in enumerate(names, 1):
        option, why = match_vehicle(name, options)
        if option is not None:
            origin = ('등록된 차량이 하나' if len(names) == 1 else
                      f'등록 차량 {len(names)}대 중 첫 번째로 선택지 하나에 맞는 것({index}번째)')
            return option, name, origin, why
        reasons.append(f'{index}번째: {why}')
    origin = f'등록된 차량 {len(names)}대'
    return None, None, origin, (f'등록된 차량 {len(names)}대 가운데 차량 선택지 하나와만 맞는 것이 없습니다('
                                + '; '.join(reasons) + ')')


def vehicle_options(fields) -> list[dict]:
    one = next((f for f in fields or [] if isinstance(f, dict) and f.get('id') in VEHICLE_FIELDS), None)
    return [o for o in ((one or {}).get('options') or []) if isinstance(o, dict)]


def match_vehicle(name: str | None, options: list[dict]) -> tuple[dict | None, str]:
    """폼의 차량 선택지 가운데 그 이름과 **유일하게** 맞는 것. 아니면 (None, 사유)."""
    if not name:
        return None, '기본 차량이 없습니다'
    want = name.strip().casefold()
    hits = [o for o in options if want and want in {str(o.get(k) or '').strip().casefold() for k in ('value', 'code')}]
    if len(hits) == 1:
        return hits[0], '선택지와 유일하게 맞음'
    return None, f'기본 차량이 차량 선택지 {len(options)}개 가운데 {len(hits)}개와 맞습니다(하나여야 합니다)'


def comment_of(fields) -> str | None:
    one = next((f for f in fields or [] if isinstance(f, dict) and f.get('id') == 'comment'), None)
    value = (one or {}).get('value')
    if isinstance(value, dict):  # 실측: {'__typename': 'StringValue', 'stringValue': ...}
        if isinstance(value.get('stringValue'), str):
            return value['stringValue']
        return next((v for k, v in value.items() if k != '__typename' and isinstance(v, str)), None)
    return value if isinstance(value, str) else None


def _form_fields(data) -> list[dict]:
    form = s._find_any(data, 'existingExpenseForm') or {}
    fields = ((form.get('mainForm') or {}).get('fields')) if isinstance(form, dict) else None
    return [f for f in (fields or []) if isinstance(f, dict)]


def _new_form_fields(bodies) -> list[dict]:
    """잡은 응답 가운데 차량 칸이 든 폼의 칸 목록(메모리에서만 쓴다)."""
    for body in bodies:
        fields = s._find_any(body, 'fields')
        if isinstance(fields, list) and vehicle_options(fields):
            return fields
    return []


def _new_form_cars(bodies):
    """잡은 응답 가운데 backendMileageConfigs(차량 설정). 메모리에서만 쓴다."""
    for body in bodies:
        found = s._find_any(body, 'backendMileageConfigs')
        if found:
            return found
    return None


def vehicle_rate_relations(configs, fields, registered=None) -> dict:
    """차량마다 Concur 요율 기록의 꼴과, 우리 long/short 요율과의 관계. 이름·금액 대신 관계만 남긴다.

    2026-12-10 실측: API 로 만든 마일리지가 계획 470원/km 인데 Concur 는 280원/km 로 계산했다.
    CarRateTypes 의 모양이 '(깊음)' 으로만 남아 있어서, 요율을 보내기 전에 맞춰 보는 해석
    (concur_graphql.car_rates) 이 실제로 읽히는지 이 꼴로 확인한다.
    """
    from decimal import Decimal
    from .mileage import RATES
    if registered is None:
        try:
            from .mileage import vehicles_store
            registered = vehicles_store().rows
        except (ValueError, OSError):
            registered = []
    options = vehicle_options(fields)
    cars = []
    for index, car in enumerate(gq.car_details(configs), 1):
        option = next((o for o in options if str(o.get('id')) == str(car.get('CarKey'))), None)
        names = {str(option.get(k) or '').strip().casefold() for k in ('value', 'code')} - {''} if option else set()
        kinds = sorted({r.get('kind') for r in registered
                        if str(r.get('vehicle') or '').strip().casefold() in names})
        rates = gq.car_rates(car)

        def relation(rate):
            hits = [kind for kind, value in RATES.items() if Decimal(value) == rate]
            return '=' + '|'.join(hits) if hits else 'other'
        cars.append({
            'index': index,
            'option_found': option is not None,
            'registered_kind': kinds or None,
            'rate_types_shape': s.shape(car.get('CarRateTypes'), dict(RATES)),
            'rates_parsed': None if rates is None else [relation(r) for r in rates],
        })
    return {'car_count': len(cars), 'cars': cars}


# --- 요청 잡기 -------------------------------------------------------------------
def _bodies(survey) -> list:
    cap = getattr(survey, '_cap', None) or {}
    out = []
    for res in cap.get('responses') or []:
        try:
            out.append(res.json())
        except Exception:
            pass
    return out


def _quiet(survey, seconds: float, calm: float = 3.0) -> None:
    """화면이 요청을 그만 보낼 때까지(calm 초 동안 새 요청 없음) 기다린다. 길어도 seconds 초."""
    cap = getattr(survey, '_cap', None) or {'captured': []}
    last = {'n': -1, 'at': time.monotonic()}

    def calm_now():
        n = len(cap['captured'])
        if n != last['n']:
            last.update(n=n, at=time.monotonic())
        return time.monotonic() - last['at'] >= calm * survey.patience
    survey._until(seconds, calm_now, step=500)


def _only_write_op(document, name) -> bool:
    """문서의 맨 바깥 작전이 그 이름의 쓰기 작전 하나뿐인가(fragment 는 괜찮다)."""
    words = s._top_level_words(document or '')
    ops = [(w, words[n + 1] if n + 1 < len(words) else None) for n, w in enumerate(words)
           if w in ('query', 'subscription') or w in s.WRITE_OPERATIONS]
    return ops == [('mut' + 'ation', name)]


def _is_page_auto_write(row: dict, documents: dict) -> bool:
    """화면이 이동하는 동안 스스로 보낸 MatchAvailableExpensesToReport 인가. 다른 쓰기는 아니다.

    잡는 요청은 화면(page)의 것뿐이다 - 우리 API 호출(`page.context.request`)은 page 의 request 이벤트에
    잡히지 않는다. 그래도 이름·단계·문서를 모두 본다.
    """
    return (row.get('kind') == 'graphql' and row.get('is_read') is False
            and row.get('call') in PAGE_AUTO_WRITES and row.get('phase') in NAVIGATION_PHASES
            and _only_write_op(documents.get(row.get('document')), row.get('call')))


def _page_auto_writes(calls: dict) -> list[str]:
    docs = calls.get('documents') or {}
    return [str(r.get('call')) for r in calls.get('calls') or [] if _is_page_auto_write(r, docs)]


def _writes_seen(calls: dict, phases=None) -> list[str]:
    """잡은 요청 가운데 읽기가 아닌 것(GraphQL 쓰기 작전·구형 라우터의 저장류)의 이름.

    화면이 이동 중에 스스로 보낸 MatchAvailableExpensesToReport 는 뺀다(`_page_auto_writes` 에 따로 남는다).
    """
    out, docs = [], calls.get('documents') or {}
    for row in calls.get('calls') or []:
        if phases and row.get('phase') not in phases:
            continue
        if _is_page_auto_write(row, docs):
            continue
        if row.get('kind') == 'graphql' and row.get('is_read') is False:
            out.append(str(row.get('call')))
        elif row.get('kind') == 'legacy' and re.search(r'save|create|delete|update|remove|insert', str(row.get('call')), re.I):
            out.append(str(row.get('call')))
    return out


def _by_phase(calls: dict) -> dict:
    out = {}
    for row in calls.get('calls') or []:
        out.setdefault(row.get('phase'), [])
        if row.get('call') not in out[row.get('phase')]:
            out[row.get('phase')].append(row.get('call'))
    return out


def _save_keys(calls: dict, phases) -> list[dict]:
    """저장 요청마다 `fields` 입력 키와 그 값의 꼴(=testOrigin 처럼 우리가 친 값과 같은지)."""
    out = []
    for row in calls.get('calls') or []:
        if row.get('phase') not in phases or row.get('kind') != 'graphql' or row.get('is_read') is not False:
            continue
        variables = row.get('variables') if isinstance(row.get('variables'), dict) else {}
        fields = s._find_key(variables, 'fields')
        out.append({'call': row.get('call'), 'document': row.get('document'),
                    'variable_names': sorted(variables), 'fields_keys': sorted(fields) if fields else None,
                    'fields': fields})
    return out


def _delete_keys(calls: dict, phases) -> list[dict]:
    """지우기 동안 화면이 보낸 쓰기의 꼴: GraphQL 쓰기 + 이름에 delete/remove 가 든 구형 라우터 호출. 값은 이미 가려져 있다."""
    out = []
    for row in calls.get('calls') or []:
        if row.get('phase') not in phases:
            continue
        if row.get('kind') == 'graphql' and row.get('is_read') is False:
            variables = row.get('variables')
            out.append({'kind': 'graphql', 'call': row.get('call'), 'document': row.get('document'),
                        'variable_names': sorted(variables) if isinstance(variables, dict) else None,
                        'variables': variables})
        elif row.get('kind') == 'legacy' and re.search(r'delete|remove', str(row.get('call')), re.I):
            out.append({'kind': 'legacy', 'call': row.get('call'), 'data': row.get('data'), 'args': row.get('args')})
    return out


def _amount_texts(amount) -> list[str]:
    """목록 체크박스 라벨에 보일 금액 글자: 통화 + 천 단위 쉼표. {'value': 280, 'currencyCode': 'KRW'} -> ['KRW 280'],
    28000 -> ['KRW 28,000'], 12.5 USD -> ['USD 12.50']. 금액을 못 읽으면 [] (아무것도 맞지 않는다)."""
    amount = amount if isinstance(amount, dict) else {}
    value, code = amount.get('value'), amount.get('currencyCode')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isinstance(code, str) or not code:
        return []
    text = f'{int(value):,}' if float(value).is_integer() else f'{value:,.2f}'
    return [f'{code} {text}']


def _type_names(entry: dict, out: dict) -> list[str]:
    """라벨에서 찾을 유형 이름: 새 경비의 expenseType 이름과 메뉴에서 고른 화면 이름(예: '자동차 마일리지')."""
    names = [((entry.get('expenseType') or {}).get('name')), out.get('type_item')]
    return list(dict.fromkeys(n.strip() for n in names if isinstance(n, str) and n.strip()))


# --- 화면 조작 -------------------------------------------------------------------
def _leave(survey) -> dict:
    """저장하지 않고 리포트로 돌아간다. 브라우저가 '나가시겠습니까'를 물으면 나간다."""
    asked = []

    def on_dialog(dialog):
        asked.append(dialog.type)
        dialog.accept()
    survey.page.on('dialog', on_dialog)
    try:
        survey.page.goto(survey.report_url, wait_until='domcontentloaded')
    finally:
        survey.page.remove_listener('dialog', on_dialog)
    return {'browser_asked_on_leave': asked}


def open_new_form(survey, out: dict) -> None:
    """경비 추가 → 새 경비 → 마일리지 유형. 하나라도 확실하지 않으면 Stop. 아무것도 치지 않는다."""
    page = survey.page
    survey.phase = 'menu'
    add = survey._until(15, lambda: survey._js(ADD_BUTTON_JS))
    if not add:
        raise Stop("경비 추가 단추(add-expense-menu-button)를 하나로 찾지 못했습니다")
    survey._js(MARK_OLD_TEXT_JS, list(NEW_EXPENSE_TEXTS))
    out['clicked'] = True
    page.click(add)
    item = survey._until(10, lambda: survey._js(PICK_TEXT_JS, {'names': list(NEW_EXPENSE_TEXTS)}))
    if not item or not item.get('selector'):
        raise Stop('경비 추가 메뉴에서 새 경비 항목을 하나로 찾지 못했습니다' + (f' ({item})' if item else ''))
    out['new_expense_item'] = item['name']
    survey._js(MARK_OLD_TEXT_JS, list(TYPE_NAMES))  # 목록의 기존 마일리지 행은 받지 않는다
    page.click(item['selector'])
    survey.phase = 'type_list'
    kind = survey._until(15, lambda: survey._js(PICK_TEXT_JS, {'names': list(TYPE_NAMES), 'many': True}))
    if not kind or not kind.get('selector'):
        raise Stop('경비유형 목록에서 마일리지 유형을 하나로 찾지 못했습니다' + (f' ({kind})' if kind else ''))
    out['type_item'] = kind['name']
    out['type_item_count'] = kind.get('count')
    survey.phase = 'form_load'  # 여기서부터 나가는 요청이 새 마일리지 폼을 여는 것이다
    page.click(kind['selector'])
    out['form_ready'] = bool(survey._until(25, lambda: survey._js(FORM_READY_JS)))
    _quiet(survey, 20)
    out['screen'] = survey._js(FORM_DUMP_JS)


def read_only(survey) -> dict:
    """새 마일리지 폼이 뜨는 동안의 요청을 잡고, 저장하지 않고 나온다. 경비 수가 그대로인지 API 로 본다."""
    out = {'saved': False}
    before = expense_ids(survey)
    out['count_before'] = len(before)
    survey.page.goto(survey.report_url, wait_until='domcontentloaded')
    survey.start_capture()
    opened = False
    try:
        try:
            open_new_form(survey, out)
            opened = True
        except Stop as why:
            out['stopped'] = str(why)
            out['screen'] = survey._js(FORM_DUMP_JS)
        except Exception as exc:  # 화면 오류여도 경비 수 대조는 한다
            out['stopped'] = type(exc).__name__ + ': ' + s._clean_error((str(exc).splitlines() or [''])[0])
            out['screen'] = survey._js(FORM_DUMP_JS)
        survey._new_form = _new_form_fields(_bodies(survey))  # 차량 선택지(메모리에만)
        survey._new_cars = _new_form_cars(_bodies(survey))     # 차량 설정(메모리에만)
        survey.phase = 'leave'
        if out.get('clicked') or survey.page.url.split('?')[0] != survey.report_url.split('?')[0]:  # 뭔가 눌렀으면
            out['leaving'] = _leave(survey)
            _quiet(survey, 8, calm=2)
    finally:
        out['calls'] = survey.stop_capture()
    out['opened'] = opened
    out['calls_by_phase'] = _by_phase(out['calls'])
    out['writes_seen'] = _writes_seen(out['calls'])
    out['page_auto_writes'] = _page_auto_writes(out['calls'])
    out['new_form_vehicle_options'] = len(vehicle_options(survey._new_form))
    try:
        out['vehicle_rates'] = vehicle_rate_relations(getattr(survey, '_new_cars', None), survey._new_form)
    except Exception as exc:  # 진단일 뿐이다 - 조사 전체를 멈추지 않는다
        out['vehicle_rates'] = {'error': type(exc).__name__ + ': ' + s._clean_error(str(exc))}
    after = expense_ids(survey)
    out['count_after'] = len(after)
    out['count_unchanged'] = after == before
    if after != before:
        out['stop'] = '읽기 단계에서 경비 수가 바뀌었습니다'
        out['manual_steps'] = list(COUNT_CHANGED_STEPS)
        _say(f'※ 읽기만 했는데 리포트의 경비가 바뀌었습니다({len(before)}건 → {len(after)}건). 시험은 하지 않습니다.')
        _steps('손으로 확인해 주세요:', COUNT_CHANGED_STEPS)
    elif out['writes_seen']:
        _say('※ 저장하지 않았는데 화면이 쓰기 요청을 보냈습니다(경비 수는 그대로): ' + ', '.join(out['writes_seen']))
    return out


def existing_entry(survey) -> dict:
    """사람이 만든 마일리지 경비 하나를 화면 문서로 다시 읽어 칸 ID·값의 형을 남긴다(값은 꼴만)."""
    tops = [e for e in survey.entries if not e.get('parentExpenseId') and is_mileage(e)]
    survey._existing_form = []
    if not tops:
        return {'skipped': '리포트에 마일리지 경비가 없습니다(손으로 하나 만들어 두면 다음 조사가 읽습니다)'}
    e = tops[0]
    survey.known['expenseId'] = e.get('expenseId')
    out = {'type': survey._type_key(e), 'mileage_entries': len(tops)}
    variables = dict(gq.lodging_variables(e.get('expenseId'), survey.vars['reportId'], survey.vars['userId'],
                                          survey.vars['contextRole']), shouldFetchExpenseForm=True)
    fields = []
    try:
        data = gq.call(survey.page.context, 'GetExistingExpenseEntry', entry_doc.DOCUMENT, variables)
        fields = _form_fields(data)
        entry = s._find_key(data, 'entry')
        out['page_document'] = {'ok': True, 'fields': [survey._field(f) for f in fields],
                                'entry': s.shape(entry, survey.known) if entry is not None else None}
    except gq.GraphQLError as exc:
        out['page_document'] = {'ok': False, 'error': s._clean_error(exc)}
    ours = survey.entry_form(e)  # 우리 질의(형 이름까지) - 화면 문서가 거절될 때의 비교용
    out['our_form'] = ([survey._field(f) for f in ours] if isinstance(ours, list) else ours)
    survey._existing_form = fields or (ours if isinstance(ours, list) else [])
    out['vehicle_field'] = next(({'id': f.get('id'), 'options': len(f.get('options') or [])}
                                 for f in survey._existing_form if f.get('id') in VEHICLE_FIELDS), None)
    return out


# --- 시험 (START) ---------------------------------------------------------------
def plan(survey, ro: dict) -> dict:
    """시험을 해도 되는가. 하나라도 아니면 ready False 와 사유. 쓰지 않는다."""
    if not ro.get('opened'):
        return {'ready': False, 'reason': '읽기 단계에서 새 마일리지 폼을 열지 못했습니다'}
    if not ro.get('count_unchanged'):
        return {'ready': False, 'reason': '읽기 단계에서 경비 수가 바뀌었습니다'}
    if ro.get('writes_seen'):
        return {'ready': False, 'reason': '읽기 단계에서 화면이 쓰기 요청을 보냈습니다: ' + ', '.join(ro['writes_seen'])}
    options = vehicle_options(getattr(survey, '_new_form', None)) or vehicle_options(getattr(survey, '_existing_form', None))
    option, name, origin, why = choose_vehicle(survey.cfg, options)
    out = {'vehicle_from': origin, 'vehicle_options': len(options), 'vehicle_match': why}
    if option is None:
        return dict(out, ready=False, reason='차량을 하나로 정하지 못했습니다: ' + why)
    mileage = [x for x in survey.entries if not x.get('parentExpenseId') and is_mileage(x)]
    leftovers, unread = [], 0
    for e in mileage[:LEFTOVER_SCAN]:
        fields = survey.entry_form(e)
        if not isinstance(fields, list):
            unread += 1
        elif comment_of(fields) == MARK:
            leftovers.append(e)
    out['leftover_cleanup'] = {'found': len(leftovers), 'deleted': False}
    ready = dict(out, ready=True, vehicle=str(option.get('value') or name), vehicle_option_id=option.get('id'))
    if not leftovers:
        return ready
    doubt = leftover_doubt(leftovers, mileage, unread)
    if doubt is None:  # 한 건이고 우리 것이 확실하다: START 뒤에 그것부터 지운다
        return dict(ready, leftover=leftovers[0], leftover_types=_type_names(leftovers[0], ro))
    out['leftover_cleanup']['not_attempted'] = doubt
    _steps('지난 시험 경비가 남아 있어 새로 만들지 않습니다:', LEFTOVER_STEPS)
    return dict(out, ready=False, reason=f'지난 시험 경비가 {len(leftovers)}건 남아 있습니다',
                manual_steps=list(LEFTOVER_STEPS))


def _same_day_amount(a: dict, b: dict) -> bool:
    return (str(a.get('transactionDate') or '')[:10] == str(b.get('transactionDate') or '')[:10]
            and _amount_texts(a.get('transactionAmount')) == _amount_texts(b.get('transactionAmount')))


def leftover_doubt(leftovers: list, mileage: list, unread: int = 0) -> str | None:
    """남은 시험 경비를 스스로 지워도 될 만큼 확실한가. 확실하면 None, 아니면 사유(값 없이).

    한 건뿐이고, 유형 코드가 PCARMILE 이고, 날짜·금액을 읽었고, 마일리지 경비를 전부 읽어 봤고, 같은 날짜·금액의
    다른 마일리지 경비가 없을 때만(목록의 체크박스 라벨은 유형·금액·날짜뿐이라 그 셋이 같으면 가를 수 없다).
    """
    if len(leftovers) != 1:
        return f'{len(leftovers)}건입니다(한 건일 때만 스스로 지웁니다)'
    e = leftovers[0]
    if (e.get('expenseType') or {}).get('code') != TEST_TYPE_CODE:
        return f'유형 코드가 {TEST_TYPE_CODE} 가 아닙니다'
    if not e.get('expenseId') or not _amount_texts(e.get('transactionAmount')) or not str(e.get('transactionDate') or '')[:10]:
        return '그 경비의 ID·날짜·금액을 읽지 못했습니다'
    if unread or len(mileage) > LEFTOVER_SCAN:
        return '코멘트를 읽어 보지 못한 마일리지 경비가 있습니다'
    if sum(_same_day_amount(e, x) for x in mileage) != 1:
        return '날짜와 금액이 같은 마일리지 경비가 또 있습니다'
    return None


def confirmation_text(p: dict, today: date) -> str:
    first = []
    if p.get('leftover'):
        e = p['leftover']
        what = ' · '.join([str(e.get('transactionDate') or '')[:10]] + _amount_texts(e.get('transactionAmount')))
        first = [f"  0. 먼저 지난 시험 경비 한 건(코멘트 '{MARK}', {what})을 리포트 목록에서 그 줄 하나만 체크해 "
                 '화면의 삭제 단추로 지웁니다',
                 '     (지워진 것을 API 로 확인하지 못하면 새로 만들지 않고 멈춥니다)']
    return '\n'.join([
        '', '[마일리지 시험] START 를 치면 아래를 화면으로 Concur 에 실제로 만들고, 확인한 뒤 바로 지웁니다.', *first,
        f"  1. 마일리지 경비 한 건 만들기: 차량 '{p['vehicle']}', {today.isoformat()}, "
        f'{TEST_ORIGIN} → {TEST_DESTINATION}, {TEST_DISTANCE} km, 탑승자 {TEST_PASSENGERS}명, 코멘트 \'{MARK}\'',
        '     (금액은 Concur 가 요율로 계산합니다. 저장할 때 화면이 보내는 요청을 기록합니다)',
        '  2. API 로 새 경비가 정확히 한 건이고 코멘트가 맞는지 확인',
        "  3. 리포트 목록에서 그 경비 줄 하나만 체크해 화면의 삭제 단추로 지우기 - 삭제 확인 창이 확인될 때만 '삭제'를 누릅니다",
        '  4. 경비 수가 처음과 같아졌는지 API 로 확인',
        '  리포트 상태: 제출 전으로 읽혔습니다.',
        '  어느 단계든 확실하지 않으면 멈추고, 손으로 지우는 순서를 알려 드립니다.'])


def _wait_ids(survey, want, seconds: float = 20):
    """경비 ID 집합이 want(함수)를 만족할 때까지 API 로 본다. 마지막에 읽은 집합."""
    seen = {'ids': None}

    def check():
        try:
            seen['ids'] = expense_ids(survey)
        except gq.GraphQLError:
            return False
        return want(seen['ids'])
    survey._until(seconds, check, step=2000)
    return seen['ids']


def _fill_hook(survey, spec, value) -> dict:
    """훅으로 찾은 입력칸 하나에 친다. 못 찾거나 값이 들어가지 않았으면 Stop(저장 전이다)."""
    hook, field_id, what = spec
    found = survey._js(HOOK_INPUT_JS, {'hook': hook, 'id': field_id}) or {}
    if not found.get('selector'):
        raise Stop(f'{what} 입력칸({hook})을 하나로 찾지 못했습니다({found}) - 저장하지 않았습니다')
    survey.page.fill(found['selector'], str(value))
    shown = (survey.page.input_value(found['selector']) or '').strip()
    kept = shown == str(value)
    if not (kept or (hook == DATE_HOOK[0] and shown)):  # 날짜는 화면이 꼴을 바꿔 보일 수 있다
        raise Stop(f'{what} 입력칸({hook})에 친 값이 들어가지 않았습니다 - 저장하지 않았습니다')
    return {'what': what, 'hook': hook, 'tag': found.get('tag'), 'value_kept': kept}


def _pick_vehicle(survey, name: str) -> dict:
    """차량 칸을 열고, 선택지 가운데 기본 차량과 **유일하게** 맞는 것만 고른다. 아니면 Stop(저장 전이다)."""
    page = survey.page
    box = survey._js(VEHICLE_BOX_JS, list(VEHICLE_HOOKS)) or {}
    if not box.get('selector'):
        raise Stop(f"차량 선택칸({'/'.join(VEHICLE_HOOKS)})을 하나로 찾지 못했습니다({box or '없음'}) - 저장하지 않았습니다")
    page.click(box['selector'])
    arg = {'name': name, 'popper': VEHICLE_POPPER}
    survey._until(10, lambda: (survey._js(VEHICLE_OPTION_JS, arg) or {}).get('options'))
    option = survey._js(VEHICLE_OPTION_JS, arg) or {}
    out = {'what': '차량', 'hook': box.get('hook'), 'options': option.get('options'), 'exact': option.get('exact'),
           'prefix': option.get('prefix')}
    if not option.get('selector'):
        page.keyboard.press('Escape')
        raise Stop(f"화면의 차량 선택지 {option.get('options')}개 가운데 기본 차량과 맞는 것이 하나가 아닙니다"
                   ' - 저장하지 않았습니다')
    page.click(option['selector'])
    survey._until(5, lambda: (survey._js(VEHICLE_SHOWN_JS, arg) or {}).get('shown'))
    state = survey._js(VEHICLE_SHOWN_JS, arg) or {}
    if state.get('popper_open'):  # 열린 목록이 다음 칸·저장 단추를 가리지 않게 닫는다
        page.keyboard.press('Escape')
    if not state.get('shown'):
        raise Stop('차량을 골랐지만 차량 칸에 그 차량이 보이지 않습니다 - 저장하지 않았습니다')
    return out


def fill_form(survey, vehicle: str, today: date) -> list:
    """새 마일리지 폼을 화면 훅으로 채운다: 차량 → 날짜 → 출발·도착 → 거리 → 탑승자 → 설명(시험 표시).

    차량을 먼저 고른다(차량에 따라 칸이 다시 그려질 수 있다). 결제수단은 건드리지 않는다.
    """
    done = [_pick_vehicle(survey, vehicle)]
    for spec, value in ((DATE_HOOK, today.isoformat()), (ORIGIN_HOOK, TEST_ORIGIN),
                        (DESTINATION_HOOK, TEST_DESTINATION), (DISTANCE_HOOK, TEST_DISTANCE),
                        (PASSENGER_HOOK, TEST_PASSENGERS), (COMMENT_HOOK, MARK)):
        done.append(_fill_hook(survey, spec, value))
    return done


def _delete_listed(survey, out: dict, q: dict, mark, phases=('open_created', 'delete')) -> None:
    """리포트 목록에서 q(유형 이름·금액 글자·날짜)에 맞는 체크박스 **하나만** 체크하고 목록의 삭제 단추로 지운다.

    시험 경비를 지울 때와 지난 시험 경비를 치울 때 같은 순서다. 하나라도 확실하지 않으면 Stop. 지워졌는지는
    부르는 쪽이 API 로 확인한다. mark(단계, 요청을 가를 phase) 로 어디까지 갔는지 알린다.
    """
    page = survey.page
    mark('지우기 준비', phases[0])
    page.goto(survey.report_url, wait_until='domcontentloaded')  # 지우기는 리포트 목록에서 한다(아홉 번째 실측)
    survey._until(20, lambda: (survey._js(ROW_PICK_JS, q) or {}).get('selector'))
    _quiet(survey, 10, calm=2)
    row = survey._js(ROW_PICK_JS, q) or {}
    out['delete_row'] = {k: v for k, v in row.items() if k != 'selector'}  # 수와 참/거짓뿐
    if not row.get('selector'):
        raise Stop('리포트 목록에서 시험 경비의 체크박스를 하나로 정하지 못했습니다'
                   f"(표 {row.get('tables')}개, 체크박스 {row.get('checkboxes')}개, 유형 {row.get('type_match')} · "
                   f"금액 {row.get('amount_match')} · 날짜 {row.get('date_match')}개가 맞고 모두 맞는 것 "
                   f"{row.get('matching')}개, 이미 체크된 것 {row.get('checked_before')}개) - 아무것도 체크하지 않았습니다")
    mark('줄 체크')
    page.click(row['selector'])
    if not survey._until(10, lambda: (survey._js(ROW_CHECKED_JS) or {}).get('ok')):
        raise Stop(f'시험 경비 줄 하나만 체크됐는지 확인하지 못했습니다({survey._js(ROW_CHECKED_JS)}) - 지우지 않았습니다')
    button = survey._until(10, lambda: (survey._js(DELETE_BUTTON_JS) or {}).get('selector'))
    if not button:
        raise Stop('줄을 체크했지만 지우기 단추(delete-expense)를 하나로 찾지 못했습니다'
                   f"({(survey._js(DELETE_BUTTON_JS) or {}).get('count')}개) - 누르지 않았습니다")
    if not (survey._js(ROW_CHECKED_JS) or {}).get('ok'):  # 누르기 직전에 한 번 더
        raise Stop('누르기 직전에 체크된 줄이 시험 경비 하나가 아니었습니다 - 지우지 않았습니다')
    survey._js(MARK_OLD_DIALOGS_JS)
    mark('지우기', phases[1])
    page.click(button)
    confirm = survey._until(10, lambda: survey._js(CONFIRM_JS))
    if not confirm:
        out['confirm_screen'] = survey._js(s.SCREEN_DUMP_JS)
        page.keyboard.press('Escape')  # 확인되지 않은 창은 닫는다. 아무것도 누르지 않는다
        raise Stop('삭제 확인 창을 확인하지 못해 확인 단추를 누르지 않았습니다')
    again = survey._js(CONFIRM_JS)  # 누르기 직전에 한 번 더
    if not again or again.get('selector') != confirm.get('selector'):
        page.keyboard.press('Escape')
        raise Stop('삭제 확인 창이 바뀌어 확인 단추를 누르지 않았습니다')
    out['confirm_dialog'] = {'title': again.get('title'), 'button': again.get('button')}
    out['pressed_delete'] = True
    page.click(again['selector'])
    _quiet(survey, 20)


def cleanup_leftover(survey, p: dict) -> dict:
    """지난 시험 경비 한 건(plan 이 확실하다고 본 것)을 목록의 체크박스 → 삭제 단추로 지운다. 값은 남기지 않는다.

    누르기 전에 API 로 다시 읽어 여전히 우리 것인지(유형 코드·코멘트·같은 날짜·금액의 다른 마일리지 없음) 본다.
    지운 뒤에는 그 한 건만 사라졌는지 API 로 확인한다. 어디서든 확실하지 않으면 지우지 않고 멈춘다.
    """
    eid = (p.get('leftover') or {}).get('expenseId')
    out = {'found': 1, 'deleted': False, 'pressed_delete': False}
    survey.known['leftoverExpenseId'] = eid
    step = '지난 시험 경비 다시 확인'

    def mark(name, phase=None):
        nonlocal step
        step = name
        if phase:
            survey.phase = phase
    survey.start_capture()
    try:
        rows = survey.load_entries()
        before = {e.get('expenseId') for e in rows if e.get('expenseId')}
        entry = next((e for e in rows if eid and e.get('expenseId') == eid), None)
        if entry is None:
            raise Stop('지난 시험 경비가 목록 API 에 보이지 않습니다 - 아무것도 지우지 않았습니다')
        mileage = [x for x in rows if not x.get('parentExpenseId') and is_mileage(x)]
        marked = 0
        for x in mileage[:LEFTOVER_SCAN]:  # 저장해 둔 답이 아니라 지금 다시 읽는다
            fields = survey.entry_form(x, False)
            if not isinstance(fields, list):
                raise Stop('마일리지 경비의 코멘트를 다시 읽지 못했습니다 - 아무것도 지우지 않았습니다')
            if comment_of(fields) == MARK:
                marked += 1
                if x.get('expenseId') != eid:
                    raise Stop('시험 표시가 붙은 경비가 달라졌습니다 - 아무것도 지우지 않았습니다')
        if marked != 1:
            raise Stop('그 경비의 코멘트가 시험 표시와 같은지 다시 확인하지 못했습니다 - 아무것도 지우지 않았습니다')
        doubt = leftover_doubt([entry], mileage)
        if doubt:
            raise Stop(f'지난 시험 경비를 스스로 지울 만큼 확실하지 않습니다: {doubt} - 아무것도 지우지 않았습니다')
        q = {'date': str(entry.get('transactionDate'))[:10], 'amounts': _amount_texts(entry.get('transactionAmount')),
             'types': _type_names(entry, {'type_item': None})}
        q['types'] += [n for n in p.get('leftover_types') or [] if n not in q['types']]
        _delete_listed(survey, out, q, mark, ('cleanup_open', 'cleanup_delete'))
        mark('지운 뒤 확인', 'cleanup_after')
        want = before - {eid}
        final = _wait_ids(survey, lambda ids: ids == want)
        out['count_before'], out['count_after'] = len(before), None if final is None else len(final)
        if final is None or eid in final:
            raise Stop('지운 뒤에도 지난 시험 경비가 목록 API 에 남아 있습니다(또는 읽지 못했습니다)')
        if final != want:
            raise Stop('지운 뒤 다른 경비의 수가 처음과 같지 않습니다')
        out['deleted'] = True
        _say('지난 시험 경비를 지웠습니다. 다른 경비는 그대로입니다.')
    except Stop as why:
        out.update(stopped=str(why), failed_at=step)
    except Exception as exc:  # 화면 오류 문구에는 값이 섞일 수 있다. 종류와 단계만 남긴다
        out.update(stopped=type(exc).__name__ + ': ' + s._clean_error((str(exc).splitlines() or [''])[0]),
                   failed_at=step)
    finally:
        out['calls'] = survey.stop_capture()
    out['calls_by_phase'] = _by_phase(out['calls'])
    out['delete_requests'] = _delete_keys(out['calls'], ('cleanup_delete', 'cleanup_after'))
    if out.get('stopped'):
        _say(f"지난 시험 경비 지우기가 '{out['failed_at']}' 단계에서 멈췄습니다: {out['stopped']}")
    return out


def create_and_delete(survey, p: dict, today: date) -> dict:
    """화면으로 시험 경비 한 건을 만들고 지운다. 그동안 화면이 보낸 요청을 남긴다."""
    page = survey.page
    out = {'saved': False, 'deleted': False, 'pressed_save': False, 'pressed_delete': False}
    survey.known.update(testOrigin=TEST_ORIGIN, testDestination=TEST_DESTINATION, testComment=MARK,
                        today=today.isoformat(), vehicleOptionId=p.get('vehicle_option_id'),
                        **{'testDistance|testPassengers': str(TEST_DISTANCE)})
    before = expense_ids(survey)
    out['count_before'] = len(before)
    page.goto(survey.report_url, wait_until='domcontentloaded')
    step = '새 마일리지 폼 열기'

    def mark(name, phase=None):
        nonlocal step
        step = name
        if phase:
            survey.phase = phase
    survey.start_capture()
    try:
        open_new_form(survey, out)
        if not out.get('form_ready'):
            raise Stop('새 마일리지 폼이 뜬 것을 확인하지 못했습니다')
        step, survey.phase = '입력', 'fill'
        out['filled'] = fill_form(survey, p['vehicle'], today)
        _quiet(survey, 10, calm=2)
        save = survey._js(SAVE_BUTTON_JS, SAVE_HOOK) or {}
        if not save.get('selector'):
            raise Stop(f"저장 단추({SAVE_HOOK})를 하나로 찾지 못했습니다({save.get('count')}개) - 누르지 않았습니다")
        step, survey.phase = '저장', 'save'
        out['pressed_save'] = True
        page.click(save['selector'])
        _quiet(survey, 20)
        out['screen_after_save'] = survey._js(FORM_DUMP_JS)
        step, survey.phase = '저장 확인', 'after_save'
        after = _wait_ids(survey, lambda ids: bool(ids - before))
        new = sorted((after or set()) - before)
        out['new_expenses'] = len(new)
        if after is None:
            raise Stop('저장 뒤 경비 목록을 API 로 읽지 못했습니다')
        if before - after:
            raise Stop('저장 뒤 원래 있던 경비가 목록에서 사라졌습니다')
        if not new:
            out['leaving'] = _leave(survey)
            if expense_ids(survey) == before:
                raise Stop('저장되지 않았습니다(새 경비가 생기지 않았습니다) - 화면의 오류 문구는 screen_after_save 에 있습니다')
            raise Stop('저장 뒤 새 경비를 확인하지 못했습니다')
        if len(new) != 1:
            raise Stop(f'새 경비가 {len(new)}건 생겼습니다(한 건이어야 합니다)')
        new_id = new[0]
        survey.known['newExpenseId'] = new_id
        fields = survey.entry_form({'expenseId': new_id})
        if not isinstance(fields, list) or comment_of(fields) != MARK:
            raise Stop('새 경비의 코멘트가 시험 표시와 같은지 API 로 확인하지 못했습니다')
        entry = next((e for e in survey.load_entries() if e.get('expenseId') == new_id), {})
        out.update(saved=True, new_is_mileage=is_mileage(entry),
                   new_entry=s.shape(entry, survey.known),
                   new_form=[survey._field(f) for f in fields])
        _say('시험 경비를 만들었습니다. 이제 지웁니다.')
        q = {'date': str(entry.get('transactionDate') or today.isoformat())[:10],
             'amounts': _amount_texts(entry.get('transactionAmount')), 'types': _type_names(entry, out)}
        _delete_listed(survey, out, q, mark)
        mark('지운 뒤 확인', 'after_delete')
        final = _wait_ids(survey, lambda ids: ids == before)
        out['count_after'] = None if final is None else len(final)
        if final is None or new_id in final:
            raise Stop('지운 뒤에도 시험 경비가 목록 API 에 남아 있습니다(또는 읽지 못했습니다)')
        if final != before:
            raise Stop('지운 뒤 경비 수가 처음과 같지 않습니다')
        out['deleted'] = True
        _say('시험 경비를 지웠습니다. 리포트의 경비 수가 처음과 같습니다.')
    except Stop as why:
        out.update(stopped=str(why), failed_at=step)
    except Exception as exc:  # 화면 오류 문구에는 값이 섞일 수 있다. 종류와 단계만 남긴다
        out.update(stopped=type(exc).__name__ + ': ' + s._clean_error((str(exc).splitlines() or [''])[0]),
                   failed_at=step)
    finally:
        out['calls'] = survey.stop_capture()
    if out.get('stopped'):
        _say(f"마일리지 시험이 '{out['failed_at']}' 단계에서 멈췄습니다: {out['stopped']}")
        try:
            out['leaving'] = out.get('leaving') or _leave(survey)
        except Exception:
            pass
    out['calls_by_phase'] = _by_phase(out['calls'])
    out['save_requests'] = _save_keys(out['calls'], ('save', 'after_save'))
    out['delete_requests'] = _delete_keys(out['calls'], ('delete', 'after_delete'))
    if not out['deleted']:  # 저장을 누르지 않았어도 새 경비가 생겼는지 본다
        try:
            left = expense_ids(survey) - before
        except gq.GraphQLError:
            left = None
        out['left_behind'] = None if left is None else len(left)
        if left or (left is None and out['pressed_save']):
            out['manual_steps'] = list(CLEANUP_STEPS)
            _steps(f"※ 시험 경비가 남아 있을 수 있습니다({today.isoformat()} · 차량 '{p['vehicle']}'). 손으로 지워 주세요:",
                   CLEANUP_STEPS)
    return out


def run(survey) -> dict:
    if not getattr(survey, 'vars', None) or getattr(survey, 'entries', None) is None:
        return {'skipped': '경비 목록을 읽지 못해 마일리지 조사를 하지 않았습니다'}
    out = {}
    try:
        out['existing_entry'] = existing_entry(survey)
    except Exception as exc:
        out['existing_entry'] = {'error': type(exc).__name__ + ': ' + s._clean_error(exc)}
    ro = out['read_only'] = read_only(survey)
    p = plan(survey, ro)
    hidden = ('vehicle', 'vehicle_option_id', 'leftover', 'leftover_types')
    out['test'] = {k: v for k, v in p.items() if k not in hidden}
    if not p.get('ready'):
        out['test']['skipped'] = p['reason']
        _say('마일리지 시험은 하지 않습니다: ' + p['reason'])
        return out
    status = out['test']['report_status'] = survey.report_state()
    if status['state'] != 'unsubmitted':
        out['test']['skipped'] = ('리포트가 제출된 것으로 읽혀 만들지 않았습니다' if status['state'] == 'submitted'
                                  else '리포트가 제출 전인지 확인하지 못해 만들지 않았습니다')
        _say(out['test']['skipped'])
        return out
    today = date.today()
    out['test']['confirmed'] = bool(console.confirm_action(confirmation_text(p, today), ACTION))
    if not out['test']['confirmed']:
        _say('마일리지 시험 경비를 만들지 않았습니다.')
        return out
    if p.get('leftover'):
        clean = out['test']['leftover_cleanup'] = cleanup_leftover(survey, p)
        if not clean['deleted']:  # 지금까지처럼 멈춘다: 새로 만들지 않는다
            out['test'].update(skipped='지난 시험 경비를 지우지 못해 새로 만들지 않았습니다',
                               manual_steps=list(LEFTOVER_STEPS))
            _steps('지난 시험 경비가 남아 있어 새로 만들지 않습니다:', LEFTOVER_STEPS)
            return out
    out['test'].update(create_and_delete(survey, p, today))
    return out
