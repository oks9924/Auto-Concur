"""PySide6 차량 마일리지: 기존 Tk 화면(src/mileage_ui.py)과 같은 규칙을 지키는지 본다."""
import json
import os
from copy import deepcopy
from datetime import date

import pytest

pytest.importorskip('PySide6')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image  # noqa: E402

from src import paths  # noqa: E402
from src.mileage import BOOK_NAME, MileageBook, new_row, vehicles_store  # noqa: E402

KEYS = ('origin', 'destination', 'vehicle', 'kind', 'rate', 'distance', 'passengers',
        'description', 'map', 'map_sha256', 'map_name')


def dispose(widget):
    from PySide6.QtCore import QCoreApplication, QEvent
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def image(folder, name='map.png'):
    path = folder / name
    Image.new('RGB', (20, 20), 'white').save(path)
    return path


def ready(book, folder, **over):
    return {**new_row(), 'date': '2026-09-18', 'origin': '테스트 출발', 'destination': '테스트 도착',
            'vehicle': 'My Car', 'kind': 'long', 'rate': '280', 'distance': '12.5', 'passengers': '1',
            'description': '업무 방문', **book.attach_image(image(folder)), **over}


@pytest.fixture
def qapp():
    from src.qt.main_window import create_app
    return create_app([])


@pytest.fixture
def folder(tmp_path, monkeypatch):
    # 차량 목록(paths.at('mileage-vehicles.json'))이 실제 사용자 파일을 건드리지 않게 한다
    monkeypatch.setattr(paths, 'base', lambda: tmp_path)
    work = tmp_path / 'work'
    work.mkdir()
    return work


@pytest.fixture
def msg(monkeypatch):
    """QMessageBox 를 바꿔 끼운다. answers 에 다음 question 답을 넣는다."""
    from src.qt import mileage_ui
    calls = {'question': [], 'critical': [], 'information': [], 'answers': []}

    def question(parent, title, text, *a, **k):
        calls['question'].append((title, text))
        return calls['answers'].pop(0) if calls['answers'] else mileage_ui.QMessageBox.Yes
    monkeypatch.setattr(mileage_ui.QMessageBox, 'question', question)
    monkeypatch.setattr(mileage_ui.QMessageBox, 'critical', lambda p, t, x, *a: calls['critical'].append((t, x)))
    monkeypatch.setattr(mileage_ui.QMessageBox, 'information', lambda p, t, x, *a: calls['information'].append((t, x)))
    return calls


@pytest.fixture
def panel(qapp, folder, msg):
    from src.qt.mileage_ui import MileagePanel
    widget = MileagePanel(folder)
    yield widget
    dispose(widget)


def with_row(panel, folder, **over):
    row = ready(panel.book, folder, **over)
    panel.book.commit_rows([row])
    panel.render()
    panel.select_id(row['id'])
    return deepcopy(panel.book.rows[0])


def register(name='my-name', kind='long'):
    store = vehicles_store()
    store.rows = [{'vehicle': name, 'kind': kind}]
    store.save()


def fill(form, folder):
    register()
    form.reload_vehicles()
    form.fields['origin'].setText('출발')
    form.fields['destination'].setText('도착')
    form.fields['vehicle'].setCurrentText('my-name')
    form.fields['distance'].setText('10.5')
    form.fields['passengers'].setText('2')
    form.description.setPlainText('출장 경로')
    form.chosen_image = str(image(folder, 'route.png'))


def test_add_via_form_adds_row_and_is_dirty(panel, folder):
    seen = []
    panel.changed.connect(lambda: seen.append(True))
    form = panel.add()
    assert form.windowTitle() == '차량 마일리지 추가'
    assert form.fields['passengers'].text() == '1'  # 새 행 기본값
    fill(form, folder)
    assert '2,940' in form.estimate.text() and 'long · 280원/km' in form.estimate.text()
    assert form.apply()
    assert len(panel.book.rows) == 1 and panel.book.dirty and seen
    row = panel.book.rows[0]
    assert row['estimate'] == '2940.0' and row['passengers'] == '2' and row['map_name'] == 'route.png'
    assert (folder / row['map']).is_file()
    assert '저장 전 변경 있음' in panel.note.text()
    assert panel.table.item(0, 0).text() == '생성 대상'
    assert not (folder / BOOK_NAME).exists()  # 저장 전에는 파일을 쓰지 않는다


