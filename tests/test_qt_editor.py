"""PySide6 경비 입력: 기존 Tk 편집창과 같은 규칙을 지키는지 본다."""
import json
import os
from datetime import date

import pytest

pytest.importorskip('PySide6')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from src import organize, secret_store, settings, sheet  # noqa: E402
from src.worksheet import write_json  # noqa: E402

MEAL = '내부 직원간 식음료'


def make_rows():
    data = [('2026-11-03', 12000, '주차장'), ('2026-11-04', 36000, '한식당'), ('2026-11-06', 200000, '호텔')]
    return [{**dict.fromkeys(organize.MANIFEST_COLUMNS, ''), '거래일': d, '금액': str(a), '승인번호': str(i),
             '파일명': f'{i}.pdf', '가맹점명': m} for i, (d, a, m) in enumerate(data, 1)]


@pytest.fixture
def qapp():
    from src.qt.main_window import create_app
    return create_app([])


@pytest.fixture
def source(tmp_path):
    path = tmp_path / 'workbook.json'
    write_json(path, {'version': 1, 'rows': make_rows()})
    return path


@pytest.fixture
def cfg():
    return {**settings.DEFAULTS, 'attendee_default': 'me@x.com'}


@pytest.fixture
def editor(qapp, source, cfg, monkeypatch):
    from src.qt import editor as module
    monkeypatch.setattr(secret_store, 'load', lambda: None)
    win = module.ExpenseEditor(source, cfg)
    yield win
    win.ws.dirty = False
    dispose(win)


def dispose(widget):
    from PySide6.QtCore import QCoreApplication, QEvent
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def col(editor, name):
    return editor.model.columns.index(name)


def value(editor, r, name):
    return editor.model.value(r, name)


def select(editor, cells):
    from PySide6.QtCore import QItemSelectionModel
    sel = editor.view.selectionModel()
    sel.clearSelection()
    indexes = [editor.proxy.mapFromSource(editor.model.index(r, col(editor, name))) for r, name in cells]
    sel.setCurrentIndex(indexes[0], QItemSelectionModel.NoUpdate)
    for index in indexes:
        sel.select(index, QItemSelectionModel.Select)


def test_original_columns_are_locked(editor):
    from PySide6.QtCore import Qt
    for name in ('상태', '거래일', '금액', '가맹점명'):
        assert not editor.model.flags(editor.model.index(0, col(editor, name))) & Qt.ItemIsEditable
    assert editor.set_cells([(0, '금액', '1'), (0, '가맹점명', 'x')]) == 0
    assert value(editor, 1, '금액') == '36,000'


def test_edit_undo_redo_and_status(editor):
    assert value(editor, 0, '상태') == '영수증만'
    editor.set_cells([(0, '코멘트', '외근 주차')])
    assert value(editor, 0, '코멘트') == '외근 주차' and value(editor, 0, '상태') == '입력 있음'
    assert editor.ws.dirty
    editor.undo.undo()
    assert value(editor, 0, '코멘트') == '' and value(editor, 0, '상태') == '영수증만' and not editor.ws.dirty
    editor.undo.redo()
    assert value(editor, 0, '코멘트') == '외근 주차'


def test_meal_type_fills_attendee_in_same_undo(editor):
    editor.set_cells([(1, '경비유형', MEAL)])
    assert value(editor, 1, '참석자') == 'me@x.com'
    assert '기본 참석자' in editor.status_label.text()
    editor.undo.undo()
    assert value(editor, 1, '경비유형') == '' and value(editor, 1, '참석자') == ''


def test_existing_attendee_is_kept(editor):
    editor.set_cells([(1, '참석자', 'kim')])
    editor.set_cells([(1, '경비유형', MEAL)])
    assert value(editor, 1, '참석자') == 'kim'


