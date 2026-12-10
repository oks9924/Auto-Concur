from pathlib import Path
from PIL import Image
from src.mileage import MileageBook, new_row
from src import mileage_concur


def prepared(tmp_path):
    image=tmp_path/'map.png'
    Image.new('RGB',(8,8)).save(image)
    book=MileageBook(tmp_path)
    row={**new_row(),'date':'2026-09-18','origin':'출발','destination':'도착',
         'vehicle':'My Car','kind':'long','rate':'470','distance':'10',
         'passengers':'1','description':'업무 이동',
         **book.attach_image(image)}
    book.commit_rows([row]);book.save()
    return book


class Closeable:
    def close(self): pass
    def stop(self): pass


def test_verified_mileage_is_persisted_and_not_created_twice(tmp_path,monkeypatch):
    prepared(tmp_path)
    calls=[]
    monkeypatch.setattr(mileage_concur.ar,'open_report',lambda:(Closeable(),Closeable(),object(),'https://example/reports/R'))
    monkeypatch.setattr(mileage_concur,'create_one',lambda page,url,row,image:(calls.append(row['id']) or 'EXP-1'))
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:True)
    assert mileage_concur.run(tmp_path,True,None)==0
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='verified' and saved['concur_expense_id']=='EXP-1'
    assert saved['concur_receipt_verified'] is True
    assert len(calls)==1
    assert mileage_concur.run(tmp_path,True,None)==0
    assert len(calls)==1


def test_uncertain_create_is_never_auto_retried(tmp_path,monkeypatch):
    prepared(tmp_path)
    calls=[]
    monkeypatch.setattr(mileage_concur.ar,'open_report',lambda:(Closeable(),Closeable(),object(),'https://example/reports/R'))
    def uncertain(*args):
        calls.append(1)
        raise mileage_concur.UncertainMileageCreate('save unknown')
    monkeypatch.setattr(mileage_concur,'create_one',uncertain)
    assert mileage_concur.run(tmp_path,True,None)==1
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='needs_review'
    assert len(calls)==1
    assert mileage_concur.run(tmp_path,True,None)==1
    assert len(calls)==1


def test_preview_does_not_open_browser(tmp_path,monkeypatch):
    prepared(tmp_path)
    monkeypatch.setattr(mileage_concur.ar,'open_report',lambda:(_ for _ in ()).throw(AssertionError('browser opened')))
    assert mileage_concur.run(tmp_path,False,None)==0


def test_expense_id_parser():
    assert mileage_concur._expense_id('https://x/nui/expense/reports/R/expenses/ABC123?x=1')=='ABC123'
    assert mileage_concur._expense_id('https://x/nui/expense/reports/R') is None


class FakePage:
    def __init__(self):
        self.url='https://eu2.concursolutions.com/nui/expense/reports/R'
        self.gotos=[]
    def goto(self,url,wait_until=None):
        self.url=url
        self.gotos.append(url)
    def wait_for_timeout(self,ms):
        pass


def test_create_one_clicks_manual_create_before_mileage_type(tmp_path,monkeypatch):
    page=FakePage()
    events=[]
    ids=iter([{'OLD'},{'OLD','NEW'}])
    monkeypatch.setattr(mileage_concur,'check_context',lambda *a:None)
    monkeypatch.setattr(mileage_concur,'_report_ids',lambda *a:next(ids))
    monkeypatch.setattr(mileage_concur.ui,'click_target',
        lambda page,script,what,*args,**kwargs:events.append(what))
    def manual(page,labels,what,timeout=10000):
        assert '수동으로 경비 생성' in labels
        events.append(what)
    monkeypatch.setattr(mileage_concur,'_click_unique_text',manual)
    def mileage_type(page):
        events.append('자동차 마일리지 유형')
        page.url='https://eu2.concursolutions.com/nui/expense/reports/R/expenses/NEW'
    monkeypatch.setattr(mileage_concur,'_select_mileage_type',mileage_type)
    monkeypatch.setattr(mileage_concur,'_fill',lambda *a,**k:None)
    monkeypatch.setattr(mileage_concur,'_select_vehicle',lambda *a,**k:None)
    monkeypatch.setattr(mileage_concur,'_upload_map',lambda *a,**k:None)
    row={'date':'2026-09-18','origin':'A','destination':'B','vehicle':'V',
         'distance':'1','passengers':'1','description':'D'}
    assert mileage_concur.create_one(page,page.url,row,tmp_path/'map.png')=='NEW'
    assert events[:3]==['경비 추가','수동으로 경비 생성','자동차 마일리지 유형']
    assert '마일리지 저장' in events