def test_form_validation_error_changes_nothing(panel, folder):
    form = panel.add()
    fill(form, folder)
    form.fields['distance'].setText('1,200')
    assert not form.apply()
    assert '거리(km)' in form.error.text() and not panel.book.rows and not panel.book.undo_stack
    assert not (folder / 'mileage-maps').exists()  # 검증 실패면 지도도 복사하지 않는다
    form.fields['distance'].setText('10')
    form.fields['vehicle'].setCurrentIndex(-1)
    assert not form.apply() and '차량 관리' in form.error.text()
    assert form.selected_vehicle() is None and '추측하지 않습니다' in form.estimate.text()


def test_edit_keeps_original_rate_and_changes_row(panel, folder):
    stored = with_row(panel, folder, vehicle='Old car')
    register('Old car', 'short')  # 차량 설정이 바뀌어도 기존 행은 원래 환급률 유지
    form = panel.edit()
    assert form.windowTitle() == '차량 마일리지 수정'
    assert form.fields['vehicle'].currentText() == 'Old car'
    form.fields['distance'].setText('20')
    assert form.apply()
    row = panel.book.rows[0]
    assert row['id'] == stored['id'] and row['distance'] == '20' and row['rate'] == '280' and row['kind'] == 'long'
    assert len(panel.book.rows) == 1


def test_edit_without_selection_shows_info(panel, msg):
    assert panel.edit() is None and panel.copy() is None and panel.copy_dates() is None
    assert [t for t, _ in msg['information']] == ['행 선택'] * 3
    assert '먼저 선택' in msg['information'][0][1]


def test_form_rejects_when_list_changed_meanwhile(panel, folder):
    with_row(panel, folder)
    form = panel.edit()
    panel.book.commit_rows([])
    assert not form.apply() and '변경되었습니다' in form.error.text()
    assert panel.book.rows == []


def test_copy_changes_date_only_and_clears_concur_state(panel, folder):
    stored = with_row(panel, folder, concur_state='verified', concur_stage='verified',
                      concur_expense_id='EXP-OLD', concur_receipt_verified=True)
    assert panel.table.item(0, 0).text() == '생성 확인'
    form = panel.copy()
    assert form.copying and form.windowTitle() == '차량 마일리지 복사 · 날짜 변경'
    assert '복사본입니다' in form.error.text()
    assert form.original['id'] != stored['id'] and not [k for k in form.original if k.startswith('concur_')]
    form.date_input.set_text('2026-09-19')
    assert form.apply()
    assert len(panel.book.rows) == 2 and panel.book.rows[0] == stored
    copied = panel.book.rows[1]
    assert copied['date'] == '2026-09-19' and copied['id'] != stored['id']
    assert not [k for k in copied if k.startswith('concur_')]
    assert all(copied[k] == stored[k] for k in KEYS)
    assert panel.table.item(1, 0).text() == '생성 대상'


def test_copy_cancel_creates_nothing(panel, folder):
    stored = with_row(panel, folder)
    form = panel.copy()
    form.reject()
    assert panel.book.rows == [stored]


def test_multi_date_copy_one_row_per_day_and_one_undo(panel, folder):
    stored = with_row(panel, folder, concur_state='verified', concur_expense_id='EXP-OLD')
    dialog = panel.copy_dates()
    assert not dialog.apply_button.isEnabled() and dialog.apply_button.text() == '복사'
    for day in (2, 3, 4, 5, 6):
        dialog.calendar.toggle(date(2026, 11, day))
    assert dialog.apply_button.isEnabled() and dialog.apply_button.text() == '5건 복사'
    assert '11/2(월)' in dialog.summary.text() and '11/6(금)' in dialog.summary.text()
    assert dialog.apply()
    assert [r['date'] for r in panel.book.rows] == [
        '2026-09-18', '2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05', '2026-11-06']
    assert panel.book.rows[0] == stored
    copies = panel.book.rows[1:]
    assert len({r['id'] for r in copies} | {stored['id']}) == 6
    assert not [k for r in copies for k in r if k.startswith('concur_')]
    assert all(r[k] == stored[k] for r in copies for k in KEYS)
    panel.undo()
    assert panel.book.rows == [stored]
    panel.redo()
    assert len(panel.book.rows) == 6


