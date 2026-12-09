"""PySide6 AI 화면: 기존 Tk 창(src/ai_ui.py)과 같은 규칙을 지키는지 본다. 실제 Bedrock 은 부르지 않는다."""
import os
import time
from pathlib import Path

import pytest

pytest.importorskip('PySide6')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from src import ai_fill, ai_plan, organize, projects, secret_store, settings  # noqa: E402


@pytest.fixture
def qapp():
    from src.qt.main_window import create_app
    return create_app([])


@pytest.fixture
def ui(qapp):
    from src.qt import ai_ui
    return ai_ui


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """키·프로젝트·설정은 모두 임시 폴더에. 실제 사용자 파일과 Bedrock 은 건드리지 않는다."""
    monkeypatch.setattr(secret_store, 'folder', lambda: tmp_path / 'keys')
    monkeypatch.delenv(secret_store.ENV, raising=False)
    monkeypatch.setattr(projects.paths, 'base', lambda: tmp_path)
    monkeypatch.setattr(settings, 'SETTINGS_PATH', tmp_path / 'settings.json')

    def no_network(*args, **kwargs):
        raise AssertionError('테스트에서 Bedrock 을 부르면 안 됩니다')
    monkeypatch.setattr(ai_fill, 'suggest', no_network)
    monkeypatch.setattr(ai_fill, 'test', no_network)


def dispose(widget):
    from PySide6.QtCore import QCoreApplication, QEvent
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def pump_until(check, timeout=5.0):
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if check():
            return True
        time.sleep(0.01)
    return False


def make_rows():
    data = [('2026-11-03', '12000', '주차장', ''), ('2026-11-04', '36000', '한식당', ''),
            ('2026-11-06', '200000', '호텔', '숙박 이미 적음')]
    rows = []
    for i, (d, a, m, comment) in enumerate(data, 1):
        row = {**dict.fromkeys(organize.MANIFEST_COLUMNS, ''), '거래일': d, '금액': a, '승인번호': str(i),
               '파일명': f'{i}.pdf', '가맹점명': m}
        if comment:
            row.update({'경비유형': '기타', '비즈니스목적': '출장', '코멘트': comment})
        rows.append(row)
    return rows


class FakeHost:
    """Qt 편집창이 구현할 AIHost 약속 그대로."""

    def __init__(self, folder: Path, rows=None, selected=None):
        self.cfg = {'expense_type_codes': {}}
        self.folder = folder
        self.plan = ai_plan.Plan.load(folder)
        self.table = rows if rows is not None else make_rows()
        self.selected = selected
        self.applied: list[dict] = []
        self.refreshed = 0
        self.saved_settings: list[dict] = []

    def rows(self):
        return self.table

    def target_rows(self, selected_only):
        if not selected_only:
            return list(range(len(self.table)))
        return self.selected

    def apply_ai(self, values):
        self.applied.append(values)
        placed = 0
        for r, fields in values.items():
            for name, value in fields.items():
                if not str(self.table[r].get(name, '')).strip():
                    self.table[r][name] = value
                    placed += 1
        return placed

    def refresh_projects(self):
        self.refreshed += 1
        self.plan = ai_plan.Plan.load(self.folder)

    def settings_saved(self, values):
        self.saved_settings.append(values)
        self.cfg.update(values)


# --- AI 설정 ---------------------------------------------------------------
def test_설정_키_저장_리전_모델_저장(ui, monkeypatch):
    stored = {}
    monkeypatch.setattr(secret_store, 'save', lambda key: stored.update(key=key.strip()) if key.strip() else
                        (_ for _ in ()).throw(ValueError('API 키가 비어 있습니다.')))
    monkeypatch.setattr(secret_store, 'load', lambda: stored.get('key', ''))
    keyed, saved = [], []
    cfg = {'ai_region': 'us-east-1'}
    dialog = ui.AISettings(cfg, on_saved=saved.append, on_key=lambda: keyed.append(1))
    try:
        assert dialog.saved.text() == '저장된 키 없음'
        assert dialog.region.currentText() == 'us-east-1'
        dialog.save_key()  # 빈 키
        assert '비어' in dialog.result.text() and keyed == []
        dialog.key.setText('  ABCD-secret-9876 ')
        dialog.save_key()
        assert stored['key'] == 'ABCD-secret-9876'
        assert dialog.key.text() == ''
        assert dialog.saved.text() == '저장된 키: …9876'
        assert keyed == [1]
        assert 'ABCD' not in dialog.saved.text() + dialog.result.text()

        dialog.region.setCurrentText('ap-northeast-1')
        dialog.model.setCurrentIndex(len(ai_fill.MODELS) - 1)
        dialog.save_options()
        want = {'ai_region': 'ap-northeast-1', 'ai_model': ai_fill.MODELS[-1][0]}
        assert saved == [want]
        assert cfg['ai_model'] == want['ai_model'] and cfg['ai_region'] == 'ap-northeast-1'
        assert settings.load()['ai_region'] == 'ap-northeast-1'
        assert dialog.result.text() == '리전·모델을 저장했습니다.'
    finally:
        dispose(dialog)


