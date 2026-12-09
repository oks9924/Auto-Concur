"""첫 화면이 쓰는 부품: 날짜 입력, 결과 기록, 실행 로그, 표시 서식, 시작 확인."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCalendarWidget, QComboBox, QDialog, QHBoxLayout,
    QHeaderView, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget, QWidgetAction,
)

from .. import settings
from ..calendar_widgets import date_text
from ..date_input import parse_date
from ..result_viewer import load_records
from .theme import STATUS, button, label


class DateField(QWidget):
    """직접 입력과 달력 선택을 둘 다 받는다. 읽을 수 없는 값은 바꾸지 않고 빨갛게 표시한다."""
    changed = Signal()

    def __init__(self, text: str = '', parent=None, separator: str = '.') -> None:
        super().__init__(parent)
        self.separator = separator
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        self.edit = QLineEdit(text)
        self.edit.setFixedWidth(112)
        self.edit.setPlaceholderText(f'YYYY{separator}MM{separator}DD')
        self.edit.editingFinished.connect(self.normalize)
        self.edit.textChanged.connect(self._typed)
        box.addWidget(self.edit)
        self.pick = QToolButton()
        self.pick.setText('📅')
        self.pick.setToolTip('달력에서 선택 (Alt+↓)')
        self.pick.setCursor(Qt.PointingHandCursor)
        self.pick.clicked.connect(self.open_calendar)
        box.addWidget(self.pick)

    def text(self) -> str:
        return self.edit.text().strip()

    def set_text(self, text: str) -> None:
        self.edit.setText(text)

    def value(self) -> date | None:
        return parse_date(self.text())

    def _typed(self) -> None:
        self._mark(False)
        self.changed.emit()

    def _mark(self, invalid: bool) -> None:
        self.edit.setProperty('invalid', invalid)
        self.edit.setToolTip('날짜 확인: 2026.11.01, 20261101, 11/1 처럼 입력하세요' if invalid else '')
        self.edit.style().unpolish(self.edit)
        self.edit.style().polish(self.edit)

    def normalize(self) -> None:
        text, value = self.text(), self.value()
        if text and value is None:
            self._mark(True)
        elif value is not None and date_text(value, self.separator) != text:
            self.edit.setText(date_text(value, self.separator))

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt 이름
        if event.key() in (Qt.Key_F4,) or (event.key() == Qt.Key_Down and event.modifiers() & Qt.AltModifier):
            self.open_calendar()
            return
        super().keyPressEvent(event)

    def open_calendar(self) -> None:
        menu = QMenu(self)
        calendar = QCalendarWidget()
        calendar.setGridVisible(False)
        current = self.value() or date.today()
        calendar.setSelectedDate(QDate(current.year, current.month, current.day))

        def chosen(qdate: QDate) -> None:
            self.edit.setText(date_text(date(qdate.year(), qdate.month(), qdate.day()), self.separator))
            menu.close()
        calendar.clicked.connect(chosen)
        calendar.activated.connect(chosen)
        action = QWidgetAction(menu)
        action.setDefaultWidget(calendar)
        menu.addAction(action)
        menu.exec(self.edit.mapToGlobal(self.edit.rect().bottomLeft()))


class LogView(QWidget):
    """이번 실행의 전체 기록. 강조 문구는 굵은 초록색."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName('page')
        box = QVBoxLayout(self)
        box.setContentsMargins(32, 26, 32, 26)
        box.addWidget(label('상세 로그', 'h1'))
        box.addWidget(label('현재 실행의 전체 기록 · 확인이 필요한 문구는 복사해서 공유할 수 있습니다.', 'sub'))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFont(QFont('Consolas', 10))
        box.addWidget(self.text, 1)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(button('로그 전체 복사', slot=self.copy))
        box.addLayout(bar)

    def append(self, text: str, emphasis: bool = False) -> None:
        cursor = self.text.textCursor()
        cursor.movePosition(QTextCursor.End)
        fmt = QTextCharFormat()
        if emphasis:
            fmt.setFontWeight(QFont.Bold)
            fmt.setForeground(QColor('#17603b'))
        cursor.insertText(text, fmt)
        self.text.setTextCursor(cursor)
        self.text.ensureCursorVisible()

    def copy(self) -> None:
        QApplication.clipboard().setText(self.text.toPlainText())


