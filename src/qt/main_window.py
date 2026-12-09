"""첫 화면: 왼쪽 단계 표시줄 + 작업 공간 / 결과 기록 / 상세 로그.

단계를 돌리는 방법과 문구는 src.gui 와 같다. 바뀐 것은 화면뿐이다.
아직 옮기지 않은 창(작업지 편집, 참석자 관리, AI)은 legacy.py 로 기존 Tk 창을 띄운다.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtGui import QAction, QFont
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QProgressBar, QScrollArea, QStackedWidget, QVBoxLayout,
    QWidget,
)

from .. import paths, settings
from ..calendar_input import checked_period, initial_period
from ..calendar_widgets import date_text, period_preset
from ..date_input import parse_date
from . import legacy, overview
from .runner import StepRunner
from .theme import DOT, QSS, FONT, button, card, chip, label, set_chip
from .widgets import ConfirmDialog, DateField, FormatsDialog, LogView, ResultsPage

ROOT = Path(__file__).resolve().parents[2]


def _module(name: str, quiet: bool = False):
    from ..gui import _module as load  # 파일 잠김 재시도를 같이 쓴다
    return load(name, quiet)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f'Auto-Concur · 코드 {paths.stamp()}')
        self.cfg = settings.load()
        self.child: QProcess | None = None
        self.runner = StepRunner(self)
        self.runner.log.connect(lambda text: self.log.append(text))
        self.runner.note.connect(lambda text: self.log.append(text, emphasis=True))
        self.runner.ask.connect(self._on_ask)
        self.runner.confirm.connect(self._on_confirm)
        self.runner.finished.connect(self._on_finished)
        self.action_buttons, self.inputs = [], []
        self._refresh_timer = QTimer(self, singleShot=True, interval=250)
        self._refresh_timer.timeout.connect(self.refresh)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._sidebar())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._workspace())
        self.results = ResultsPage(self.results_folder)
        self.pages.addWidget(self.results)
        self.log = LogView()
        self.pages.addWidget(self.log)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(central)

        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1200, screen.width() - 40), min(820, screen.height() - 60))
        self.log.append(f'코드 기준: {paths.stamp()}\n기존 작업지가 있으면 다시 생성하지 않고 ② 경비 입력에서 열 수 있습니다.\n')
        self.refresh()
        from ..gui import _preload
        _preload()

    # --- 화면 구성 ------------------------------------------------------------
    def _sidebar(self) -> QFrame:
        side = card('sidebar')
        side.setFixedWidth(232)
        box = QVBoxLayout(side)
        box.setContentsMargins(16, 22, 16, 16)
        box.addWidget(label('Auto-Concur', 'brand'))
        self.period_label = label('', wrap=True)
        box.addWidget(self.period_label)
        box.addSpacing(22)
        self.step_rows = {}
        for number, key in enumerate(('prepare', 'entry', 'apply', 'results'), 1):
            row = QFrame()
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 8, 10, 8)
            dot = label(str(number))
            dot.setFixedSize(24, 24)
            dot.setAlignment(Qt.AlignCenter)
            name = label('')
            line.addWidget(dot)
            line.addWidget(name, 1)
            box.addWidget(row)
            self.step_rows[key] = (row, dot, name, number)
        box.addStretch(1)
        self.nav = QButtonGroup(self)
        for index, text in enumerate(('작업 공간', '결과 기록', '상세 로그')):
            b = button(text, 'nav', slot=lambda _=False, i=index: self.show_page(i))
            b.setCheckable(True)
            b.setChecked(index == 0)
            self.nav.addButton(b, index)
            box.addWidget(b)
        tools = button('설정 · 도구', 'nav')
        self.tools_menu = QMenu(tools)
        self.tools_menu.aboutToShow.connect(self._fill_tools)
        tools.setMenu(self.tools_menu)
        box.addWidget(tools)
        self.action_buttons.append(tools)
        return side

    def _fill_tools(self) -> None:
        from .. import secret_store
        menu = self.tools_menu
        menu.clear()
        entries = [('Concur 표시 서식', self.show_formats),
                   ('자주 쓰는 추가 참석자 관리', lambda: self.open_legacy('favorites')),
                   None,
                   ('AI 설정', lambda: self.open_legacy('ai-settings'))]
        if secret_store.load():  # AI 기능은 이 PC에 Bedrock 키가 있을 때만
            entries.append(('프로젝트 관리', lambda: self.open_legacy('projects')))
        entries += [None, ('경비유형 코드 확인', self.step_list_types), ('숙박비 목록 확인', self.step_list_lodging)]
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            action = QAction(entry[0], menu)
            action.triggered.connect(entry[1])
            menu.addAction(action)

    def _workspace(self) -> QScrollArea:
        page = QWidget()
        page.setObjectName('page')
        box = QVBoxLayout(page)
        box.setContentsMargins(32, 26, 32, 26)
        box.setSpacing(16)
        box.addWidget(label('작업 공간', 'h1'))
        self.folder_label = label('', 'sub', wrap=True)
        box.addWidget(self.folder_label)
        # 실행 중·확인 대기·종료 결과만 보인다. 평소 안내는 '다음 할 일' 카드가 한다.
        self.status_label = label('', 'status', wrap=True)
        self.status_label.hide()
        box.addWidget(self.status_label)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # 완료율을 지어내지 않는다
        self.progress.setTextVisible(False)
        self.progress.hide()
        box.addWidget(self.progress)

        box.addWidget(self._settings_card())

        nxt = card('nextcard')
        line = QHBoxLayout(nxt)
        line.setContentsMargins(22, 18, 22, 18)
        texts = QVBoxLayout()
        texts.addWidget(label('다음 할 일', 'sub'))
        self.next_title = label('', wrap=True)
        self.next_title.setStyleSheet('font-size:12.5pt; font-weight:bold;')
        texts.addWidget(self.next_title)
        self.next_detail = label('', 'sub', wrap=True)
        texts.addWidget(self.next_detail)
        line.addLayout(texts, 1)
        self.next_button = button('', 'primary', slot=self.do_next)
        line.addWidget(self.next_button)
        self.action_buttons.append(self.next_button)
        box.addWidget(nxt)

        tiles = QGridLayout()
        tiles.setSpacing(14)
        self.tiles = {}
        for i, (key, name, color) in enumerate((('total', '카드 전표', '#111827'), ('filled', '입력 있음', '#166534'),
                                                ('receipt_only', '영수증만', '#92400e'), ('mileage', '차량 마일리지', '#1e40af'))):
            tile = card()
            inner = QVBoxLayout(tile)
            inner.setContentsMargins(18, 14, 18, 14)
            inner.addWidget(label(name, 'sub'))
            value = label('')
            value.setProperty('color', color)
            inner.addWidget(value)
            tiles.addWidget(tile, 0, i)
            self.tiles[key] = value
        box.addLayout(tiles)

        steps = card()
        inner = QVBoxLayout(steps)
        inner.setContentsMargins(20, 16, 20, 16)
        inner.setSpacing(10)
        inner.addWidget(label('단계별 작업', 'section'))
        specs = {
            'prepare': ('① 전표 준비', [('전표 다운로드', self.step_download), ('작업지 생성', self.step_organize)]),
            'entry': ('② 경비 입력', [('작업지 열기', self.edit_worksheet)]),
            'apply': ('③ Concur 반영', [('카드 + 마일리지 Concur 반영', self.step_update)]),
            'results': ('④ 결과 확인', [('검증 기록 보기', lambda: self.show_page(1)), ('상세 로그', lambda: self.show_page(2))]),
        }
        self.step_cards = {}
        for i, (key, (title, actions)) in enumerate(specs.items()):
            if i:
                rule = QFrame()
                rule.setFixedHeight(1)
                rule.setStyleSheet('background:#f0f1f3;')
                inner.addWidget(rule)
            row = QHBoxLayout()
            name = label(title)
            name.setFixedWidth(130)
            name.setStyleSheet('font-weight:bold;')
            row.addWidget(name)
            state = chip('대기')
            state.setFixedWidth(76)
            row.addWidget(state)
            row.addSpacing(12)
            detail = label('', 'sub', wrap=True)
            row.addWidget(detail, 1)
            for text, slot in actions:
                b = button(text, slot=slot)
                row.addWidget(b)
                if key != 'results':
                    self.action_buttons.append(b)
            inner.addLayout(row)
            self.step_cards[key] = (state, detail)
        box.addWidget(steps)
        box.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(page)
        return scroll

    def _settings_card(self) -> QFrame:
        box = card()
        grid = QGridLayout(box)
        grid.setContentsMargins(20, 16, 20, 16)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.addWidget(label('작업 설정', 'section'), 0, 0, 1, 3)
        grid.addWidget(label('전표 폴더'), 1, 0)
        self.folder = QLineEdit(str(paths.folder(self.cfg.get('downloads_dir') or '')))
        self.folder.textChanged.connect(self.schedule_refresh)
        grid.addWidget(self.folder, 1, 1)
        pick = button('찾아보기', slot=self.pick_folder)
        grid.addWidget(pick, 1, 2)
        self.inputs.append(self.folder)
        self.action_buttons.append(pick)

        grid.addWidget(label('조회 기간'), 2, 0)
        period = QHBoxLayout()
        first, last = initial_period(self.cfg)
        self.from_date, self.to_date = DateField(first), DateField(last)
        for field in (self.from_date, self.to_date):
            field.changed.connect(self.schedule_refresh)
            self.inputs.extend([field.edit, field.pick])
        period.addWidget(self.from_date)
        period.addWidget(label('~'))
        period.addWidget(self.to_date)
        period.addSpacing(10)
        for name in ('지난달', '이번 달', '최근 7일', '오늘'):
            b = button(name, 'link', slot=lambda _=False, n=name: self.set_period(n))
            period.addWidget(b)
            self.inputs.append(b)
        period.addStretch(1)
        grid.addLayout(period, 2, 1, 1, 2)

        grid.addWidget(label('기본 참석자'), 3, 0)
        self.attendee = QLineEdit(str(self.cfg.get('attendee_default', '')))
        self.attendee.setPlaceholderText('여러 명: 쉼표로 구분')
        grid.addWidget(self.attendee, 3, 1, 1, 2)
        self.inputs.append(self.attendee)

        grid.addWidget(label('앞 N건만'), 4, 0)
        limit_row = QHBoxLayout()
        self.limit = QLineEdit()
        self.limit.setFixedWidth(64)
        limit_row.addWidget(self.limit)
        limit_row.addWidget(label('선택 · 빈칸이면 전체 처리. 작업 종류별로 앞 N건씩 적용됩니다.', 'sub'))
        limit_row.addStretch(1)
        grid.addLayout(limit_row, 4, 1, 1, 2)
        self.inputs.append(self.limit)
        grid.setColumnStretch(1, 1)
        return box

    # --- 상태 표시 ------------------------------------------------------------
    def schedule_refresh(self) -> None:
        self._refresh_timer.start()

    def refresh(self) -> None:
        folder = self.work_folder(quiet=True)
        state = overview.load(folder, self.cfg)
        first, last = self.from_date.value(), self.to_date.value()
        self.period_label.setText(f'{date_text(first, ".")} – {date_text(last, ".")}' if first and last else '조회 기간 확인 필요')
        if folder is None:
            self.folder_label.setText('이번 작업 폴더: 조회 기간을 확인해 주세요')
        elif folder.is_dir():
            self.folder_label.setText(f'이번 작업 폴더 (있음 · 이어서 작업): {folder}')
        else:
            self.folder_label.setText(f'이번 작업 폴더 (없음 · 전표 다운로드 때 새로 만듭니다): {folder}')
        for step in state.steps():
            row, dot, name, number = self.step_rows[step.key]
            active = step.state in (overview.ACTIVE, overview.REVIEW)
            row.setStyleSheet('background:#1f2937; border-radius:8px;' if active else '')
            dot.setText('✓' if step.state == overview.DONE else '!' if step.state == overview.REVIEW else str(number))
            dot.setStyleSheet(f'background:{DOT[step.state]}; color:white; border-radius:12px; font-weight:bold;')
            name.setText(step.name)
            name.setToolTip(f'{step.state} · {step.detail}')
            name.setStyleSheet(f'color:{"#9ca3af" if step.state == overview.WAIT else "white"};'
                               f' font-weight:{"bold" if active else "normal"};')
            chip_label, detail = self.step_cards[step.key]
            set_chip(chip_label, step.state)
            detail.setText(step.detail)
        values = {'total': (state.total, '건'), 'filled': (state.filled, '건'),
                  'receipt_only': (state.receipt_only, '건'), 'mileage': (state.mileage, '건 저장됨')}
        for key, (number, unit) in values.items():
            tile = self.tiles[key]
            tile.setText(f"<span style='font-size:22pt; font-weight:bold; color:{tile.property('color')}'>{number}</span>"
                         f" <span style='color:#6b7280'>{unit}</span>")
        self.next_action = state.next_action()
        self.next_title.setText(self.next_action.title)
        self.next_detail.setText(self.next_action.detail)
        self.next_button.setText(f'{self.next_action.label}  →' if self.next_action.label else '')
        self.next_button.setVisible(bool(self.next_action.action))
        if self.pages.currentWidget() is self.results:
            self.results.reload()

    def show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.nav.button(index).setChecked(True)
        if index == 1:
            self.results.reload()

    def set_busy(self, busy: bool, message: str) -> None:
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        self.progress.setVisible(busy)
        for widget in self.action_buttons + self.inputs:
            widget.setEnabled(not busy)
        if busy:
            self.show_page(2)

    # --- 입력 ----------------------------------------------------------------
    def set_period(self, name: str) -> None:
        first, last = period_preset(name)
        self.from_date.set_text(date_text(first, '.'))
        self.to_date.set_text(date_text(last, '.'))

    def pick_folder(self) -> None:
        here = Path(self.folder.text().strip() or paths.base())
        if not here.is_dir():
            here = paths.base()
        chosen = QFileDialog.getExistingDirectory(self, '전표 폴더 선택', str(here))
        if chosen:
            self.folder.setText(str(Path(chosen)))

    def work_folder(self, quiet: bool = False) -> Path | None:
        from ..work_folder import resolve
        base = paths.folder(self.folder.text().strip())
        try:
            first, last = checked_period(self.from_date.text(), self.to_date.text())
        except ValueError as exc:
            if not quiet:
                QMessageBox.critical(self, '조회 기간 확인', str(exc))
            return None
        return resolve(base, parse_date(first), parse_date(last))

    def results_folder(self) -> Path:
        return self.work_folder(quiet=True) or paths.folder(self.folder.text().strip())

    def save(self) -> None:
        self.cfg['downloads_dir'] = self.folder.text().strip()
        self.cfg['attendee_default'] = self.attendee.text().strip()
        self.cfg['period_from'] = self.from_date.text()
        self.cfg['period_to'] = self.to_date.text()
        settings.save(self.cfg)

    def _limit(self) -> int | None:
        text = self.limit.text().strip()
        return int(text) if text.isdigit() else None

    # --- 단계 실행 ------------------------------------------------------------
    def _blocked(self) -> bool:
        if self.runner.busy:
            QMessageBox.information(self, '잠깐만요', '앞 단계가 아직 돌고 있습니다.')
            return True
        if self.child is not None:
            QMessageBox.information(self, '다른 창이 열려 있습니다', '열려 있는 편집·설정 창을 먼저 닫아 주세요.')
            return True
        return False

    def _start(self, title: str, work, note: str = '') -> None:
        if self._blocked():
            return
        text = self.limit.text().strip()
        if text and (not text.isascii() or not text.isdecimal() or int(text) < 1):
            QMessageBox.critical(self, '처리 건수 확인', '앞 N건에는 1 이상의 정수를 입력하세요. 전체 처리는 빈칸으로 두세요.')
            return
        try:
            self.save()
        except OSError as exc:
            self.log.append(f'\n(설정을 저장하지 못했습니다: {exc}\n 이번 실행에는 창의 값을 씁니다.)\n')
        self.set_busy(True, title + ' · 진행 중 (실제 완료율은 아직 확인되지 않았습니다)')
        self.log.append(f"\n{'=' * 60}\n{title}\n{'=' * 60}\n")
        self.runner.start(title, work, note)

    def _on_ask(self, payload) -> None:
        message, done = payload
        self.status_label.setText('사용자 확인 대기 · 안내창을 확인하세요.')
        self.raise_()
        self.activateWindow()
        QMessageBox.information(self, '확인', message)
        self.status_label.setText('작업을 계속 진행합니다.')
        done.set()

    def _on_confirm(self, payload) -> None:
        message, action, done, answer = payload
        self.status_label.setText('리포트 확인 대기 · 대상과 건수를 확인한 뒤 시작하세요.')
        self.raise_()
        self.activateWindow()
        value = ConfirmDialog(message, action, self).exec() == ConfirmDialog.Accepted
        self.status_label.setText('작업을 계속 진행합니다.' if value else '반영 취소를 처리합니다.')
        answer.append(value)
        done.set()

    def _on_finished(self, text: str) -> None:
        self.log.append(text)
        self.set_busy(False, text.strip())
        self.refresh()

    def step_download(self) -> None:
        try:
            from_date, to_date = checked_period(self.from_date.text(), self.to_date.text())
        except ValueError as exc:
            QMessageBox.critical(self, '조회 기간 확인', str(exc))
            return
        folder = self.work_folder()
        if folder is None:
            return
        limit = self._limit()

        def work():
            print(f'작업 폴더: {folder}')
            download_slips = _module('download_slips')
            return download_slips.download(download_slips._norm_date(from_date), download_slips._norm_date(to_date),
                                           folder, limit)
        self._start('전표 다운로드', work, '다음: ① 전표 준비의 [작업지 생성]을 눌러 주세요.')

    def step_organize(self) -> None:
        folder = self.work_folder()
        if folder is None:
            return

        def work():
            print(f'작업 폴더: {folder}')
            return _module('organize').organize(folder, True)
        self._start('작업지 생성', work,
                    '다음: [작업 공간]으로 돌아가 ② 경비 입력의 [작업지 열기]를 눌러 주세요.\n'
                    '      빈칸은 Concur 값을 그대로 두며 영수증이 없는 경비에는 영수증만 첨부합니다.\n'
                    '      입력 창의 [저장 후 반영 대상 확인]을 누르면 Concur 반영으로 이어집니다.')

    def step_update(self) -> None:
        """카드 경비와 저장된 마일리지를 한 Concur 세션에서 이어 처리한다."""
        folder = self.work_folder()
        if folder is None:
            return
        limit = self._limit()

        def work():
            print(f'작업 폴더: {folder}')
            update_concur = _module('update_concur')
            return update_concur.run(folder, True, int(self.cfg['date_tolerance_days']), limit,
                                     update_concur.pick_sheet(folder, None), cfg=dict(self.cfg))
        self._start('Concur 반영', work, 'Concur 화면에서 결과를 확인해 주세요. 실패한 건이 있으면 위 기록에 남아 있습니다.')

    def step_list_types(self) -> None:
        self._start('경비유형 코드 확인', lambda: _module('fix_expenses').run(False, None, True))

    def step_list_lodging(self) -> None:
        self._start('숙박비 목록 확인', lambda: _module('fix_expenses').run(False, None, False, None, True))

    def do_next(self) -> None:
        action = getattr(self, 'next_action', None)
        handler = {'download': self.step_download, 'organize': self.step_organize,
                   'editor': self.edit_worksheet, 'results': lambda: self.show_page(1)}.get(action and action.action)
        if handler:
            handler()

    # --- 아직 Tk 인 창 ---------------------------------------------------------
    def edit_worksheet(self) -> None:
        from ..update_concur import pick_sheet
        folder = self.work_folder()
        if folder is None:
            return
        source = pick_sheet(folder, None)
        if source is None:
            QMessageBox.information(self, '작업지 없음', f'이 달의 작업 폴더에 작업지가 없습니다.\n{folder}\n\n'
                                    '조회 기간이 맞는지 보고, 맞으면 ① 전표 준비의 [전표 다운로드] → [작업지 생성]부터 해 주세요.')
            return
        self.open_legacy('editor', str(source), self.attendee.text().strip())

    def show_formats(self) -> None:
        FormatsDialog(self.cfg, self).exec()

    def open_legacy(self, kind: str, *args: str) -> None:
        if self._blocked():
            return
        try:
            self.save()
        except OSError:
            pass  # 창의 값은 넘기는 인자로 전달된다
        process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert('PYTHONUTF8', '1')
        process.setProcessEnvironment(env)
        process.setWorkingDirectory(str(ROOT))
        if getattr(sys, 'frozen', False):
            process.setProgram(sys.executable)
            process.setArguments(['--legacy', kind, *args])
        else:
            process.setProgram(sys.executable)
            process.setArguments(['-m', 'src.qt', '--legacy', kind, *args])
        process.finished.connect(lambda code, _status, k=kind: self._legacy_closed(k, code))
        self.child = process
        self.set_busy(True, '다른 창에서 작업 중입니다 · 그 창을 닫으면 이어서 진행합니다.')
        self.progress.hide()
        self.pages.setCurrentIndex(0)
        self.nav.button(0).setChecked(True)
        process.start()

    def _legacy_closed(self, kind: str, code: int) -> None:
        process, self.child = self.child, None
        error = bytes(process.readAllStandardError()).decode('utf-8', 'replace').strip() if process else ''
        if process is not None:
            process.deleteLater()
        self.cfg = settings.load()  # AI 설정 등 다른 창이 바꾼 설정을 다시 읽는다
        self.set_busy(False, '')
        self.refresh()
        if code == legacy.FAILED or (code not in (0, legacy.RUN_REQUESTED)):
            QMessageBox.critical(self, '창을 열지 못했습니다', error or f'종료 코드 {code}')
        elif code == legacy.RUN_REQUESTED and kind == 'editor':
            self.step_update()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 이름
        if self.runner.busy:
            QMessageBox.information(self, '작업 진행 중', '반영 중 강제 종료하면 저장 결과를 확정할 수 없습니다. 현재 작업이 끝난 뒤 닫아 주세요.')
            event.ignore()
            return
        if self.child is not None:
            QMessageBox.information(self, '다른 창이 열려 있습니다', '열려 있는 편집·설정 창을 먼저 닫아 주세요.')
            event.ignore()
            return
        event.accept()


def create_app(argv: list[str]) -> QApplication:
    app = QApplication.instance() or QApplication(argv)
    app.setStyle('Fusion')
    app.setFont(QFont(FONT, 10))
    app.setStyleSheet(QSS)
    return app


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if len(argv) > 2 and argv[1] == '--legacy':
        return legacy.run(argv[2], argv[3:])
    from .. import console
    console.setup()
    app = create_app(argv)
    window = MainWindow()
    window.show()
    return app.exec()
