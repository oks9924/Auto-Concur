from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import json
import tkinter as tk
import pytest
from PIL import Image
from src import paths, settings
from src.mileage import MileageBook, LocalRows, checked_row, new_row, number, validate_vehicles
from src.worksheet import write_json


def image(tmp_path):
    path=tmp_path/'map.png';Image.new('RGB',(20,20)).save(path);return path


def ready(book,tmp_path):
    return {**new_row(),'date':'2026-09-18','origin':'테스트 출발','destination':'테스트 도착','vehicle':'My Car',
            'kind':'long','rate':'280','distance':'12.5','passengers':'1','description':'업무 방문',
            **book.attach_image(image(tmp_path))}


def test_estimate_and_vehicle_no_inference(tmp_path):
    book=MileageBook(tmp_path);row=ready(book,tmp_path)
    assert checked_row(row)['estimate']=='3500.0'
    row['passengers']='4'
    assert checked_row(row)['estimate']=='3500.0'
    assert validate_vehicles([{'vehicle':'I choose my own name','kind':'short'}])[0]['rate']=='470'


@pytest.mark.parametrize('field,value',[('origin',''),('destination',''),('distance','0'),('distance','-1'),
    ('distance','1,200'),('distance','NaN'),('distance','Infinity'),('distance','1e4'),
    ('passengers','1.5'),('passengers','-1'),('date','bad'),('date','2026-02-30'),('description',''),
    ('kind','auto'),('map','')])
def test_invalid_row(field,value,tmp_path):
    book=MileageBook(tmp_path);row=ready(book,tmp_path);row[field]=value
    with pytest.raises(ValueError): checked_row(row)


def test_new_row_defaults_to_one_passenger_and_saved_zero_is_kept(tmp_path):
    assert new_row()['passengers']=='1'
    book=MileageBook(tmp_path);row={**ready(book,tmp_path),'passengers':'0'}
    book.commit_rows([row]);book.save()
    assert MileageBook(tmp_path).rows[0]['passengers']=='0'  # 저장된 0은 1로 바꾸지 않는다
    # 빈 값·누락은 다른 숫자 칸과 같이 거부한다(조용히 1로 채우지 않는다)
    for bad in ({**row,'passengers':''},{k:v for k,v in row.items() if k!='passengers'}):
        with pytest.raises(ValueError): checked_row(bad)


def test_independent_storage_restore_undo(tmp_path):
    card=tmp_path/'workbook.json';card.write_text('original card data')
    book=MileageBook(tmp_path);row=ready(book,tmp_path)
    book.commit_rows([row]);assert book.dirty
    book.undo();assert not book.rows
    book.redo();book.save()
    assert MileageBook(tmp_path).rows[0]['vehicle']=='My Car'
    assert card.read_text()=='original card data'
    original=image(tmp_path);original.unlink()
    assert book.check_image(book.rows[0]).is_file()


def test_missing_map_and_tampering(tmp_path):
    book=MileageBook(tmp_path);row=ready(book,tmp_path);book.commit_rows([row]);book.save()
    book.check_image(row).write_bytes(b'changed')
    with pytest.raises(ValueError): book.save()
    row['map']='../private.png'
    with pytest.raises(ValueError): book.image_path(row)


def test_invalid_image_and_duplicate_id(tmp_path):
    book=MileageBook(tmp_path)
    bad=tmp_path/'bad.png';bad.write_text('not an image')
    with pytest.raises(OSError): book.attach_image(bad)
    row=ready(book,tmp_path)
    with pytest.raises(ValueError): book.commit_rows([row,row])


def test_stale_store_and_duplicate_vehicle(tmp_path):
    path=tmp_path/'v.json';a=LocalRows(path,validate_vehicles);b=LocalRows(path,validate_vehicles)
    a.rows=[{'vehicle':'V','kind':'short'}];a.save()
    b.rows=[{'vehicle':'other','kind':'long'}]
    with pytest.raises(ValueError): b.save()
    with pytest.raises(ValueError): validate_vehicles([{'vehicle':'V','kind':'long'},{'vehicle':'v','kind':'short'}])
    assert LocalRows(path,validate_vehicles).rows[0]['vehicle']=='V'