def test_설정_키_지우기는_묻고_on_key(ui, monkeypatch):
    secret_store.save('KEY-123456789')
    keyed = []
    dialog = ui.AISettings({}, on_key=lambda: keyed.append(1))
    try:
        assert dialog.saved.text() == '저장된 키: …6789'
        monkeypatch.setattr(ui.QMessageBox, 'question', lambda *a, **k: ui.QMessageBox.No)
        dialog.clear_key()
        assert secret_store.load() == 'KEY-123456789' and keyed == []
        monkeypatch.setattr(ui.QMessageBox, 'question', lambda *a, **k: ui.QMessageBox.Yes)
        dialog.clear_key()
        assert secret_store.load() == '' and keyed == [1]
        assert dialog.saved.text() == '저장된 키 없음'
    finally:
        dispose(dialog)


def test_설정_연결_테스트는_스레드에서(ui, monkeypatch):
    calls = []
    monkeypatch.setattr(ai_fill, 'test', lambda key, region, model: calls.append((key, region, model)) or 'claude-x')
    dialog = ui.AISettings({})
    try:
        dialog.key.setText('TYPED-KEY')
        dialog.test()
        assert not dialog.test_button.isEnabled()
        assert pump_until(lambda: dialog.test_button.isEnabled())
        assert dialog.result.text() == '연결 성공 · claude-x'
        assert calls == [('TYPED-KEY', ai_fill.DEFAULT_REGION, ai_fill.DEFAULT_MODEL)]

        def fail(*a):
            raise ai_fill.AIError('키가 틀렸습니다')
        monkeypatch.setattr(ai_fill, 'test', fail)
        dialog.test()
        assert pump_until(lambda: dialog.test_button.isEnabled())
        assert dialog.result.text() == '연결 실패: 키가 틀렸습니다'
    finally:
        dispose(dialog)


# --- 프로젝트 관리 -------------------------------------------------------------
def test_프로젝트_추가_수정_삭제_저장(ui):
    saved = []
    dialog = ui.ProjectManager(on_saved=lambda: saved.append(1))
    try:
        assert dialog.table.rowCount() == 0
        dialog.name.setText('A 프로젝트')
        dialog.site.setText('A사 평택 공장')
        assert dialog.upsert()
        dialog.name.setText('B 프로젝트')
        dialog.note.setText('고객사 B')
        assert dialog.upsert()
        assert dialog.table.rowCount() == 2
        assert dialog.error.text() == '[목록 저장]을 누르면 다음에도 남습니다.'
        assert projects.load() == []  # 아직 저장 전

        dialog.name.setText('a 프로젝트')  # 같은 이름(대소문자 무시)은 막는다
        assert not dialog.upsert()
        assert '두 번' in dialog.error.text()
        dialog.new()

        dialog.table.selectRow(1)
        assert dialog.editing == 1 and dialog.name.text() == 'B 프로젝트' and dialog.note.text() == '고객사 B'
        dialog.name.setText('B2 프로젝트')
        assert dialog.upsert()
        assert [r['name'] for r in dialog.rows] == ['A 프로젝트', 'B2 프로젝트']

        dialog.table.selectRow(0)
        dialog.remove()
        assert [r['name'] for r in dialog.rows] == ['B2 프로젝트']

        dialog.name.setText('C 프로젝트')  # 적어 두고 바로 [목록 저장]해도 들어간다
        dialog.save()
        assert [p['name'] for p in projects.load()] == ['B2 프로젝트', 'C 프로젝트']
        assert projects.load()[0]['note'] == '고객사 B'
        assert saved == [1]
    finally:
        dispose(dialog)


def test_프로젝트_너무_긴_이름은_저장하지_않는다(ui):
    dialog = ui.ProjectManager()
    try:
        dialog.name.setText('x' * 101)
        dialog.save()
        assert '100자' in dialog.error.text()
        assert projects.load() == []
    finally:
        dispose(dialog)