def test_paste_block_skips_locked_and_is_one_undo(editor, qapp):
    qapp.clipboard().setText('목적1\t코멘트1\n목적2\t코멘트2\n목적3\t코멘트3\n넘침\t넘침')
    select(editor, [(0, '비즈니스목적')])
    editor.paste()
    assert [value(editor, r, '코멘트') for r in range(3)] == ['코멘트1', '코멘트2', '코멘트3']
    editor.undo.undo()
    assert all(value(editor, r, '비즈니스목적') == '' for r in range(3))
    qapp.clipboard().setText('A\tB')
    select(editor, [(0, '가맹점명')])
    editor.paste()
    assert value(editor, 0, '가맹점명') == '주차장' and value(editor, 0, '프로젝트' if editor.ai_on else '경비유형') == 'B'


def test_single_value_fills_selection_and_delete_clears(editor, qapp):
    qapp.clipboard().setText('같은 값')
    select(editor, [(0, '코멘트'), (2, '코멘트')])
    editor.paste()
    assert value(editor, 0, '코멘트') == value(editor, 2, '코멘트') == '같은 값' and value(editor, 1, '코멘트') == ''
    editor.clear_selected('지우기')
    assert value(editor, 0, '코멘트') == '' and value(editor, 2, '코멘트') == ''


def test_copy_is_tab_separated(editor, qapp):
    editor.set_cells([(0, '코멘트', 'a'), (1, '코멘트', 'b')])
    select(editor, [(0, '가맹점명'), (0, '코멘트'), (1, '가맹점명'), (1, '코멘트')])
    editor.copy()
    lines = qapp.clipboard().text().split('\n')
    assert lines[0].startswith('주차장') and lines[0].endswith('a') and lines[1].endswith('b')


def test_filters_only_change_display(editor):
    editor.set_cells([(2, '경비유형', '숙박비'), (0, '코멘트', 'x')])
    editor.set_filter(mode='숙박비')
    assert editor.visible_rows() == [2]
    editor.set_filter(mode='영수증만')
    assert editor.visible_rows() == [1]
    editor.set_filter(mode='전체', query='한식')
    assert editor.visible_rows() == [1]
    assert '전체 3건' in editor.count_label.text()


def test_find_replace_all_is_one_undo(editor, monkeypatch):
    from src.qt import editor_dialogs
    monkeypatch.setattr(editor_dialogs.QMessageBox, 'question', lambda *a, **k: editor_dialogs.QMessageBox.Yes)
    editor.set_cells([(0, '코멘트', '팀 회의'), (1, '비즈니스목적', '팀 점검')])
    dialog = editor_dialogs.FindReplaceDialog(editor)
    dialog.find.setText('팀')
    dialog.replacement.setText('부서')
    dialog.change(True)
    assert value(editor, 0, '코멘트') == '부서 회의' and value(editor, 1, '비즈니스목적') == '부서 점검'
    assert value(editor, 0, '가맹점명') == '주차장'
    editor.undo.undo()
    assert value(editor, 0, '코멘트') == '팀 회의' and value(editor, 1, '비즈니스목적') == '팀 점검'


def test_bulk_input(editor):
    from src.qt.editor_dialogs import BulkDialog
    dialog = BulkDialog(editor, [0, 2])
    dialog.field.setCurrentText('코멘트')
    dialog.text.setEditText('출장')
    dialog.apply()
    assert [value(editor, r, '코멘트') for r in range(3)] == ['출장', '', '출장']
    dialog = BulkDialog(editor, [2])
    dialog.field.setCurrentText('입실날짜')
    dialog.date.set_text('2026.11.6')
    dialog.apply()
    assert value(editor, 2, '입실날짜') == '2026-11-06'


def test_save_normalizes_and_drops_draft(editor, source):
    editor.set_cells([(2, '입실날짜', '11/6'), (2, '퇴실날짜', '2026.11.08')])
    editor.autosave()
    assert editor.ws.draft_path.exists()
    assert editor.save()
    saved = json.loads(source.read_text(encoding='utf-8'))['rows'][2]
    assert (saved['입실날짜'], saved['퇴실날짜']) == ('2026-11-06', '2026-11-08')
    assert not editor.ws.draft_path.exists() and not editor.ws.dirty


