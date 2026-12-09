"""경비 입력 표의 데이터: Worksheet 행을 열 단위로 보여 주고, 편집은 실행 취소 단위로 묶는다.

- 원본 열(상태·거래일·거래시각·금액·가맹점명)은 편집하지 않는다.
- 안내가 등록된 경비유형이면 경비유형과 그 유형의 초록(안내) 칸만 편집한다. 나머지는 잠그되
  이미 있는 값은 지우지 않고 회색으로 보인다. 유형이 비었거나 안내 미등록 유형이면 다 연다.
  잠금은 '바뀐 뒤의 유형' 으로 판단한다 - 유형과 다른 칸을 한 번에 붙여넣어도 맞게 된다.
- 한 번의 사용자 동작(셀 입력, 붙여넣기, 모두 바꾸기, 여러 행 입력)은 실행 취소 한 번이다.
- 경비유형을 '내부 직원간 식음료'로 바꾸면 빈 참석자에 기본 참석자를 같은 실행 취소 단위로 채운다
  (attendee_defaults.attendee_on_type_change 규칙 그대로).
"""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFont, QUndoCommand

from .. import settings, sheet
from ..attendee_defaults import attendee_on_type_change
from ..expense_policy import input_guide
from ..worksheet import normalize, row_status

LOCKED = ['상태', '거래일', '거래시각', '금액', '가맹점명']
WIDTHS = {'상태': 92, '거래일': 86, '거래시각': 72, '금액': 64, '가맹점명': 96, '프로젝트': 150,
          '경비유형': 200, '비즈니스목적': 170, '코멘트': 200, '참석자': 180, '추가 참석자': 180,
          '입실날짜': 104, '퇴실날짜': 104, '숙박위치': 90, 'Booking Channel': 140}
FILTERS = ['전체', '입력 있음', '영수증만', '입력 확인', '숙박비', '식음료', '안내 미등록']

GUIDE_BG, GUIDE_FG = QColor('#e3f4e6'), QColor('#173d22')
UNKNOWN_BG, UNKNOWN_FG = QColor('#fff0c2'), QColor('#604b08')
AI_BG, AI_FG = QColor('#ece6ff'), QColor('#3b2a7a')
LOCKED_BG, LOCKED_FG = QColor('#f6f7f9'), QColor('#4b5563')
CLOSED_BG, CLOSED_FG = QColor('#e7e9ee'), QColor('#9aa1ad')  # 이 유형에서는 잠긴 입력 칸
ORIGINAL_SMALL = ('거래일', '금액', '가맹점명')                  # 한 단계 작은 글자로 좁게 보이는 원본 열
HIDDEN = ('상태', '거래시각')                                    # 상태는 행 번호 ●, 시각은 거래일 칸에 합쳐 보인다


def type_fields(kind: str, cfg: dict):
    """(초록 안내 칸, 잠금을 적용하는 유형인가). 비었거나 안내 미등록 유형이면 잠그지 않는다."""
    kind = str(kind or '').strip()
    fields, known = input_guide(kind, cfg.get('expense_type_codes', {}).get(kind))
    return set(fields), bool(kind) and known
PROJECT_ROW_BG, PROJECT_PLAN_BG = QColor('#ffe4c4'), QColor('#eef4f1')


def amount_text(row: dict) -> str:
    raw = str(row.get('금액') or row.get('합계') or '').strip()
    try:
        return f'{int(float(raw.replace(",", ""))):,}'
    except ValueError:
        return raw


