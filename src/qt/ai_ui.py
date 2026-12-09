"""AI 빈칸 채우기 화면(PySide6): AI 설정(내 API 키) · 프로젝트 관리 · 채우기 창.

규칙은 기존 Tk 창(src/ai_ui.py)과 같다. 키는 이 PC의 내 Windows 계정에만 저장하고,
AI 제안은 빈칸에만 넣으며, 프로젝트는 AI가 아니라 프로그램(ai_plan)이 정한다.
Bedrock 호출은 작업 스레드에서 돌리고, 결과는 창 스레드의 타이머가 받아서 화면에 쓴다.

AIFill 은 작업지 화면(host)에 아래만 기대한다 (Tk 편집창 내부를 모른다):

    class AIHost(Protocol):
        cfg: dict                     # 편집창의 설정 사본
        folder: Path                  # 그 기간 작업 폴더 (ai-plan.json 이 있는 곳)
        plan: ai_plan.Plan            # 현재 계획 (refresh_projects 에서 host 가 다시 읽는다)
        def rows(self) -> list[dict]: ...                     # 저장 안 한 입력까지 포함한 현재 줄
        def target_rows(self, selected_only: bool) -> list[int] | None: ...  # None = 고른 줄 없음
        def apply_ai(self, values: dict[int, dict[str, str]]) -> int: ...   # 빈칸에만, 되돌리기 한 번, 넣은 칸 수
        def refresh_projects(self) -> None: ...               # 이 창에서 계획·프로젝트 목록을 바꾼 뒤
        def settings_saved(self, values: dict) -> None: ...   # AI 설정에서 리전·모델을 저장한 뒤
"""
from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Protocol

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QDialog, QGridLayout, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QMessageBox, QRadioButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from .. import ai_fill, ai_plan, projects, secret_store, settings, taxi_route
from .theme import button, label
from .widgets import DateField

REGIONS = ["ap-northeast-2", "ap-northeast-1", "us-east-1", "us-west-2", "eu-central-1", "eu-west-1"]
MUTED, GREEN, AMBER, RED = '#536273', '#14634b', '#8a5a00', '#a52834'
NO_PROJECT = '(프로젝트 없음)'


class AIHost(Protocol):
    cfg: dict
    folder: Path
    plan: ai_plan.Plan

    def rows(self) -> list[dict]: ...
    def target_rows(self, selected_only: bool) -> list[int] | None: ...
    def apply_ai(self, values: dict[int, dict[str, str]]) -> int: ...
    def refresh_projects(self) -> None: ...
    def settings_saved(self, values: dict) -> None: ...


def _paint(widget: QLabel, text: str, color: str | None = None) -> None:
    widget.setText(text)
    widget.setStyleSheet(f'color:{color};' if color else '')


def run_in_background(owner: QWidget, work, done, interval: int = 50) -> QTimer:
    """work() 를 스레드에서 돌리고, 끝나면 창 스레드에서 done(결과, 예외).

    작업 스레드는 화면을 만지지 않고 상자에 결과만 넣는다. 창의 타이머가 상자를 보다가
    결과가 오면 done 을 부른다. 창이 닫혀 타이머가 멈추면(또는 지워지면) 결과는 버린다.
    """
    box: queue.Queue = queue.Queue()

    def runner():
        try:
            box.put((work(), None))
        except Exception as exc:  # 화면에 보여 준다
            box.put((None, exc))

    timer = QTimer(owner)
    timer.setInterval(interval)

    def poll():
        try:
            result, error = box.get_nowait()
        except queue.Empty:
            return
        timer.stop()
        timer.deleteLater()
        done(result, error)
    timer.timeout.connect(poll)
    threading.Thread(target=runner, daemon=True).start()
    timer.start()
    return timer


def _muted(text: str) -> QLabel:
    widget = label(text, wrap=True)
    widget.setStyleSheet(f'color:{MUTED};')
    return widget