def test_invalid_row_blocks_save(editor, monkeypatch, source):
    from src.qt import editor as module
    errors = []
    monkeypatch.setattr(module.QMessageBox, 'critical', lambda *a: errors.append(a[2]))
    editor.set_cells([(2, '입실날짜', '2026-11-06')])
    assert value(editor, 2, '상태') == '입력 확인' and '입실·퇴실' in editor.model.problem(2)
    assert not editor.save() and '3행' in errors[0]
    assert json.loads(source.read_text(encoding='utf-8'))['rows'][2].get('입실날짜', '') == ''


def test_draft_is_recovered(qapp, source, cfg, monkeypatch):
    from src.qt import editor as module
    monkeypatch.setattr(secret_store, 'load', lambda: None)
    first = module.ExpenseEditor(source, cfg)
    first.set_cells([(0, '코멘트', '임시')])
    first.autosave()
    first.ws.dirty = False
    second = module.ExpenseEditor(source, cfg)
    assert second.model.value(0, '코멘트') == '임시' and '복원' in second.status_label.text()
    second.ws.dirty = False
    dispose(first)
    dispose(second)


def test_panel_commits_to_table(editor):
    editor.view.setCurrentIndex(editor.proxy.index(1, col(editor, '코멘트')))
    panel = editor.panel
    assert panel.row == 1 and '한식당' in panel.title.text()
    panel.fields['비즈니스목적'].setText('팀 회의')
    panel.commit('비즈니스목적')
    assert value(editor, 1, '비즈니스목적') == '팀 회의'
    panel.fields['경비유형'].setCurrentText(MEAL)
    panel.commit('경비유형')
    assert value(editor, 1, '참석자') == 'me@x.com'
    assert panel.fields['참석자'].text() == 'me@x.com'  # 표가 바뀌면 패널도 따라온다
    editor.undo.undo()
    assert panel.fields['참석자'].text() == ''


def test_panel_shows_list_values_without_focus(editor):
    editor.set_cells([(2, '숙박위치', '국내'), (2, 'Booking Channel', 'Others')])
    editor.panel.load(2)
    assert editor.panel.fields['숙박위치'].currentText() == '국내'
    assert editor.panel.fields['Booking Channel'].currentText() == 'Others'


def test_original_columns_stay_frozen(editor):
    frozen = editor.view.frozen
    shown = [c for c in range(editor.model.columnCount()) if not frozen.isColumnHidden(c)]
    # 상태는 행 번호 ●로, 거래시각은 거래일 칸(11-03 19:24)으로 합쳐 보인다
    assert [editor.model.columns[c] for c in shown] == ['거래일', '금액', '가맹점명']
    assert frozen.selectionModel() is editor.view.selectionModel()
    assert editor.view.frozen_width() < 300


TRANSIT = '대중교통비(지하철, 버스, 기차, 택시, 통행료 등)'


def test_only_type_and_guide_fields_are_editable(editor):
    from PySide6.QtCore import Qt
    from src.qt.editor_model import CLOSED_BG

    def can_edit(r, name):
        return bool(editor.model.flags(editor.model.index(r, col(editor, name))) & Qt.ItemIsEditable)
    # 유형이 비었으면 다 열려 있다
    assert can_edit(0, '비즈니스목적') and can_edit(0, '입실날짜')
    editor.set_cells([(0, '비즈니스목적', '남는 값')])
    editor.set_cells([(0, '경비유형', TRANSIT)])
    assert can_edit(0, '코멘트') and can_edit(0, '경비유형')
    assert not can_edit(0, '비즈니스목적') and not can_edit(0, '참석자') and not can_edit(0, '입실날짜')
    # 잠긴 칸의 기존 값은 지우지 않고 회색으로 보인다
    assert value(editor, 0, '비즈니스목적') == '남는 값'
    assert editor.model.data(editor.model.index(0, col(editor, '비즈니스목적')), Qt.BackgroundRole) == CLOSED_BG
    # 유형을 바꾸면 열리는 칸도 바뀐다
    editor.set_cells([(0, '경비유형', MEAL)])
    assert can_edit(0, '비즈니스목적') and can_edit(0, '참석자') and not can_edit(0, '입실날짜')
    editor.set_cells([(0, '경비유형', '숙박비')])
    assert can_edit(0, '입실날짜') and can_edit(0, '숙박위치') and not can_edit(0, '참석자')


