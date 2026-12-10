"""Manual mileage table below the original card worksheet; Concur creation runs with card apply."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from .attendee_picker import Dialog
from .calendar_input import DateEntry
from .calendar_widgets import CalendarDialog, CalendarPanel
from .date_input import parse_date
from .ui_scroll import ScrollArea
from .mileage import (RATES, MileageBook, checked_row, copies_for_dates, new_row,
                      taken_dates, vehicles_store, validate_vehicles)


class VehicleManager(Dialog):
    def __init__(self, parent, on_saved=None):
        self.store = vehicles_store()
        super().__init__(parent, '차량 ID 관리 · 마일리지')
        self.rows, self.editing, self.on_saved = deepcopy(self.store.rows), None, on_saved
        self.rowconfigure(1, weight=1)
        ttk.Label(self, text='Concur 차량 ID에 본인이 지정한 이름을 정확히 등록하세요.\n'
                  f"long {RATES['long']}원/km · short {RATES['short']}원/km (사용자 제공 기준, 실제 Concur 환급률 별도 확인)",
                  wraplength=560, padding=12).grid(row=0, column=0, sticky='ew')
        self.table = ttk.Treeview(self, columns=('vehicle', 'kind', 'rate'), show='headings', selectmode='browse')
        for key, title in [('vehicle','Concur 차량 ID'), ('kind','구분'), ('rate','환급률(원/km)')]:
            self.table.heading(key,text=title); self.table.column(key,width=160,minwidth=70)
        self.table.grid(row=1,column=0,sticky='nsew',padx=12)
        self.table.bind('<<TreeviewSelect>>',self.select)
        box=ttk.Frame(self,padding=12);box.grid(row=2,column=0,sticky='ew');box.columnconfigure(1,weight=1)
        self.vehicle=tk.StringVar(self);self.kind=tk.StringVar(self,value='long')
        ttk.Label(box,text='차량 ID').grid(row=0,column=0,padx=(0,8))
        ttk.Entry(box,textvariable=self.vehicle).grid(row=0,column=1,sticky='ew')
        ttk.Combobox(box,textvariable=self.kind,values=list(RATES),state='readonly',width=10).grid(row=0,column=2,padx=6)
        actions=ttk.Frame(box);actions.grid(row=1,column=0,columnspan=3,sticky='ew',pady=10)
        for text,command in [('새 차량',self.new),('추가 / 수정',self.upsert),('선택 삭제',self.remove),('목록 저장',self.save)]:
            ttk.Button(actions,text=text,command=command).pack(side='left',padx=3)
        self.error=ttk.Label(box,wraplength=550);self.error.grid(row=2,column=0,columnspan=3,sticky='w')
        self.render();self.present()

    def render(self):
        self.table.delete(*self.table.get_children())
        for i,r in enumerate(self.rows): self.table.insert('','end',iid=str(i),values=(r['vehicle'],r['kind'],r['rate']))

    def select(self,event=None):
        selected=self.table.selection()
        if selected:
            self.editing=int(selected[0]);r=self.rows[self.editing]
            self.vehicle.set(r['vehicle']);self.kind.set(r['kind'])

    def new(self):
        self.editing=None;self.vehicle.set('');self.kind.set('long')
        self.table.selection_remove(*self.table.selection())

    def upsert(self):
        rows=deepcopy(self.rows);value={'vehicle':self.vehicle.get(),'kind':self.kind.get()}
        if self.editing is None: rows.append(value)
        else: rows[self.editing]=value
        try: self.rows=validate_vehicles(rows)
        except ValueError as exc: self.error.configure(text=str(exc));return False
        self.render();self.new();self.error.configure(text='목록 저장을 누르면 다음 실행에도 유지됩니다.');return True

    def remove(self):
        if self.editing is None: return
        if messagebox.askyesno('차량 삭제','등록 목록에서만 삭제합니다. 기존 마일리지 행은 보존합니다. 삭제할까요?',parent=self):
            del self.rows[self.editing];self.render();self.new()

    def save(self):
        if self.vehicle.get().strip():
            if not self.upsert(): return False
        self.store.rows=deepcopy(self.rows)
        try: self.store.save()
        except (ValueError,OSError) as exc: self.error.configure(text=str(exc));return False
        if self.on_saved: self.on_saved()
        super().close();return True

    def close(self):
        if (self.rows!=self.store.original or self.vehicle.get().strip()) and not messagebox.askyesno(
                '차량 목록 닫기','저장하지 않은 입력은 버리고 닫을까요?',parent=self): return
        super().close()


class MileageForm(Dialog):
    def __init__(self, panel, index=None, template=None):
        self.copying = template is not None
        title = ('차량 마일리지 복사 · 날짜 변경' if self.copying
                 else '차량 마일리지 추가' if index is None else '차량 마일리지 수정')
        super().__init__(panel,title)
        self.panel,self.index=panel,index
        if self.copying:
            self.original=deepcopy(template)
            self.original['id']=new_row()['id']
            for key in list(self.original):
                if key.startswith('concur_'):
                    self.original.pop(key, None)
        else:
            self.original=deepcopy(panel.book.rows[index]) if index is not None else new_row()
        self.snapshot=deepcopy(panel.book.rows)
        self.map_fields={k:v for k,v in self.original.items() if k.startswith('map')}
        self.chosen_image=None
        self.rowconfigure(0,weight=1)
        area=ScrollArea(self);area.grid(row=0,column=0,sticky='nsew')
        box=area.body;box.columnconfigure(1,weight=1)
        self.vars={k:tk.StringVar(self,value=str(self.original.get(k,''))) for k in
                   ('date','origin','destination','vehicle','distance','passengers')}
        if not self.vars['date'].get(): self.vars['date'].set(date.today().isoformat())
        self.vehicle_records=[]
        fields=[('거래 날짜','date'),('출발지','origin'),('도착지','destination'),('차량 ID','vehicle'),('거리 (km)','distance'),('탑승자 수','passengers')]
        for i,(label,key) in enumerate(fields):
            ttk.Label(box,text=label).grid(row=i,column=0,sticky='w',padx=(0,10),pady=6)
            if key=='date':
                widget=DateEntry(box,self.vars[key],'마일리지 거래 날짜',separator='-')
                self.date_input=widget
            elif key=='vehicle':
                frame=ttk.Frame(box);frame.columnconfigure(0,weight=1)
                self.vehicles=ttk.Combobox(frame,textvariable=self.vars[key],state='readonly')
                self.vehicles.grid(row=0,column=0,sticky='ew')
                ttk.Button(frame,text='차량 관리',command=self.manage).grid(row=0,column=1,padx=(5,0));widget=frame
            else: widget=ttk.Entry(box,textvariable=self.vars[key])
            widget.grid(row=i,column=1,sticky='ew',pady=6)
        ttk.Label(box,text='탑승자 수는 Concur의 입력 기준으로 지정하세요. 예상금액에 곱하지 않습니다.',wraplength=510).grid(row=6,column=0,columnspan=2,sticky='w')
        self.estimate=ttk.Label(box,wraplength=510);self.estimate.grid(row=7,column=0,columnspan=2,sticky='w',pady=8)
        ttk.Label(box,text='설명').grid(row=8,column=0,sticky='nw',pady=6)
        self.description=tk.Text(box,height=3,width=30,wrap='word');self.description.insert('1.0',self.original.get('description',''))
        self.description.grid(row=8,column=1,sticky='ew',pady=6)
        ttk.Button(box,text='지도 이미지 첨부',command=self.pick_image).grid(row=9,column=0,sticky='w',pady=6)
        self.map_label=ttk.Label(box,text=self.map_fields.get('map_name') or 'PNG / JPG · 20MB 이하',wraplength=370)
        self.map_label.grid(row=9,column=1,sticky='w')
        ttk.Label(box,text='지도는 실제 경로 이미지 파일을 선택하세요. 도구가 경로나 증빙을 생성하지 않습니다.\n저장 후 [저장 후 반영 대상 확인]을 누르면 카드 경비와 같은 실행에서 Concur 신규 생성됩니다.',wraplength=520).grid(row=10,column=0,columnspan=2,sticky='w',pady=6)
        foot=ttk.Frame(self,padding=12);foot.grid(row=1,column=0,sticky='ew')
        self.error=ttk.Label(foot,wraplength=540);self.error.pack(anchor='w')
        if self.copying:
            self.error.configure(text='복사본입니다. 날짜만 바꾸고 적용해도 됩니다. 기존 Concur 경비 ID·완료 상태는 복사하지 않습니다.')
        ttk.Button(foot,text='취소',command=self.close).pack(side='right')
        ttk.Button(foot,text='마일리지 표에 적용',command=self.apply).pack(side='right',padx=6)
        self.vars['vehicle'].trace_add('write',lambda *a:self.update_estimate())
        self.vars['distance'].trace_add('write',lambda *a:self.update_estimate())
        self.reload_vehicles();area.enable_children();self.present()
        if self.copying:
            self.after_idle(lambda: (self.date_input.entry.focus_set(), self.date_input.entry.selection_range(0, 'end')))

    def reload_vehicles(self):
        self.vehicle_records=vehicles_store().rows
        self.vehicles.configure(values=list(dict.fromkeys([*[r['vehicle'] for r in self.vehicle_records],
                                    *([self.original['vehicle']] if self.original.get('vehicle') else [])])))
        self.update_estimate()

    def manage(self):
        try: return VehicleManager(self,self.reload_vehicles)
        except (ValueError,OSError) as exc: self.error.configure(text=str(exc))

    def selected_vehicle(self):
        value=self.vars['vehicle'].get()
        # Existing rows retain their original rate even when vehicle settings change.
        if value==self.original.get('vehicle'): return {k:self.original[k] for k in ('vehicle','kind','rate')}
        return next((r for r in self.vehicle_records if r['vehicle']==value),None)

    def update_estimate(self):
        row=self.selected_vehicle()
        if not row: self.estimate.configure(text='차량 ID를 등록·선택하세요. 이름에서 long/short를 추측하지 않습니다.');return
        try:
            from .mileage import number
            km=number(self.vars['distance'].get(),'거리')
            amount=format(Decimal(km)*Decimal(row['rate']),',f')+'원 (예상)'
        except ValueError: amount='거리를 입력하세요'
        self.estimate.configure(text=f"{row['kind']} · {row['rate']}원/km · {amount}\n실제 Concur 환급률·반올림·저장 금액은 별도 확인이 필요합니다.")

    def pick_image(self):
        path=filedialog.askopenfilename(parent=self,title='지도 이미지 선택',filetypes=[('지도 이미지','*.png *.jpg *.jpeg')])
        if path: self.chosen_image=path;self.map_label.configure(text=Path(path).name)

    def apply(self):
        try:
            selected=self.selected_vehicle()
            if not selected: raise ValueError('차량 관리에서 본인의 Concur 차량 ID를 등록·선택하세요.')
            value={**self.original,**{k:v.get() for k,v in self.vars.items()},**selected,
                   'description':self.description.get('1.0','end-1c'),**self.map_fields}
            # Validate fields before copying the image. Revalidate its real path below.
            candidate=checked_row({**value,'map':value.get('map') or ('pending' if self.chosen_image else ''),
                                  'map_sha256':value.get('map_sha256') or ('pending' if self.chosen_image else '')})
            if self.panel.book.rows!=self.snapshot: raise ValueError('마일리지 목록이 변경되었습니다. 닫고 다시 열어 주세요.')
            if self.chosen_image: candidate.update(self.panel.book.attach_image(self.chosen_image))
            self.panel.book.check_image(candidate)
            rows=deepcopy(self.snapshot)
            if self.index is None: rows.append(candidate)
            else: rows[self.index]=candidate
            self.panel.book.commit_rows(rows);self.panel.render()
        except (ValueError,OSError) as exc:
            self.error.configure(text=str(exc));return False
        super().close();return True


class MileagePanel(ttk.LabelFrame):
    COLUMNS=[('date','거래 날짜',105),('origin','출발지',150),('destination','도착지',150),('vehicle','차량 ID',160),
             ('kind','구분',65),('distance','거리(km)',85),('rate','환급률',80),('estimate','예상금액(원)',110),
             ('passengers','탑승자 수',90),('description','설명',220),('map_name','지도 이미지',150)]

    def __init__(self,parent,folder):
        self.book=MileageBook(folder)
        super().__init__(parent,text='차량 마일리지 · 카드 경비와 별도 관리',padding=6)
        self.columnconfigure(0,weight=1);self.rowconfigure(2,weight=1)
        ttk.Label(self,text='카드 경비와 별도 표 · 저장 후 반영 대상 확인 시 카드 경비 다음에 같은 Concur 세션에서 신규 생성합니다.',wraplength=800).grid(row=0,column=0,sticky='w')
        actions=ttk.Frame(self);actions.grid(row=1,column=0,sticky='ew',pady=4)
        for text,cmd in [('추가',self.add),('선택 수정',self.edit),('선택 복사',self.copy),('여러 날짜로 복사',self.copy_dates),('선택 삭제',self.remove),('지도 보기',self.preview),
                         ('되돌리기',self.undo),('다시 실행',self.redo),('마일리지 저장',self.save)]:
            ttk.Button(actions,text=text,command=cmd).pack(side='left',padx=2)
        area=ttk.Frame(self);area.grid(row=2,column=0,sticky='nsew');area.columnconfigure(0,weight=1);area.rowconfigure(0,weight=1)
        self.table=ttk.Treeview(area,columns=[k for k,_,_ in self.COLUMNS],show='headings',height=5,selectmode='browse')
        for key,label,width in self.COLUMNS: self.table.heading(key,text=label);self.table.column(key,width=width,minwidth=50,stretch=False)
        self.table.grid(row=0,column=0,sticky='nsew')
        for orient,row,col in [('vertical',0,1),('horizontal',1,0)]:
            bar=ttk.Scrollbar(area,orient=orient,command=self.table.yview if orient=='vertical' else self.table.xview)
            bar.grid(row=row,column=col,sticky='ns' if orient=='vertical' else 'ew')
            self.table.configure(**{'yscrollcommand' if orient=='vertical' else 'xscrollcommand':bar.set})
        self.table.bind('<Double-1>',lambda event:self.edit());self.table.bind('<Return>',lambda event:self.edit())
        self.table.bind('<Control-z>',lambda event:(self.undo(),'break')[1]);self.table.bind('<Control-y>',lambda event:(self.redo(),'break')[1])
        self.note=ttk.Label(self,wraplength=800);self.note.grid(row=3,column=0,sticky='w',pady=4)
        self.render()

    def render(self):
        selected=self.table.selection()
        self.table.delete(*self.table.get_children())
        for row in self.book.rows:
            self.table.insert('','end',iid=row['id'],values=[row.get(k,'') for k,_,_ in self.COLUMNS])
        if selected and self.table.exists(selected[0]): self.table.selection_set(selected[0])
        verified=sum(r.get('concur_state')=='verified' for r in self.book.rows)
        review=sum(r.get('concur_state')=='needs_review' for r in self.book.rows)
        self.note.configure(text=f"{len(self.book.rows)}건 · "+('저장 전 변경 있음' if self.book.dirty else '로컬 저장 상태')+f' · Concur 확인 {verified}건 · 확인 필요 {review}건')

    def index(self):
        selected=self.table.selection()
        if not selected: return None
        return next((i for i,r in enumerate(self.book.rows) if r['id']==selected[0]),None)

    def add(self):
        try: return MileageForm(self)
        except (OSError,ValueError) as exc: messagebox.showerror('마일리지 입력',str(exc),parent=self)

    def edit(self):
        index=self.index()
        if index is None: messagebox.showinfo('행 선택','마일리지 행을 먼저 선택하세요.',parent=self);return
        try: return MileageForm(self,index)
        except (OSError,ValueError) as exc: messagebox.showerror('마일리지 입력',str(exc),parent=self)

    def copy(self):
        index=self.index()
        if index is None:
            messagebox.showinfo('행 선택','복사할 마일리지 행을 먼저 선택하세요.',parent=self)
            return
        try:
            return MileageForm(self,template=self.book.rows[index])
        except (OSError,ValueError) as exc:
            messagebox.showerror('마일리지 복사',str(exc),parent=self)

    def copy_dates(self):
        index=self.index()
        if index is None:
            messagebox.showinfo('행 선택','복사할 마일리지 행을 먼저 선택하세요.',parent=self)
            return
        try:
            return MileageDatesCopy(self,self.book.rows[index])
        except (OSError,ValueError) as exc:
            messagebox.showerror('마일리지 복사',str(exc),parent=self)

    def remove(self):
        index=self.index()
        if index is None: return
        if not messagebox.askyesno('마일리지 행 삭제','로컬 표에서만 삭제합니다. Concur와 지도 파일은 삭제하지 않습니다. 계속할까요?',parent=self): return
        rows=deepcopy(self.book.rows);del rows[index];self.book.commit_rows(rows);self.render()

    def undo(self): self.book.undo();self.render()
    def redo(self): self.book.redo();self.render()

    def save(self):
        try: self.book.save()
        except (ValueError,OSError) as exc:
            messagebox.showerror('마일리지 저장',str(exc),parent=self);return False
        self.render();return True

    def confirm_close(self):
        if not self.book.dirty: return True
        answer=messagebox.askyesnocancel('마일리지 저장','마일리지 표의 변경도 저장할까요? 카드 경비와 별도 파일입니다.',parent=self)
        return False if answer is None else self.save() if answer else True

    def preview(self):
        index=self.index()
        if index is None: return
        try:
            from PIL import Image,ImageTk
            path=self.book.check_image(self.book.rows[index])
            with Image.open(path) as image:
                image=image.copy();image.thumbnail((700,500))
            dialog=Dialog(self,'지도 이미지 확인')
            picture=ImageTk.PhotoImage(image,master=dialog)
            label=ttk.Label(dialog,image=picture);label.image=picture;label.pack(fill='both',expand=True)
            dialog.present()
        except (ValueError,OSError) as exc: messagebox.showerror('지도 이미지',str(exc),parent=self)


WEEKDAYS = '월화수목금토일'


class MultiDayPanel(CalendarPanel):
    """날짜를 여러 개 고르는 달력. 누르면 들어가고, 다시 누르면 빠진다.

    `taken` 은 이미 같은 경로의 행이 있는 날짜다. 회색으로 보이고 고를 수 없다 -
    골라도 건너뛸 날짜를 고르게 두면, 다섯 개를 골랐는데 네 건만 생긴 이유를 모른다.
    """
    def __init__(self, parent, initial, on_change, taken=(), months=2):
        self.chosen, self.taken, self.on_change = set(), set(taken), on_change
        super().__init__(parent, initial, self.toggle, months)

    def toggle(self, value):
        if value in self.taken:
            return
        self.chosen ^= {value}
        self.paint_selection()
        self.on_change()

    def clear(self):
        self.chosen.clear()
        self.paint_selection()
        self.on_change()

    def day_colors(self, value, col=None):
        col = value.weekday() if col is None else col
        if value in self.chosen:
            return '#14634b', '#ffffff'
        if value in self.taken:
            return '#e5e7eb', '#9ca3af'
        return '#ffffff', '#a52834' if col == 6 else '#1f2937'


class MileageDatesCopy(CalendarDialog):
    """한 행을 여러 날짜로 복사한다. 날짜만 다르고 나머지는 같다.

    한 번에 넣으므로 [되돌리기] 한 번이면 전부 사라진다.
    """
    def __init__(self, panel, source):
        super().__init__(panel, '차량 마일리지 복사 · 여러 날짜')
        self.panel, self.source = panel, deepcopy(source)
        self.snapshot = deepcopy(panel.book.rows)
        box = ttk.Frame(self, padding=14)
        box.pack(fill='both', expand=True)
        ttk.Label(box, wraplength=560, font=('맑은 고딕', 10, 'bold'),
                  text=f"{source['origin']} → {source['destination']} · "
                       f"{source['distance']}km · {source['vehicle']}").pack(anchor='w')
        ttk.Label(box, wraplength=560,
                  text='복사할 날짜를 눌러 고르세요. 다시 누르면 빠집니다. '
                       '회색 날짜는 이미 같은 경로의 행이 있어 고를 수 없습니다.'
                  ).pack(anchor='w', pady=(4, 10))
        start = parse_date(source.get('date')) or date.today()
        self.calendar = MultiDayPanel(box, start, self.changed,
                                      taken=taken_dates(source, self.snapshot))
        self.calendar.pack()
        self.summary = ttk.Label(box, wraplength=560)
        self.summary.pack(anchor='w', pady=(10, 0))
        self.error = ttk.Label(box, wraplength=560, foreground='#a52834')
        self.error.pack(anchor='w')
        foot = ttk.Frame(box)
        foot.pack(fill='x', pady=(10, 0))
        ttk.Button(foot, text='선택 지우기', command=self.calendar.clear).pack(side='left')
        ttk.Button(foot, text='취소', command=self.close).pack(side='right')
        self.apply_button = ttk.Button(foot, text='복사', command=self.apply)
        self.apply_button.pack(side='right', padx=6)
        self.changed()
        self.present(self.calendar)

    def changed(self):
        days = sorted(self.calendar.chosen)
        if days:
            shown = ', '.join(f'{d.month}/{d.day}({WEEKDAYS[d.weekday()]})' for d in days)
            self.summary.configure(text=f'{len(days)}일 선택 · {shown}')
        else:
            self.summary.configure(text='선택한 날짜가 없습니다.')
        self.apply_button.configure(text=f'{len(days)}건 복사' if days else '복사',
                                    state='normal' if days else 'disabled')
        self.error.configure(text='')

    def apply(self):
        try:
            if self.panel.book.rows != self.snapshot:
                raise ValueError('마일리지 목록이 변경되었습니다. 닫고 다시 열어 주세요.')
            self.panel.book.check_image(self.source)
            made, _ = copies_for_dates(self.source, self.calendar.chosen, self.snapshot)
            if not made:
                raise ValueError('새로 만들 날짜가 없습니다. 날짜를 골라 주세요.')
            self.panel.book.commit_rows(deepcopy(self.snapshot) + made)
            self.panel.render()
        except (ValueError, OSError) as exc:
            self.error.configure(text=str(exc))
            return False
        self.close()
        return True
