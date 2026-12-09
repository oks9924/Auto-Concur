"""AI 빈칸 채우기 화면: AI 설정(내 API 키) · 프로젝트 관리 · 채우기 창."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from . import ai_fill, ai_plan, projects, secret_store, settings, taxi_route
from .calendar_input import DateEntry
from .attendee_picker import Dialog

REGIONS = ["ap-northeast-2", "ap-northeast-1", "us-east-1", "us-west-2", "eu-central-1", "eu-west-1"]


def _run_in_background(widget, work, done):
    """work() 를 스레드에서 돌리고, 끝나면 창 스레드에서 done(결과, 예외)."""
    box: queue.Queue = queue.Queue()

    def runner():
        try:
            box.put((work(), None))
        except Exception as exc:  # 화면에 보여 준다
            box.put((None, exc))
    threading.Thread(target=runner, daemon=True).start()

    def poll():
        try:
            result, error = box.get_nowait()
        except queue.Empty:
            if widget.winfo_exists():
                widget.after(200, poll)
            return
        if widget.winfo_exists():
            done(result, error)
    widget.after(200, poll)


class AISettings(Dialog):
    """내 Bedrock API 키·리전·모델. 키는 이 PC의 내 Windows 계정에만 저장된다."""

    def __init__(self, parent, cfg: dict, on_saved=None, on_key=None):
        super().__init__(parent, 'AI 설정 · Bedrock')
        # on_key: 키를 저장·지운 뒤 부른다 - 키가 있을 때만 AI 기능이 보이므로 화면을 다시 그린다.
        self.cfg, self.on_saved, self.on_key = cfg, on_saved, on_key
        box = ttk.Frame(self, padding=16)
        box.grid(row=0, column=0, sticky='nsew')
        box.columnconfigure(1, weight=1)
        ttk.Label(box, wraplength=560, text=(
            '사람마다 자기 Amazon Bedrock API 키를 넣어 씁니다.\n'
            '키는 이 PC의 내 Windows 계정에만 암호화해 저장하고, 프로그램 폴더에는 남기지 않습니다. '
            '프로그램을 나눠 줘도 키는 같이 가지 않습니다.\n'
            '키 받는 곳: AWS 콘솔 → Amazon Bedrock → API keys (회사 AWS 관리자에게 문의)')).grid(
            row=0, column=0, columnspan=3, sticky='w', pady=(0, 12))
        ttk.Label(box, text='API 키').grid(row=1, column=0, sticky='w', padx=(0, 10))
        self.key = tk.StringVar(self)
        ttk.Entry(box, textvariable=self.key, show='•').grid(row=1, column=1, sticky='ew')
        keys = ttk.Frame(box)
        keys.grid(row=1, column=2, padx=(6, 0))
        ttk.Button(keys, text='키 저장', command=self.save_key).pack(side='left')
        ttk.Button(keys, text='키 지우기', command=self.clear_key).pack(side='left', padx=(4, 0))
        self.saved = ttk.Label(box, foreground='#536273')
        self.saved.grid(row=2, column=1, columnspan=2, sticky='w', pady=(4, 10))
        ttk.Label(box, text='리전').grid(row=3, column=0, sticky='w', padx=(0, 10), pady=6)
        self.region = tk.StringVar(self, cfg.get('ai_region') or ai_fill.DEFAULT_REGION)
        ttk.Combobox(box, textvariable=self.region, values=REGIONS).grid(row=3, column=1, sticky='w', pady=6)
        ttk.Label(box, text='모델').grid(row=4, column=0, sticky='w', padx=(0, 10), pady=6)
        labels = [label for _, label in ai_fill.MODELS]
        current = dict(ai_fill.MODELS).get(cfg.get('ai_model'), labels[0])
        self.model = tk.StringVar(self, current)
        ttk.Combobox(box, textvariable=self.model, values=labels, state='readonly', width=30).grid(
            row=4, column=1, sticky='w', pady=6)
        ttk.Label(box, wraplength=560, foreground='#536273', text=(
            '키를 만든 리전과 같아야 합니다. 회사에서 쓸 수 있는 모델이 아니면 연결 테스트에서 알려 줍니다.')).grid(
            row=5, column=0, columnspan=3, sticky='w')
        self.result = ttk.Label(box, wraplength=560)
        self.result.grid(row=6, column=0, columnspan=3, sticky='w', pady=10)
        foot = ttk.Frame(box)
        foot.grid(row=7, column=0, columnspan=3, sticky='ew')
        self.test_button = ttk.Button(foot, text='연결 테스트', command=self.test)
        self.test_button.pack(side='left')
        ttk.Button(foot, text='닫기', command=self.close).pack(side='right')
        ttk.Button(foot, text='리전·모델 저장', command=self.save_options).pack(side='right', padx=6)
        self.show_saved()
        self.geometry('640x430')
        self.present()

    def model_id(self):
        return next((m for m, label in ai_fill.MODELS if label == self.model.get()), ai_fill.DEFAULT_MODEL)

    def show_saved(self):
        stored = secret_store.load()
        self.saved.configure(text=f'저장된 키: {secret_store.hint(stored)}' if stored else '저장된 키 없음')

    def save_key(self):
        try:
            secret_store.save(self.key.get())
        except (ValueError, OSError) as exc:
            self.result.configure(text=str(exc), foreground='#a52834')
            return
        self.key.set('')
        self.show_saved()
        self.result.configure(text='키를 저장했습니다. [연결 테스트]로 확인해 보세요. '
                                   '열려 있는 작업지 화면은 다시 열어야 AI 기능이 보입니다.', foreground='#14634b')
        if self.on_key:
            self.on_key()

    def clear_key(self):
        if messagebox.askyesno('키 지우기', '이 PC에 저장된 Bedrock API 키를 지울까요?', parent=self):
            secret_store.clear()
            self.show_saved()
            if self.on_key:
                self.on_key()

    def save_options(self):
        values = {'ai_region': self.region.get().strip() or ai_fill.DEFAULT_REGION, 'ai_model': self.model_id()}
        cfg = settings.load()
        cfg.update(values)
        settings.save(cfg)
        self.cfg.update(values)
        if self.on_saved:
            self.on_saved(values)
        self.result.configure(text='리전·모델을 저장했습니다.', foreground='#14634b')

    def test(self):
        key = self.key.get().strip() or secret_store.load()
        region, model = self.region.get().strip(), self.model_id()
        self.test_button.state(['disabled'])
        self.result.configure(text='Bedrock 에 묻는 중…', foreground='#536273')

        def done(served, error):
            self.test_button.state(['!disabled'])
            if error:
                self.result.configure(text=f'연결 실패: {error}', foreground='#a52834')
            else:
                self.result.configure(text=f'연결 성공 · {served}', foreground='#14634b')
        _run_in_background(self, lambda: ai_fill.test(key, region, model), done)


class ProjectManager(Dialog):
    """AI가 목적·코멘트에 넣을 프로젝트명. 메모에는 고객사·현장·기간 같은 단서를 적는다."""

    def __init__(self, parent, on_saved=None):
        super().__init__(parent, '프로젝트 관리')
        self.on_saved = on_saved
        self.rows = projects.load()
        self.editing = None
        self.rowconfigure(1, weight=1)
        ttk.Label(self, padding=(14, 12, 14, 4), wraplength=600, text=(
            '여기 적은 프로젝트명이 AI 제안의 비즈니스목적·코멘트 문장에 들어갑니다. '
            '메모에는 고객사, 현장, 기간처럼 경비와 프로젝트를 잇는 단서를 적어 두세요.')).grid(row=0, column=0, sticky='w')
        self.table = ttk.Treeview(self, columns=('name', 'site', 'note'), show='headings', selectmode='browse')
        self.table.heading('name', text='프로젝트명')
        self.table.heading('site', text='출장지 (택시 코멘트에 들어감)')
        self.table.heading('note', text='메모 (고객사 등)')
        self.table.column('name', width=170)
        self.table.column('site', width=190)
        self.table.column('note', width=220)
        self.table.grid(row=1, column=0, sticky='nsew', padx=14)
        self.table.bind('<<TreeviewSelect>>', self.select)
        box = ttk.Frame(self, padding=14)
        box.grid(row=2, column=0, sticky='ew')
        box.columnconfigure(1, weight=1)
        self.name, self.site, self.note = tk.StringVar(self), tk.StringVar(self), tk.StringVar(self)
        ttk.Label(box, text='프로젝트명').grid(row=0, column=0, sticky='w', padx=(0, 8))
        ttk.Entry(box, textvariable=self.name).grid(row=0, column=1, sticky='ew', pady=3)
        ttk.Label(box, text='출장지').grid(row=1, column=0, sticky='w', padx=(0, 8))
        ttk.Entry(box, textvariable=self.site).grid(row=1, column=1, sticky='ew', pady=3)
        ttk.Label(box, text='메모').grid(row=2, column=0, sticky='w', padx=(0, 8))
        ttk.Entry(box, textvariable=self.note).grid(row=2, column=1, sticky='ew', pady=3)
        ttk.Label(box, foreground='#536273', text='출장지 예: A사 평택 공장 → 택시 코멘트가 "택시 (집 → A사 평택 공장)"처럼 됩니다.').grid(
            row=3, column=0, columnspan=2, sticky='w')
        actions = ttk.Frame(box)
        actions.grid(row=4, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        for text, command in [('새 프로젝트', self.new), ('추가 / 수정', self.upsert), ('선택 삭제', self.remove)]:
            ttk.Button(actions, text=text, command=command).pack(side='left', padx=(0, 4))
        ttk.Button(actions, text='닫기', command=self.close).pack(side='right')
        ttk.Button(actions, text='목록 저장', command=self.save).pack(side='right', padx=6)
        self.error = ttk.Label(box, foreground='#a52834', wraplength=600)
        self.error.grid(row=5, column=0, columnspan=2, sticky='w')
        self.render()
        self.present()

    def render(self):
        self.table.delete(*self.table.get_children())
        for i, row in enumerate(self.rows):
            self.table.insert('', 'end', iid=str(i), values=(row['name'], row.get('site', ''), row['note']))

    def select(self, event=None):
        chosen = self.table.selection()
        if chosen:
            self.editing = int(chosen[0])
            self.name.set(self.rows[self.editing]['name'])
            self.site.set(self.rows[self.editing].get('site', ''))
            self.note.set(self.rows[self.editing]['note'])

    def new(self):
        self.editing = None
        self.name.set('')
        self.site.set('')
        self.note.set('')
        self.table.selection_remove(*self.table.selection())

    def upsert(self):
        rows = list(self.rows)
        value = {'name': self.name.get(), 'site': self.site.get(), 'note': self.note.get()}
        if self.editing is None:
            rows.append(value)
        else:
            rows[self.editing] = value
        try:
            self.rows = projects.clean(rows)
        except ValueError as exc:
            self.error.configure(text=str(exc))
            return False
        self.error.configure(text='[목록 저장]을 누르면 다음에도 남습니다.')
        self.render()
        self.new()
        return True

    def remove(self):
        if self.editing is not None:
            del self.rows[self.editing]
            self.render()
            self.new()

    def save(self):
        if self.name.get().strip() and not self.upsert():
            return
        try:
            self.rows = projects.save(self.rows)
        except (ValueError, OSError) as exc:
            self.error.configure(text=str(exc))
            return
        if self.on_saved:
            self.on_saved()
        self.close()


class AIFill(Dialog):
    """AI로 빈칸 채우기. 처음 보는 사람도 위에서 아래로 ①②③만 따라 하면 되게 만든다.

    ① 이 기간의 프로젝트 하나 (대부분 여기서 끝)
    ② 날짜마다 다르면 일정 추가 (선택)
    ③ 몇 줄이 어느 프로젝트로 들어가는지 보고 제안 받기
    """

    MUTED, GREEN, AMBER, RED = '#536273', '#14634b', '#8a5a00', '#a52834'

    def __init__(self, editor):
        super().__init__(editor, 'AI로 빈칸 채우기')
        self.editor = editor
        self.folder = Path(editor.model.target).parent
        self.plan = ai_plan.Plan.load(self.folder)
        box = ttk.Frame(self, padding=(18, 14, 18, 14))
        box.grid(row=0, column=0, sticky='nsew')
        box.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        # 키가 없으면 맨 위에서 바로 알려 준다
        self.banner = ttk.Frame(box)
        self.banner.grid(row=0, column=0, sticky='ew', pady=(0, 10))
        self.banner_text = ttk.Label(self.banner, foreground=self.AMBER, wraplength=470,
                                     text='AI 키가 아직 없습니다. 먼저 내 Bedrock API 키를 넣어 주세요.')
        self.banner_text.pack(side='left')
        ttk.Button(self.banner, text='AI 설정 열기', command=self.open_settings).pack(side='right')

        ttk.Label(box, wraplength=600, text='비어 있는 경비유형·비즈니스목적·코멘트를 AI가 채워 줍니다. '
                  '이미 적은 칸은 그대로 둡니다.').grid(row=1, column=0, sticky='w')

        # ① ---------------------------------------------------------------
        self.step(box, 2, '①', '이 기간의 프로젝트')
        one = ttk.Frame(box)
        one.grid(row=3, column=0, sticky='w', padx=(26, 0), pady=(4, 0))
        self.default = tk.StringVar(self)
        self.default_box = ttk.Combobox(one, textvariable=self.default, state='readonly', width=30)
        self.default_box.pack(side='left')
        self.default_box.bind('<<ComboboxSelected>>', lambda e: self.set_default())
        ttk.Button(one, text='새 프로젝트…', command=self.new_project).pack(side='left', padx=(6, 0))
        ttk.Button(one, text='목록 관리', command=lambda: ProjectManager(self, self.projects_changed)).pack(side='left', padx=(6, 0))
        self.hint(box, 4, '날짜를 따로 넣지 않은 경비는 모두 이 프로젝트로 씁니다. 프로젝트가 하나뿐이면 여기서 끝입니다.')

        # ② ---------------------------------------------------------------
        self.step(box, 5, '②', '날짜마다 프로젝트가 다르면 (아니면 건너뛰세요)')
        two = ttk.Frame(box)
        two.grid(row=6, column=0, sticky='w', padx=(26, 0), pady=(4, 0))
        first_day = self.first_day()
        self.start, self.end = tk.StringVar(self, first_day), tk.StringVar(self, first_day)
        DateEntry(two, self.start, '일정 시작일', separator='-').pack(side='left')
        ttk.Label(two, text='~').pack(side='left', padx=4)
        DateEntry(two, self.end, '일정 종료일', separator='-').pack(side='left')
        self.period_project = tk.StringVar(self)
        self.period_box = ttk.Combobox(two, textvariable=self.period_project, state='readonly', width=18)
        self.period_box.pack(side='left', padx=(8, 0))
        ttk.Button(two, text='일정 추가', command=self.add_period).pack(side='left', padx=(6, 0))
        lst = ttk.Frame(box)
        lst.grid(row=7, column=0, sticky='ew', padx=(26, 0), pady=(6, 0))
        lst.columnconfigure(0, weight=1)
        self.periods = ttk.Treeview(lst, columns=('when', 'project'), show='headings', height=3, selectmode='browse')
        self.periods.heading('when', text='날짜')
        self.periods.heading('project', text='프로젝트')
        self.periods.column('when', width=210)
        self.periods.column('project', width=260)
        self.periods.grid(row=0, column=0, sticky='ew')
        ttk.Button(lst, text='선택 삭제', command=self.remove_period).grid(row=0, column=1, sticky='n', padx=(6, 0))
        self.hint(box, 8, '한두 줄만 다르면 경비 입력 표의 [프로젝트] 칸에서 바로 고르는 것이 더 쉽습니다.')

        # ③ ---------------------------------------------------------------
        self.step(box, 9, '③', 'AI가 채울 줄 확인')
        three = ttk.Frame(box)
        three.grid(row=10, column=0, sticky='ew', padx=(26, 0), pady=(4, 0))
        self.preview = ttk.Label(three, wraplength=600, font=('맑은 고딕', 10, 'bold'))
        self.preview.pack(anchor='w')
        self.preview_project = ttk.Label(three, wraplength=600)
        self.preview_project.pack(anchor='w', pady=(2, 0))
        self.preview_taxi = ttk.Label(three, wraplength=600)
        self.preview_taxi.pack(anchor='w', pady=(2, 0))
        scope = ttk.Frame(three)
        scope.pack(anchor='w', pady=(8, 0))
        ttk.Label(scope, text='맡길 줄:').pack(side='left', padx=(0, 8))
        self.scope = tk.StringVar(self, 'all')
        for text, value in (('빈칸이 남은 줄 전부', 'all'), ('표에서 골라 둔 줄만', 'selected')):
            ttk.Radiobutton(scope, text=text, value=value, variable=self.scope,
                            command=self.show_preview).pack(side='left', padx=(0, 12))
        self.status = ttk.Label(box, wraplength=600)
        self.status.grid(row=11, column=0, sticky='w', pady=(10, 0))
        # [제안 받기]는 창 맨 아래에 붙인다. 내용 칸 안에 두면 화면 배율(125%·150%)이나
        # 늘어난 안내 줄 때문에 창 밖으로 밀려 안 보였다(2026-12 실측).
        foot = ttk.Frame(self, padding=(18, 0, 18, 14))
        foot.grid(row=1, column=0, sticky='ew')
        ttk.Label(foot, foreground=self.MUTED, wraplength=380, text='제안은 보라색 칸으로 들어갑니다. '
                  '확인하고 [작업지 저장]해야 반영되고, Ctrl+Z 한 번이면 모두 되돌립니다.').pack(side='left')
        ttk.Button(foot, text='닫기', command=self.close).pack(side='right')
        self.run_button = ttk.Button(foot, text='제안 받기', command=self.run, default='active')
        self.run_button.pack(side='right', padx=6)

        self.projects_changed()
        self.refresh_key()
        self.bind('<FocusIn>', lambda e: self.refresh_key() if e.widget is self else None)
        self.fit_to_content()
        self.bind('<Return>', lambda e: self.run())
        self.present()

    # --- 모양 ---------------------------------------------------------------
    def step(self, box, row, number, text):
        ttk.Label(box, text=f'{number}  {text}', font=('맑은 고딕', 11, 'bold')).grid(
            row=row, column=0, sticky='w', pady=(16, 0))

    def hint(self, box, row, text):
        ttk.Label(box, text=text, foreground=self.MUTED, wraplength=570).grid(
            row=row, column=0, sticky='w', padx=(26, 0), pady=(3, 0))

    def first_day(self):
        days = sorted(str(r.get('거래일', ''))[:10] for r in self.editor.model.rows if r.get('거래일'))
        return days[0] if days else ''

    # --- 상태 ---------------------------------------------------------------
    def refresh_key(self):
        if secret_store.load():
            self.banner.grid_remove()
        else:
            self.banner.grid()

    def open_settings(self):
        AISettings(self, self.editor.cfg, self.editor.ai_settings_saved)

    def projects_changed(self):
        names = [p['name'] for p in projects.load()]
        self.default_box.configure(values=['(프로젝트 없음)', *names])
        self.period_box.configure(values=names)
        self.default.set(self.plan.default or '(프로젝트 없음)')
        if not self.period_project.get() and names:
            self.period_project.set(names[0])
        self.render_periods()

    def changed(self):
        self.plan.save(self.folder)
        self.editor.refresh_projects()
        self.show_preview()

    def render_periods(self):
        self.periods.delete(*self.periods.get_children())
        for i, p in enumerate(self.plan.periods):
            when = p['start'] if p['start'] == p['end'] else f"{p['start']} ~ {p['end']}"
            self.periods.insert('', 'end', iid=str(i), values=(when, p['project']))
        self.show_preview()

    def fit_to_content(self):
        """내용이 다 보이는 크기로 연다. 화면보다 크면 화면에 맞추고, 버튼 줄은 늘 보인다."""
        self.update_idletasks()
        width = max(730, self.winfo_reqwidth())
        height = min(self.winfo_reqheight() + 10, self.winfo_screenheight() - 80)
        self.geometry(f'{width}x{height}')
        self.minsize(600, min(height, 420))

    def targets(self):
        indexes = self.editor.ai_target_rows(self.scope.get() == 'selected') or []
        codes = self.editor.cfg.get('expense_type_codes', {}) or {}
        return [i for i in indexes if ai_fill.targets_for(self.editor.model.rows[i], codes)]

    def show_preview(self):
        """보내기 전에 '몇 줄을, 어느 프로젝트로' 채울지 말로 보여 준다."""
        targets = self.targets()
        if not targets:
            text = ('표에서 맡길 줄을 먼저 골라 주세요.' if self.scope.get() == 'selected'
                    else '채울 빈칸이 없습니다. 모든 줄이 이미 채워져 있습니다.')
            self.preview.configure(text=text, foreground=self.MUTED)
            self.preview_project.configure(text='')
            self.preview_taxi.configure(text='')
            return
        self.preview.configure(text=f'AI가 채울 줄: {len(targets)}줄 (빈 경비유형·비즈니스목적·코멘트)',
                               foreground=self.GREEN)
        found = ai_plan.counts(self.editor.model.rows, self.plan, targets)
        if list(found) == ['']:
            self.preview_project.configure(
                text='들어갈 프로젝트: 없음 — 목적·코멘트에 프로젝트명이 들어가지 않습니다. 넣으려면 ①에서 고르세요.',
                foreground=self.AMBER)
        else:
            self.preview_project.configure(
                text='들어갈 프로젝트: ' + ai_plan.describe(self.editor.model.rows, self.plan, targets),
                foreground=self.GREEN)
        self.show_taxi(targets)

    def show_taxi(self, targets):
        """택시 코멘트는 숙박 날짜를 보고 정하므로, 숙박 날짜가 비었으면 미리 알린다."""
        rows = self.editor.model.rows
        codes = self.editor.cfg.get('expense_type_codes', {}) or {}
        taxis = sum(1 for i in targets if taxi_route.is_taxi(rows[i])
                    and '코멘트' in ai_fill.targets_for(rows[i], codes))
        if not taxis:
            self.preview_taxi.configure(text='')
            return
        missing = taxi_route.lodging_without_dates(rows)
        if missing:
            self.preview_taxi.configure(foreground=self.AMBER, text=(
                f'택시 {taxis}줄: 숙박비 {missing}줄에 입실·퇴실 날짜가 비어 있어 호텔/집 구분이 틀릴 수 있습니다. '
                '먼저 표에서 입실·퇴실을 넣으면 더 정확합니다.'))
        else:
            self.preview_taxi.configure(foreground=self.GREEN, text=(
                f'택시 {taxis}줄: 숙박 날짜와 시각을 보고 "택시 (집 → 출장지)"처럼 구간을 씁니다. '
                '출장지 이름은 [목록 관리]에서 프로젝트마다 적어 둘 수 있습니다.'))

    # --- 동작 ---------------------------------------------------------------
    def set_default(self):
        value = self.default.get()
        self.plan.default = '' if value == '(프로젝트 없음)' else value
        self.changed()

    def new_project(self):
        name = simpledialog.askstring('새 프로젝트', '프로젝트명을 적어 주세요.\n(목적·코멘트 문장에 이 이름 그대로 들어갑니다)',
                                      parent=self)
        if not name or not name.strip():
            return
        site = simpledialog.askstring('새 프로젝트', '출장지를 적어 주세요. (선택, 비워도 됩니다)\n예: A사 평택 공장 → 택시 코멘트에 들어갑니다',
                                      parent=self) or ''
        try:
            saved = projects.save([*projects.load(), {'name': name.strip(), 'site': site.strip(), 'note': ''}])
        except (ValueError, OSError) as exc:
            messagebox.showerror('새 프로젝트', str(exc), parent=self)
            return
        self.plan.default = self.plan.default or saved[-1]['name']
        self.projects_changed()
        self.changed()

    def add_period(self):
        try:
            self.plan.add_period(self.start.get().replace('.', '-'), self.end.get().replace('.', '-'),
                                 self.period_project.get())
        except ValueError as exc:
            self.status.configure(text=str(exc), foreground=self.RED)
            return
        self.status.configure(text='')
        self.render_periods()
        self.changed()

    def remove_period(self):
        chosen = self.periods.selection()
        if chosen:
            self.plan.remove_period(int(chosen[0]))
            self.render_periods()
            self.changed()

    def run(self):
        key = secret_store.load()
        if not key:
            self.refresh_key()
            self.status.configure(text='먼저 위의 [AI 설정 열기]에서 키를 넣어 주세요.', foreground=self.AMBER)
            return
        editor = self.editor
        indexes = self.targets()
        if not indexes:
            self.show_preview()
            return
        rows = [dict(r) for r in editor.model.rows]
        cfg = dict(editor.cfg)
        try:  # 첫 화면 [AI 설정]에서 바꾼 리전·모델이 열려 있는 창에도 먹게
            saved = settings.load()
            cfg.update({k: saved[k] for k in ('ai_region', 'ai_model') if saved.get(k)})
        except (OSError, ValueError, SystemExit):
            pass
        listed = projects.load()
        plan = ai_plan.Plan(self.plan.default, self.plan.periods, self.plan.rows)
        region = cfg.get('ai_region') or ai_fill.DEFAULT_REGION
        model = cfg.get('ai_model') or ai_fill.DEFAULT_MODEL
        self.run_button.state(['disabled'])
        self.status.configure(text='AI에게 묻는 중… 보통 10~60초 걸립니다. 이 창을 닫지 마세요.', foreground=self.MUTED)

        def done(result, error):
            self.run_button.state(['!disabled'])
            if error:
                self.status.configure(text=f'실패: {error}', foreground=self.RED)
                return
            values, dropped, used, count = result
            filled = editor.apply_ai(values, rows)
            note = f' · 다른 모델({used})로 답을 받았습니다' if used != model else ''
            extra = f' · 버린 제안 {len(dropped)}건' if dropped else ''
            self.status.configure(text=f'{count}줄을 보내 {filled}칸을 넣었습니다{note}{extra}. 표의 보라색 칸을 확인하세요.',
                                  foreground=self.GREEN)
            self.show_preview()
            for line in dropped:
                print('AI 제안 버림:', line)
        _run_in_background(self, lambda: ai_fill.suggest(rows, indexes, cfg, listed, plan, key, region, model), done)