# --- AI로 빈칸 채우기 ----------------------------------------------------------
@pytest.fixture
def host(tmp_path):
    folder = tmp_path / 'period'
    folder.mkdir()
    return FakeHost(folder)


@pytest.fixture
def fill(ui, host):
    secret_store.save('KEY-123456789')
    projects.save([{'name': 'A 프로젝트', 'site': 'A사 공장', 'note': ''}, {'name': 'B 프로젝트'}])
    dialog = ui.AIFill(host)
    yield dialog
    dispose(dialog)


def test_키가_없으면_안내가_보이고_묻지_않는다(ui, host):
    dialog = ui.AIFill(host)
    try:
        assert not dialog.banner.isHidden()
        dialog.run()
        assert '키를 넣어 주세요' in dialog.status.text()
        assert dialog.run_button.isEnabled() and host.applied == []
        secret_store.save('KEY-123456789')
        dialog.refresh_key()
        assert dialog.banner.isHidden()
    finally:
        dispose(dialog)


def test_대상_줄_전부와_골라_둔_줄만(fill, host):
    assert fill.banner.isHidden()
    assert fill.start.text() == '2026-11-03' and fill.end.text() == '2026-11-03'
    assert fill.targets() == [0, 1]  # 3번째 줄은 이미 다 채워져 있다
    assert fill.preview.text().startswith('AI가 채울 줄: 2줄')
    assert '없음' in fill.preview_project.text()

    fill.set_scope('selected')
    assert fill.scope_value() == 'selected'
    assert fill.targets() == []
    assert fill.preview.text() == '표에서 맡길 줄을 먼저 골라 주세요.'

    host.selected = [1, 2]
    fill.show_preview()
    assert fill.targets() == [1]
    assert fill.preview.text().startswith('AI가 채울 줄: 1줄')

    host.selected = [2]
    fill.set_scope('all')
    for name in ('경비유형', '비즈니스목적', '코멘트'):
        for row in host.table:
            row[name] = row[name] or '채움'
    fill.show_preview()
    assert fill.preview.text() == '채울 빈칸이 없습니다. 모든 줄이 이미 채워져 있습니다.'


def test_제안은_스레드에서_받아_빈칸에만_넣는다(fill, host, monkeypatch, ui):
    seen = {}

    def suggest(rows, indexes, cfg, listed, plan, key, region, model):
        seen.update(indexes=indexes, key=key, names=[p['name'] for p in listed], default=plan.default,
                    region=region, model=model)
        host.table[0]['코멘트'] = '사람이 기다리는 사이 적음'  # 기다리는 사이 사람이 적은 칸
        return ({0: {'경비유형': '주차비', '코멘트': 'AI 코멘트'}, 1: {'비즈니스목적': 'A 프로젝트 회의'}},
                ['버린 줄'], 'other-model', 2)
    monkeypatch.setattr(ai_fill, 'suggest', suggest)
    fill.default_box.setCurrentText('A 프로젝트')
    fill.set_default()
    fill.run()
    assert not fill.run_button.isEnabled()
    assert fill.status.text() == 'AI에게 묻는 중… 보통 10~60초 걸립니다. 이 창을 닫지 마세요.'
    assert fill.busy()
    assert pump_until(lambda: fill.run_button.isEnabled())
    assert seen['indexes'] == [0, 1] and seen['key'] == 'KEY-123456789'
    assert seen['default'] == 'A 프로젝트' and seen['names'] == ['A 프로젝트', 'B 프로젝트']
    assert seen['region'] == ai_fill.DEFAULT_REGION and seen['model'] == ai_fill.DEFAULT_MODEL
    assert len(host.applied) == 1
    assert host.table[0]['경비유형'] == '주차비'
    assert host.table[0]['코멘트'] == '사람이 기다리는 사이 적음'
    assert host.table[1]['비즈니스목적'] == 'A 프로젝트 회의'
    text = fill.status.text()
    assert text.startswith('2줄을 보내 2칸을 넣었습니다')
    assert '다른 모델(other-model)' in text and '버린 제안 1건' in text
    assert not fill.busy()


def test_실패하면_알리고_버튼을_되살린다(fill, host, monkeypatch):
    def suggest(*args):
        raise ai_fill.AIError('Bedrock 키가 틀렸습니다')
    monkeypatch.setattr(ai_fill, 'suggest', suggest)
    fill.run()
    assert not fill.run_button.isEnabled()
    assert pump_until(lambda: fill.run_button.isEnabled())
    assert fill.status.text() == '실패: Bedrock 키가 틀렸습니다'
    assert host.applied == []


