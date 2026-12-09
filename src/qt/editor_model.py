"""경비 입력 표의 데이터: Worksheet 행을 열 단위로 보여 주고, 편집은 실행 취소 단위로 묶는다.

- 원본 열(상태·거래일·거래시각·금액·가맹점명)은 편집하지 않는다.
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
WIDTHS = {'상태': 92, '거래일': 96, '거래시각': 72, '금액': 86, '가맹점명': 150, '프로젝트': 150,
          '경비유형': 200, '비즈니스목적': 170, '코멘트': 200, '참석자': 180, '추가 참석자': 180,
          '입실날짜': 104, '퇴실날짜': 104, '숙박위치': 90, 'Booking Channel': 140}
FILTERS = ['전체', '입력 있음', '영수증만', '입력 확인', '숙박비', '식음료', '안내 미등록']

GUIDE_BG, GUIDE_FG = QColor('#e3f4e6'), QColor('#173d22')
UNKNOWN_BG, UNKNOWN_FG = QColor('#fff0c2'), QColor('#604b08')
AI_BG, AI_FG = QColor('#ece6ff'), QColor('#3b2a7a')
LOCKED_BG, LOCKED_FG = QColor('#f6f7f9'), QColor('#4b5563')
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

    # --- Qt 모델 ------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.ws.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role == Qt.DisplayRole:
            return self.columns[section] if orientation == Qt.Horizontal else str(section + 1)
        if role == Qt.ToolTipRole and orientation == Qt.Horizontal and self.columns[section] in LOCKED:
            return '원본 정보 · 수정할 수 없습니다'
        return None

    def flags(self, index):
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        return base | Qt.ItemIsEditable if self.editable(self.columns[index.column()]) else base

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r, name = index.row(), self.columns[index.column()]
        if role in (Qt.DisplayRole, Qt.EditRole):
            return self.value(r, name)
        if role == Qt.TextAlignmentRole:
            return int((Qt.AlignRight if name == '금액' else Qt.AlignLeft) | Qt.AlignVCenter)
        if role == Qt.FontRole:
            return self.font
        if role == Qt.ToolTipRole:
            if name == '상태' and self._status[r] == '입력 확인':
                return self.problem(r)
            if name == '경비유형' and not self._guide[r][1]:
                return '안내 미등록 유형 · 필수 항목은 Concur에서 확인하세요'
            return None
        if role in (Qt.BackgroundRole, Qt.ForegroundRole):
            bg = role == Qt.BackgroundRole
            if (r, name) in self.ai_cells and self.value(r, name):  # 실행 취소로 비면 보라색도 뺀다
                return AI_BG if bg else AI_FG
            if name in LOCKED:
                return LOCKED_BG if bg else LOCKED_FG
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
        """[(행, 열, 값)] → (이전 값, 새 값, 기본 참석자로 채운 수). 원본 열·같은 값은 뺀다."""
        after: dict[tuple[int, str], str] = {}
        for r, name, value in edits:
            if name in sheet.EDITABLE and 0 <= r < len(self.ws.rows):
                after[(r, name)] = str(value if value is not None else '').strip()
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