class AISettings(QDialog):
    """내 Bedrock API 키·리전·모델. 키는 이 PC의 내 Windows 계정에만 저장된다."""

    def __init__(self, cfg: dict, parent=None, on_saved=None, on_key=None) -> None:
        super().__init__(parent)
        # on_key: 키를 저장·지운 뒤 부른다 - 키가 있을 때만 AI 기능이 보이므로 화면을 다시 그린다.
        self.cfg, self.on_saved, self.on_key = cfg, on_saved, on_key
        self.setWindowTitle('AI 설정 · Bedrock')
        self.setMinimumWidth(640)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.setSpacing(8)
        box.addWidget(label(
            '사람마다 자기 Amazon Bedrock API 키를 넣어 씁니다.\n'
            '키는 이 PC의 내 Windows 계정에만 암호화해 저장하고, 프로그램 폴더에는 남기지 않습니다. '
            '프로그램을 나눠 줘도 키는 같이 가지 않습니다.\n'
            '키 받는 곳: AWS 콘솔 → Amazon Bedrock → API keys (회사 AWS 관리자에게 문의)', wrap=True))
        box.addSpacing(6)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.addWidget(label('API 키'), 0, 0)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText('Bedrock API 키 붙여넣기')
        grid.addWidget(self.key, 0, 1)
        keys = QHBoxLayout()
        keys.setSpacing(4)
        keys.addWidget(button('키 저장', slot=self.save_key))
        keys.addWidget(button('키 지우기', slot=self.clear_key))
        grid.addLayout(keys, 0, 2)
        self.saved = _muted('')
        grid.addWidget(self.saved, 1, 1, 1, 2)
        grid.addWidget(label('리전'), 2, 0)
        self.region = QComboBox()
        self.region.setEditable(True)
        self.region.addItems(REGIONS)
        self.region.setCurrentText(cfg.get('ai_region') or ai_fill.DEFAULT_REGION)
        self.region.setMinimumWidth(220)
        grid.addWidget(self.region, 2, 1, Qt.AlignLeft)
        grid.addWidget(label('모델'), 3, 0)
        labels = [text for _, text in ai_fill.MODELS]
        self.model = QComboBox()
        self.model.addItems(labels)
        self.model.setCurrentText(dict(ai_fill.MODELS).get(cfg.get('ai_model'), labels[0]))
        self.model.setMinimumWidth(260)
        grid.addWidget(self.model, 3, 1, Qt.AlignLeft)
        box.addLayout(grid)
        box.addWidget(_muted('키를 만든 리전과 같아야 합니다. 회사에서 쓸 수 있는 모델이 아니면 연결 테스트에서 알려 줍니다.'))
        self.result = label('', wrap=True)
        self.result.setMinimumHeight(40)
        box.addWidget(self.result)
        box.addStretch(1)
        foot = QHBoxLayout()
        self.test_button = button('연결 테스트', slot=self.test)
        foot.addWidget(self.test_button)
        foot.addStretch(1)
        foot.addWidget(button('리전·모델 저장', slot=self.save_options))
        close = button('닫기', slot=self.reject)
        close.setAutoDefault(False)
        foot.addWidget(close)
        box.addLayout(foot)
        self.show_saved()

    def model_id(self) -> str:
        return next((m for m, text in ai_fill.MODELS if text == self.model.currentText()), ai_fill.DEFAULT_MODEL)

    def show_saved(self) -> None:
        stored = secret_store.load()
        self.saved.setText(f'저장된 키: {secret_store.hint(stored)}' if stored else '저장된 키 없음')

    def save_key(self) -> None:
        try:
            secret_store.save(self.key.text())
        except (ValueError, OSError) as exc:
            _paint(self.result, str(exc), RED)
            return
        self.key.clear()
        self.show_saved()
        _paint(self.result, '키를 저장했습니다. [연결 테스트]로 확인해 보세요. '
                            '열려 있는 작업지 화면은 다시 열어야 AI 기능이 보입니다.', GREEN)
        if self.on_key:
            self.on_key()

    def clear_key(self) -> None:
        if QMessageBox.question(self, '키 지우기', '이 PC에 저장된 Bedrock API 키를 지울까요?') == QMessageBox.Yes:
            secret_store.clear()
            self.show_saved()
            if self.on_key:
                self.on_key()

    def save_options(self) -> None:
        values = {'ai_region': self.region.currentText().strip() or ai_fill.DEFAULT_REGION, 'ai_model': self.model_id()}
        try:
            cfg = settings.load()
            cfg.update(values)
            settings.save(cfg)
        except (OSError, SystemExit) as exc:
            _paint(self.result, f'설정을 저장하지 못했습니다: {exc}', RED)
            return
        self.cfg.update(values)
        if self.on_saved:
            self.on_saved(values)
        _paint(self.result, '리전·모델을 저장했습니다.', GREEN)

    def test(self) -> None:
        key = self.key.text().strip() or secret_store.load()
        region, model = self.region.currentText().strip(), self.model_id()
        self.test_button.setEnabled(False)
        _paint(self.result, 'Bedrock 에 묻는 중…', MUTED)

        def done(served, error):
            self.test_button.setEnabled(True)
            if error:
                _paint(self.result, f'연결 실패: {error}', RED)
            else:
                _paint(self.result, f'연결 성공 · {served}', GREEN)
        self.worker = run_in_background(self, lambda: ai_fill.test(key, region, model), done)


