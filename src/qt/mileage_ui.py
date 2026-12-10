"""차량 마일리지 표 (PySide6). 기존 Tk 화면(src/mileage_ui.py)과 규칙·문구가 같다.

카드 경비와 별도 파일(mileage-workbook.json)에 저장하고, 저장 후 반영 대상 확인 시 카드 경비
다음에 같은 Concur 세션에서 새로 만든다. 데이터 규칙은 모두 src/mileage.py 가 가진다.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPixmap, QTextCharFormat
from PySide6.QtWidgets import (
    QAbstractItemView, QCalendarWidget, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..date_input import parse_date
from ..mileage import (RATES, MileageBook, checked_row, copies_for_dates, new_row, number,
                       taken_dates, validate_vehicles, vehicles_store)
from .theme import STATUS, button, label
from .widgets import DateField

ERROR_STYLE = 'color:#b42318;'
CONCUR_STATES = {'verified': '생성 확인', 'needs_review': '확인 필요'}
WEEKDAYS = '월화수목금토일'


def concur_text(row: dict) -> str:
    return CONCUR_STATES.get(row.get('concur_state'), '생성 대상')


def _qdate(value: date) -> QDate:
    return QDate(value.year, value.month, value.day)


def _pydate(value: QDate) -> date:
    return date(value.year(), value.month(), value.day())


def _table(columns: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(32)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return table


def _show(dialog: QDialog) -> QDialog:
    """창 단위 모달로 띄우고 바로 돌려준다(Tk의 grab 과 같다). 닫히면 지운다."""
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.open()
    return dialog


class VehicleManager(QDialog):
    def __init__(self, parent=None, on_saved=None) -> None:
        self.store = vehicles_store()  # 읽지 못하면 ValueError/OSError - 창을 만들지 않는다
        super().__init__(parent)
        self.setWindowTitle('차량 ID 관리 · 마일리지')
        self.resize(620, 520)
        self.rows, self.editing, self.on_saved = deepcopy(self.store.rows), None, on_saved
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.addWidget(label('Concur 차량 ID에 본인이 지정한 이름을 정확히 등록하세요.\n'
                            f"long {RATES['long']}원/km · short {RATES['short']}원/km "
                            '(사용자 제공 기준, 실제 Concur 환급률 별도 확인)',
                            'sub', wrap=True))
        self.table = _table(['Concur 차량 ID', '구분', '환급률(원/km)'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.select)
        box.addWidget(self.table, 1)
        form = QHBoxLayout()
        form.addWidget(label('차량 ID'))
        self.vehicle = QLineEdit()
        form.addWidget(self.vehicle, 1)
        self.kind = QComboBox()
        self.kind.addItems(list(RATES))
        form.addWidget(self.kind)
        box.addLayout(form)
        actions = QHBoxLayout()
        for text, slot in (('새 차량', self.new), ('추가 / 수정', self.upsert), ('선택 삭제', self.remove)):
            actions.addWidget(button(text, slot=slot))
        actions.addStretch(1)
        box.addLayout(actions)
        self.error = label('', 'sub', wrap=True)
        box.addWidget(self.error)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(button('닫기', slot=self.reject))
        bar.addWidget(button('목록 저장', 'primary', slot=self.save))
        box.addLayout(bar)
        self.render()

    def render(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            for c, key in enumerate(('vehicle', 'kind', 'rate')):
                self.table.setItem(i, c, QTableWidgetItem(r[key]))
        self.table.blockSignals(False)

    def select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            self.editing = rows[0].row()
            r = self.rows[self.editing]
            self.vehicle.setText(r['vehicle'])
            self.kind.setCurrentText(r['kind'])

    def new(self) -> None:
        self.editing = None
        self.vehicle.setText('')
        self.kind.setCurrentText('long')
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.blockSignals(False)

    def upsert(self) -> bool:
        rows = deepcopy(self.rows)
        value = {'vehicle': self.vehicle.text(), 'kind': self.kind.currentText()}
        if self.editing is None:
            rows.append(value)
        else:
            rows[self.editing] = value
        try:
            self.rows = validate_vehicles(rows)
        except ValueError as exc:
            self.error.setText(str(exc))
            return False
        self.render()
        self.new()
        self.error.setText('목록 저장을 누르면 다음 실행에도 유지됩니다.')
        return True

    def remove(self) -> None:
        if self.editing is None:
            return
        if QMessageBox.question(self, '차량 삭제', '등록 목록에서만 삭제합니다. 기존 마일리지 행은 보존합니다. 삭제할까요?') \
                != QMessageBox.Yes:
            return
        del self.rows[self.editing]
        self.render()
        self.new()

    def save(self) -> bool:
        if self.vehicle.text().strip() and not self.upsert():
            return False
        self.store.rows = deepcopy(self.rows)
        try:
            self.store.save()
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))
            return False
        if self.on_saved:
            self.on_saved()
        self.accept()
        return True

    def reject(self) -> None:
        if (self.rows != self.store.original or self.vehicle.text().strip()) and QMessageBox.question(
                self, '차량 목록 닫기', '저장하지 않은 입력은 버리고 닫을까요?') != QMessageBox.Yes:
            return
        super().reject()


class MileageForm(QDialog):
    FIELDS = [('거래 날짜', 'date'), ('출발지', 'origin'), ('도착지', 'destination'), ('차량 ID', 'vehicle'),
              ('거리 (km)', 'distance'), ('탑승자 수', 'passengers')]

    def __init__(self, panel: 'MileagePanel', index: int | None = None, template: dict | None = None) -> None:
        super().__init__(panel)
        self.copying = template is not None
        self.setWindowTitle('차량 마일리지 복사 · 날짜 변경' if self.copying
                            else '차량 마일리지 추가' if index is None else '차량 마일리지 수정')
        self.resize(640, 660)
        self.panel, self.index = panel, index
        if self.copying:
            self.original = deepcopy(template)
            self.original['id'] = new_row()['id']
            for key in list(self.original):
                if key.startswith('concur_'):
                    self.original.pop(key, None)
        else:
            self.original = deepcopy(panel.book.rows[index]) if index is not None else new_row()
        self.snapshot = deepcopy(panel.book.rows)
        self.map_fields = {k: v for k, v in self.original.items() if k.startswith('map')}
        self.chosen_image: str | None = None
        self.vehicle_records: list[dict] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        body.setObjectName('page')
        area.setWidget(body)
        outer.addWidget(area, 1)
        grid = QGridLayout(body)
        grid.setContentsMargins(20, 18, 20, 10)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.fields: dict[str, QWidget] = {}
        for i, (title, key) in enumerate(self.FIELDS):
            grid.addWidget(label(title), i, 0)
            current = str(self.original.get(key, ''))
            if key == 'date':
                widget = DateField(current or date.today().isoformat(), separator='-')
                self.date_input = widget
                holder = QHBoxLayout()
                holder.addWidget(widget)
                holder.addStretch(1)
                grid.addLayout(holder, i, 1)
            elif key == 'vehicle':
                widget = QComboBox()
                widget.setPlaceholderText('차량 선택')
                self.vehicles = widget
                row = QHBoxLayout()
                row.addWidget(widget, 1)
                row.addWidget(button('차량 관리', slot=self.manage))
                grid.addLayout(row, i, 1)
            else:
                widget = QLineEdit(current)
                grid.addWidget(widget, i, 1)
            self.fields[key] = widget
        grid.addWidget(label('탑승자 수는 Concur의 입력 기준으로 지정하세요. 예상금액에 곱하지 않습니다.', 'sub', wrap=True),
                       6, 0, 1, 2)
        self.estimate = label('', 'status', wrap=True)
        grid.addWidget(self.estimate, 7, 0, 1, 2)
        grid.addWidget(label('설명'), 8, 0, Qt.AlignTop)
        self.description = QPlainTextEdit(self.original.get('description', ''))
        self.description.setFixedHeight(76)
        grid.addWidget(self.description, 8, 1)
        grid.addWidget(button('지도 이미지 첨부', slot=self.pick_image), 9, 0)
        self.map_label = label(self.map_fields.get('map_name') or 'PNG / JPG · 20MB 이하', wrap=True)
        grid.addWidget(self.map_label, 9, 1)
        grid.addWidget(label('지도는 실제 경로 이미지 파일을 선택하세요. 도구가 경로나 증빙을 생성하지 않습니다.\n'
                             '저장 후 [저장 후 반영 대상 확인]을 누르면 카드 경비와 같은 실행에서 Concur 신규 생성됩니다.',
                             'sub', wrap=True), 10, 0, 1, 2)
        grid.setRowStretch(11, 1)

        foot = QFrame()
        foot.setObjectName('footer')
        fl = QVBoxLayout(foot)
        fl.setContentsMargins(20, 10, 20, 14)
        self.error = label('', wrap=True)
        self.error.setStyleSheet(ERROR_STYLE)
        if self.copying:
            self.error.setText('복사본입니다. 날짜만 바꾸고 적용해도 됩니다. 기존 Concur 경비 ID·완료 상태는 복사하지 않습니다.')
        fl.addWidget(self.error)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(button('취소', slot=self.reject))
        bar.addWidget(button('마일리지 표에 적용', 'primary', slot=self.apply))
        fl.addLayout(bar)
        outer.addWidget(foot)

        self.vehicles.currentTextChanged.connect(self.update_estimate)
        self.fields['distance'].textChanged.connect(self.update_estimate)
        self.reload_vehicles()
        if self.copying:
            self.date_input.edit.setFocus()
            self.date_input.edit.selectAll()

    def value(self, key: str) -> str:
        widget = self.fields[key]
        if isinstance(widget, DateField):
            return widget.text()
        if isinstance(widget, QComboBox):
            return widget.currentText()
        return widget.text()

    def reload_vehicles(self) -> None:
        current = self.vehicles.currentText() if self.vehicles.currentIndex() >= 0 else self.original.get('vehicle', '')
        self.vehicle_records = vehicles_store().rows
        names = list(dict.fromkeys([*[r['vehicle'] for r in self.vehicle_records],
                                    *([self.original['vehicle']] if self.original.get('vehicle') else [])]))
        self.vehicles.blockSignals(True)
        self.vehicles.clear()
        self.vehicles.addItems(names)
        self.vehicles.setCurrentIndex(names.index(current) if current in names else -1)
        self.vehicles.blockSignals(False)
        self.update_estimate()

    def manage(self):
        try:
            return _show(VehicleManager(self, self.reload_vehicles))
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))
            return None

    def selected_vehicle(self) -> dict | None:
        value = self.value('vehicle')
        # Existing rows retain their original rate even when vehicle settings change.
        if value == self.original.get('vehicle'):
            return {k: self.original[k] for k in ('vehicle', 'kind', 'rate')}
        return next((r for r in self.vehicle_records if r['vehicle'] == value), None)

    def update_estimate(self) -> None:
        row = self.selected_vehicle()
        if not row:
            self.estimate.setText('차량 ID를 등록·선택하세요. 이름에서 long/short를 추측하지 않습니다.')
            return
        try:
            km = number(self.value('distance'), '거리')
            amount = format(Decimal(km) * Decimal(row['rate']), ',f') + '원 (예상)'
        except ValueError:
            amount = '거리를 입력하세요'
        self.estimate.setText(f"{row['kind']} · {row['rate']}원/km · {amount}\n"
                              '실제 Concur 환급률·반올림·저장 금액은 별도 확인이 필요합니다.')

    def pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, '지도 이미지 선택', '', '지도 이미지 (*.png *.jpg *.jpeg)')
        if path:
            self.chosen_image = path
            self.map_label.setText(Path(path).name)

    def apply(self) -> bool:
        book = self.panel.book
        try:
            selected = self.selected_vehicle()
            if not selected:
                raise ValueError('차량 관리에서 본인의 Concur 차량 ID를 등록·선택하세요.')
            value = {**self.original, **{k: self.value(k) for k in self.fields}, **selected,
                     'description': self.description.toPlainText(), **self.map_fields}
            # Validate fields before copying the image. Revalidate its real path below.
            candidate = checked_row({**value, 'map': value.get('map') or ('pending' if self.chosen_image else ''),
                                     'map_sha256': value.get('map_sha256') or ('pending' if self.chosen_image else '')})
            if book.rows != self.snapshot:
                raise ValueError('마일리지 목록이 변경되었습니다. 닫고 다시 열어 주세요.')
            if self.chosen_image:
                candidate.update(book.attach_image(self.chosen_image))
            book.check_image(candidate)
            rows = deepcopy(self.snapshot)
            if self.index is None:
                rows.append(candidate)
            else:
                rows[self.index] = candidate
            book.commit_rows(rows)
            self.panel.render(select=candidate['id'])
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))
            return False
        self.accept()
        return True


class _DayCalendar(QCalendarWidget):
    """한 달. 칸 색은 MultiDayPanel.day_colors 로 직접 칠한다(Qt 의 선택 표시는 쓰지 않는다)."""

    def __init__(self, owner: 'MultiDayPanel') -> None:
        super().__init__()
        self.owner = owner
        self.setGridVisible(False)
        self.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.setHorizontalHeaderFormat(QCalendarWidget.SingleLetterDayNames)
        self.setFirstDayOfWeek(Qt.Monday)
        self.setMinimumSize(300, 240)
        # 머리글도 칸과 같이 일요일만 빨갛게
        plain, sunday = QTextCharFormat(), QTextCharFormat()
        plain.setForeground(QColor('#1f2937'))
        sunday.setForeground(QColor('#a52834'))
        self.setWeekdayTextFormat(Qt.Saturday, plain)
        self.setWeekdayTextFormat(Qt.Sunday, sunday)

    def paintCell(self, painter, rect: QRect, qdate: QDate) -> None:  # noqa: N802 - Qt 이름
        value = _pydate(qdate)
        bg, fg = self.owner.day_colors(value)
        outside = qdate.month() != self.monthShown()
        painter.save()
        painter.fillRect(rect.adjusted(2, 2, -2, -2), QColor(bg))
        color = QColor(fg)
        if outside and value not in self.owner.chosen:
            color.setAlpha(90)
        painter.setPen(color)
        font = QFont(painter.font())
        font.setBold(value in self.owner.chosen)
        font.setStrikeOut(value in self.owner.taken)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignCenter, str(qdate.day()))
        if qdate == self.selectedDate() and self.hasFocus():
            painter.setPen(QColor('#2563eb'))
            painter.drawRect(rect.adjusted(2, 2, -3, -3))
        painter.restore()


class MultiDayPanel(QWidget):
    """날짜를 여러 개 고르는 달력. 누르면 들어가고, 다시 누르면 빠진다.

    `taken` 은 이미 같은 경로의 행이 있는 날짜다. 회색으로 보이고 고를 수 없다 -
    골라도 건너뛸 날짜를 고르게 두면, 다섯 개를 골랐는데 네 건만 생긴 이유를 모른다.
    """

    def __init__(self, initial: date, on_change, taken=(), months: int = 2, parent=None) -> None:
        super().__init__(parent)
        self.chosen: set[date] = set()
        self.taken, self.on_change = set(taken), on_change
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        self.calendars: list[_DayCalendar] = []
        for i in range(months):
            calendar = _DayCalendar(self)
            first = _qdate(initial.replace(day=1)).addMonths(i)
            calendar.setCurrentPage(first.year(), first.month())
            calendar.setSelectedDate(_qdate(initial) if i == 0 else first)
            calendar.clicked.connect(lambda qd: self.toggle(_pydate(qd)))
            calendar.currentPageChanged.connect(lambda y, m, i=i: self._follow(i, y, m))
            # 키보드: 스페이스·Enter 로 현재 칸을 넣고 뺀다
            view = calendar.findChild(QAbstractItemView)
            if view is not None:
                view.installEventFilter(self)
                view.setProperty('calendar_index', i)
            box.addWidget(calendar)
            self.calendars.append(calendar)

    def _follow(self, index: int, year: int, month: int) -> None:
        """한 달을 넘기면 나머지 달도 이어지게 맞춘다."""
        base = QDate(year, month, 1).addMonths(-index)
        for i, calendar in enumerate(self.calendars):
            page = base.addMonths(i)
            if (calendar.yearShown(), calendar.monthShown()) != (page.year(), page.month()):
                calendar.blockSignals(True)
                calendar.setCurrentPage(page.year(), page.month())
                calendar.blockSignals(False)

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            calendar = self.calendars[obj.property('calendar_index') or 0]
            self.toggle(_pydate(calendar.selectedDate()))
            return True
        return False

    def toggle(self, value: date) -> None:
        if value in self.taken:
            return
        self.chosen ^= {value}
        self.paint_selection()
        self.on_change()

    def clear(self) -> None:
        self.chosen.clear()
        self.paint_selection()
        self.on_change()

    def paint_selection(self) -> None:
        for calendar in self.calendars:
            calendar.updateCells()

    def day_colors(self, value: date, col: int | None = None) -> tuple[str, str]:
        col = value.weekday() if col is None else col
        if value in self.chosen:
            return '#14634b', '#ffffff'
        if value in self.taken:
            return '#e5e7eb', '#9ca3af'
        return '#ffffff', '#a52834' if col == 6 else '#1f2937'


class MileageDatesCopy(QDialog):
    """한 행을 여러 날짜로 복사한다. 날짜만 다르고 나머지는 같다.

    한 번에 넣으므로 [되돌리기] 한 번이면 전부 사라진다.
    """

    def __init__(self, panel: 'MileagePanel', source: dict) -> None:
        super().__init__(panel)
        self.setWindowTitle('차량 마일리지 복사 · 여러 날짜')
        self.panel, self.source = panel, deepcopy(source)
        self.snapshot = deepcopy(panel.book.rows)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.addWidget(label(f"{source['origin']} → {source['destination']} · "
                            f"{source['distance']}km · {source['vehicle']}", 'section', wrap=True))
        box.addWidget(label('복사할 날짜를 눌러 고르세요. 다시 누르면 빠집니다. '
                            '회색 날짜는 이미 같은 경로의 행이 있어 고를 수 없습니다.', 'sub', wrap=True))
        box.addSpacing(6)
        start = parse_date(source.get('date')) or date.today()
        self.calendar = MultiDayPanel(start, self.changed, taken=taken_dates(source, self.snapshot))
        box.addWidget(self.calendar)
        legend = QHBoxLayout()
        for text, (bg, fg) in (('선택', ('#14634b', '#ffffff')), ('이미 있음 · 고를 수 없음', ('#e5e7eb', '#6b7280'))):
            chip = QLabel(text)
            chip.setStyleSheet(f'background:{bg}; color:{fg}; border-radius:8px; padding:2px 10px; font-size:9pt;')
            legend.addWidget(chip)
        legend.addStretch(1)
        box.addLayout(legend)
        self.summary = label('', wrap=True)
        box.addWidget(self.summary)
        self.error = label('', wrap=True)
        self.error.setStyleSheet(ERROR_STYLE)
        box.addWidget(self.error)
        bar = QHBoxLayout()
        bar.addWidget(button('선택 지우기', slot=self.calendar.clear))
        bar.addStretch(1)
        bar.addWidget(button('취소', slot=self.reject))
        self.apply_button = button('복사', 'primary', slot=self.apply)
        bar.addWidget(self.apply_button)
        box.addLayout(bar)
        self.changed()
        self.calendar.calendars[0].setFocus()

    def changed(self) -> None:
        days = sorted(self.calendar.chosen)
        if days:
            shown = ', '.join(f'{d.month}/{d.day}({WEEKDAYS[d.weekday()]})' for d in days)
            self.summary.setText(f'{len(days)}일 선택 · {shown}')
        else:
            self.summary.setText('선택한 날짜가 없습니다.')
        self.apply_button.setText(f'{len(days)}건 복사' if days else '복사')
        self.apply_button.setEnabled(bool(days))
        self.error.setText('')

    def apply(self) -> bool:
        book = self.panel.book
        try:
            if book.rows != self.snapshot:
                raise ValueError('마일리지 목록이 변경되었습니다. 닫고 다시 열어 주세요.')
            book.check_image(self.source)
            made, _ = copies_for_dates(self.source, self.calendar.chosen, self.snapshot)
            if not made:
                raise ValueError('새로 만들 날짜가 없습니다. 날짜를 골라 주세요.')
            book.commit_rows(deepcopy(self.snapshot) + made)
            self.panel.render()
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))
            return False
        self.accept()
        return True


class MapPreview(QDialog):
    """지도 이미지 확인. 700×500 안으로 줄여 보여 준다(키우지 않는다)."""

    def __init__(self, path: Path, parent=None) -> None:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            raise ValueError('지도 이미지를 열 수 없습니다. 다시 첨부하세요.')
        super().__init__(parent)
        self.setWindowTitle('지도 이미지 확인')
        if pixmap.width() > 700 or pixmap.height() > 500:
            pixmap = pixmap.scaled(700, 500, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        self.picture = QLabel()
        self.picture.setPixmap(pixmap)
        self.picture.setAlignment(Qt.AlignCenter)
        box.addWidget(self.picture, 1)
        bar = QHBoxLayout()
        bar.addWidget(label(path.name, 'sub'))
        bar.addStretch(1)
        bar.addWidget(button('닫기', slot=self.accept))
        box.addLayout(bar)


class MileagePanel(QWidget):
    """차량 마일리지 표와 작업 단추. book.rows 가 바뀌거나 저장되면 changed 를 낸다."""
    changed = Signal()
    COLUMNS = [('concur_state', 'Concur', 90), ('date', '거래 날짜', 105), ('origin', '출발지', 150),
               ('destination', '도착지', 150), ('vehicle', '차량 ID', 160), ('kind', '구분', 65),
               ('distance', '거리(km)', 85), ('rate', '환급률', 80), ('estimate', '예상금액(원)', 110),
               ('passengers', '탑승자 수', 90), ('description', '설명', 220), ('map_name', '지도 이미지', 150)]
    NUMERIC = {'distance', 'rate', 'estimate', 'passengers'}

    def __init__(self, folder: Path, parent=None) -> None:
        self.folder = Path(folder)
        self.book = MileageBook(self.folder)  # 읽지 못하면 ValueError/OSError - 파일은 그대로 둔다
        super().__init__(parent)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        box.addWidget(label('차량 마일리지 · 카드 경비와 별도 관리', 'section'))
        box.addWidget(label('카드 경비와 별도 표 · 저장 후 반영 대상 확인 시 카드 경비 다음에 같은 Concur 세션에서 신규 생성합니다.',
                            'sub', wrap=True))
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.buttons: dict[str, object] = {}
        for text, slot in (('추가', self.add), ('선택 수정', self.edit), ('선택 복사', self.copy),
                           ('여러 날짜로 복사', self.copy_dates), ('선택 삭제', self.remove), ('지도 보기', self.preview),
                           ('되돌리기', self.undo), ('다시 실행', self.redo)):
            self.buttons[text] = button(text, slot=lambda _=False, s=slot: s())
            actions.addWidget(self.buttons[text])
        self.buttons['되돌리기'].setToolTip('Ctrl+Z')
        self.buttons['다시 실행'].setToolTip('Ctrl+Y')
        actions.addStretch(1)
        self.buttons['마일리지 저장'] = button('마일리지 저장', 'primary', slot=lambda: self.save())
        actions.addWidget(self.buttons['마일리지 저장'])
        box.addLayout(actions)
        self.table = _table([title for _, title, _ in self.COLUMNS])
        for c, (_, _, width) in enumerate(self.COLUMNS):
            self.table.setColumnWidth(c, width)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(lambda _: self.edit())
        self.table.installEventFilter(self)
        box.addWidget(self.table, 1)
        self.note = label('', 'sub', wrap=True)
        box.addWidget(self.note)
        self.render()

    # --- 표 -------------------------------------------------------------------
    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.table and event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress):
            action = None
            if event.modifiers() & ~Qt.KeypadModifier == Qt.ControlModifier:
                action = {Qt.Key_Z: self.undo, Qt.Key_Y: self.redo}.get(event.key())
            if action is not None:
                # 표에 초점이 있으면 창 전체의 Ctrl+Z(카드 경비 되돌리기)보다 마일리지 것이 먼저다
                event.accept()
                if event.type() == QEvent.KeyPress:
                    action()
                return True
            if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.edit()
                return True
        return super().eventFilter(obj, event)

    def render(self, select: str | None = None) -> None:
        selected = select or self.selected_id()
        self.table.setRowCount(len(self.book.rows))
        for r, row in enumerate(self.book.rows):
            for c, (key, _, _) in enumerate(self.COLUMNS):
                if key == 'concur_state':
                    text = concur_text(row)
                    item = QTableWidgetItem(text)
                    bg, fg = STATUS.get(text, STATUS['대기'])
                    item.setBackground(QColor(bg))
                    item.setForeground(QColor(fg))
                    item.setData(Qt.UserRole, row['id'])
                else:
                    value = row.get(key, '')
                    item = QTableWidgetItem(str(value if value is not None else ''))
                    if key in self.NUMERIC:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, item)
        index = next((i for i, row in enumerate(self.book.rows) if row['id'] == selected), None)
        if index is not None:
            self.table.selectRow(index)
        else:
            self.table.clearSelection()
        rows = self.book.rows
        verified = sum(r.get('concur_state') == 'verified' for r in rows)
        review = sum(r.get('concur_state') == 'needs_review' for r in rows)
        self.note.setText(f'{len(rows)}건 · ' + ('저장 전 변경 있음' if self.book.dirty else '로컬 저장 상태')
                          + f' · Concur 확인 {verified}건 · 확인 필요 {review}건')
        self.buttons['되돌리기'].setEnabled(bool(self.book.undo_stack))
        self.buttons['다시 실행'].setEnabled(bool(self.book.redo_stack))
        self.changed.emit()

    def selected_id(self) -> str | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return item.data(Qt.UserRole) if item is not None else None

    def select_id(self, ident: str) -> None:
        index = next((i for i, r in enumerate(self.book.rows) if r['id'] == ident), None)
        if index is not None:
            self.table.selectRow(index)

    def index(self) -> int | None:
        selected = self.selected_id()
        if selected is None:
            return None
        return next((i for i, r in enumerate(self.book.rows) if r['id'] == selected), None)

    def reload(self) -> None:
        """디스크에서 다시 읽는다. 저장하지 않은 변경이 있으면 덮지 않는다."""
        if self.book.dirty:
            return
        try:
            self.book = MileageBook(self.folder)
        except (ValueError, OSError) as exc:
            self.render()
            self.note.setText(f'마일리지 데이터를 읽지 못했습니다: {exc}')
            return
        self.render()

    # --- 작업 -----------------------------------------------------------------
    def add(self):
        try:
            return _show(MileageForm(self))
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, '마일리지 입력', str(exc))
            return None

    def edit(self):
        index = self.index()
        if index is None:
            QMessageBox.information(self, '행 선택', '마일리지 행을 먼저 선택하세요.')
            return None
        try:
            return _show(MileageForm(self, index))
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, '마일리지 입력', str(exc))
            return None

    def copy(self):
        index = self.index()
        if index is None:
            QMessageBox.information(self, '행 선택', '복사할 마일리지 행을 먼저 선택하세요.')
            return None
        try:
            return _show(MileageForm(self, template=self.book.rows[index]))
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, '마일리지 복사', str(exc))
            return None

    def copy_dates(self):
        index = self.index()
        if index is None:
            QMessageBox.information(self, '행 선택', '복사할 마일리지 행을 먼저 선택하세요.')
            return None
        try:
            return _show(MileageDatesCopy(self, self.book.rows[index]))
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, '마일리지 복사', str(exc))
            return None

    def remove(self) -> None:
        index = self.index()
        if index is None:
            return
        if QMessageBox.question(self, '마일리지 행 삭제',
                                '로컬 표에서만 삭제합니다. Concur와 지도 파일은 삭제하지 않습니다. 계속할까요?') != QMessageBox.Yes:
            return
        rows = deepcopy(self.book.rows)
        del rows[index]
        self.book.commit_rows(rows)
        self.render()

    def undo(self) -> None:
        self.book.undo()
        self.render()

    def redo(self) -> None:
        self.book.redo()
        self.render()

    def save(self) -> bool:
        try:
            self.book.save()
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, '마일리지 저장', str(exc))
            return False
        self.render()
        return True

    def confirm_close(self) -> bool:
        if not self.book.dirty:
            return True
        answer = QMessageBox.question(self, '마일리지 저장', '마일리지 표의 변경도 저장할까요? 카드 경비와 별도 파일입니다.',
                                      QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
        if answer == QMessageBox.Yes:
            return self.save()
        return answer == QMessageBox.No

    def preview(self):
        index = self.index()
        if index is None:
            return None
        try:
            path = self.book.check_image(self.book.rows[index])
            return _show(MapPreview(path, self))
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, '지도 이미지', str(exc))
            return None