def test_묻는_사이_창을_닫으면_결과는_버린다(fill, host, monkeypatch):
    import threading
    gate = threading.Event()

    def suggest(*args):
        gate.wait(5)
        return {0: {'코멘트': 'x'}}, [], ai_fill.DEFAULT_MODEL, 1
    monkeypatch.setattr(ai_fill, 'suggest', suggest)
    fill.run()
    fill.run()  # 두 번 눌러도 한 번만
    fill.reject()
    gate.set()
    pump_until(lambda: False, timeout=0.3)
    assert host.applied == []
    assert fill.run_button.isEnabled()


def test_대상이_없으면_묻지_않는다(fill, host):
    fill.set_scope('selected')
    fill.run()
    assert fill.run_button.isEnabled() and not fill.busy()
    assert fill.preview.text() == '표에서 맡길 줄을 먼저 골라 주세요.'


def test_기본_프로젝트와_일정은_저장하고_host_에_알린다(fill, host):
    fill.default_box.setCurrentText('B 프로젝트')
    fill.set_default()
    assert host.refreshed == 1
    assert ai_plan.Plan.load(host.folder).default == 'B 프로젝트'
    assert host.plan.default == 'B 프로젝트'
    assert "모두 'B 프로젝트'" in fill.preview_project.text()

    fill.start.set_text('2026-11-04')
    fill.end.set_text('2026-11-03')
    fill.add_period()
    assert fill.status.text() == '종료일은 시작일과 같거나 뒤여야 합니다.'
    assert host.refreshed == 1

    fill.end.set_text('2026-11-05')
    fill.period_box.setCurrentText('A 프로젝트')
    fill.add_period()
    assert fill.status.text() == ''
    assert host.refreshed == 2
    assert fill.periods.rowCount() == 1
    assert fill.periods.item(0, 0).text() == '2026-11-04 ~ 2026-11-05'
    assert fill.periods.item(0, 1).text() == 'A 프로젝트'
    assert ai_plan.Plan.load(host.folder).periods == [{'start': '2026-11-04', 'end': '2026-11-05', 'project': 'A 프로젝트'}]
    assert "'A 프로젝트' 1줄" in fill.preview_project.text() and "'B 프로젝트' 1줄" in fill.preview_project.text()

    fill.add_period()  # 겹치는 일정
    assert '겹칩니다' in fill.status.text()

    fill.periods.selectRow(0)
    fill.remove_period()
    assert fill.periods.rowCount() == 0 and host.refreshed == 3
    assert ai_plan.Plan.load(host.folder).periods == []

    fill.default_box.setCurrentText(ui_no_project())
    fill.set_default()
    assert ai_plan.Plan.load(host.folder).default == ''


def ui_no_project():
    from src.qt.ai_ui import NO_PROJECT
    return NO_PROJECT


def test_새_프로젝트는_목록에_넣고_기본으로(fill, host, monkeypatch, ui):
    answers = iter([('C 프로젝트 ', True), ('C사 현장', True)])
    monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *a, **k: next(answers))
    fill.new_project()
    assert [p['name'] for p in projects.load()] == ['A 프로젝트', 'B 프로젝트', 'C 프로젝트']
    assert projects.load()[-1]['site'] == 'C사 현장'
    assert fill.default_box.currentText() == 'C 프로젝트'
    assert ai_plan.Plan.load(host.folder).default == 'C 프로젝트'
    assert host.refreshed == 1

    errors = []
    answers = iter([('A 프로젝트', True), ('', False)])
    monkeypatch.setattr(ui.QMessageBox, 'critical', lambda *a: errors.append(a[-1]))
    fill.new_project()
    assert errors and '두 번' in errors[0]
    assert host.refreshed == 1

    answers = iter([('', False)])
    fill.new_project()  # 취소
    assert host.refreshed == 1


def test_설정과_목록_관리_창을_연다(fill, host):
    dialog = fill.open_settings()
    try:
        dialog.save_options()
        assert host.saved_settings == [{'ai_region': ai_fill.DEFAULT_REGION, 'ai_model': ai_fill.DEFAULT_MODEL}]
    finally:
        dialog.reject()
        dispose(dialog)
    manager = fill.manage_projects()
    try:
        manager.name.setText('D 프로젝트')
        manager.save()
        assert 'D 프로젝트' in [fill.period_box.itemText(i) for i in range(fill.period_box.count())]
    finally:
        dispose(manager)