class ProjectManager(QDialog):
    """AI가 목적·코멘트에 넣을 프로젝트명. 메모에는 고객사·현장·기간 같은 단서를 적는다."""

    def __init__(self, parent=None, on_saved=None) -> None:
        super().__init__(parent)
        self.on_saved = on_saved
        self.rows = projects.load()
        self.editing: int | None = None
        self.setWindowTitle('프로젝트 관리')
        self.resize(680, 560)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.setSpacing(8)
        box.addWidget(label(
            '여기 적은 프로젝트명이 AI 제안의 비즈니스목적·코멘트 문장에 들어갑니다. '
            '메모에는 고객사, 현장, 기간처럼 경비와 프로젝트를 잇는 단서를 적어 두세요.', wrap=True))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['프로젝트명', '출장지 (택시 코멘트에 들어감)', '메모 (고객사 등)'])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for column, width in enumerate((170, 210, 220)):
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.select)
        box.addWidget(self.table, 1)
        form = QGridLayout()
        form.setHorizontalSpacing(8)
        form.setColumnStretch(1, 1)
        self.name, self.site, self.note = QLineEdit(), QLineEdit(), QLineEdit()
        for row, (title, edit) in enumerate((('프로젝트명', self.name), ('출장지', self.site), ('메모', self.note))):
            form.addWidget(label(title), row, 0)
            form.addWidget(edit, row, 1)
        box.addLayout(form)
        box.addWidget(_muted('출장지 예: A사 평택 공장 → 택시 코멘트가 "택시 (집 → A사 평택 공장)"처럼 됩니다.'))
        actions = QHBoxLayout()
        for text, slot in (('새 프로젝트', self.new), ('추가 / 수정', self.upsert), ('선택 삭제', self.remove)):
            actions.addWidget(button(text, slot=slot))
        actions.addStretch(1)
        actions.addWidget(button('목록 저장', 'primary', slot=self.save))
        close = button('닫기', slot=self.reject)
        close.setAutoDefault(False)
        actions.addWidget(close)
        box.addLayout(actions)
        self.error = label('', wrap=True)
        self.error.setStyleSheet(f'color:{RED};')
        box.addWidget(self.error)
        self.render()

    def render(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            for c, value in enumerate((row['name'], row.get('site', ''), row['note'])):
                self.table.setItem(r, c, QTableWidgetItem(value))
        self.table.clearSelection()
        self.table.blockSignals(False)

    def select(self) -> None:
        chosen = self.table.selectionModel().selectedRows()
        if chosen and chosen[0].row() < len(self.rows):
            self.editing = chosen[0].row()
            row = self.rows[self.editing]
            self.name.setText(row['name'])
            self.site.setText(row.get('site', ''))
            self.note.setText(row['note'])

    def new(self) -> None:
        self.editing = None
        for edit in (self.name, self.site, self.note):
            edit.clear()
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.blockSignals(False)

    def upsert(self) -> bool:
        rows = list(self.rows)
        value = {'name': self.name.text(), 'site': self.site.text(), 'note': self.note.text()}
        if self.editing is None:
            rows.append(value)
        else:
            rows[self.editing] = value
        try:
            self.rows = projects.clean(rows)
        except ValueError as exc:
            self.error.setText(str(exc))
            return False
        self.error.setText('[목록 저장]을 누르면 다음에도 남습니다.')
        self.render()
        self.new()
        return True

    def remove(self) -> None:
        if self.editing is not None:
            del self.rows[self.editing]
            self.render()
            self.new()

    def save(self) -> None:
        if self.name.text().strip() and not self.upsert():
            return
        try:
            self.rows = projects.save(self.rows)
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))
            return
        if self.on_saved:
            self.on_saved()
        self.accept()