def test_multiple_mileage_rows_each_persist_verified_id(tmp_path,monkeypatch):
    book=prepared(tmp_path)
    image=tmp_path/'map2.png';Image.new('RGB',(8,8)).save(image)
    second={**new_row(),'date':'2026-09-19','origin':'C','destination':'D',
            'vehicle':'My Car','kind':'long','rate':'470','distance':'2',
            'passengers':'1','description':'두 번째',**book.attach_image(image)}
    book.commit_rows([*book.rows,second]);book.save()
    calls=[]
    monkeypatch.setattr(mileage_concur.ar,'open_report',
        lambda:(Closeable(),Closeable(),object(),'https://example/reports/R'))
    monkeypatch.setattr(mileage_concur,'create_one',
        lambda page,url,row,image:(calls.append(row['id']) or 'EXP-'+row['id'][:6]))
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:True)
    assert mileage_concur.run(tmp_path,True,None)==0
    saved=MileageBook(tmp_path).rows
    assert len(calls)==2
    assert all(r['concur_state']=='verified' and r['concur_expense_id'].startswith('EXP-') for r in saved)
    assert mileage_concur.run(tmp_path,True,None)==0
    assert len(calls)==2


def test_known_prewrite_ui_failure_is_retryable(tmp_path,monkeypatch):
    book=prepared(tmp_path)
    book.rows[0]['concur_state']='needs_review'
    book.rows[0]['concur_note']='Locator.click timeout [data-auto-mileage-combo="1"]'
    book.save()
    info=mileage_concur.status(tmp_path)
    assert info['pending']==1 and info['needs_review']==0 and info['retryable_prewrite']==1

    called=[]
    monkeypatch.setattr(mileage_concur,'create_one',
        lambda page,url,row,image:(called.append(row['id']) or 'EXP-RETRY'))
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:True)
    result=mileage_concur.run_in_session(object(),'https://example/reports/R',tmp_path,True,None)
    assert result==0 and len(called)==1
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='verified' and saved['concur_expense_id']=='EXP-RETRY'


def test_safe_pre_save_screen_failure_stays_retryable(tmp_path,monkeypatch):
    prepared(tmp_path)
    monkeypatch.setattr(mileage_concur,'create_one',
        lambda *a,**k:(_ for _ in ()).throw(mileage_concur.MileageConcurError('상세 화면을 못 찾음')))
    result=mileage_concur.run_in_session(object(),'https://example/reports/R',tmp_path,True,None)
    assert result==1
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='retryable'
    assert '상세 화면' in saved['concur_note']
    assert mileage_concur.status(tmp_path)['pending']==1


class Page:
    def __init__(self):
        self.url='https://example/reports/R'
        self.gotos=[]
    def goto(self,url,wait_until=None):
        self.url=url;self.gotos.append(url)