def test_unregistered_type_keeps_everything_open(editor):
    from PySide6.QtCore import Qt
    editor.set_cells([(0, '경비유형', '고객 접대비')])
    assert editor.model.flags(editor.model.index(0, col(editor, '참석자'))) & Qt.ItemIsEditable


def test_locked_cells_are_skipped_but_type_change_in_same_paste_counts(editor, qapp):
    editor.set_cells([(1, '경비유형', TRANSIT)])
    qapp.clipboard().setText('목적은 잠김')
    select(editor, [(1, '비즈니스목적')])
    editor.paste()
    assert value(editor, 1, '비즈니스목적') == '' and '잠긴 칸 1개' in editor.status_label.text()
    # 유형과 목적을 한 번에: 바뀐 유형(식음료) 기준이라 목적이 들어간다
    qapp.clipboard().setText(f'{MEAL}\t회의')
    select(editor, [(1, '경비유형')])
    editor.paste()
    assert value(editor, 1, '경비유형') == MEAL and value(editor, 1, '비즈니스목적') == '회의'


def test_panel_disables_locked_fields(editor):
    editor.set_cells([(1, '경비유형', TRANSIT)])
    editor.panel.load(1)
    fields = editor.panel.fields
    assert fields['코멘트'].isEnabled() and fields['경비유형'].isEnabled()
    assert not fields['비즈니스목적'].isEnabled() and not fields['참석자'].isEnabled()
    assert not editor.panel.extras[sheet.EXTRA_ATTENDEE_COLUMN].isEnabled()
    assert '🔒' in editor.panel.labels['참석자'].text() and '🔒' in editor.panel.hint.text()


def test_needs_check_row_is_marked_in_row_number(editor):
    from PySide6.QtCore import Qt
    editor.set_cells([(2, '입실날짜', '2026-11-06')])           # 퇴실이 없어 '입력 확인'
    assert editor.model.headerData(2, Qt.Vertical) == '● 3'
    assert '입실·퇴실' in editor.model.headerData(2, Qt.Vertical, Qt.ToolTipRole)
    assert editor.model.headerData(0, Qt.Vertical) == '1'
    assert editor.model.data(editor.model.index(0, col(editor, '거래일'))) == '11-03'


def test_stay_dialog_validates_range(qapp):
    from src.qt.editor_dialogs import StayDialog, _qdate
    dialog = StayDialog(date(2026, 11, 6), None, None)
    dialog.choose(_qdate(date(2026, 11, 6)))
    dialog.choose(_qdate(date(2026, 11, 8)))
    assert '2박' in dialog.selection.text()
    dialog.apply()
    assert dialog.result_dates == ('2026-11-06', '2026-11-08')
    bad = StayDialog(date(2026, 11, 6), None, None)
    bad.edits[0].setText('2026-11-08')
    bad.edits[1].setText('2026-11-07')
    bad.apply()
    assert bad.result_dates is None and '뒤로' in bad.error.text()
    empty = StayDialog(date(2026, 11, 6), date(2026, 11, 6), date(2026, 11, 7))
    empty.clear()
    empty.apply()
    assert empty.result_dates == ('', '')


def test_attendee_picker(qapp, tmp_path):
    from src.attendee_favorites import FavoriteStore
    from src.qt.editor_dialogs import AttendeePicker
    store = FavoriteStore(tmp_path / 'fav.json')
    store.save([{'label': '김', 'value': 'kim@x.com'}, {'label': '이', 'value': 'lee@x.com'}])
    picker = AttendeePicker('old@x.com', store)
    assert picker.value() == 'old@x.com'
    picker.checked['lee@x.com'] = True
    picker.manual.setText('new@x.com')
    picker.apply()
    assert picker.result_value == 'old@x.com, lee@x.com, new@x.com'


def test_run_saves_and_requests_apply(editor, monkeypatch, source):
    from src.qt import editor as module
    monkeypatch.setattr(module.QMessageBox, 'exec', lambda self: module.QMessageBox.Ok)
    editor.set_cells([(0, '코멘트', '반영')])
    editor.run()
    assert editor.outcome == 'run'
    assert json.loads(source.read_text(encoding='utf-8'))['rows'][0]['코멘트'] == '반영'


