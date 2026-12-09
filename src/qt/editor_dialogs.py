"""경비 입력 화면의 대화상자: 숙박 날짜, 추가 참석자 선택, 자주 쓰는 참석자, 찾기·바꾸기, 여러 행 입력.

규칙은 기존 Tk 창과 같다. 숙박 날짜는 둘 다 넣거나 둘 다 비우고, 참석자 목록은 이 PC에만
저장하며 Concur 참석자를 등록·삭제하지 않는다. 찾기·바꾸기는 입력 열만 바꾼다.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QTextCharFormat
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCalendarWidget, QCheckBox, QComboBox, QDialog, QGridLayout,
    QHBoxLayout, QHeaderView, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QRadioButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import replacements, sheet
from ..attendee_favorites import FavoriteStore, split_people, validate_people, validate_person
from ..calendar_widgets import date_text
from ..date_input import parse_date
from .theme import button, label
from .widgets import DateField


def _qdate(value: date) -> QDate:
    return QDate(value.year, value.month, value.day)


def _pydate(value: QDate) -> date:
    return date(value.year(), value.month(), value.day())


class StayDialog(QDialog):
    """입실·퇴실을 한 달력에서 고른다. 적용을 누를 때만 값이 넘어간다."""

    def __init__(self, anchor: date, start: date | None, end: date | None, parent=None, focus_end: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle('입실·퇴실 날짜 선택')
        self.anchor, self.start, self.end = anchor, start, end
        self.result_dates: tuple[str, str] | None = None
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.addWidget(label(f'거래일 {date_text(anchor)} · 날짜를 누르면 입실 → 퇴실 순서로 들어갑니다.', 'sub'))
        fields = QHBoxLayout()
        self.mode = QButtonGroup(self)
        self.edits = []
        for i, title in enumerate(('입실일', '퇴실일')):
            part = QVBoxLayout()
            radio = QRadioButton(title)
            self.mode.addButton(radio, i)
            part.addWidget(radio)
            edit = QLineEdit()
            edit.setPlaceholderText('YYYY-MM-DD')
            edit.editingFinished.connect(self.manual)
            edit.installEventFilter(self)
            part.addWidget(edit)
            fields.addLayout(part)
            self.edits.append(edit)
        self.mode.button(1 if focus_end else 0).setChecked(True)
        quick = QVBoxLayout()
        quick.addStretch(1)
        row = QHBoxLayout()
        for nights in (1, 2, 3):
            row.addWidget(button(f'{nights}박', 'link', slot=lambda _=False, n=nights: self.nights(n)))
        row.addWidget(button('거래일로 이동', 'link', slot=lambda: self.calendar.setSelectedDate(_qdate(anchor))))
        quick.addLayout(row)
        fields.addLayout(quick)
        box.addLayout(fields)
        self.calendar = QCalendarWidget()
        self.calendar.setGridVisible(False)
        self.calendar.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.calendar.setMinimumSize(420, 270)
        self.calendar.setSelectedDate(_qdate(start or anchor))
        self.calendar.clicked.connect(self.choose)
        self.calendar.activated.connect(self.choose)
        box.addWidget(self.calendar)
        self.selection = label('', 'section')
        self.selection.setAlignment(Qt.AlignCenter)
        box.addWidget(self.selection)
        self.error = label('', wrap=True)
        self.error.setStyleSheet('color:#b42318;')
        box.addWidget(self.error)
        bar = QHBoxLayout()
        bar.addWidget(button('두 날짜 비우기', slot=self.clear))
        bar.addStretch(1)
        bar.addWidget(button('취소', slot=self.reject))
        bar.addWidget(button('적용', 'primary', slot=self.apply))
        box.addLayout(bar)
        self.draw()

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == event.Type.FocusIn and obj in self.edits:
            self.mode.button(self.edits.index(obj)).setChecked(True)
        return False

    def choose(self, qdate: QDate) -> None:
        value = _pydate(qdate)
        if self.mode.checkedId() == 0:
            self.start = value
            if self.end and self.end <= value:
                self.end = None
            self.mode.button(1).setChecked(True)
        else:
            self.end = value
        self.error.setText('')
        self.draw()

    def nights(self, count: int) -> None:
        if not self.manual():
            return
        self.start = self.start or self.anchor
        self.end = self.start + timedelta(days=count)
        self.draw()

    def manual(self) -> bool:
        values = []
        for title, edit in zip(('입실', '퇴실'), self.edits):
            raw = edit.text().strip()
            value = parse_date(raw, self.anchor.year)
            if raw and value is None:
                self.error.setText(f'{title}일 형식을 확인하세요. 예: 2026-09-17')
                return False
            values.append(value)
        self.start, self.end = values
        self.error.setText('')
        self.draw()
        return True

    def clear(self) -> None:
        self.start = self.end = None
        self.mode.button(0).setChecked(True)
        self.draw()

    def draw(self) -> None:
        for edit, value in zip(self.edits, (self.start, self.end)):
            edit.setText(date_text(value))
        self.calendar.setDateTextFormat(QDate(), QTextCharFormat())
        if self.start:
            fmt = QTextCharFormat()
            fmt.setBackground(QColor('#dbeafe'))
            day, last = self.start, self.end or self.start
            while day <= last:
                self.calendar.setDateTextFormat(_qdate(day), fmt)
                day += timedelta(days=1)
            edge = QTextCharFormat()
            edge.setBackground(QColor('#2563eb'))
            edge.setForeground(QColor('white'))
            for value in (self.start, self.end):
                if value:
                    self.calendar.setDateTextFormat(_qdate(value), edge)
        nights = (self.end - self.start).days if self.start and self.end else None
        self.selection.setText(f'입실 {date_text(self.start) or "미선택"} → 퇴실 {date_text(self.end) or "미선택"}'
                               + (f' · {nights}박' if nights is not None and nights > 0 else ''))

    def apply(self) -> None:
        if not self.manual():
            return
        empty = self.start is None and self.end is None
        if not empty and not (self.start and self.end and self.end > self.start):
            self.error.setText('입실·퇴실을 함께 선택하고, 퇴실일은 입실일보다 뒤로 선택해 주세요.')
            return
        self.result_dates = (date_text(self.start), date_text(self.end))
        self.accept()


class FavoritesDialog(QDialog):
    """자주 쓰는 추가 참석자. 이 PC에만 저장하고 작업지·Concur 는 바꾸지 않는다."""

    def __init__(self, store: FavoriteStore | None = None, parent=None) -> None:
        super().__init__(parent)
        self.store = store if store is not None else FavoriteStore()
        self.people = deepcopy(self.store.people)
        self.editing: int | None = None
        self.setWindowTitle('자주 쓰는 추가 참석자 관리')
        self.resize(620, 560)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.addWidget(label('표시 이름은 구분용, 검색값은 Concur에서 찾을 때 사용할 값입니다.\n'
                            '이 목록은 이 PC에만 저장됩니다. 기존 작업지와 기본 참석자는 바뀌지 않습니다.', 'sub', wrap=True))
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(['표시 이름', 'Concur 검색값'])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.select)
        box.addWidget(self.table, 1)
        form = QGridLayout()
        self.label_edit, self.value_edit = QLineEdit(), QLineEdit()
        form.addWidget(label('표시 이름'), 0, 0)
        form.addWidget(self.label_edit, 0, 1)
        form.addWidget(label('Concur 검색값'), 1, 0)
        form.addWidget(self.value_edit, 1, 1)
        box.addLayout(form)
        box.addWidget(label('검색값: 기존에 Concur 참석자 검색에 사용하던 이름 / 기업 이메일 등', 'sub'))
        actions = QHBoxLayout()
        for text, slot in (('새 항목', self.new), ('추가 / 수정', self.upsert), ('선택 삭제', self.remove)):
            actions.addWidget(button(text, slot=slot))
        actions.addStretch(1)
        box.addLayout(actions)
        self.error = label('', 'sub', wrap=True)
        box.addWidget(self.error)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(button('취소', slot=self.reject))
        bar.addWidget(button('목록 저장', 'primary', slot=self.save))
        box.addLayout(bar)
        self.render()

    def render(self) -> None:
        self.table.setRowCount(len(self.people))
        for r, person in enumerate(self.people):
            self.table.setItem(r, 0, QTableWidgetItem(person['label']))
            self.table.setItem(r, 1, QTableWidgetItem(person['value']))

    def select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            self.editing = rows[0].row()
            person = self.people[self.editing]
            self.label_edit.setText(person['label'])
            self.value_edit.setText(person['value'])

    def new(self) -> None:
        self.editing = None
        self.table.clearSelection()
        self.label_edit.clear()
        self.value_edit.clear()
        self.error.setText('새 참석자를 입력하세요.')

    def _pending(self) -> bool:
        base = self.people[self.editing] if self.editing is not None else {'label': '', 'value': ''}
        return (self.label_edit.text().strip(), self.value_edit.text().strip()) != (base['label'], base['value'])

    def upsert(self) -> bool:
        try:
            person = validate_person(self.label_edit.text(), self.value_edit.text())
            proposed = deepcopy(self.people)
            if self.editing is None:
                proposed.append(person)
            else:
                proposed[self.editing] = person
            self.people = validate_people(proposed)
        except ValueError as exc:
            self.error.setText(str(exc))
            return False
        self.render()
        self.new()
        self.error.setText('목록에 적용했습니다. 목록 저장을 눌러야 다음 실행에도 유지됩니다.')
        return True

    def remove(self) -> None:
        if self.editing is None:
            return
        if QMessageBox.question(self, '목록에서 삭제', '선택한 즐겨찾기를 삭제할까요? 기존 작업지의 참석자는 삭제되지 않습니다.') \
                != QMessageBox.Yes:
            return
        del self.people[self.editing]
        self.render()
        self.new()

    def save(self) -> bool:
        if self._pending() and not self.upsert():
            return False
        try:
            self.store.save(self.people)
        except (OSError, ValueError) as exc:
            self.error.setText(f'저장하지 못했습니다: {exc}')
            return False
        self.accept()
        return True

    def reject(self) -> None:
        if (self._pending() or self.people != self.store.people) and QMessageBox.question(
                self, '목록 편집 취소', '저장하지 않은 참석자 목록 변경을 버릴까요?') != QMessageBox.Yes:
            return
        super().reject()


def open_favorites(parent=None) -> bool:
    try:
        return FavoritesDialog(parent=parent).exec() == QDialog.Accepted
    except (OSError, ValueError) as exc:
        QMessageBox.critical(parent, '참석자 목록 확인', f'목록을 열지 못했습니다. 원본 파일은 바꾸지 않았습니다.\n{exc}')
        return False


class AttendeePicker(QDialog):
    """추가 참석자 여러 명 체크. 체크한 사람만 칸에 들어가고, 기존 값은 목록에 남겨 보여 준다."""

    def __init__(self, current: str, store: FavoriteStore | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('추가 참석자 선택 · 여러 명 체크')
        self.resize(560, 560)
        self.store = store if store is not None else FavoriteStore()
        self.original = current or ''
        self.result_value: str | None = None
        self.options: dict[str, dict] = {}
        self.checked: dict[str, bool] = {}
        selected = split_people(current)
        self.order = [value.casefold() for value in selected]
        for value in selected:
            self.add_option(value, value, True)
        self.refresh_favorites()
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 14)
        head = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText('🔍  이름 / 검색값')
        self.query.textChanged.connect(self.render)
        head.addWidget(self.query, 1)
        head.addWidget(button('목록 관리', slot=self.manage))
        box.addLayout(head)
        box.addWidget(label('체크한 사람만 추가 참석자 칸에 적용됩니다. 기존 입력도 목록에서 확인하세요.', 'sub', wrap=True))
        self.list = QListWidget()
        self.list.itemChanged.connect(self.toggled)
        box.addWidget(self.list, 1)
        self.count = label('', 'sub')
        box.addWidget(self.count)
        manual = QHBoxLayout()
        self.manual = QLineEdit()
        self.manual.setPlaceholderText('이번 경비에만 직접 추가 (여러 명: 쉼표 구분)')
        self.manual.returnPressed.connect(self.add_manual)
        manual.addWidget(self.manual, 1)
        manual.addWidget(button('직접 추가', slot=self.add_manual))
        box.addLayout(manual)
        bar = QHBoxLayout()
        bar.addWidget(button('전체 선택', slot=lambda: self.check_all(True)))
        bar.addWidget(button('전체 선택 해제', slot=lambda: self.check_all(False)))
        bar.addStretch(1)
        bar.addWidget(button('취소', slot=self.reject))
        bar.addWidget(button('적용', 'primary', slot=self.apply))
        box.addLayout(bar)
        box.addWidget(label('빈칸은 기존 Concur 값 유지 · 여기서 Concur 참석자를 등록/삭제하지 않습니다.', 'sub', wrap=True))
        self.render()
        self.query.setFocus()

    def add_option(self, value: str, text: str, selected: bool = False) -> str:
        key = value.casefold()
        if key not in self.options:
            self.options[key] = {'label': text, 'value': value, 'registered': False}
            self.checked[key] = selected
        return key

    def refresh_favorites(self) -> None:
        for item in self.options.values():
            item['registered'] = False
        for item in self.store.people:
            key = self.add_option(item['value'], item['label'])
            self.options[key].update(label=item['label'], registered=True)

    def render(self) -> None:
        q = self.query.text().strip().casefold()
        self.shown = [k for k, p in self.options.items() if q in (p['label'] + ' ' + p['value']).casefold()]
        self.list.blockSignals(True)
        self.list.clear()
        for key in self.shown:
            person = self.options[key]
            suffix = '' if person['registered'] else ' · 미등록 / 이번 경비만'
            item = QListWidgetItem(f"{person['label']}  ({person['value']}){suffix}")
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if self.checked[key] else Qt.Unchecked)
            self.list.addItem(item)
        if not self.shown:
            item = QListWidgetItem('등록된 참석자가 없습니다. 목록 관리에서 추가하세요.' if not self.options else '검색 결과가 없습니다.')
            item.setFlags(Qt.NoItemFlags)
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.update_count()

    def toggled(self, item: QListWidgetItem) -> None:
        key = item.data(Qt.UserRole)
        if key:
            self.checked[key] = item.checkState() == Qt.Checked
            self.update_count()

    def update_count(self) -> None:
        self.count.setText(f'선택 {sum(self.checked.values())}명 · 표시 {len(self.shown)} / 전체 {len(self.options)}명')

    def check_all(self, value: bool) -> None:
        for key in self.checked:
            self.checked[key] = value
        self.render()

    def add_manual(self) -> bool:
        values = split_people(self.manual.text())
        try:
            for value in values:
                validate_person('', value)
        except ValueError as exc:
            self.count.setText(str(exc))
            return False
        for value in values:
            self.checked[self.add_option(value, value, True)] = True
        self.manual.clear()
        self.render()
        return True

    def manage(self) -> None:
        if FavoritesDialog(self.store, self).exec() == QDialog.Accepted:
            self.refresh_favorites()
            self.render()

    def value(self) -> str:
        order = list(dict.fromkeys([*self.order, *self.options]))
        values = [self.options[k]['value'] for k in order if self.checked[k]]
        return self.original if values == split_people(self.original) else ', '.join(values)

    def apply(self) -> None:
        if self.manual.text().strip() and not self.add_manual():
            return
        self.result_value = self.value()
        self.accept()


def pick_attendees(current: str, parent=None) -> str | None:
    try:
        dialog = AttendeePicker(current, parent=parent)
    except (OSError, ValueError) as exc:
        QMessageBox.critical(parent, '참석자 목록 확인', f'목록을 열지 못했습니다. 직접 입력은 계속 사용할 수 있습니다.\n{exc}')
        return None
    return dialog.result_value if dialog.exec() == QDialog.Accepted else None


class FindReplaceDialog(QDialog):
    """문자열 그대로 찾는다(정규식 아님). 모두 바꾸기는 실행 취소 한 번으로 되돌린다."""

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self.editor = editor
        self.current: tuple[int, int] | None = None
        self.setWindowTitle('찾기·바꾸기')
        self.setMinimumWidth(480)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        grid = QGridLayout()
        self.find, self.replacement = QLineEdit(), QLineEdit()
        self.field, self.scope = QComboBox(), QComboBox()
        self.field.addItems(['모든 입력 열', *sheet.EDITABLE])
        self.scope.addItems(['현재 표시 행', '전체 행'])
        for r, (title, widget) in enumerate((('찾을 내용', self.find), ('바꿀 내용', self.replacement),
                                             ('열', self.field), ('범위', self.scope))):
            grid.addWidget(label(title), r, 0)
            grid.addWidget(widget, r, 1)
        box.addLayout(grid)
        self.case, self.whole = QCheckBox('대소문자 구분'), QCheckBox('셀 내용 전체 일치')
        box.addWidget(self.case)
        box.addWidget(self.whole)
        self.info = label('거래일·금액·가맹점은 교체하지 않습니다. 빈 값으로 교체할 수 있습니다.', 'sub', wrap=True)
        box.addWidget(self.info)
        bar = QHBoxLayout()
        bar.addWidget(button('다음 찾기', slot=self.next_match))
        bar.addWidget(button('바꾸기', slot=lambda: self.change(False)))
        bar.addWidget(button('모두 바꾸기', slot=lambda: self.change(True)))
        bar.addStretch(1)
        bar.addWidget(button('닫기', slot=self.close))
        box.addLayout(bar)
        self.find.returnPressed.connect(self.next_match)

    def search(self):
        editor = self.editor
        model = editor.model
        rows = editor.visible_rows() if self.scope.currentText() == '현재 표시 행' else list(range(model.rowCount()))
        data = [[model.value(r, name) if r in rows else '' for name in model.columns] for r in range(model.rowCount())]
        field = None if self.field.currentText() == '모든 입력 열' else self.field.currentText()
        pattern, cells = replacements.matches(data, model.columns, rows, self.find.text(), field,
                                              self.case.isChecked(), self.whole.isChecked())
        return data, pattern, sorted(cells)

    def next_match(self) -> None:
        try:
            data, _, cells = self.search()
        except ValueError as exc:
            self.info.setText(str(exc))
            return
        if not cells:
            self.current = None
            self.info.setText('일치하는 셀이 없습니다.')
            return
        cell = next((c for c in cells if self.current is None or c > self.current), cells[0])
        self.current = cell
        r, c = cell
        self.editor.focus_cell(r, c)
        self.info.setText(f'{len(cells)}개 셀 일치 · 원본 {r + 1}행 / {self.editor.model.columns[c]}: {data[r][c]}')

    def change(self, all_cells: bool) -> None:
        try:
            data, pattern, cells = self.search()
        except ValueError as exc:
            self.info.setText(str(exc))
            return
        if not all_cells:
            if self.current not in cells:
                self.next_match()
                return
            cells = [self.current]
        if not cells:
            self.info.setText('일치하는 셀이 없습니다.')
            return
        if all_cells and QMessageBox.question(
                self, '모두 바꾸기', f'{self.scope.currentText()}의 {len(cells)}개 셀에서\n'
                f'{self.find.text()!r} → {self.replacement.text()!r}\n바꿀까요? 실행 취소할 수 있습니다.') != QMessageBox.Yes:
            return
        result = replacements.replaced(data, pattern, cells, self.replacement.text())
        columns = self.editor.model.columns
        self.editor.set_cells([(r, columns[c], result[r][c]) for r, c in cells],
                              '모두 바꾸기' if all_cells else '바꾸기', defaults=False)
        self.info.setText(f'{len(cells)}개 셀을 바꿨습니다. Ctrl+Z로 실행 취소할 수 있습니다.')


class BulkDialog(QDialog):
    """선택한 행에 같은 값을 넣는다. 기존 값도 바뀌고, 빈 값은 미입력으로 만든다."""

    def __init__(self, editor, rows: list[int]) -> None:
        super().__init__(editor)
        self.editor, self.rows = editor, rows
        self.setWindowTitle(f'선택한 {len(rows)}개 행에 입력')
        self.setMinimumWidth(520)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        self.field = QComboBox()
        self.field.addItems(sheet.EDITABLE)
        self.field.setCurrentText('코멘트')
        box.addWidget(label('입력할 열', 'section'))
        box.addWidget(self.field)
        self.stack = QWidget()
        stack = QHBoxLayout(self.stack)
        stack.setContentsMargins(0, 0, 0, 0)
        self.text = QComboBox()
        self.text.setEditable(True)
        self.date = DateField('', separator='-')
        self.people = QLineEdit()
        self.pick = button('선택 ▾', slot=self.pick_people)
        for widget in (self.text, self.date, self.people, self.pick):
            stack.addWidget(widget)
        box.addWidget(label('값', 'section'))
        box.addWidget(self.stack)
        box.addWidget(label('기존 값도 바뀝니다. 빈 값은 해당 필드를 미입력으로 만듭니다.', 'sub'))
        bar = QHBoxLayout()
        if editor.cfg.get('attendee_default'):
            bar.addWidget(button('설정한 내 참석자 불러오기', slot=self.fill_mine))
        bar.addStretch(1)
        bar.addWidget(button('취소', slot=self.reject))
        bar.addWidget(button('선택 행에 적용', 'primary', slot=self.apply))
        box.addLayout(bar)
        self.field.currentTextChanged.connect(self.change_field)
        self.change_field()

    def change_field(self) -> None:
        name = self.field.currentText()
        people, dates = name == sheet.EXTRA_ATTENDEE_COLUMN, name in sheet.DATE_COLUMNS
        self.people.setVisible(people)
        self.pick.setVisible(people)
        self.date.setVisible(dates)
        self.text.setVisible(not people and not dates)
        self.text.clear()
        self.text.addItems(['', *self.editor.model.choices.get(name, [])])
        self.text.setEditText('')
        self.people.clear()
        self.date.set_text('')

    def pick_people(self) -> None:
        value = pick_attendees(self.people.text(), self)
        if value is not None:
            self.people.setText(value)

    def fill_mine(self) -> None:
        self.field.setCurrentText('참석자')
        self.text.setEditText(self.editor.cfg['attendee_default'])

    def value(self) -> str:
        name = self.field.currentText()
        if name == sheet.EXTRA_ATTENDEE_COLUMN:
            return self.people.text()
        if name in sheet.DATE_COLUMNS:
            self.date.normalize()
            return self.date.text()
        return self.text.currentText()

    def apply(self) -> None:
        name, value = self.field.currentText(), self.value().strip()
        # 기존 화면과 같이 여러 행 입력은 기본 참석자를 따로 채우지 않는다
        self.editor.set_cells([(r, name, value) for r in self.rows], f'여러 행 입력 · {name}', defaults=False)
        self.accept()
