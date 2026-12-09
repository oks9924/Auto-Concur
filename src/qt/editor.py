"""경비 입력: 표 + 오른쪽 편집 패널 + 차량 마일리지 탭.

기존 Tk 편집창(worksheet_editor)과 같은 데이터·규칙을 쓴다.
- 저장은 Worksheet.save (원본 변경 감지·이전 저장 백업 그대로). 편집 중에는 임시 저장만 한다.
- 거래일·금액·가맹점 등 원본 열은 편집하지 않는다.
- 필터와 선택은 표시만 바꾼다. Concur 반영은 저장된 전체 작업지 기준이다.
- 마일리지 편집과 AI 빈칸 채우기는 아직 기존 창을 쓴다.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QModelIndex, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QShortcut, QUndoStack
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QStyledItemDelegate, QTableView, QTableWidget, QTableWidgetItem, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from .. import ai_plan, projects, secret_store, settings, sheet
from ..expense_policy import input_guide
from ..worksheet import Worksheet
from .editor_dialogs import BulkDialog, FindReplaceDialog, StayDialog, open_favorites, pick_attendees
from .editor_model import FILTERS, HIDDEN, LOCKED, WIDTHS, EditCommand, ExpenseFilter, ExpenseModel, amount_text
from .theme import STATUS, button, card, chip, label, set_chip

FONT_SIZES = ('10', '11', '12', '14')


def editing(widget, focused) -> bool:
    """사람이 지금 입력하고 있는 칸인가. 포커스가 없으면(None) 어느 칸도 아니다."""
    if focused is None:
        return False
    if widget is focused:
        return True
    return isinstance(widget, QComboBox) and widget.isEditable() and widget.lineEdit() is focused


class StatusDelegate(QStyledItemDelegate):
    """상태 칸: 색 + 글자 칩."""

    def initStyleOption(self, option, index):  # noqa: N802
        super().initStyleOption(option, index)
        option.text = ''

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        text = index.data()
        bg, fg = STATUS.get(text, STATUS['대기'])
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont(option.font)
        font.setBold(True)
        font.setPointSizeF(max(8.0, font.pointSizeF() - 1.5))
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 18
        rect = QRectF(option.rect.x() + 6, option.rect.center().y() - 10, width, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(QColor(fg))
        painter.drawText(rect, Qt.AlignCenter, text)
        painter.restore()


class ChoiceDelegate(QStyledItemDelegate):
    """목록 칸. 경비유형 등은 목록 밖 값도 직접 쓸 수 있고(기존 표와 같음), 프로젝트는 목록에서만 고른다."""

    def __init__(self, values, editable: bool, parent=None) -> None:
        super().__init__(parent)
        self.values, self.editable = values, editable

    def createEditor(self, parent, option, index):  # noqa: N802
        combo = QComboBox(parent)
        combo.setEditable(self.editable)
        combo.addItems(self.values() if callable(self.values) else self.values)
        combo.activated.connect(lambda _=0, c=combo: (self.commitData.emit(c), self.closeEditor.emit(c)))
        return combo

    def setEditorData(self, editor, index):  # noqa: N802
        value = index.data(Qt.EditRole) or ''
        if editor.findText(value) < 0 and value:
            editor.addItem(value)
        editor.setCurrentText(value)
        QTimer.singleShot(0, editor.showPopup)

    def setModelData(self, editor, model, index):  # noqa: N802
        if editor.currentText() != (index.data(Qt.EditRole) or ''):
            model.setData(index, editor.currentText(), Qt.EditRole)


class ExpenseView(QTableView):
    def __init__(self, editor) -> None:
        super().__init__()
        self.editor = editor
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                             | QAbstractItemView.AnyKeyPressed)
        self.setShowGrid(True)
        self.setWordWrap(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalHeader().setDefaultAlignment(Qt.AlignCenter)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)

    # --- 원본 열 고정: 같은 모델·선택을 쓰는 두 번째 표를 왼쪽 위에 겹친다 (Qt Frozen Column 예제 방식)
    def freeze(self, count: int, delegate) -> None:
        self.frozen_count = count
        frozen = self.frozen = QTableView(self)
        frozen.setModel(self.model())
        frozen.setSelectionModel(self.selectionModel())
        frozen.setItemDelegateForColumn(0, delegate)
        frozen.setFocusPolicy(Qt.NoFocus)
        frozen.setEditTriggers(QAbstractItemView.NoEditTriggers)
        frozen.setSelectionMode(self.selectionMode())
        frozen.verticalHeader().hide()
        frozen.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        frozen.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        frozen.horizontalHeader().setHighlightSections(False)
        frozen.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        frozen.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        frozen.setVerticalScrollMode(self.verticalScrollMode())
        frozen.setWordWrap(False)
        frozen.setStyleSheet('QTableView { border: none; border-right: 2px solid #cbd5e1; }')
        self.viewport().stackUnder(frozen)
        for c in range(self.model().columnCount()):
            frozen.setColumnHidden(c, c >= count)
        frozen.verticalScrollBar().valueChanged.connect(self.verticalScrollBar().setValue)
        self.verticalScrollBar().valueChanged.connect(frozen.verticalScrollBar().setValue)
        self.horizontalHeader().sectionResized.connect(self._column_resized)
        self.verticalHeader().sectionResized.connect(lambda i, _o, size: frozen.setRowHeight(i, size))
        frozen.show()
        self.sync_frozen()

    def _column_resized(self, index, _old, size) -> None:
        if getattr(self, 'frozen', None) is not None and index < self.frozen_count:
            self.frozen.setColumnWidth(index, size)
            self.sync_frozen()

    def frozen_width(self) -> int:
        return sum(self.columnWidth(c) for c in range(getattr(self, 'frozen_count', 0)))

    def sync_frozen(self) -> None:
        frozen = getattr(self, 'frozen', None)
        if frozen is None:
            return
        for c in range(self.frozen_count):
            frozen.setColumnWidth(c, self.columnWidth(c))
        frozen.verticalHeader().setDefaultSectionSize(self.verticalHeader().defaultSectionSize())
        frozen.horizontalHeader().setFixedHeight(self.horizontalHeader().height())
        frozen.horizontalHeader().setFont(self.horizontalHeader().font())
        frozen.setGeometry(self.verticalHeader().width() + self.frameWidth(), self.frameWidth(),
                           self.frozen_width(), self.viewport().height() + self.horizontalHeader().height())

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.sync_frozen()

    def updateGeometries(self):  # noqa: N802
        super().updateGeometries()
        self.sync_frozen()

    def _uncover(self, index) -> None:
        """고정 열 밑으로 들어간 칸이 보이게 가로 위치를 당긴다."""
        if index.isValid() and index.column() >= getattr(self, 'frozen_count', 0):
            x = self.visualRect(index).x()
            if x < self.frozen_width():
                bar = self.horizontalScrollBar()
                bar.setValue(bar.value() + x - self.frozen_width())

    def moveCursor(self, action, modifiers):  # noqa: N802
        current = super().moveCursor(action, modifiers)
        self._uncover(current)
        return current

    def scrollTo(self, index, hint=QAbstractItemView.EnsureVisible):  # noqa: N802
        if index.column() >= getattr(self, 'frozen_count', 0):
            super().scrollTo(index, hint)
            self._uncover(index)
        else:  # 고정 열은 늘 보이므로 세로만 맞춘다
            super().scrollTo(self.model().index(index.row(), getattr(self, 'frozen_count', 0)), hint)

    def column_name(self, index) -> str:
        return self.editor.model.columns[index.column()]

    def edit(self, index, trigger=None, event=None):
        if trigger is None:  # QAbstractItemView.edit(index) 오버로드
            return super().edit(index)
        name = self.column_name(index) if index.isValid() else ''
        row = self.editor.proxy.mapToSource(index).row() if index.isValid() else -1
        if name in sheet.DATE_COLUMNS and trigger in (QAbstractItemView.DoubleClicked, QAbstractItemView.EditKeyPressed):
            QTimer.singleShot(0, lambda: self.editor.pick_stay_dates(row, name))
            return False
        if name == sheet.EXTRA_ATTENDEE_COLUMN and trigger == QAbstractItemView.DoubleClicked:
            QTimer.singleShot(0, lambda: self.editor.pick_extra_attendees(row))
            return False
        return super().edit(index, trigger, event)

    def keyPressEvent(self, event):  # noqa: N802
        index = self.currentIndex()
        name = self.column_name(index) if index.isValid() else ''
        key, mods = event.key(), event.modifiers()
        if event.matches(QKeySequence.Copy):
            self.editor.copy()
            return
        if event.matches(QKeySequence.Paste):
            self.editor.paste()
            return
        if event.matches(QKeySequence.Cut):
            self.editor.copy()
            self.editor.clear_selected('잘라내기')
            return
        if key in (Qt.Key_Delete, Qt.Key_Backspace) and not mods:
            self.editor.clear_selected('지우기')
            return
        if index.isValid() and self.state() != QAbstractItemView.EditingState:
            row = self.editor.proxy.mapToSource(index).row()
            enter = key in (Qt.Key_Return, Qt.Key_Enter)
            lov = key == Qt.Key_F4 or (key == Qt.Key_Down and mods & Qt.AltModifier)
            if name == sheet.EXTRA_ATTENDEE_COLUMN and (enter or lov):
                self.editor.pick_extra_attendees(row)
                return
            if name in sheet.DATE_COLUMNS and (enter or lov):
                self.editor.pick_stay_dates(row, name)
                return
            if name in sheet.DATE_COLUMNS and event.text().strip():
                self.editor.pick_stay_dates(row, name)  # 날짜는 달력으로 (직접 입력은 달력 창에서)
                return
            if enter and self.editor.model.flags(self.editor.proxy.mapToSource(index)) & Qt.ItemIsEditable:
                self.edit(index, QAbstractItemView.EditKeyPressed, event)
                return
        super().keyPressEvent(event)


class DetailPanel(QFrame):
    """선택한 한 건을 세로로 편집한다. 칸을 벗어나면 표에 바로 들어가고 실행 취소할 수 있다.

    좁게 쓰려고 항목 이름을 입력칸 위에 둔다. 이 경비유형에서 잠긴 칸은 🔒 와 함께 꺼 둔다.
    """
    GROUPS = (('입실 ~ 퇴실', ('입실날짜', '퇴실날짜')), ('숙박위치 · Booking Channel', ('숙박위치', 'Booking Channel')))
    WIDTH = 340

    def __init__(self, editor) -> None:
        super().__init__()
        self.setObjectName('detail')
        self.setMinimumWidth(300)
        self.editor, self.row = editor, None
        self.loading = False
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(3)
        self.title = label('', 'section', wrap=True)
        box.addWidget(self.title)
        head = QHBoxLayout()
        self.identity = label('', 'sub', wrap=True)
        head.addWidget(self.identity, 1)
        self.state = chip('영수증만')
        head.addWidget(self.state)
        box.addLayout(head)
        self.problem = label('', wrap=True)
        self.problem.setStyleSheet('color:#b42318;')
        box.addWidget(self.problem)
        box.addSpacing(4)

        self.labels, self.fields, self.extras = {}, {}, {}
        choices = editor.model.choices
        names = [*(['프로젝트'] if editor.model.ai_on else []), *sheet.EDITABLE]
        for name in names:
            if name == '프로젝트':
                widget = QComboBox()
                widget.activated.connect(lambda _=0, n=name: self.commit(n))
            elif name in choices:
                widget = QComboBox()
                widget.setEditable(name == '경비유형')
                widget.addItems(['', *choices[name]])
                widget.activated.connect(lambda _=0, n=name: self.commit(n))
                if widget.isEditable():
                    widget.lineEdit().editingFinished.connect(lambda n=name: self.commit(n))
            elif name == '코멘트':
                widget = QPlainTextEdit()
                widget.setFixedHeight(56)
                widget.installEventFilter(self)
            elif name in sheet.DATE_COLUMNS:
                widget = QLineEdit()
                widget.setReadOnly(True)
                widget.setPlaceholderText('달력')
            else:
                widget = QLineEdit()
                widget.editingFinished.connect(lambda n=name: self.commit(n))
            self.fields[name] = widget

        def caption(title, members):
            text = label(title)
            for member in members:
                self.labels[member] = text
            box.addWidget(text)
            return text

        for name in names:
            group = next((g for g in self.GROUPS if name in g[1]), None)
            if group and name != group[1][0]:
                continue  # 묶음의 첫 칸에서 한 줄로 그린다
            if group:
                title, members = group
                caption(title, members)
                line = QHBoxLayout()
                line.setSpacing(4)
                for i, member in enumerate(members):
                    if i and member in sheet.DATE_COLUMNS:
                        line.addWidget(label('~', 'sub'))
                    line.addWidget(self.fields[member], 1)
                if members[0] in sheet.DATE_COLUMNS:
                    pick = button('📅', slot=lambda: self.editor.pick_stay_dates(self.row))
                    pick.setToolTip('입실·퇴실 달력')
                    line.addWidget(pick)
                    self.extras[members[0]] = pick
                box.addLayout(line)
            else:
                caption(name, (name,))
                if name == sheet.EXTRA_ATTENDEE_COLUMN:
                    line = QHBoxLayout()
                    line.setSpacing(4)
                    line.addWidget(self.fields[name], 1)
                    pick = button('선택 ▾', slot=lambda: self.editor.pick_extra_attendees(self.row))
                    line.addWidget(pick)
                    self.extras[name] = pick
                    box.addLayout(line)
                else:
                    box.addWidget(self.fields[name])
            box.addSpacing(5)
        box.addStretch(1)
        self.hint = label('', 'sub', wrap=True)
        box.addWidget(self.hint)
        self.empty = label('왼쪽 표에서 경비를 선택하세요.', 'sub', wrap=True)
        box.addWidget(self.empty)
        self.load(None)

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.FocusOut and obj is self.fields.get('코멘트'):
            self.commit('코멘트')
        return False

    def widget_value(self, name: str) -> str:
        widget = self.fields[name]
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText()
        return widget.text()

    def commit(self, name: str) -> None:
        if self.loading or self.row is None:
            return
        value = self.widget_value(name)
        if name == '프로젝트':
            current = self.editor.model.value(self.row, name)
            if value != current:
                self.editor.set_project([self.row], value)
            return
        if value.strip() != self.editor.model.value(self.row, name):
            self.editor.set_cells([(self.row, name, value)], f'{name} 입력')

    def _caption(self, name: str, fields: set, closed: bool) -> None:
        group = next((g for g in self.GROUPS if name in g[1]), None)
        text = group[0] if group else name
        self.labels[name].setText(text + ('  · 안내' if name in fields else '') + ('  🔒' if closed else ''))
        self.labels[name].setStyleSheet('color:#17603b; font-weight:bold;' if name in fields else
                                        'color:#9ca3af;' if closed else 'font-weight:bold;')

    def load(self, row: int | None) -> None:
        self.row = row
        model = self.editor.model
        visible = row is not None and 0 <= row < model.rowCount()
        for widget in (*self.fields.values(), *self.labels.values(), *self.extras.values()):
            widget.setEnabled(visible)
        self.empty.setVisible(not visible)
        if not visible:
            self.row = None
            for text in (self.title, self.identity, self.problem, self.hint):
                text.setText('')
            self.state.hide()
            return
        self.loading = True
        try:
            data = model.ws.rows[row]
            self.title.setText(f"{data.get('가맹점명', '')} · {amount_text(data)}원")
            approval = data.get('승인번호', '')
            self.identity.setText(f"{str(data.get('거래일', ''))[5:10]} {model.value(row, '거래시각')}"
                                  + (f' · 승인 {approval}' if approval else '') + f' · 원본 {row + 1}행')
            self.state.show()
            set_chip(self.state, model.status(row))
            self.problem.setText(model.problem(row))
            fields, known = model.guide(row)
            kind = str(data.get('경비유형') or '').strip()
            any_closed = False
            focused = QApplication.focusWidget()
            for name, widget in self.fields.items():
                closed = model.closed(row, name)
                any_closed = any_closed or closed
                self._caption(name, fields, closed)
                widget.setEnabled(not closed)
                if name in self.extras:
                    self.extras[name].setEnabled(not closed)
                if editing(widget, focused):
                    continue  # 입력 중인 칸은 덮지 않는다
                value = model.value(row, name)
                if isinstance(widget, QComboBox):
                    if name == '프로젝트':
                        widget.clear()
                        widget.addItems(['', ai_plan.NONE, *[p['name'] for p in projects.load()]])
                    if value and widget.findText(value) < 0:
                        widget.addItem(value)
                    widget.setCurrentText(value)
                elif isinstance(widget, QPlainTextEdit):
                    if widget.toPlainText() != value:
                        widget.setPlainText(value)
                else:
                    widget.setText(value)
            self.hint.setText(
                ('🔒 이 경비유형에서는 Concur에 보내지 않는 칸입니다. 경비유형을 바꾸면 열립니다.\n' if any_closed else
                 '안내 미등록 유형 · 필수 항목은 Concur에서 확인하세요.\n' if kind and not known else
                 '경비유형을 고르면 입력할 칸이 정해집니다.\n' if not kind else '')
                + 'ⓘ 빈칸은 Concur 값을 유지합니다. 칸을 벗어나면 표에 들어가고 Ctrl+Z로 되돌립니다.')
        finally:
            self.loading = False


class MileageTab(QWidget):
    """차량 마일리지 표(mileage_ui.MileagePanel). 카드 경비와 별도 파일이고 저장도 따로 한다."""

    def __init__(self, editor) -> None:
        super().__init__()
        self.panel = None
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 10, 24, 12)
        try:
            from .mileage_ui import MileagePanel
            self.panel = MileagePanel(editor.folder, self)
        except (OSError, ValueError) as exc:
            box.addWidget(label(f'마일리지 데이터를 읽지 못했습니다: {exc}\n원본 파일은 바꾸지 않았습니다.', wrap=True))
            box.addStretch(1)
            return
        self.panel.changed.connect(editor.mileage_changed)
        box.addWidget(self.panel)

    @property
    def rows(self) -> list[dict]:
        return self.panel.book.rows if self.panel else []

    def add(self) -> None:
        if self.panel:
            self.panel.add()

    def confirm_close(self) -> bool:
        return self.panel.confirm_close() if self.panel else True

class ExpenseEditor(QDialog):
    """outcome: None(닫기) · 'run'(저장 후 Concur 반영)."""

    def __init__(self, source: Path, cfg: dict, parent=None) -> None:
        super().__init__(parent)
        self.ws = Worksheet(source)
        self.cfg = dict(cfg)
        self.folder = Path(self.ws.target).parent
        self.outcome: str | None = None
        self.ai_on = bool(secret_store.load())
        self.plan = ai_plan.Plan.load(self.folder) if self.ai_on else None
        self.setWindowTitle('경비 입력 · Auto-Concur')
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1360, screen.width() - 40), min(780, screen.height() - 60))
        self.undo = QUndoStack(self)
        self.undo.indexChanged.connect(self.modified)
        self.model = ExpenseModel(self.ws, self.cfg, self.plan, self.ai_on, self)
        self.model.edit_hook = self.set_cells
        self.proxy = ExpenseFilter(self.model, self)
        self.autosave_timer = QTimer(self, singleShot=True, interval=800)
        self.autosave_timer.timeout.connect(self.autosave)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header())
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._cards(), '')
        self.mileage = MileageTab(self)
        self.tabs.addTab(self.mileage, '')
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(16, 0, 0, 0)
        hl.addWidget(self.tabs)
        root.addWidget(holder, 1)
        root.addWidget(self._footer())
        self._shortcuts()

        warning, recovered = '', False
        try:
            recovered = self.ws.recover_draft()
        except Exception as exc:
            warning = str(exc)
        self.model.replace_all_rows()
        self.apply_widths()
        self.set_font_size('11')
        self.update_counts()
        self.mileage_changed()
        self.status(warning or ('임시 저장 내용을 복원했습니다. 확인 후 저장하세요.' if recovered
                                else '거래일·금액·가맹점은 원본 보호를 위해 수정할 수 없습니다.'))
        if self.model.rowCount():
            self.view.setCurrentIndex(self.proxy.index(0, self.model.columns.index('경비유형')))

    # --- 구성 ----------------------------------------------------------------
    def _header(self) -> QWidget:
        head = QWidget()
        box = QVBoxLayout(head)
        box.setContentsMargins(24, 16, 24, 6)
        top = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label('경비 입력', 'h1'))
        self.subtitle = label('', 'sub')
        titles.addWidget(self.subtitle)
        top.addLayout(titles, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText('🔍  가맹점·코멘트 검색  (Ctrl+F)')
        self.search.setFixedWidth(260)
        self.search.textChanged.connect(lambda text: self.set_filter(query=text))
        top.addWidget(self.search)
        self.size_box = QComboBox()
        self.size_box.addItems(FONT_SIZES)
        self.size_box.setCurrentText('11')
        self.size_box.setToolTip('글자 크기 (pt)')
        self.size_box.currentTextChanged.connect(self.set_font_size)
        top.addWidget(self.size_box)
        top.addWidget(label('pt', 'sub'))
        box.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(2)

        def tool(text, slot=None, menu=None, tip=''):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            if slot:
                b.clicked.connect(slot)
            if menu:
                b.setMenu(menu)
                b.setPopupMode(QToolButton.InstantPopup)
            bar.addWidget(b)
            return b
        tool('✎  여러 행 입력', self.bulk, tip='선택한 행에 같은 값 넣기')
        tool('📅  숙박 날짜', lambda: self.pick_stay_dates(), tip='입실·퇴실 달력')
        people = QMenu(self)
        people.addAction('추가 참석자 선택  (F4)', lambda: self.pick_extra_attendees())
        people.addAction('자주 쓰는 참석자 관리', lambda: open_favorites(self))
        tool('👥  참석자', menu=people)
        tool('⇄  찾기·바꾸기', self.find_replace, tip='Ctrl+H')
        tool('🚗  마일리지 추가', self.add_mileage, tip='차량 마일리지 탭에 새 행 추가')
        self.undo_button = tool('↶  실행 취소', self.undo.undo, tip='Ctrl+Z')
        self.redo_button = tool('↷  다시 실행', self.undo.redo, tip='Ctrl+Y')
        self.undo.canUndoChanged.connect(self.undo_button.setEnabled)
        self.undo.canRedoChanged.connect(self.redo_button.setEnabled)
        self.undo_button.setEnabled(False)
        self.redo_button.setEnabled(False)
        if self.ai_on:
            tool('✨  AI로 빈칸 채우기', self.ai_fill, tip='빈 경비유형·목적·코멘트를 AI가 제안합니다')
        more = QMenu(self)
        for text, slot in (('복사  (Ctrl+C)', self.copy), ('붙여넣기  (Ctrl+V)', self.paste), (None, None),
                           ('유형 입력 안내', self.show_input_guide), ('도움말', self.show_help), (None, None),
                           ('다시 불러오기', self.reload), ('이전 저장 복원', self.restore),
                           ('가져오기', self.import_file), ('엑셀로 내보내기', self.export_file)):
            if text is None:
                more.addSeparator()
            else:
                more.addAction(text, slot)
        tool('⋯  더 보기', menu=more)
        bar.addStretch(1)
        self.segment = {}
        seg = QFrame()
        seg.setObjectName('segment')
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        for mode in FILTERS:
            b = QPushButton(mode)
            b.setCheckable(True)
            b.setChecked(mode == '전체')
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, m=mode: self.set_filter(mode=m))
            sl.addWidget(b)
            self.segment[mode] = b
        bar.addWidget(seg)
        box.addLayout(bar)
        return head

    def _cards(self) -> QWidget:
        split = QSplitter()
        split.setHandleWidth(1)
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(8, 10, 12, 8)
        self.view = ExpenseView(self)
        self.view.setModel(self.proxy)
        status = StatusDelegate(self.view)
        self.view.setItemDelegateForColumn(0, status)
        for name, values in self.model.choices.items():
            self.view.setItemDelegateForColumn(self.model.columns.index(name),
                                               ChoiceDelegate(['', *values], True, self.view))
        if self.ai_on:
            self.view.setItemDelegateForColumn(
                self.model.columns.index('프로젝트'),
                ChoiceDelegate(lambda: ['', ai_plan.NONE, *[p['name'] for p in projects.load()]], False, self.view))
        self.view.selectionModel().currentRowChanged.connect(self.row_selected)
        self.view.freeze(len(LOCKED), status)
        for name in HIDDEN:  # 상태는 행 번호 ●로, 거래시각은 거래일 칸(11-03 19:24)에 합쳐 보인다
            column = self.model.columns.index(name)
            self.view.setColumnHidden(column, True)
            self.view.frozen.setColumnHidden(column, True)
        wl.addWidget(self.view, 1)
        self.count_label = label('', 'sub')
        wl.addWidget(self.count_label)
        split.addWidget(wrap)
        self.panel = DetailPanel(self)
        split.addWidget(self.panel)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([1000, DetailPanel.WIDTH])
        self.model.dataChanged.connect(self.data_changed)
        return split

    def _footer(self) -> QFrame:
        foot = card('footer')
        box = QHBoxLayout(foot)
        box.setContentsMargins(24, 10, 24, 10)
        texts = QVBoxLayout()
        self.status_label = label('', 'sub', wrap=True)
        texts.addWidget(self.status_label)
        self.legend = label('', 'sub')
        texts.addWidget(self.legend)
        box.addLayout(texts, 1)
        box.addWidget(button('닫기', slot=self.close_editor))
        box.addWidget(button('작업지 저장', slot=self.save))
        box.addWidget(button('저장 후 반영 대상 확인  →', 'primary', slot=self.run))
        return foot

    def _shortcuts(self) -> None:
        for keys, slot in ((QKeySequence.Undo, self.undo.undo), (QKeySequence.Redo, self.undo.redo),
                           ('Ctrl+Y', self.undo.redo), (QKeySequence.Save, self.save),
                           ('Ctrl+H', self.find_replace), (QKeySequence.Find, self.search.setFocus),
                           ('Ctrl+E', self.focus_panel)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.activated.connect(slot)

    # --- 표시 ----------------------------------------------------------------
    def apply_widths(self) -> None:
        for i, name in enumerate(self.model.columns):
            self.view.setColumnWidth(i, WIDTHS.get(name, 125))
        self.view.sync_frozen()

    def set_font_size(self, size: str) -> None:
        points = int(size)
        font = QFont(self.font())
        font.setPointSize(points)
        self.model.font = font
        self.view.verticalHeader().setDefaultSectionSize(max(30, points * 3))
        header_font = QFont(font)
        header_font.setBold(True)
        self.view.horizontalHeader().setFont(header_font)
        self.view.sync_frozen()
        if self.model.rowCount():
            self.model.dataChanged.emit(self.model.index(0, 0),
                                        self.model.index(self.model.rowCount() - 1, len(self.model.columns) - 1))

    def status(self, text: str) -> None:
        self.status_label.setText(text)

    def update_counts(self) -> None:
        shown, total = self.proxy.rowCount(), self.model.rowCount()
        self.count_label.setText(f'표시 {shown} / 전체 {total}건 · 필터는 표시만 바꿉니다. Concur 반영은 저장된 전체 작업지 기준입니다.')
        for mode, b in self.segment.items():
            n = self.proxy.count(mode)
            b.setText(f'{mode} {n}')
            b.setVisible(mode in ('전체', '입력 있음', '영수증만') or n > 0 or self.proxy.mode == mode)
        self.tabs.setTabText(0, f'카드 경비  {total}')
        self.subtitle.setText(f'{self.folder.name} · 카드 전표 {total}건 · 거래일·금액·가맹점은 원본 보호로 수정할 수 없습니다')
        unregistered = self.model.unregistered()
        self.legend.setText('초록: 입력 안내 (필수 확정 아님) · 회색: 이 유형에서 잠긴 칸 · ●: 입력 확인'
                            + (f' · 노랑: 안내 미등록 {unregistered}건' if unregistered else '')
                            + (' · 보라: AI 제안' if self.model.ai_cells else '') + ' · 입력 상태 ≠ Concur 반영 결과')

    def set_filter(self, mode: str | None = None, query: str | None = None) -> None:
        self.commit_panel()
        if mode is not None:
            for name, b in self.segment.items():
                b.setChecked(name == mode)
        self.proxy.set_filter(mode, query)
        self.update_counts()

    def row_selected(self, current: QModelIndex, _previous=None) -> None:
        self.panel.load(self.proxy.mapToSource(current).row() if current.isValid() else None)

    def data_changed(self, top_left, bottom_right, roles=()) -> None:
        if self.panel.row is not None and top_left.row() <= self.panel.row <= bottom_right.row():
            self.panel.load(self.panel.row)

    def focus_panel(self) -> None:
        field = self.panel.fields.get('경비유형')
        if field is not None and self.panel.row is not None:
            field.setFocus()

    def commit_panel(self) -> None:
        focused = QApplication.focusWidget()
        for name, widget in self.panel.fields.items():
            if editing(widget, focused):
                self.panel.commit(name)

    # --- 편집 ----------------------------------------------------------------
    def set_cells(self, edits, text: str = '입력', defaults: bool = True) -> int:
        """한 번의 동작 = 실행 취소 한 번. 바뀐 칸 수를 돌려준다."""
        before, after, filled = self.model.changes(edits, defaults=defaults)
        skipped = self.model.closed_skips
        if not after:
            if skipped:
                self.status(f'잠긴 칸 {skipped}개는 바꾸지 않았습니다. 이 경비유형에서는 Concur에 보내지 않는 칸입니다.')
            return 0
        self.model.ai_cells -= set(after)
        self.undo.push(EditCommand(self.model, before, after, text))
        if filled:
            self.status(f'내부 직원간 식음료 {filled}건의 빈 참석자에 기본 참석자를 채웠습니다. Ctrl+Z로 함께 되돌릴 수 있습니다.')
        elif skipped:
            self.status(f'{len(after)}칸을 바꿨습니다. 잠긴 칸 {skipped}개는 건너뛰었습니다(이 경비유형에서는 보내지 않는 칸).')
        return len(after)

    def set_project(self, rows, value) -> None:
        try:
            self.model.set_project(rows, value)
        except OSError as exc:
            QMessageBox.critical(self, '프로젝트 저장', str(exc))

    def modified(self, *_):
        self.update_counts()
        self.autosave_timer.start()
        self.status('편집 중 · 잠시 후 임시 저장합니다. 저장된 입력만 Concur에 반영됩니다.')

    def autosave(self) -> None:
        if not self.ws.dirty:
            return
        try:
            self.ws.save_draft()
            self.status('임시 저장했습니다. 입력 확인 후 저장하거나 Concur 반영을 누르세요.')
        except OSError as exc:
            self.status(f'임시 저장 실패: {exc}')

    def visible_rows(self) -> list[int]:
        return [self.proxy.mapToSource(self.proxy.index(i, 0)).row() for i in range(self.proxy.rowCount())]

    def selected_cells(self) -> list[tuple[int, int]]:
        """(원본 행, 열) 목록. 선택이 없으면 현재 칸."""
        indexes = self.view.selectionModel().selectedIndexes() or (
            [self.view.currentIndex()] if self.view.currentIndex().isValid() else [])
        return sorted({(self.proxy.mapToSource(i).row(), i.column()) for i in indexes})

    def selected_rows(self) -> list[int]:
        return sorted({r for r, _ in self.selected_cells()})

    def focus_cell(self, row: int, column: int) -> None:
        index = self.proxy.mapFromSource(self.model.index(row, column))
        if index.isValid():
            self.view.setCurrentIndex(index)
            self.view.scrollTo(index)

    def copy(self) -> None:
        indexes = self.view.selectionModel().selectedIndexes()
        if not indexes:
            return
        rows = sorted({i.row() for i in indexes})
        cols = sorted({i.column() for i in indexes})
        chosen = {(i.row(), i.column()) for i in indexes}
        lines = ['\t'.join(str(self.proxy.index(r, c).data() or '') if (r, c) in chosen else '' for c in cols)
                 for r in rows]
        QApplication.clipboard().setText('\n'.join(lines))

    def paste(self) -> None:
        text = QApplication.clipboard().text()
        if not text:
            return
        grid = [line.split('\t') for line in text.replace('\r\n', '\n').rstrip('\n').split('\n')]
        indexes = self.view.selectionModel().selectedIndexes()
        edits = []
        if len(grid) == 1 and len(grid[0]) == 1 and len(indexes) > 1:
            # 한 값을 여러 칸에: 선택한 모든 입력 칸에 넣는다
            edits = [(self.proxy.mapToSource(i).row(), self.model.columns[i.column()], grid[0][0]) for i in indexes]
        else:
            start = min(indexes, key=lambda i: (i.row(), i.column())) if indexes else self.view.currentIndex()
            if not start.isValid():
                return
            for dr, values in enumerate(grid):
                r = start.row() + dr
                if r >= self.proxy.rowCount():
                    break  # 표를 늘리지 않는다
                for dc, value in enumerate(values):
                    c = start.column() + dc
                    if c >= len(self.model.columns):
                        break
                    edits.append((self.proxy.mapToSource(self.proxy.index(r, c)).row(), self.model.columns[c], value))
        locked = sum(name not in sheet.EDITABLE for _, name, _ in edits)
        changed = self.set_cells(edits, '붙여넣기')
        if locked:
            self.status(f'{changed}칸을 붙여넣었습니다. 원본·잠금 열 {locked}칸은 건너뛰었습니다.')

    def clear_selected(self, text: str) -> None:
        self.set_cells([(r, self.model.columns[c], '') for r, c in self.selected_cells()], text, defaults=False)

    def current_row(self, message: str) -> int | None:
        index = self.view.currentIndex()
        if not index.isValid():
            QMessageBox.information(self, '행 선택', message)
            return None
        return self.proxy.mapToSource(index).row()

    def pick_stay_dates(self, row: int | None = None, column: str | None = None) -> None:
        self.commit_panel()
        if row is None:
            row = self.current_row('날짜를 입력할 경비 행을 먼저 선택해 주세요.')
            if row is None:
                return
        if self.model.closed(row, '입실날짜'):
            self.status('이 경비유형에서는 숙박 날짜를 보내지 않습니다. 숙박비로 바꾸면 입력할 수 있습니다.')
            return
        data = self.ws.rows[row]
        anchor = sheet._as_date(data.get('거래일'))
        if anchor is None:
            QMessageBox.critical(self, '거래일 확인', '원본 거래일을 읽지 못했습니다.')
            return
        dialog = StayDialog(anchor, sheet._as_date(data.get('입실날짜'), anchor.year),
                            sheet._as_date(data.get('퇴실날짜'), anchor.year), self, focus_end=column == '퇴실날짜')
        if dialog.exec() == QDialog.Accepted and dialog.result_dates is not None:
            start, end = dialog.result_dates
            self.set_cells([(row, '입실날짜', start), (row, '퇴실날짜', end)], '숙박 날짜')

    def pick_extra_attendees(self, row: int | None = None) -> None:
        self.commit_panel()
        if row is None:
            row = self.current_row('추가 참석자를 입력할 경비 한 행을 선택하세요.')
            if row is None:
                return
        name = sheet.EXTRA_ATTENDEE_COLUMN
        if self.model.closed(row, name):
            self.status('이 경비유형에서는 참석자를 보내지 않습니다. 식음료 유형에서 입력할 수 있습니다.')
            return
        original = self.model.value(row, name)
        value = pick_attendees(original, self)
        if value is None:
            return
        if self.model.value(row, name) != original:
            QMessageBox.critical(self, '입력 변경', '참석자 값이 변경되었습니다. 닫고 다시 열어 주세요.')
            return
        self.set_cells([(row, name, value)], '추가 참석자')

    def bulk(self) -> None:
        self.commit_panel()
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, '행 선택', '먼저 입력할 행이나 셀 범위를 선택해 주세요.')
            return
        BulkDialog(self, rows).exec()

    def find_replace(self) -> None:
        self.commit_panel()
        dialog = getattr(self, '_find', None)
        if dialog is None:
            dialog = self._find = FindReplaceDialog(self)
        dialog.show()
        dialog.raise_()
        dialog.find.setFocus()

    # --- 파일 ----------------------------------------------------------------
    def save(self) -> bool:
        self.commit_panel()
        try:
            self.ws.save(self.cfg)
        except Exception as exc:
            self.status(str(exc))
            QMessageBox.critical(self, '입력 또는 저장 확인', str(exc))
            return False
        self.autosave_timer.stop()
        self.ws.draft_path.unlink(missing_ok=True)
        self.model.replace_all_rows()
        self.undo.setClean()
        self.update_counts()
        self.status('저장했습니다. [저장 후 반영 대상 확인] 또는 첫 화면의 [카드 + 마일리지 Concur 반영]으로 반영할 수 있습니다.')
        return True

    def _reset(self, text: str) -> None:
        self.undo.clear()
        self.model.replace_all_rows()
        self.update_counts()
        self.panel.load(self.panel.row)
        self.status(text)

    def reload(self) -> None:
        if self.ws.dirty and QMessageBox.question(self, '다시 불러오기', '저장하지 않은 변경을 버릴까요?') != QMessageBox.Yes:
            return
        try:
            self.autosave_timer.stop()
            self.ws.draft_path.unlink(missing_ok=True)
            self.ws = Worksheet(self.ws.target if self.ws.target.exists() else self.ws.source)
            self.model.ws = self.ws
            self._reset('저장된 입력을 다시 불러왔습니다.')
        except Exception as exc:
            QMessageBox.critical(self, '불러오기 실패', str(exc))

    def restore(self) -> None:
        if self.ws.dirty and QMessageBox.question(self, '이전 저장 복원', '현재 편집을 이전 저장 값으로 바꿀까요?') != QMessageBox.Yes:
            return
        try:
            self.ws.restore_previous()
            self._reset('직전 저장의 입력값을 불러왔습니다. 저장해야 반영됩니다.')
            self.autosave_timer.start()
        except Exception as exc:
            QMessageBox.critical(self, '복원 실패', str(exc))

    def import_file(self) -> None:
        if self.ws.dirty and QMessageBox.question(self, '입력 가져오기', '현재 편집을 가져온 값으로 바꿀까요?') != QMessageBox.Yes:
            return
        name, _ = QFileDialog.getOpenFileName(self, '입력 가져오기', str(self.folder), '작업 데이터 (*.xlsx *.csv *.json)')
        if not name:
            return
        try:
            incoming = sheet.read_raw(Path(name))
            key = lambda row: (row.get('승인번호'), str(row.get('거래일', ''))[:10], row.get('금액') or row.get('합계'))
            mapping = {key(row): row for row in incoming}
            if len(mapping) != len(incoming) or any(key(row) not in mapping for row in self.ws.rows):
                raise sheet.SheetError('현재 전표와 날짜·금액·승인번호가 일치하는 입력만 가져올 수 있습니다.')
            self.ws.replace_edits([mapping[key(row)] for row in self.ws.rows])
            self._reset('입력을 가져왔습니다. 확인한 뒤 저장하세요.')
            self.autosave_timer.start()
        except Exception as exc:
            QMessageBox.critical(self, '가져오기 실패', str(exc))

    def export_file(self) -> None:
        self.commit_panel()
        name, _ = QFileDialog.getSaveFileName(self, '현재 입력을 엑셀로 내보내기', str(self.folder / 'workbook.xlsx'), '엑셀 (*.xlsx)')
        if name:
            try:
                sheet.write_xlsx(self.ws.columns, self.ws.rows, Path(name), settings.choices(self.cfg))
                self.status(f'내보냈습니다: {name}')
            except Exception as exc:
                QMessageBox.critical(self, '내보내기 실패', str(exc))

    # --- 안내 ----------------------------------------------------------------
    def show_input_guide(self) -> None:
        row = self.current_row('경비 행을 먼저 선택해 주세요.')
        if row is None:
            return
        kind = str(self.ws.rows[row].get('경비유형') or '').strip()
        fields, known = input_guide(kind, self.cfg.get('expense_type_codes', {}).get(kind))
        detail = '초록색 안내 항목: ' + ', '.join(fields) if known else '이 유형의 안내 규칙은 아직 등록되지 않았습니다.'
        QMessageBox.information(self, '유형 입력 안내', (kind or '경비유형 미선택') + '\n\n' + detail +
                                '\n\n초록색은 Concur 필수값 확정을 뜻하지 않습니다. 빈칸은 기존 값을 유지합니다.\n'
                                '미등록 유형은 임의로 필수값을 정하지 않습니다.')

    def show_help(self) -> None:
        QMessageBox.information(self, '경비 입력 도움말', (
            '작업지 사용 안내\n\n'
            '• 빈칸은 기존 Concur 값을 유지합니다.\n'
            '• 오른쪽 패널에서 선택한 한 건을 편집합니다. 칸을 벗어나면 표에 들어갑니다.\n'
            + ('• 프로젝트 칸: AI가 목적·코멘트 문장에 넣을 프로젝트입니다. Concur에는 보내지 않습니다.\n'
               '  초록 = 기본·일정 프로젝트, 주황 = 이 줄만 직접 고른 것.\n' if self.ai_on else '') +
            '• 초록색은 입력 안내이며 Concur 필수값 확정을 뜻하지 않습니다.\n'
            '• 입실·퇴실: 셀 더블클릭/Enter → 달력\n'
            '• 추가 참석자: 더블클릭/Enter/F4/Alt+↓ → 체크 목록 · 문자 입력/F2는 셀 직접 편집\n'
            '• Ctrl+C/V: 복사/붙여넣기 · Delete: 비우기 · Ctrl+Z/Y: 실행 취소/다시 실행\n'
            '• Ctrl+S: 저장 · Ctrl+H: 찾기·바꾸기 · Ctrl+F: 검색 · Ctrl+E: 오른쪽 패널로\n\n'
            'Concur 반영은 저장된 전체 작업지를 기준으로 합니다.\n'
            '현재 필터나 선택 행은 실행 범위를 제한하지 않습니다.'))

    # --- 차량 마일리지 ------------------------------------------------------------
    def mileage_changed(self) -> None:
        mileage = getattr(self, 'mileage', None)
        if mileage is not None and hasattr(self, 'tabs'):
            self.tabs.setTabText(1, f'차량 마일리지  {len(mileage.rows)}')

    def add_mileage(self) -> None:
        self.tabs.setCurrentWidget(self.mileage)
        self.mileage.add()

    # --- AI 빈칸 채우기 (ai_ui.AIHost) ---------------------------------------
    def ai_fill(self) -> None:
        from .ai_ui import AIFill
        self.commit_panel()
        dialog = getattr(self, '_ai', None)
        if dialog is None or not dialog.isVisible():
            dialog = self._ai = AIFill(self, self)
        dialog.show()  # 열어 둔 채 표에서 줄을 고를 수 있게 모달로 띄우지 않는다
        dialog.raise_()
        dialog.activateWindow()

    def rows(self) -> list[dict]:
        self.commit_panel()
        return [dict(row) for row in self.ws.rows]

    def target_rows(self, selected_only: bool) -> list[int] | None:
        if not selected_only:
            return list(range(self.model.rowCount()))
        rows = set(self.selected_rows())
        current = self.view.currentIndex()
        if current.isValid():
            rows.add(self.proxy.mapToSource(current).row())
        return sorted(rows) or None

    def apply_ai(self, values: dict[int, dict[str, str]]) -> int:
        """제안을 빈칸에만 넣는다. 기다리는 사이 사람이 적은 칸은 건너뛴다. 넣은 칸 수."""
        self.commit_panel()
        edits = [(r, name, value) for r, fields in values.items() if 0 <= r < self.model.rowCount()
                 for name, value in fields.items() if not self.model.value(r, name).strip()]
        before, after, _ = self.model.changes(edits, defaults=False)
        if not after:
            return 0
        self.undo.push(EditCommand(self.model, before, after, 'AI 제안'))
        self.model.ai_cells |= set(after)  # 보라색. 사람이 고치면 빠진다
        self.model.dataChanged.emit(self.model.index(0, 0),
                                    self.model.index(self.model.rowCount() - 1, len(self.model.columns) - 1))
        self.update_counts()
        self.status(f'AI 제안 {len(after)}칸을 넣었습니다(보라색). 확인하고 고칠 것은 고친 뒤 [작업지 저장]하세요. '
                    'Ctrl+Z 한 번이면 모두 되돌립니다.')
        return len(after)

    def refresh_projects(self) -> None:
        """AI 창에서 기본 프로젝트·일정을 바꾸면 표의 프로젝트 칸을 다시 그린다."""
        self.plan = self.model.plan = ai_plan.Plan.load(self.folder)
        if self.model.rowCount():
            self.model.dataChanged.emit(self.model.index(0, 0),
                                        self.model.index(self.model.rowCount() - 1, len(self.model.columns) - 1))
        self.panel.load(self.panel.row)

    def settings_saved(self, values: dict) -> None:
        self.cfg.update(values)

    # --- 마치기 ---------------------------------------------------------------
    def run(self) -> None:
        self.commit_panel()
        shown, total = self.proxy.rowCount(), self.model.rowCount()
        rows = self.mileage.rows
        pending = sum(r.get('concur_state') not in ('verified', 'needs_review') for r in rows)
        verified = sum(r.get('concur_state') == 'verified' for r in rows)
        review = sum(r.get('concur_state') == 'needs_review' for r in rows)
        text = (f'표시 {shown}건 / 작업지 전체 {total}건\n\n'
                '필터나 선택 행에 관계없이 저장된 전체 작업지를 기준으로 매칭합니다.\n'
                '영수증만 첨부되는 거래도 있을 수 있으며 실제 대상 건수는 다음 리포트 확인창에서 결정됩니다.')
        if rows:
            text += (f'\n\n마일리지 전체 {len(rows)}건 · 이번 신규 생성 대상 {pending}건'
                     f' · 기존 생성 확인 {verified}건 · 확인 필요 {review}건'
                     '\n저장 후 카드 경비 처리 다음에 같은 Concur 세션에서 이어서 생성합니다.'
                     '\n기존 생성 확인/확인 필요 행은 자동으로 다시 생성하지 않습니다.')
        text += '\n\n입력을 저장한 뒤 Concur 대상 확인 단계로 이동할까요?'
        box = QMessageBox(QMessageBox.Question, '실제 처리 범위 확인', text, QMessageBox.Ok | QMessageBox.Cancel, self)
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() != QMessageBox.Ok:
            return
        if not self.mileage.confirm_close():  # 마일리지 변경도 저장할지 묻는다 (별도 파일)
            return
        if self.save():
            self.outcome = 'run'
            self.accept()

    def close_editor(self) -> None:
        self.reject()

    def reject(self) -> None:
        if not self.mileage.confirm_close():  # 기존 화면과 같이 마일리지 변경부터 묻는다
            return
        self.commit_panel()
        if self.ws.dirty:
            answer = QMessageBox.question(self, '입력 저장', '변경한 내용을 저장하고 닫을까요?',
                                          QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if answer == QMessageBox.Cancel or (answer == QMessageBox.Yes and not self.save()):
                return
            if answer == QMessageBox.No:
                self.ws.draft_path.unlink(missing_ok=True)
        self.autosave_timer.stop()
        super().reject()

    def closeEvent(self, event):  # noqa: N802
        event.ignore()
        self.reject()
