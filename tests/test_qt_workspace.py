"""PySide6 첫 화면: 폴더 상태 요약, 단계 실행 다리, 시작 확인, 닫기 보호."""
import json
import os
import threading
import time

import pytest

pytest.importorskip('PySide6')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from src import console, organize, settings  # noqa: E402
from src.qt import overview  # noqa: E402
from src.worksheet import write_json  # noqa: E402


def rows(*comments, extra=None):
    result = [{**dict.fromkeys(organize.MANIFEST_COLUMNS, ''), '거래일': f'2026-11-0{i}', '금액': str(i * 1000),
               '승인번호': str(i), '파일명': f'{i}.pdf', '가맹점명': f'가게 {i}', '코멘트': comment}
              for i, comment in enumerate(comments, 1)]
    if extra:
        result[0].update(extra)
    return result


def progress(folder, *states):
    tasks = {f'https://x/report/R1|E{i}|edit|h{i}': {'state': s, 'label': f'경비 {i}', 'updated': '2026-12-01T09:00:00+09:00'}
             for i, s in enumerate(states)}
    (folder / 'concur-progress.json').write_text(json.dumps({'version': 1, 'tasks': tasks}), encoding='utf-8')


# --- overview (Qt 없음) -------------------------------------------------------
def test_missing_folder_waits_for_period():
    state = overview.load(None, settings.DEFAULTS)
    assert state.next_action().action is None


def test_empty_folder_suggests_download(tmp_path):
    state = overview.load(tmp_path, settings.DEFAULTS)
    assert [s.state for s in state.steps()] == ['대기'] * 4
    assert state.next_action().action == 'download'


def test_slips_without_sheet_suggest_organize(tmp_path):
    (tmp_path / 'a.pdf').write_bytes(b'%PDF')
    action = overview.load(tmp_path, settings.DEFAULTS).next_action()
    assert action.action == 'organize' and '1개' in action.title


def test_sheet_counts_match_editor_status(tmp_path):
    write_json(tmp_path / 'workbook.json', {'version': 1, 'rows': rows('팀 회의', '', '')})
    state = overview.load(tmp_path, settings.DEFAULTS)
    assert (state.total, state.filled, state.receipt_only, state.invalid) == (3, 1, 2, 0)
    assert [s.state for s in state.steps()][:2] == ['완료', '진행 중']
    action = state.next_action()
    assert action.action == 'editor' and '2건은 영수증만' in action.title


def test_invalid_row_needs_review(tmp_path):
    write_json(tmp_path / 'workbook.json', {'version': 1, 'rows': rows('', extra={'입실날짜': '2026-11-01'})})
    state = overview.load(tmp_path, settings.DEFAULTS)
    assert state.invalid == 1 and state.steps()[1].state == '확인 필요'
    assert state.next_action().action == 'editor'


def test_review_records_point_to_results(tmp_path):
    write_json(tmp_path / 'workbook.json', {'version': 1, 'rows': rows('x')})
    progress(tmp_path, 'verified', 'needs_review')
    state = overview.load(tmp_path, settings.DEFAULTS)
    assert (state.records, state.review) == (2, 1)
    assert [s.state for s in state.steps()][2:] == ['완료', '확인 필요']
    assert state.next_action().action == 'results'


def test_broken_files_are_reported_not_raised(tmp_path):
    (tmp_path / 'workbook.json').write_text('{broken', encoding='utf-8')
    (tmp_path / 'concur-progress.json').write_text('[]', encoding='utf-8')
    state = overview.load(tmp_path, settings.DEFAULTS)
    assert state.sheet_error and state.records_error
    assert state.steps()[1].state == '확인 필요'


# --- 창 ------------------------------------------------------------------------
@pytest.fixture
def window(tmp_path, monkeypatch):
    from src import gui
    from src.qt import main_window
    cfg = {**settings.DEFAULTS, 'downloads_dir': str(tmp_path)}
    monkeypatch.setattr(settings, 'load', lambda: dict(cfg))
    monkeypatch.setattr(settings, 'save', lambda value: None)
    monkeypatch.setattr(gui, '_preload', lambda: None)
    main_window.create_app([])
    win = main_window.MainWindow()
    yield win
    win.runner.busy = False
    win.close()
    from PySide6.QtCore import QCoreApplication, QEvent
    win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def wait_until(condition, timeout=10):
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + timeout
    while not condition():
        QApplication.processEvents()
        assert time.monotonic() < end, 'timed out'
        time.sleep(0.01)


def test_window_shows_folder_state(window):
    window.from_date.set_text('2026.11.01')
    window.to_date.set_text('2026.11.30')
    folder = window.work_folder(quiet=True)
    folder.mkdir(parents=True)
    write_json(folder / 'workbook.json', {'version': 1, 'rows': rows('a', '')})
    window.refresh()
    assert '>2<' in window.tiles['total'].text() and '>1<' in window.tiles['receipt_only'].text()
    assert window.next_action.action == 'editor' and window.next_button.isVisibleTo(window)
    assert window.step_cards['prepare'][0].text() == '완료'
    assert '2026.11.01' in window.period_label.text()