def test_multi_date_taken_dates_refused_and_toggle(panel, folder):
    stored = with_row(panel, folder)
    dialog = panel.copy_dates()
    assert date(2026, 9, 18) in dialog.calendar.taken
    assert dialog.calendar.day_colors(date(2026, 9, 18)) == ('#e5e7eb', '#9ca3af')
    dialog.calendar.toggle(date(2026, 9, 18))  # 원본 날짜는 이미 있어 고를 수 없다
    assert not dialog.calendar.chosen
    dialog.calendar.toggle(date(2026, 9, 21))
    dialog.calendar.toggle(date(2026, 9, 22))
    dialog.calendar.toggle(date(2026, 9, 21))  # 다시 누르면 빠진다
    assert dialog.calendar.chosen == {date(2026, 9, 22)}
    assert dialog.calendar.day_colors(date(2026, 9, 22)) == ('#14634b', '#ffffff')
    assert dialog.apply_button.text() == '1건 복사'
    dialog.calendar.clear()
    assert not dialog.apply_button.isEnabled() and dialog.summary.text() == '선택한 날짜가 없습니다.'
    dialog.reject()
    assert panel.book.rows == [stored]


def test_multi_date_calendar_click_and_months(panel, folder):
    from src.qt.mileage_ui import _qdate
    with_row(panel, folder)
    dialog = panel.copy_dates()
    first, second = dialog.calendar.calendars
    assert (first.monthShown(), second.monthShown()) == (9, 10)
    second.clicked.emit(_qdate(date(2026, 10, 7)))
    assert dialog.calendar.chosen == {date(2026, 10, 7)}
    first.setCurrentPage(2026, 12)
    assert (second.yearShown(), second.monthShown()) == (2027, 1)
    dialog.reject()


def test_multi_date_copy_missing_map_shows_error(panel, folder):
    stored = with_row(panel, folder)
    panel.book.check_image(stored).unlink()
    dialog = panel.copy_dates()
    dialog.calendar.toggle(date(2026, 11, 2))
    assert not dialog.apply() and '지도 이미지' in dialog.error.text()
    assert panel.book.rows == [stored]


def test_delete_needs_confirmation(panel, folder, msg):
    stored = with_row(panel, folder)
    msg['answers'].append(panel_answer('No'))
    panel.remove()
    assert panel.book.rows == [stored] and msg['question'][0][0] == '마일리지 행 삭제'
    msg['answers'].append(panel_answer('Yes'))
    panel.remove()
    assert panel.book.rows == []
    assert (folder / stored['map']).is_file()  # 지도 파일은 지우지 않는다
    panel.undo()
    assert panel.book.rows == [stored]


def panel_answer(name):
    from src.qt import mileage_ui
    return getattr(mileage_ui.QMessageBox, name)


def test_undo_redo_and_buttons(panel, folder):
    assert not panel.buttons['되돌리기'].isEnabled() and not panel.buttons['다시 실행'].isEnabled()
    stored = with_row(panel, folder)
    assert panel.buttons['되돌리기'].isEnabled()
    panel.undo()
    assert panel.book.rows == [] and panel.buttons['다시 실행'].isEnabled()
    panel.redo()
    assert panel.book.rows == [stored]


def test_ctrl_z_on_table_undoes_mileage(panel, folder):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    with_row(panel, folder)
    QApplication.sendEvent(panel.table, QKeyEvent(QEvent.KeyPress, Qt.Key_Z, Qt.ControlModifier))
    assert panel.book.rows == []
    QApplication.sendEvent(panel.table, QKeyEvent(QEvent.KeyPress, Qt.Key_Y, Qt.ControlModifier))
    assert len(panel.book.rows) == 1


def test_save_writes_file_and_reopens(panel, folder):
    stored = with_row(panel, folder)
    seen = []
    panel.changed.connect(lambda: seen.append(True))
    assert panel.save() and seen and not panel.book.dirty
    assert json.loads((folder / BOOK_NAME).read_text(encoding='utf-8'))['rows'] == [stored]
    assert '로컬 저장 상태' in panel.note.text()
    assert MileageBook(folder).rows == [stored]


def test_save_error_is_shown(panel, folder, msg):
    stored = with_row(panel, folder)
    panel.book.check_image(stored).write_bytes(b'changed')
    assert not panel.save()
    assert msg['critical'][0][0] == '마일리지 저장' and '지도 이미지' in msg['critical'][0][1]
    assert not (folder / BOOK_NAME).exists() and panel.book.dirty


