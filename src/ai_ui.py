"""AI 빈칸 채우기 화면: AI 설정(내 API 키) · 프로젝트 관리 · 채우기 창."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import ai_fill, projects, secret_store, settings
from .attendee_picker import Dialog

REGIONS = ["ap-northeast-2", "ap-northeast-1", "us-east-1", "us-west-2", "eu-central-1", "eu-west-1"]
MEMO_NAME = "ai-memo.txt"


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

    def __init__(self, parent, cfg: dict, on_saved=None):
        super().__init__(parent, 'AI 설정 · Bedrock')
        self.cfg, self.on_saved = cfg, on_saved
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
        self.result.configure(text='키를 저장했습니다. [연결 테스트]로 확인해 보세요.', foreground='#14634b')

    def clear_key(self):
        if messagebox.askyesno('키 지우기', '이 PC에 저장된 Bedrock API 키를 지울까요?', parent=self):
            secret_store.clear()
            self.show_saved()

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
        self.table = ttk.Treeview(self, columns=('name', 'note'), show='headings', selectmode='browse')
        self.table.heading('name', text='프로젝트명')
        self.table.heading('note', text='메모 (고객사·현장·기간 등)')
        self.table.column('name', width=200)
        self.table.column('note', width=380)
        self.table.grid(row=1, column=0, sticky='nsew', padx=14)
        self.table.bind('<<TreeviewSelect>>', self.select)
        box = ttk.Frame(self, padding=14)
        box.grid(row=2, column=0, sticky='ew')
        box.columnconfigure(1, weight=1)
        self.name, self.note = tk.StringVar(self), tk.StringVar(self)
        ttk.Label(box, text='프로젝트명').grid(row=0, column=0, sticky='w', padx=(0, 8))
        ttk.Entry(box, textvariable=self.name).grid(row=0, column=1, sticky='ew', pady=3)
        ttk.Label(box, text='메모').grid(row=1, column=0, sticky='w', padx=(0, 8))
        ttk.Entry(box, textvariable=self.note).grid(row=1, column=1, sticky='ew', pady=3)
        actions = ttk.Frame(box)
        actions.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        for text, command in [('새 프로젝트', self.new), ('추가 / 수정', self.upsert), ('선택 삭제', self.remove)]:
            ttk.Button(actions, text=text, command=command).pack(side='left', padx=(0, 4))
        ttk.Button(actions, text='닫기', command=self.close).pack(side='right')
        ttk.Button(actions, text='목록 저장', command=self.save).pack(side='right', padx=6)
        self.error = ttk.Label(box, foreground='#a52834', wraplength=600)
        self.error.grid(row=3, column=0, columnspan=2, sticky='w')
        self.render()
        self.present()

    def render(self):
        self.table.delete(*self.table.get_children())
        for i, row in enumerate(self.rows):
            self.table.insert('', 'end', iid=str(i), values=(row['name'], row['note']))

    def select(self, event=None):
        chosen = self.table.selection()
        if chosen:
            self.editing = int(chosen[0])
            self.name.set(self.rows[self.editing]['name'])
            self.note.set(self.rows[self.editing]['note'])

    def new(self):
        self.editing = None
        self.name.set('')
        self.note.set('')
        self.table.selection_remove(*self.table.selection())

    def upsert(self):
        rows = list(self.rows)
        value = {'name': self.name.get(), 'note': self.note.get()}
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
    """이번 달 메모를 받고, 빈칸 제안을 받아 작업지 표에 넣는다."""

    def __init__(self, editor):
        super().__init__(editor, 'AI로 빈칸 채우기')
        self.editor = editor
        self.memo_path = Path(editor.model.target).parent / MEMO_NAME
        self.rowconfigure(2, weight=1)
        head = ttk.Frame(self, padding=(16, 14, 16, 4))
        head.grid(row=0, column=0, sticky='ew')
        ttk.Label(head, wraplength=600, text=(
            '비어 있는 경비유형·비즈니스목적·코멘트만 제안합니다. 이미 적은 칸은 건드리지 않습니다.\n'
            '제안은 보라색 칸으로 표에 들어가며, 확인하고 [작업지 저장]해야 반영됩니다. Ctrl+Z 한 번이면 모두 되돌립니다.')).pack(anchor='w')
        ttk.Label(self, padding=(16, 8, 16, 2), text='이번 달 메모 — 일정과 프로젝트 (예: 11/3~5 A사 공장 점검 출장 = 프로젝트 X)').grid(
            row=1, column=0, sticky='w')
        self.memo = tk.Text(self, height=7, wrap='word')
        self.memo.grid(row=2, column=0, sticky='nsew', padx=16)
        try:
            self.memo.insert('1.0', self.memo_path.read_text(encoding='utf-8'))
        except OSError:
            pass
        mid = ttk.Frame(self, padding=(16, 8))
        mid.grid(row=3, column=0, sticky='ew')
        self.project_label = ttk.Label(mid, wraplength=470)
        self.project_label.pack(side='left')
        ttk.Button(mid, text='프로젝트 관리', command=lambda: ProjectManager(self, self.show_projects)).pack(side='right')
        scope = ttk.Frame(self, padding=(16, 0))
        scope.grid(row=4, column=0, sticky='ew')
        self.scope = tk.StringVar(self, 'all')
        ttk.Radiobutton(scope, text='빈칸이 있는 모든 줄', value='all', variable=self.scope).pack(side='left')
        ttk.Radiobutton(scope, text='표에서 고른 줄만', value='selected', variable=self.scope).pack(side='left', padx=12)
        ttk.Label(self, padding=(16, 6), foreground='#536273', wraplength=600, text=(
            '보내는 정보: 거래일·시각·금액·가맹점명, 이미 적은 유형·목적·코멘트, 프로젝트 목록, 위 메모. '
            '카드번호·승인번호·참석자는 보내지 않습니다. 내 Bedrock 키로 회사 AWS 안에서 처리됩니다.')).grid(row=5, column=0, sticky='w')
        self.status = ttk.Label(self, padding=(16, 4), wraplength=600)
        self.status.grid(row=6, column=0, sticky='w')
        foot = ttk.Frame(self, padding=(16, 8, 16, 14))
        foot.grid(row=7, column=0, sticky='ew')
        ttk.Button(foot, text='AI 설정', command=lambda: AISettings(self, editor.cfg, editor.ai_settings_saved)).pack(side='left')
        ttk.Button(foot, text='닫기', command=self.close).pack(side='right')
        self.run_button = ttk.Button(foot, text='제안 받기', command=self.run)
        self.run_button.pack(side='right', padx=6)
        self.show_projects()
        self.geometry('660x560')
        self.present()

    def show_projects(self):
        names = [p['name'] for p in projects.load()]
        self.project_label.configure(text=('프로젝트: ' + ', '.join(names)) if names
                                     else '프로젝트가 없습니다. 등록하면 목적·코멘트에 프로젝트명이 들어갑니다.')

    def run(self):
        key = secret_store.load()
        if not key:
            messagebox.showinfo('API 키 필요', '먼저 [AI 설정]에서 내 Bedrock API 키를 넣어 주세요.', parent=self)
            return
        editor = self.editor
        indexes = editor.ai_target_rows(self.scope.get() == 'selected')
        if indexes is None:
            messagebox.showinfo('행 선택', '표에서 제안받을 줄을 먼저 골라 주세요.', parent=self)
            return
        memo = self.memo.get('1.0', 'end').strip()
        try:
            self.memo_path.write_text(memo, encoding='utf-8')
        except OSError:
            pass
        rows = [dict(r) for r in editor.model.rows]
        cfg = dict(editor.cfg)
        try:  # 첫 화면 [AI 설정]에서 바꾼 리전·모델이 열려 있는 창에도 먹게
            saved = settings.load()
            cfg.update({k: saved[k] for k in ('ai_region', 'ai_model') if saved.get(k)})
        except (OSError, ValueError, SystemExit):
            pass
        listed = projects.load()
        region = cfg.get('ai_region') or ai_fill.DEFAULT_REGION
        model = cfg.get('ai_model') or ai_fill.DEFAULT_MODEL
        self.run_button.state(['disabled'])
        self.status.configure(text='AI에게 묻는 중… 보통 10~60초 걸립니다. 이 창을 닫지 마세요.', foreground='#536273')

        def done(result, error):
            self.run_button.state(['!disabled'])
            if error:
                self.status.configure(text=f'실패: {error}', foreground='#a52834')
                return
            values, dropped, used, count = result
            if not count:
                self.status.configure(text='채울 빈칸이 없습니다.', foreground='#536273')
                return
            filled = editor.apply_ai(values, rows)
            note = f' · 다른 모델({used})로 답을 받았습니다' if used != model else ''
            extra = f' · 버린 제안 {len(dropped)}건' if dropped else ''
            self.status.configure(text=f'{count}줄을 보내 {filled}칸을 제안받아 넣었습니다{note}{extra}. 보라색 칸을 확인하세요.',
                                  foreground='#14634b')
            for line in dropped:
                print('AI 제안 버림:', line)
        _run_in_background(self, lambda: ai_fill.suggest(rows, indexes, cfg, listed, memo, key, region, model), done)