def test_failed_save_preserves_original(tmp_path,monkeypatch):
    book=MileageBook(tmp_path);book.commit_rows([ready(book,tmp_path)]);book.save();original=book.path.read_bytes()
    book.rows[0]['description']='changed'
    monkeypatch.setattr('src.mileage.os.replace',lambda *a:(_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError): book.save()
    assert book.path.read_bytes()==original and book.dirty


@pytest.fixture
def editor(tmp_path,monkeypatch,tk_window):
    from src.worksheet_editor import Editor
    from src.organize import MANIFEST_COLUMNS
    monkeypatch.setattr(paths,'base',lambda:tmp_path)
    root=tk_window;root.geometry('1200x900');root.update()
    row={**dict.fromkeys(MANIFEST_COLUMNS,''),'승인번호':'T','파일명':'T.pdf','거래일':'2026-09-18','금액':'100', '가맹점명':'테스트'}
    file=tmp_path/'workbook.json';write_json(file,{'version':1,'rows':[row]})
    e=Editor(root,file,deepcopy(settings.DEFAULTS));root.update()
    yield e
    # tk_window owns cleanup, including when editor construction fails.


def fill(form,folder):
    from src.mileage import vehicles_store
    store=vehicles_store();store.rows=[{'vehicle':'my-name','kind':'long'}];store.save()
    form.reload_vehicles()
    for key,value in {'origin':'출발','destination':'도착','vehicle':'my-name','distance':'10.5','passengers':'2'}.items(): form.vars[key].set(value)
    form.description.insert('1.0','출장 경로')
    form.chosen_image=str(image(folder))


def test_add_panel_form_separate_rows_and_image(editor):
    original=deepcopy(editor.model.rows);original_disk=editor.model.target.read_bytes()
    assert editor.mileage_panel is None
    form=editor.add_mileage()
    assert form.vars['passengers'].get()=='1'  # 새 행 기본값
    fill(form,editor.model.target.parent)
    assert form.apply()
    panel=editor.mileage_panel
    assert len(panel.book.rows)==1 and len(editor.tables.panes())==2
    assert panel.book.rows[0]['estimate']=='2940.0'
    assert panel.save() and editor.model.rows==original
    assert editor.model.target.read_bytes()==original_disk
    panel.undo();assert not panel.book.rows
    panel.redo();assert len(panel.book.rows)==1


def test_cancel_does_not_create_row(editor):
    form=editor.add_mileage();fill(form,editor.model.target.parent);form.close()
    assert not editor.mileage_panel.book.rows


def test_saved_panel_reopens(editor):
    from src.worksheet_editor import Editor
    panel=editor.show_mileage();panel.book.commit_rows([ready(panel.book,editor.model.target.parent)]);panel.save()
    second=Editor(editor.master,editor.model.target,deepcopy(settings.DEFAULTS))
    assert second.mileage_panel is None  # initial card table can paint first
    second.update_idletasks()
    assert second.mileage_panel is not None and len(second.mileage_panel.book.rows)==1
    second.destroy()


def test_vehicle_manager_save_and_cancel(editor,monkeypatch):
    from src.mileage_ui import VehicleManager
    from src.mileage import vehicles_store
    dialog=VehicleManager(editor);dialog.vehicle.set('Unique name');dialog.kind.set('short');assert dialog.save()
    assert vehicles_store().rows==[{'vehicle':'Unique name','kind':'short','rate':'470'}]
    dialog=VehicleManager(editor);dialog.vehicle.set('Discarded')
    monkeypatch.setattr('src.mileage_ui.messagebox.askyesno',lambda *a,**k:True)
    dialog.close();assert len(vehicles_store().rows)==1


def test_copy_mileage_changes_date_only_and_clears_concur_state(editor):
    panel=editor.show_mileage()
    source=ready(panel.book,editor.model.target.parent)
    source.update({
        'concur_state':'verified',
        'concur_stage':'verified',
        'concur_expense_id':'EXP-OLD',
        'concur_receipt_verified':True,
        'concur_note':'old result',
    })
    panel.book.commit_rows([source]);panel.render()
    stored=deepcopy(panel.book.rows[0])
    panel.table.selection_set(stored['id'])

    form=panel.copy()
    assert form is not None and form.copying
    assert form.original['id']!=stored['id']
    assert not [key for key in form.original if key.startswith('concur_')]
    for key in ('origin','destination','vehicle','kind','rate','distance','passengers',
                'description','map','map_sha256','map_name'):
        assert form.original[key]==stored[key]

    form.vars['date'].set('2026-09-19')
    assert form.apply()
    assert len(panel.book.rows)==2
    copied=panel.book.rows[1]
    assert copied['date']=='2026-09-19'
    assert copied['id']!=stored['id']
    assert not [key for key in copied if key.startswith('concur_')]
    for key in ('origin','destination','vehicle','kind','rate','distance','passengers',
                'description','map','map_sha256','map_name'):
        assert copied[key]==stored[key]


def test_copy_mileage_cancel_creates_nothing(editor):
    panel=editor.show_mileage()
    source=ready(panel.book,editor.model.target.parent)
    panel.book.commit_rows([source]);panel.render()
    panel.table.selection_set(source['id'])
    form=panel.copy()
    form.close()
    assert len(panel.book.rows)==1 and panel.book.rows[0]['id']==source['id']



def test_copy_to_many_dates_makes_one_row_per_day_and_one_undo(editor):
    from datetime import date
    panel=editor.show_mileage()
    source=ready(panel.book,editor.model.target.parent)
    source.update({'concur_state':'verified','concur_expense_id':'EXP-OLD'})
    panel.book.commit_rows([source]);panel.render()
    stored=deepcopy(panel.book.rows[0])
    panel.table.selection_set(stored['id'])

    dialog=panel.copy_dates()
    assert dialog is not None
    assert str(dialog.apply_button.cget('state'))=='disabled'
    for day in (2,3,4,5,6):
        dialog.calendar.toggle(date(2026,11,day))
    assert dialog.apply_button.cget('text')=='5건 복사'
    assert '11/2(월)' in dialog.summary.cget('text') and '11/6(금)' in dialog.summary.cget('text')
    assert dialog.apply()

    assert [r['date'] for r in panel.book.rows]==[
        '2026-09-18','2026-11-02','2026-11-03','2026-11-04','2026-11-05','2026-11-06']
    assert panel.book.rows[0]==stored
    copies=panel.book.rows[1:]
    assert len({r['id'] for r in copies}|{stored['id']})==6
    assert not [key for row in copies for key in row if key.startswith('concur_')]
    for row in copies:
        for key in ('origin','destination','vehicle','kind','rate','distance','passengers',
                    'description','map','map_sha256','map_name'):
            assert row[key]==stored[key]
    panel.undo()
    assert panel.book.rows==[stored]


def test_copy_to_many_dates_toggle_taken_and_cancel(editor):
    from datetime import date
    panel=editor.show_mileage()
    source=ready(panel.book,editor.model.target.parent)
    panel.book.commit_rows([source]);panel.render()
    panel.table.selection_set(source['id'])

    dialog=panel.copy_dates()
    dialog.calendar.toggle(date(2026,9,18))          # 원본 날짜는 이미 있어 고를 수 없다
    assert not dialog.calendar.chosen
    dialog.calendar.toggle(date(2026,9,21));dialog.calendar.toggle(date(2026,9,22))
    dialog.calendar.toggle(date(2026,9,21))          # 다시 누르면 빠진다
    assert dialog.calendar.chosen=={date(2026,9,22)}
    assert dialog.apply_button.cget('text')=='1건 복사'
    dialog.close()
    assert len(panel.book.rows)==1 and panel.book.rows[0]['id']==source['id']


def test_copy_to_many_dates_needs_a_selected_row(editor,monkeypatch):
    panel=editor.show_mileage()
    shown=[]
    monkeypatch.setattr('src.mileage_ui.messagebox.showinfo',lambda *a,**k:shown.append(a))
    assert panel.copy_dates() is None and shown


def test_corrected_long_short_rates_and_old_rows_migrate(tmp_path):
    assert validate_vehicles([{'vehicle':'long-car','kind':'long'}])[0]['rate']=='280'
    assert validate_vehicles([{'vehicle':'short-car','kind':'short'}])[0]['rate']=='470'
    book=MileageBook(tmp_path)
    row=ready(book,tmp_path)
    row['kind']='long';row['rate']='470'
    migrated=checked_row(row)
    assert migrated['rate']=='280'
    assert migrated['estimate']=='3500.0'


def test_rows_from_swapped_period_recompute_unless_created_in_concur(tmp_path):
    """2026-12-10 a734894 저장분(long 470 · short 280)은 Concur 에 만들기 전이면 바로잡고, 만든 행은 그대로 둔다."""
    book=MileageBook(tmp_path)
    row=ready(book,tmp_path)
    row['kind']='long';row['rate']='470'
    assert checked_row(row)['rate']=='280'
    made=dict(row,concur_expense_id='EXP-1',concur_state='needs_review')
    kept=checked_row(made)
    assert kept['rate']=='470' and kept['estimate']==format(Decimal(kept['distance'])*470,'f')
    made['rate']='123'  # 알 수 없는 값은 지키지 않고 구분에서 다시 정한다
    assert checked_row(made)['rate']=='280'