class AIFill(QDialog):
    """AI로 빈칸 채우기. 처음 보는 사람도 위에서 아래로 ①②③만 따라 하면 되게 만든다.

    ① 이 기간의 프로젝트 하나 (대부분 여기서 끝)
    ② 날짜마다 다르면 일정 추가 (선택)
    ③ 몇 줄이 어느 프로젝트로 들어가는지 보고 제안 받기

    모달이 아니어도 된다: 열어 둔 채 표에서 줄을 고르고 [표에서 골라 둔 줄만]을 쓸 수 있게,
    창이 다시 활성화될 때마다 키 안내와 미리보기를 새로 그린다.
    """

    def __init__(self, host: AIHost, parent=None) -> None:
        super().__init__(parent)
        self.host = host
        self.folder = Path(host.folder)
        self.plan = ai_plan.Plan.load(self.folder)
        self.worker: QTimer | None = None
        self.setWindowTitle('AI로 빈칸 채우기')
        self.setMinimumWidth(730)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 16, 22, 14)
        outer.setSpacing(4)

        # 키가 없으면 맨 위에서 바로 알려 준다
        self.banner = QWidget()
        banner = QHBoxLayout(self.banner)
        banner.setContentsMargins(12, 8, 8, 8)
        self.banner.setObjectName('aibanner')
        self.banner.setStyleSheet('QWidget#aibanner { background:#fff7e6; border:1px solid #f5d9a6; border-radius:8px; }')
        self.banner_text = label('AI 키가 아직 없습니다. 먼저 내 Bedrock API 키를 넣어 주세요.', wrap=True)
        self.banner_text.setStyleSheet(f'color:{AMBER}; background:transparent; border:none;')
        banner.addWidget(self.banner_text, 1)
        banner.addWidget(button('AI 설정 열기', slot=self.open_settings))
        outer.addWidget(self.banner)
        outer.addSpacing(4)

        outer.addWidget(label('비어 있는 경비유형·비즈니스목적·코멘트를 AI가 채워 줍니다. 이미 적은 칸은 그대로 둡니다.', wrap=True))

        # ① ---------------------------------------------------------------
        self.step(outer, '①', '이 기간의 프로젝트')
        one = QHBoxLayout()
        one.setContentsMargins(26, 2, 0, 0)
        self.default_box = QComboBox()
        self.default_box.setMinimumWidth(260)
        self.default_box.activated.connect(lambda _=None: self.set_default())
        one.addWidget(self.default_box)
        one.addWidget(button('새 프로젝트…', slot=self.new_project))
        one.addWidget(button('목록 관리', slot=self.manage_projects))
        one.addStretch(1)
        outer.addLayout(one)
        self.hint(outer, '날짜를 따로 넣지 않은 경비는 모두 이 프로젝트로 씁니다. 프로젝트가 하나뿐이면 여기서 끝입니다.')

        # ② ---------------------------------------------------------------
        self.step(outer, '②', '날짜마다 프로젝트가 다르면 (아니면 건너뛰세요)')
        two = QHBoxLayout()
        two.setContentsMargins(26, 2, 0, 0)
        first_day = self.first_day()
        self.start = DateField(first_day, self, separator='-')
        self.start.edit.setToolTip('일정 시작일')
        self.end = DateField(first_day, self, separator='-')
        self.end.edit.setToolTip('일정 종료일')
        two.addWidget(self.start)
        two.addWidget(label('~'))
        two.addWidget(self.end)
        two.addSpacing(6)
        self.period_box = QComboBox()
        self.period_box.setMinimumWidth(170)
        two.addWidget(self.period_box)
        two.addWidget(button('일정 추가', slot=self.add_period))
        two.addStretch(1)
        outer.addLayout(two)
        lst = QHBoxLayout()
        lst.setContentsMargins(26, 4, 0, 0)
        self.periods = QTableWidget(0, 2)
        self.periods.setHorizontalHeaderLabels(['날짜', '프로젝트'])
        self.periods.verticalHeader().setVisible(False)
        self.periods.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.periods.setSelectionMode(QAbstractItemView.SingleSelection)
        self.periods.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.periods.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.periods.setColumnWidth(0, 210)
        self.periods.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.periods.verticalHeader().setDefaultSectionSize(26)
        self.periods.setFixedHeight(112)
        lst.addWidget(self.periods, 1)
        side = QVBoxLayout()
        side.addWidget(button('선택 삭제', slot=self.remove_period))
        side.addStretch(1)
        lst.addLayout(side)
        outer.addLayout(lst)
        self.hint(outer, '한두 줄만 다르면 경비 입력 표의 [프로젝트] 칸에서 바로 고르는 것이 더 쉽습니다.')

        # ③ ---------------------------------------------------------------
        self.step(outer, '③', 'AI가 채울 줄 확인')
        three = QVBoxLayout()
        three.setContentsMargins(26, 2, 0, 0)
        three.setSpacing(3)
        self.preview = label('', wrap=True)
        self.preview_project = label('', wrap=True)
        self.preview_taxi = label('', wrap=True)
        for widget in (self.preview, self.preview_project, self.preview_taxi):
            three.addWidget(widget)
        scope = QHBoxLayout()
        scope.setContentsMargins(0, 6, 0, 0)
        scope.addWidget(label('맡길 줄:'))
        self.scope = QButtonGroup(self)
        for text, value in (('빈칸이 남은 줄 전부', 'all'), ('표에서 골라 둔 줄만', 'selected')):
            radio = QRadioButton(text)
            radio.setProperty('scope', value)
            self.scope.addButton(radio)
            scope.addWidget(radio)
            if value == 'all':
                radio.setChecked(True)
        self.scope.buttonToggled.connect(lambda _b, on: on and self.show_preview())
        scope.addStretch(1)
        three.addLayout(scope)
        outer.addLayout(three)
        self.status = label('', wrap=True)
        outer.addSpacing(6)
        outer.addWidget(self.status)
        outer.addStretch(1)

        # [제안 받기]는 창 맨 아래 버튼 줄에 둔다 - 내용이 늘어나도 늘 보이게.
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 8, 0, 0)
        note = _muted('제안은 보라색 칸으로 들어갑니다. 확인하고 [작업지 저장]해야 반영되고, Ctrl+Z 한 번이면 모두 되돌립니다.')
        note.setMaximumWidth(440)
        foot.addWidget(note, 1)
        self.run_button = button('제안 받기', 'primary', slot=self.run)
        self.run_button.setDefault(True)  # Enter = 제안 받기 (Tk 와 같다)
        foot.addWidget(self.run_button)
        close = button('닫기', slot=self.reject)
        close.setAutoDefault(False)
        foot.addWidget(close)
        outer.addLayout(foot)
        self.bold(self.preview)

        self.projects_changed()
        self.refresh_key()

    # --- 모양 ---------------------------------------------------------------
    def step(self, box: QVBoxLayout, number: str, text: str) -> None:
        box.addSpacing(12)
        box.addWidget(label(f'{number}  {text}', 'section'))

    def hint(self, box: QVBoxLayout, text: str) -> None:
        widget = _muted(text)
        widget.setContentsMargins(26, 2, 0, 0)
        box.addWidget(widget)

    def bold(self, widget: QLabel) -> None:
        font = widget.font()
        font.setBold(True)
        widget.setFont(font)

    def first_day(self) -> str:
        days = sorted(str(r.get('거래일', ''))[:10] for r in self.host.rows() if r.get('거래일'))
        return days[0] if days else ''

    def scope_value(self) -> str:
        checked = self.scope.checkedButton()
        return checked.property('scope') if checked else 'all'

    def set_scope(self, value: str) -> None:
        for radio in self.scope.buttons():
            if radio.property('scope') == value:
                radio.setChecked(True)

    def fit_to_content(self) -> None:
        """내용이 다 보이는 높이로 연다. 화면보다 크면 화면에 맞추고, 버튼 줄은 늘 보인다."""
        width = max(730, self.width())
        height = self.layout().totalHeightForWidth(width)
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None:
            height = min(height, screen.height() - 80)
        self.resize(width, height)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 이름
        if not getattr(self, '_fitted', False):
            self._fitted = True
            self.fit_to_content()
        super().showEvent(event)

    def event(self, event) -> bool:  # noqa: D401 - Qt 이름
        if event.type() == QEvent.WindowActivate:
            # 설정 창에서 키를 넣고 돌아오거나, 표에서 줄을 고르고 돌아오면 다시 그린다.
            self.refresh_key()
            if self.worker is None:
                self.show_preview()
        return super().event(event)

    def done(self, result: int) -> None:  # noqa: D401 - Qt 이름
        """창을 닫으면 기다리던 결과는 버린다 (Tk 창이 닫히면 버린 것과 같다)."""
        if self.worker is not None:
            self.worker.stop()
            self.worker = None
            self.run_button.setEnabled(True)
        super().done(result)

    # --- 상태 ---------------------------------------------------------------
    def refresh_key(self) -> None:
        self.banner.setVisible(not secret_store.load())

    def open_settings(self) -> AISettings:
        dialog = AISettings(self.host.cfg, self, self.host.settings_saved, on_key=self.refresh_key)
        dialog.open()
        return dialog

    def manage_projects(self) -> ProjectManager:
        dialog = ProjectManager(self, self.projects_changed)
        dialog.open()
        return dialog

    def projects_changed(self) -> None:
        names = [p['name'] for p in projects.load()]
        current = self.period_box.currentText()
        self.default_box.clear()
        self.default_box.addItems([NO_PROJECT, *names])
        self.default_box.setCurrentText(self.plan.default or NO_PROJECT)
        self.period_box.clear()
        self.period_box.addItems(names)
        if current in names:
            self.period_box.setCurrentText(current)
        self.render_periods()

    def changed(self) -> None:
        self.plan.save(self.folder)
        self.host.refresh_projects()
        self.show_preview()

    def render_periods(self) -> None:
        self.periods.setRowCount(len(self.plan.periods))
        for i, p in enumerate(self.plan.periods):
            when = p['start'] if p['start'] == p['end'] else f"{p['start']} ~ {p['end']}"
            self.periods.setItem(i, 0, QTableWidgetItem(when))
            self.periods.setItem(i, 1, QTableWidgetItem(p['project']))
        self.show_preview()

    def codes(self) -> dict:
        return self.host.cfg.get('expense_type_codes', {}) or {}

    def targets(self, rows: list[dict] | None = None) -> list[int]:
        rows = self.host.rows() if rows is None else rows
        indexes = self.host.target_rows(self.scope_value() == 'selected') or []
        codes = self.codes()
        return [i for i in indexes if 0 <= i < len(rows) and ai_fill.targets_for(rows[i], codes)]

    def show_preview(self) -> None:
        """보내기 전에 '몇 줄을, 어느 프로젝트로' 채울지 말로 보여 준다."""
        rows = self.host.rows()
        targets = self.targets(rows)
        if not targets:
            text = ('표에서 맡길 줄을 먼저 골라 주세요.' if self.scope_value() == 'selected'
                    else '채울 빈칸이 없습니다. 모든 줄이 이미 채워져 있습니다.')
            _paint(self.preview, text, MUTED)
            self.preview_project.setText('')
            self.preview_taxi.setText('')
            return
        _paint(self.preview, f'AI가 채울 줄: {len(targets)}줄 (빈 경비유형·비즈니스목적·코멘트)', GREEN)
        found = ai_plan.counts(rows, self.plan, targets)
        if list(found) == ['']:
            _paint(self.preview_project,
                   '들어갈 프로젝트: 없음 — 목적·코멘트에 프로젝트명이 들어가지 않습니다. 넣으려면 ①에서 고르세요.', AMBER)
        else:
            _paint(self.preview_project, '들어갈 프로젝트: ' + ai_plan.describe(rows, self.plan, targets), GREEN)
        self.show_taxi(rows, targets)

    def show_taxi(self, rows: list[dict], targets: list[int]) -> None:
        """택시 코멘트는 숙박 날짜를 보고 정하므로, 숙박 날짜가 비었으면 미리 알린다."""
        codes = self.codes()
        taxis = sum(1 for i in targets if taxi_route.is_taxi(rows[i])
                    and '코멘트' in ai_fill.targets_for(rows[i], codes))
        if not taxis:
            self.preview_taxi.setText('')
            return
        missing = taxi_route.lodging_without_dates(rows)
        if missing:
            _paint(self.preview_taxi, f'택시 {taxis}줄: 숙박비 {missing}줄에 입실·퇴실 날짜가 비어 있어 호텔/집 구분이 '
                                      '틀릴 수 있습니다. 먼저 표에서 입실·퇴실을 넣으면 더 정확합니다.', AMBER)
        else:
            _paint(self.preview_taxi, f'택시 {taxis}줄: 숙박 날짜와 시각을 보고 "택시 (집 → 출장지)"처럼 구간을 씁니다. '
                                      '출장지 이름은 [목록 관리]에서 프로젝트마다 적어 둘 수 있습니다.', GREEN)

    # --- 동작 ---------------------------------------------------------------
    def set_default(self) -> None:
        value = self.default_box.currentText()
        self.plan.default = '' if value == NO_PROJECT else value
        self.changed()

    def new_project(self) -> None:
        name, ok = QInputDialog.getText(self, '새 프로젝트',
                                        '프로젝트명을 적어 주세요.\n(목적·코멘트 문장에 이 이름 그대로 들어갑니다)')
        if not ok or not name.strip():
            return
        site, ok = QInputDialog.getText(self, '새 프로젝트',
                                        '출장지를 적어 주세요. (선택, 비워도 됩니다)\n예: A사 평택 공장 → 택시 코멘트에 들어갑니다')
        site = site if ok else ''
        try:
            saved = projects.save([*projects.load(), {'name': name.strip(), 'site': site.strip(), 'note': ''}])
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, '새 프로젝트', str(exc))
            return
        self.plan.default = self.plan.default or saved[-1]['name']
        self.projects_changed()
        self.changed()

    def add_period(self) -> None:
        try:
            self.plan.add_period(self.start.text().replace('.', '-'), self.end.text().replace('.', '-'),
                                 self.period_box.currentText())
        except ValueError as exc:
            _paint(self.status, str(exc), RED)
            return
        self.status.setText('')
        self.render_periods()
        self.changed()

    def remove_period(self) -> None:
        chosen = self.periods.selectionModel().selectedRows()
        if chosen and chosen[0].row() < len(self.plan.periods):
            self.plan.remove_period(chosen[0].row())
            self.render_periods()
            self.changed()

    def run(self) -> None:
        if self.worker is not None:  # 이미 묻는 중 (Enter 를 또 눌러도 한 번만)
            return
        key = secret_store.load()
        if not key:
            self.refresh_key()
            _paint(self.status, '먼저 위의 [AI 설정 열기]에서 키를 넣어 주세요.', AMBER)
            return
        rows = [dict(r) for r in self.host.rows()]
        indexes = self.targets(rows)
        if not indexes:
            self.show_preview()
            return
        cfg = dict(self.host.cfg)
        try:  # 첫 화면 [AI 설정]에서 바꾼 리전·모델이 열려 있는 창에도 먹게
            saved = settings.load()
            cfg.update({k: saved[k] for k in ('ai_region', 'ai_model') if saved.get(k)})
        except (OSError, ValueError, SystemExit):
            pass
        listed = projects.load()
        plan = ai_plan.Plan(self.plan.default, self.plan.periods, self.plan.rows)
        region = cfg.get('ai_region') or ai_fill.DEFAULT_REGION
        model = cfg.get('ai_model') or ai_fill.DEFAULT_MODEL
        self.run_button.setEnabled(False)
        _paint(self.status, 'AI에게 묻는 중… 보통 10~60초 걸립니다. 이 창을 닫지 마세요.', MUTED)

        def done(result, error):
            self.worker = None
            self.run_button.setEnabled(True)
            if error:
                _paint(self.status, f'실패: {error}', RED)
                return
            values, dropped, used, count = result
            filled = self.host.apply_ai(values)
            note = f' · 다른 모델({used})로 답을 받았습니다' if used != model else ''
            extra = f' · 버린 제안 {len(dropped)}건' if dropped else ''
            _paint(self.status, f'{count}줄을 보내 {filled}칸을 넣었습니다{note}{extra}. 표의 보라색 칸을 확인하세요.', GREEN)
            self.show_preview()
            for line in dropped:
                print('AI 제안 버림:', line)
        self.worker = run_in_background(
            self, lambda: ai_fill.suggest(rows, indexes, cfg, listed, plan, key, region, model), done)

    def busy(self) -> bool:
        return self.worker is not None