class ExpenseModel(QAbstractTableModel):
    def __init__(self, worksheet, cfg: dict, plan=None, ai_on: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.ws, self.cfg, self.plan, self.ai_on = worksheet, cfg, plan, ai_on
        self.columns = [*LOCKED, *(['프로젝트'] if ai_on else []), *sheet.EDITABLE]
        self.choices = settings.choices(cfg)
        self.ai_cells: set[tuple[int, str]] = set()
        self.font = QFont()
        self.reset_cache()

    # --- 계산 ---------------------------------------------------------------
    def reset_cache(self) -> None:
        self._status = [row_status(row, self.cfg) for row in self.ws.rows]
        self._guide = [self._guide_for(row) for row in self.ws.rows]

    def _guide_for(self, row: dict):
        kind = str(row.get('경비유형') or '').strip()
        fields, known = input_guide(kind, self.cfg.get('expense_type_codes', {}).get(kind))
        return set(fields), (known or not kind)

    def status(self, r: int) -> str:
        return self._status[r]

    def problem(self, r: int) -> str:
        try:
            normalize(self.ws.rows[r], self.cfg)
        except (ValueError, sheet.SheetError) as exc:
            return str(exc)
        return ''

    def guide(self, r: int):
        return self._guide[r]

    def unregistered(self) -> int:
        return sum(not known for _, known in self._guide)

    def value(self, r: int, name: str) -> str:
        row = self.ws.rows[r]
        if name == '상태':
            return self._status[r]
        if name == '프로젝트':
            return self.plan.project_for(row)[0] if self.plan else ''
        if name == '금액':
            return amount_text(row)
        text = str(row.get(name) if row.get(name) is not None else '')
        return text[:5] if name == '거래시각' else text  # 14:32:05 → 14:32

    def editable(self, name: str) -> bool:
        return name in sheet.EDITABLE or name == '프로젝트'

    def closed(self, r: int, name: str, kind: str | None = None) -> bool:
        """이 유형에서 잠긴 입력 칸인가. kind 를 주면 그 유형(바뀔 유형) 기준으로 본다."""
        if name not in sheet.EDITABLE or name == '경비유형':
            return False
        fields, enforced = type_fields(self.ws.rows[r].get('경비유형') if kind is None else kind, self.cfg)
        return enforced and name not in fields

    # --- Qt 모델 ------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.ws.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if orientation == Qt.Vertical:
            # 상태 열 대신: 고칠 것이 있는 '입력 확인' 행만 행 번호에 빨간 점
            bad = 0 <= section < len(self._status) and self._status[section] == '입력 확인'
            if role == Qt.DisplayRole:
                return f'● {section + 1}' if bad else str(section + 1)
            if role == Qt.ForegroundRole and bad:
                return QColor('#dc2626')
            if role == Qt.ToolTipRole and bad:
                return '입력 확인: ' + self.problem(section)
            return None
        if role == Qt.DisplayRole:
            return '거래일시' if self.columns[section] == '거래일' else self.columns[section]
        if role == Qt.ToolTipRole and self.columns[section] in LOCKED:
            return '원본 정보 · 수정할 수 없습니다'
        return None

    def flags(self, index):
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        name = self.columns[index.column()]
        if self.editable(name) and not self.closed(index.row(), name):
            return base | Qt.ItemIsEditable
        return base

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r, name = index.row(), self.columns[index.column()]
        if role == Qt.DisplayRole and name == '거래일':  # 11-03 19:24 (연도는 조회 기간에 있다)
            return f"{self.value(r, '거래일')[5:10]} {self.value(r, '거래시각')}".strip()
        if role in (Qt.DisplayRole, Qt.EditRole):
            return self.value(r, name)
        if role == Qt.TextAlignmentRole:
            return int((Qt.AlignRight if name == '금액' else Qt.AlignLeft) | Qt.AlignVCenter)
        if role == Qt.FontRole:
            if name in ORIGINAL_SMALL:
                small = QFont(self.font)
                small.setPointSize(max(8, self.font.pointSize() - 2))
                return small
            return self.font
        if role == Qt.ToolTipRole:
            if name == '가맹점명':
                return self.value(r, name)
            if name == '거래일':
                return self.value(r, '거래일')
            if self.closed(r, name):
                return '이 경비유형에서는 Concur에 보내지 않는 칸입니다. 경비유형을 바꾸면 열립니다.'
            if name == '경비유형' and not self._guide[r][1]:
                return '안내 미등록 유형 · 필수 항목은 Concur에서 확인하세요'
            return None
        if role in (Qt.BackgroundRole, Qt.ForegroundRole):
            bg = role == Qt.BackgroundRole
            if (r, name) in self.ai_cells and self.value(r, name):  # 실행 취소로 비면 보라색도 뺀다
                return AI_BG if bg else AI_FG
            if name in LOCKED:
                return LOCKED_BG if bg else LOCKED_FG
            if self.closed(r, name):
                return CLOSED_BG if bg else CLOSED_FG
            if name == '프로젝트' and self.plan:
                source = self.plan.project_for(self.ws.rows[r])[1]
                return (PROJECT_ROW_BG if source == 'row' else PROJECT_PLAN_BG if source in ('period', 'default') else None) if bg else None
            fields, known = self._guide[r]
            if name == '경비유형' and not known:
                return UNKNOWN_BG if bg else UNKNOWN_FG
            if name in fields:
                return GUIDE_BG if bg else GUIDE_FG
        return None

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        """표에서 직접 입력. 실행 취소 단위로 만드는 일은 editor 가 한다."""
        if role != Qt.EditRole or not index.isValid():
            return False
        name = self.columns[index.column()]
        if name == '프로젝트':
            self.set_project([index.row()], str(value or ''))
            return True
        if self.edit_hook is None:
            return False
        self.edit_hook([(index.row(), name, value)], f'{name} 입력')
        return True

    edit_hook = None  # editor 가 채운다: (changes, text) -> None
    closed_skips = 0  # 마지막 changes() 가 잠긴 칸이라 건너뛴 수

    # --- 쓰기 ---------------------------------------------------------------
    def apply(self, values: dict[tuple[int, str], str]) -> None:
        """값을 넣는다. 실행 취소 명령만 부른다."""
        rows = sorted({r for r, _ in values})
        for r in rows:
            row = dict(self.ws.rows[r])
            row.update({name: value for (rr, name), value in values.items() if rr == r})
            self.ws.rows[r] = row
            self._status[r] = row_status(row, self.cfg)
            self._guide[r] = self._guide_for(row)
            self.dataChanged.emit(self.index(r, 0), self.index(r, len(self.columns) - 1))
        self.ws.dirty = self.ws.rows != self.ws.original

    def set_project(self, rows: list[int], value: str) -> None:
        """프로젝트 칸은 Concur로 가지 않는다. 그 기간 폴더의 ai-plan.json 에 바로 저장한다."""
        from pathlib import Path
        for r in rows:
            self.plan.set_row(str(self.ws.rows[r].get('파일명', '')), value)
            column = self.columns.index('프로젝트')
            self.dataChanged.emit(self.index(r, column), self.index(r, column))
        self.plan.save(Path(self.ws.target).parent)

    def changes(self, edits, *, defaults: bool = True):
        """[(행, 열, 값)] → (이전 값, 새 값, 기본 참석자로 채운 수). 원본 열·잠긴 칸·같은 값은 뺀다.

        잠긴 칸은 이 묶음이 끝난 뒤의 경비유형으로 판단한다. 건너뛴 칸 수는 self.closed_skips.
        """
        after: dict[tuple[int, str], str] = {}
        for r, name, value in edits:
            if name in sheet.EDITABLE and 0 <= r < len(self.ws.rows):
                after[(r, name)] = str(value if value is not None else '').strip()
        self.closed_skips = 0
        for (r, name) in list(after):
            kind = after.get((r, '경비유형'), self.ws.rows[r].get('경비유형'))
            if self.closed(r, name, kind):
                del after[(r, name)]
                self.closed_skips += 1
        filled = 0
        if defaults:
            for (r, name), value in list(after.items()):
                if name != '경비유형':
                    continue
                row = self.ws.rows[r]
                before_row = {'경비유형': row.get('경비유형', ''), '참석자': row.get('참석자', '')}
                after_row = {'경비유형': value, '참석자': after.get((r, '참석자'), row.get('참석자', ''))}
                default = attendee_on_type_change(before_row, after_row, self.cfg)
                if default is not None and (r, '참석자') not in after:
                    after[(r, '참석자')] = default
                    filled += 1
        before = {key: str(self.ws.rows[key[0]].get(key[1]) or '') for key in after}
        changed = {key for key in after if after[key] != before[key]}
        return ({k: before[k] for k in changed}, {k: after[k] for k in changed}, filled)

    def replace_all_rows(self) -> None:
        self.beginResetModel()
        self.reset_cache()
        self.endResetModel()


class EditCommand(QUndoCommand):
    def __init__(self, model: ExpenseModel, before: dict, after: dict, text: str) -> None:
        super().__init__(text)
        self.model, self.before, self.after = model, before, after

    def redo(self) -> None:
        self.model.apply(self.after)

    def undo(self) -> None:
        self.model.apply(self.before)


class ExpenseFilter(QSortFilterProxyModel):
    """표시만 바꾼다. Concur 반영 범위는 항상 전체 작업지다."""

    def __init__(self, model: ExpenseModel, parent=None) -> None:
        super().__init__(parent)
        self.setSourceModel(model)
        self.setDynamicSortFilter(False)  # 편집 중인 행이 갑자기 사라지지 않게
        self.mode, self.query = '전체', ''

    def set_filter(self, mode: str | None = None, query: str | None = None) -> None:
        begin = getattr(self, 'beginFilterChange', None)  # Qt 6.9+; 이전 판은 invalidateFilter
        if begin:
            begin()
        if mode is not None:
            self.mode = mode
        if query is not None:
            self.query = query.strip().casefold()
        if begin:
            self.endFilterChange()
        else:
            self.invalidateFilter()

    def accepts(self, r: int) -> bool:
        model: ExpenseModel = self.sourceModel()
        row = model.ws.rows[r]
        if self.query and self.query not in ' '.join(model.value(r, c) for c in model.columns[1:]).casefold():
            return False
        kind = str(row.get('경비유형') or '')
        mode = self.mode
        if mode in ('입력 있음', '영수증만', '입력 확인'):
            return model.status(r) == mode
        if mode == '안내 미등록':
            return bool(kind.strip()) and not model.guide(r)[1]
        if mode == '숙박비':
            return '숙박비' in kind
        if mode == '식음료':
            return '식음료' in kind
        return True

    def filterAcceptsRow(self, source_row, source_parent) -> bool:  # noqa: N802
        return self.accepts(source_row)

    def count(self, mode: str) -> int:
        model: ExpenseModel = self.sourceModel()
        saved, self.mode = self.mode, mode
        try:
            return sum(self.accepts(r) for r in range(model.rowCount()))
        finally:
            self.mode = saved