@pytest.mark.parametrize('answer,result,saved', [('Yes', True, True), ('No', True, False), ('Cancel', False, False)])
def test_confirm_close(panel, folder, msg, answer, result, saved):
    assert panel.confirm_close() and not msg['question']  # 변경이 없으면 묻지 않는다
    with_row(panel, folder)
    msg['answers'].append(panel_answer(answer))
    assert panel.confirm_close() is result
    assert msg['question'][0][0] == '마일리지 저장'
    assert (folder / BOOK_NAME).exists() is saved


def test_reload_only_when_clean(panel, folder, qapp):
    from src.qt.mileage_ui import MileagePanel
    other = MileagePanel(folder)
    stored = with_row(other, folder)
    assert other.save()
    panel.reload()
    assert panel.book.rows == [stored]
    panel.book.commit_rows([])
    panel.reload()
    assert panel.book.rows == []  # 저장하지 않은 변경은 덮지 않는다
    dispose(other)


def test_unreadable_book_raises(qapp, folder):
    from src.qt.mileage_ui import MileagePanel
    (folder / BOOK_NAME).write_text('{"version": 9, "rows": []}', encoding='utf-8')
    with pytest.raises(ValueError):
        MileagePanel(folder)


def test_vehicle_manager_add_save_and_cancel(panel, folder, msg):
    from src.qt.mileage_ui import VehicleManager
    saved = []
    dialog = VehicleManager(panel, lambda: saved.append(True))
    dialog.vehicle.setText('Unique name')
    dialog.kind.setCurrentText('short')
    assert dialog.save() and saved
    assert vehicles_store().rows == [{'vehicle': 'Unique name', 'kind': 'short', 'rate': '470'}]
    dialog = VehicleManager(panel)
    dialog.vehicle.setText('unique NAME')
    assert not dialog.upsert() and '중복' in dialog.error.text()
    dialog.vehicle.setText('Discarded')
    msg['answers'].append(panel_answer('No'))
    dialog.reject()
    assert dialog.isVisible() or dialog.result() == 0  # 아니오면 닫지 않는다
    assert msg['question'][-1][0] == '차량 목록 닫기'
    msg['answers'].append(panel_answer('Yes'))
    dialog.reject()
    assert len(vehicles_store().rows) == 1


def test_vehicle_manager_edit_and_remove(panel, msg):
    from src.qt.mileage_ui import VehicleManager
    register('A', 'long')
    dialog = VehicleManager(panel)
    dialog.table.selectRow(0)
    assert dialog.editing == 0 and dialog.vehicle.text() == 'A'
    dialog.kind.setCurrentText('short')
    assert dialog.upsert() and dialog.rows == [{'vehicle': 'A', 'kind': 'short', 'rate': '470'}]
    dialog.table.selectRow(0)
    dialog.remove()
    assert dialog.rows == [] and msg['question'][-1][0] == '차량 삭제'
    assert dialog.save() and vehicles_store().rows == []


def test_form_manage_reloads_vehicles(panel, folder):
    form = panel.add()
    manager = form.manage()
    manager.vehicle.setText('new-car')
    assert manager.save()
    assert form.fields['vehicle'].findText('new-car') >= 0
    form.fields['vehicle'].setCurrentText('new-car')
    assert 'long · 280원/km' in form.estimate.text()
    form.reject()


def test_pick_image_and_preview(panel, folder, monkeypatch, msg):
    from src.qt import mileage_ui
    form = panel.add()
    path = image(folder, 'chosen.png')
    monkeypatch.setattr(mileage_ui.QFileDialog, 'getOpenFileName', lambda *a, **k: (str(path), ''))
    form.pick_image()
    assert form.chosen_image == str(path) and form.map_label.text() == 'chosen.png'
    form.reject()
    assert panel.preview() is None  # 선택이 없으면 아무것도 안 한다
    stored = with_row(panel, folder)
    preview = panel.preview()
    assert preview is not None and not preview.picture.pixmap().isNull()
    preview.accept()
    panel.book.check_image(stored).unlink()
    assert panel.preview() is None and msg['critical'][-1][0] == '지도 이미지'


def test_vehicle_manager_label_matches_rates(panel, folder, msg):
    from src.mileage import RATES
    from src.qt.mileage_ui import VehicleManager
    from PySide6.QtWidgets import QLabel
    dialog = VehicleManager(panel)
    texts = ' '.join(w.text() for w in dialog.findChildren(QLabel))
    assert f"long {RATES['long']}원/km · short {RATES['short']}원/km" in texts
    dialog.reject()