def test_legacy_presave_id_reuses_real_report_draft(tmp_path,monkeypatch):
    book=prepared(tmp_path)
    book.rows[0]['concur_state']='needs_review'
    book.rows[0]['concur_expense_id']='EXP-DRAFT'
    book.rows[0]['concur_note']='거래 날짜 입력칸을 하나로 확인하지 못했습니다.'
    book.save()
    info=mileage_concur.status(tmp_path)
    assert info['pending']==1 and info['retryable_prewrite']==1 and info['needs_review']==0

    page=Page();called=[]
    monkeypatch.setattr(mileage_concur,'check_context',lambda *a:None)
    monkeypatch.setattr(mileage_concur,'_report_ids',lambda page,strict=False:{'EXP-DRAFT'})
    monkeypatch.setattr(mileage_concur.ui,'wait_condition',lambda *a,**k:True)
    monkeypatch.setattr(mileage_concur,'_fill_and_save',
        lambda page,url,row,image,draft,before:(called.append(('resume',draft)) or draft))
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:True)
    monkeypatch.setattr(mileage_concur,'create_one',
        lambda *a,**k:(_ for _ in ()).throw(AssertionError('must not create duplicate')))
    result=mileage_concur.run_in_session(page,'https://example/reports/R',tmp_path,True,None)
    assert result==0 and called==[('resume','EXP-DRAFT')]
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='verified' and saved['concur_expense_id']=='EXP-DRAFT'


def test_legacy_presave_id_missing_from_complete_report_creates_fresh(tmp_path,monkeypatch):
    book=prepared(tmp_path)
    book.rows[0]['concur_state']='needs_review'
    book.rows[0]['concur_expense_id']='EXP-TEMP'
    book.rows[0]['concur_note']='이전에 생성된 것으로 기록한 마일리지 경비 ID를 현재 리포트에서 찾지 못했습니다. 중복 생성을 막기 위해 새 경비를 만들지 않습니다.'
    book.save()

    page=Page();calls=[]
    monkeypatch.setattr(mileage_concur,'check_context',lambda *a:None)
    monkeypatch.setattr(mileage_concur,'_report_ids',lambda page,strict=False:set())
    monkeypatch.setattr(mileage_concur,'create_one',
        lambda page,url,row,image:(calls.append(row['id']) or 'EXP-NEW'))
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:True)
    result=mileage_concur.run_in_session(page,'https://example/reports/R',tmp_path,True,None)
    assert result==0 and len(calls)==1
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='verified'
    assert saved['concur_expense_id']=='EXP-NEW'
    assert 'concur_draft_id' not in saved


def test_presave_failure_with_url_id_stays_retryable_not_needs_review(tmp_path,monkeypatch):
    prepared(tmp_path)
    monkeypatch.setattr(mileage_concur,'create_one',
        lambda *a,**k:(_ for _ in ()).throw(mileage_concur.RetryableMileageCreate(
            '거래 날짜 입력칸을 하나로 확인하지 못했습니다.','EXP-TEMP')))
    result=mileage_concur.run_in_session(object(),'https://example/reports/R',tmp_path,True,None)
    assert result==1
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='retryable'
    assert saved['concur_stage']=='pre_save'
    assert saved['concur_draft_id']=='EXP-TEMP'
    assert 'concur_expense_id' not in saved


def test_mileage_save_targets_expense_save_button(tmp_path,monkeypatch):
    page=FakePage()
    page.url='https://example/reports/R/expenses/EXP-1'
    called=[]
    monkeypatch.setattr(mileage_concur,'_fill',lambda *a,**k:None)
    monkeypatch.setattr(mileage_concur,'_select_vehicle',lambda *a,**k:None)
    monkeypatch.setattr(mileage_concur,'_upload_map',lambda *a,**k:None)
    monkeypatch.setattr(mileage_concur,'check_context',lambda *a:None)
    monkeypatch.setattr(mileage_concur,'_report_ids',lambda *a,**k:{'EXP-1'})
    monkeypatch.setattr(mileage_concur.ui,'click_target',
        lambda page,script,what,arg=None,**kwargs:called.append((what,arg)))
    row={'date':'2026-09-18','origin':'A','destination':'B','vehicle':'V',
         'distance':'1','passengers':'1','description':'D'}
    result=mileage_concur._fill_and_save(
        page,'https://example/reports/R',row,tmp_path/'map.png','EXP-1',set())
    assert result=='EXP-1'
    save=[item for item in called if item[0]=='마일리지 저장']
    assert save==[('마일리지 저장','경비 저장,저장,Save Expense,Save')]