class ResultsPage(QWidget):
    """concur-progress.json 을 읽기 전용으로 보여 준다. 지금 Concur를 다시 확인한 결과가 아니다."""
    COLUMNS = ('기록 상태', '작업', '대상', '리포트 ID', '기록 시각 (이 PC 기준)')

    def __init__(self, folder, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName('page')
        self.folder, self.records, self.visible = folder, [], []
        box = QVBoxLayout(self)
        box.setContentsMargins(32, 26, 32, 26)
        box.setSpacing(10)
        box.addWidget(label('결과 기록', 'h1'))
        box.addWidget(label('저장된 과거 검증 기록입니다. 현재 Concur 값이나 이번 실행의 성공 여부를 보장하지 않습니다. '
                            '매칭 전 보류·취소·목록 탐색 오류는 이 기록에 없을 수 있으므로 상세 로그도 확인하세요.',
                            'sub', wrap=True))
        tools = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.addItems(['전체', '확인 필요', '당시 검증됨'])
        self.filter.currentTextChanged.connect(self.refresh)
        tools.addWidget(self.filter)
        self.query = QLineEdit()
        self.query.setPlaceholderText('🔍  대상·리포트·이유 검색')
        self.query.setFixedWidth(260)
        self.query.textChanged.connect(self.refresh)
        tools.addWidget(self.query)
        tools.addStretch(1)
        tools.addWidget(button('기록 새로 읽기', slot=self.reload))
        box.addLayout(tools)
        self.summary = label('', 'sub', wrap=True)
        box.addWidget(self.summary)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for column, width in enumerate((110, 90, 300, 150, 320)):
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.select)
        box.addWidget(self.table, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFixedHeight(96)
        box.addWidget(self.details)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(button('선택 기록 복사', slot=self.copy_selected))
        box.addLayout(bar)
        self.summary.setText('기록 새로 읽기를 눌러 선택한 전표 폴더의 기록을 확인하세요.')

    def reload(self) -> None:
        self.records = []
        try:
            self.records = load_records(self.folder() / 'concur-progress.json')
            self.refresh()
        except (OSError, ValueError) as exc:
            self.refresh()
            self.summary.setText(f'기록 읽기 실패: {exc}')

    def refresh(self) -> None:
        query, kind = self.query.text().strip().casefold(), self.filter.currentText()
        self.visible = [r for r in self.records if
                        (kind == '전체' or (r.state == '당시 검증됨' if kind == '당시 검증됨' else r.state != '당시 검증됨'))
                        and (not query or query in ' '.join((r.report, r.expense, r.label, r.message, r.state)).casefold())]
        self.table.setRowCount(len(self.visible))
        for row, record in enumerate(self.visible):
            values = (record.state, record.kind, record.label, record.report, record.updated)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    bg, fg = STATUS.get(value, ('#fff2d9', '#92400e'))
                    item.setBackground(QColor(bg))
                    item.setForeground(QColor(fg))
                self.table.setItem(row, column, item)
        review = sum(r.state != '당시 검증됨' for r in self.records)
        self.summary.setText(f'과거 작업 기록 {len(self.records)}개 · 확인 필요 {review}개 · 현재 표시 {len(self.visible)}개'
                             if self.records else '저장된 검증 기록이 없습니다. 작업을 실행하지 않았거나, 기록 전 중단됐을 수 있습니다.')
        self.details.setPlainText('기록을 선택하면 이유와 경비 ID를 볼 수 있습니다. 서로 다른 입력 내용의 이력은 별도 작업 기록입니다.')

    def select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows and rows[0].row() < len(self.visible):
            r = self.visible[rows[0].row()]
            self.details.setPlainText(f'{r.label}\n상태: {r.state} · 리포트: {r.report} · 경비 ID: {r.expense}\n'
                                      f'기록 시각: {r.updated}\n이유: {r.message or "별도 메시지 없음"}')

    def copy_selected(self) -> None:
        if self.table.selectionModel().selectedRows():
            QApplication.clipboard().setText(self.details.toPlainText())


DATE_ORDERS = {'자동 판단 (모호하면 보류)': 'AUTO', '년 / 월 / 일': 'YMD', '월 / 일 / 년': 'MDY', '일 / 월 / 년': 'DMY'}
NUMBER_STYLES = {'1,234.00 (소수점: 점)': 'DOT', '1.234,00 (소수점: 쉼표)': 'COMMA'}


class FormatsDialog(QDialog):
    """Concur 표시 서식. 이 프로그램의 해석 기준만 바꾸고 Concur 계정 설정은 바꾸지 않는다."""

    def __init__(self, cfg: dict, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle('Concur 표시 서식')
        self.setMinimumWidth(460)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 18)
        box.addWidget(label('Concur 계정에 실제로 표시되는 순서와 숫자 서식을 선택하세요.\n'
                            '브라우저 언어와 날짜 순서는 다를 수 있습니다.', wrap=True))
        self.dates, self.numbers = QComboBox(), QComboBox()
        for title, combo, options, key, default in (
                ('날짜 순서', self.dates, DATE_ORDERS, 'concur_date_order', 'AUTO'),
                ('금액 표시', self.numbers, NUMBER_STYLES, 'concur_number_style', 'DOT')):
            box.addSpacing(6)
            box.addWidget(label(title, 'section'))
            combo.addItems(list(options))
            code = cfg.get(key, default)
            combo.setCurrentText(next((k for k, v in options.items() if v == code), next(iter(options))))
            box.addWidget(combo)
        box.addSpacing(6)
        box.addWidget(label('이 프로그램의 해석 기준만 바꿉니다. Concur 계정 설정은 바꾸지 않습니다.\n'
                            '다른 계정으로 로그인할 때는 다시 확인하세요.', 'sub', wrap=True))
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(button('취소', slot=self.reject))
        bar.addWidget(button('저장', 'primary', slot=self.save))
        box.addLayout(bar)

    def save(self) -> None:
        cfg = dict(self.cfg, concur_date_order=DATE_ORDERS[self.dates.currentText()],
                   concur_number_style=NUMBER_STYLES[self.numbers.currentText()])
        try:
            settings.save(cfg)
        except OSError as exc:
            QMessageBox.critical(self, '설정을 저장하지 못했습니다', str(exc))
            return
        self.cfg.update(cfg)
        self.accept()


class ConfirmDialog(QDialog):
    """Concur 리포트 작업 대상 확인. 창을 닫으면 취소다."""

    def __init__(self, message: str, action: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Concur 작업 대상 확인')
        self.setMinimumWidth(560)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 18)
        box.addWidget(label('이 리포트에 반영할까요?', 'section'))
        text = label(message, wrap=True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(text)
        box.addSpacing(10)
        bar = QHBoxLayout()
        bar.addStretch(1)
        cancel = button('취소', slot=self.reject)
        start = button(action, 'primary', slot=self.accept)
        bar.addWidget(cancel)
        bar.addWidget(start)
        cancel.setDefault(True)  # Enter 한 번에 실제 반영이 시작되지 않게
        box.addLayout(bar)