def test_invalid_period_is_marked(window):
    window.from_date.set_text('2026.13.45')
    window.from_date.normalize()
    assert window.from_date.edit.property('invalid') is True
    window.refresh()
    assert window.work_folder(quiet=True) is None
    assert not window.next_button.isVisibleTo(window)


def test_step_runs_in_thread_and_confirms(window, monkeypatch):
    from src.qt import widgets
    asked, answers = [], []
    monkeypatch.setattr(widgets.QMessageBox, 'information', lambda *a: asked.append(a[2]))
    monkeypatch.setattr(widgets.ConfirmDialog, 'exec', lambda self: widgets.ConfirmDialog.Accepted)
    worker = []

    def work():
        worker.append(threading.current_thread() is not threading.main_thread())
        print('작업 중')
        console.wait_enter('카드 인증을 끝내셨으면')
        answers.append(console.confirm_action('리포트 R1', '이 리포트에 반영 시작'))
        return None
    window._start('시험 단계', work, '다음 안내')
    assert window.runner.busy and not window.next_button.isEnabled()
    wait_until(lambda: not window.runner.busy and window.next_button.isEnabled())
    text = window.log.text.toPlainText()
    assert worker == [True] and answers == [True]
    assert '작업 중' in text and '다음 안내' in text and '시험 단계: 마쳤습니다.' in text
    assert asked and '카드 인증' in asked[0]
    assert console._ask is None and console._confirm is None


def test_cancelled_confirmation_returns_false(window, monkeypatch):
    from src.qt import widgets
    monkeypatch.setattr(widgets.ConfirmDialog, 'exec', lambda self: widgets.ConfirmDialog.Rejected)
    answers = []
    window._start('취소 시험', lambda: answers.append(console.confirm_action('R', '시작')))
    wait_until(lambda: not window.runner.busy and answers)
    assert answers == [False]


def test_failure_is_logged(window):
    def work():
        raise RuntimeError('브라우저 없음')
    window._start('실패 시험', work)
    wait_until(lambda: not window.runner.busy and window.next_button.isEnabled())
    assert '실패 시험 중에 멈췄습니다: 브라우저 없음' in window.log.text.toPlainText()


def test_new_screen_always_processes_everything(window):
    assert not hasattr(window, 'limit')  # 앞 N건 제한은 명령줄 --limit 에만 남긴다


def test_close_is_blocked_while_busy(window, monkeypatch):
    from PySide6.QtGui import QCloseEvent
    from src.qt import main_window
    monkeypatch.setattr(main_window.QMessageBox, 'information', lambda *a: None)
    window.runner.busy = True
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted()


def test_editor_run_request_starts_concur_apply(window, monkeypatch):
    """경비 입력 창에서 [저장 후 반영 대상 확인]을 누르면 첫 화면이 Concur 반영을 잇는다."""
    from src.qt import editor
    window.from_date.set_text('2026.11.01')
    window.to_date.set_text('2026.11.30')
    folder = window.work_folder(quiet=True)
    folder.mkdir(parents=True)
    write_json(folder / 'workbook.json', {'version': 1, 'rows': rows('a')})

    class Fake:
        def __init__(self, source, cfg, parent):
            assert source == folder / 'workbook.json'
            self.outcome = 'run'

        def exec(self):
            return 1

        def deleteLater(self):
            pass
    monkeypatch.setattr(editor, 'ExpenseEditor', Fake)
    started = []
    monkeypatch.setattr(window, 'step_update', lambda: started.append(True))
    window.edit_worksheet()
    assert started == [True]


def test_formats_dialog_saves_codes(window, monkeypatch):
    from src.qt import widgets
    saved = []
    monkeypatch.setattr(widgets.settings, 'save', lambda cfg: saved.append(cfg))
    dialog = widgets.FormatsDialog(window.cfg, window)
    dialog.dates.setCurrentText('일 / 월 / 년')
    dialog.save()
    assert saved[0]['concur_date_order'] == 'DMY' and window.cfg['concur_date_order'] == 'DMY'


def test_successful_step_returns_to_workspace(window):
    window._start('성공 단계', lambda: None)
    assert window.pages.currentIndex() == 2           # 도는 동안은 로그
    wait_until(lambda: not window.runner.busy and window.next_button.isEnabled())
    assert window.pages.currentIndex() == 0           # 끝나면 작업 공간으로
    assert '성공 단계: 마쳤습니다.' in window.status_label.text()


@pytest.mark.parametrize('work', [lambda: 1, lambda: (_ for _ in ()).throw(RuntimeError('x'))])
def test_failed_step_stays_on_log(window, work):
    window._start('실패 단계', work)
    wait_until(lambda: not window.runner.busy and window.next_button.isEnabled())
    assert window.pages.currentIndex() == 2


def test_ai_and_project_buttons_on_workspace(window, monkeypatch):
    from src import secret_store
    assert window.ai_button.isVisibleTo(window) and window.favorites_button.isVisibleTo(window)
    monkeypatch.setattr(secret_store, 'load', lambda: None)
    window._update_ai_buttons()
    assert not window.projects_button.isVisibleTo(window) and 'AI 키' in window.ai_hint.text()
    monkeypatch.setattr(secret_store, 'load', lambda: 'key')
    window._update_ai_buttons()
    assert window.projects_button.isVisibleTo(window) and window.ai_hint.text() == ''