def test_run_cancel_keeps_editing(editor, monkeypatch):
    from src.qt import editor as module
    monkeypatch.setattr(module.QMessageBox, 'exec', lambda self: module.QMessageBox.Cancel)
    editor.run()
    assert editor.outcome is None


def test_close_without_saving_drops_draft(editor, monkeypatch, source):
    from src.qt import editor as module
    monkeypatch.setattr(module.QMessageBox, 'question', lambda *a, **k: module.QMessageBox.No)
    editor.set_cells([(0, '코멘트', '버림')])
    editor.autosave()
    editor.reject()
    assert not editor.ws.draft_path.exists()
    assert json.loads(source.read_text(encoding='utf-8'))['rows'][0].get('코멘트', '') == ''


def test_ai_suggestions_fill_only_blanks_in_one_undo(editor):
    editor.set_cells([(0, '코멘트', '사람이 쓴 값')])
    placed = editor.apply_ai({0: {'코멘트': 'AI', '비즈니스목적': '목적'}, 1: {'코멘트': 'AI 2'}, 9: {'코멘트': 'x'}})
    assert placed == 2
    assert value(editor, 0, '코멘트') == '사람이 쓴 값' and value(editor, 0, '비즈니스목적') == '목적'
    from PySide6.QtCore import Qt
    from src.qt.editor_model import AI_BG
    index = editor.model.index(1, col(editor, '코멘트'))
    assert editor.model.data(index, Qt.BackgroundRole) == AI_BG
    editor.undo.undo()
    assert value(editor, 1, '코멘트') == '' and value(editor, 0, '비즈니스목적') == ''
    assert editor.model.data(index, Qt.BackgroundRole) != AI_BG    # 되돌리면 보라색도 빠진다


def test_ai_target_rows(editor):
    assert editor.target_rows(False) == [0, 1, 2]
    editor.view.selectionModel().clear()
    editor.view.setCurrentIndex(editor.proxy.index(2, col(editor, '코멘트')))
    assert editor.target_rows(True) == [2]


def test_mileage_tab_is_editable_panel(editor, monkeypatch):
    from src.qt import editor as module
    from src.qt.mileage_ui import MileagePanel
    assert isinstance(editor.mileage.panel, MileagePanel)
    assert editor.tabs.tabText(1).startswith('차량 마일리지')
    asked = []
    monkeypatch.setattr(editor.mileage.panel, 'confirm_close', lambda: asked.append(1) or False)
    monkeypatch.setattr(module.QMessageBox, 'exec', lambda self: module.QMessageBox.Ok)
    editor.run()                      # 마일리지 저장 여부에서 취소하면 반영하지 않는다
    assert asked and editor.outcome is None
    editor.reject()                   # 닫기도 마일리지부터 묻고, 취소하면 닫지 않는다
    assert len(asked) == 2 and editor.result() == 0


def test_extra_attendee_column_opens_picker(editor, monkeypatch):
    from src.qt import editor as module
    monkeypatch.setattr(module, 'pick_attendees', lambda current, parent: 'a@x.com, b@x.com')
    editor.pick_extra_attendees(0)
    assert value(editor, 0, sheet.EXTRA_ATTENDEE_COLUMN) == 'a@x.com, b@x.com'


def test_stay_dates_from_table(editor, monkeypatch):
    from src.qt import editor as module

    class Fake:
        Accepted = module.QDialog.Accepted

        def __init__(self, anchor, start, end, parent, focus_end=False):
            assert anchor == date(2026, 11, 6)
            self.result_dates = ('2026-11-06', '2026-11-07')

        def exec(self):
            return module.QDialog.Accepted
    monkeypatch.setattr(module, 'StayDialog', Fake)
    editor.pick_stay_dates(2)
    assert (value(editor, 2, '입실날짜'), value(editor, 2, '퇴실날짜')) == ('2026-11-06', '2026-11-07')
    editor.undo.undo()
    assert value(editor, 2, '입실날짜') == ''