def test_old_verified_expense_without_receipt_flag_is_scheduled_for_receipt_check(tmp_path):
    book=prepared(tmp_path)
    book.rows[0]['concur_state']='verified'
    book.rows[0]['concur_stage']='verified'
    book.rows[0]['concur_expense_id']='EXP-EXISTING'
    book.rows[0].pop('concur_receipt_verified',None)
    book.save()
    info=mileage_concur.status(tmp_path)
    assert info['pending']==1
    assert info['created_receipt_check']==1
    assert info['verified']==0


def test_existing_expense_missing_receipt_is_repaired_without_new_expense(tmp_path,monkeypatch):
    book=prepared(tmp_path)
    book.rows[0]['concur_state']='verified'
    book.rows[0]['concur_stage']='verified'
    book.rows[0]['concur_expense_id']='EXP-EXISTING'
    book.save()

    states=iter([False, True])
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:next(states))
    repaired=[]
    monkeypatch.setattr(mileage_concur,'_repair_receipt',
        lambda page,url,row,image,eid:(repaired.append(eid) or True))
    monkeypatch.setattr(mileage_concur,'create_one',
        lambda *a,**k:(_ for _ in ()).throw(AssertionError('must not create another expense')))

    result=mileage_concur.run_in_session(object(),'https://example/reports/R',tmp_path,True,None)
    assert result==0
    assert repaired==['EXP-EXISTING']
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_expense_id']=='EXP-EXISTING'
    assert saved['concur_receipt_verified'] is True
    assert saved['concur_state']=='verified'


def test_existing_expense_with_receipt_is_only_marked_complete(tmp_path,monkeypatch):
    book=prepared(tmp_path)
    book.rows[0]['concur_state']='verified'
    book.rows[0]['concur_expense_id']='EXP-EXISTING'
    book.save()
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:True)
    monkeypatch.setattr(mileage_concur,'_repair_receipt',
        lambda *a,**k:(_ for _ in ()).throw(AssertionError('must not upload duplicate receipt')))
    result=mileage_concur.run_in_session(object(),'https://example/reports/R',tmp_path,True,None)
    assert result==0
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_receipt_verified'] is True


def test_new_expense_without_receipt_is_not_marked_fully_verified(tmp_path,monkeypatch):
    prepared(tmp_path)
    monkeypatch.setattr(mileage_concur,'create_one',lambda *a,**k:'EXP-NEW')
    monkeypatch.setattr(mileage_concur,'_receipt_state',lambda *a,**k:False)
    result=mileage_concur.run_in_session(object(),'https://example/reports/R',tmp_path,True,None)
    assert result==1
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_expense_id']=='EXP-NEW'
    assert saved['concur_state']=='receipt_missing'
    assert saved['concur_receipt_verified'] is False
    assert mileage_concur.status(tmp_path)['pending']==1


def test_rate_mismatch_hold_stops_without_creating(tmp_path,monkeypatch):
    prepared(tmp_path)
    calls=[]
    def held(*a,**k):
        calls.append(1)
        raise mileage_concur.MileageRateHold('Concur 차량 환급률(280원/km)이 계획(470원/km)과 다릅니다')
    monkeypatch.setattr(mileage_concur,'create_one',held)
    result=mileage_concur.run_in_session(object(),'https://example/reports/R',tmp_path,True,None)
    assert result==1 and len(calls)==1
    assert '환급률 불일치' in result.summary
    saved=MileageBook(tmp_path).rows[0]
    assert saved['concur_state']=='retryable' and saved['concur_stage']=='pre_save'
    assert '280원/km' in saved['concur_note']
    assert 'concur_expense_id' not in saved and 'concur_draft_id' not in saved
