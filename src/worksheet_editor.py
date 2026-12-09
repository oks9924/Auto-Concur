"""프로그램 안에서 편집·복사·붙여넣기·임시 저장·C단계 실행."""
from pathlib import Path
from copy import deepcopy
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from tksheet import Sheet

from . import ai_plan, projects, secret_store, sheet, settings
from .expense_policy import input_guide
from .calendar_input import DateEntry
from .worksheet import Worksheet, normalize
from .attendee_defaults import AttendeeDefaults
from .attendee_picker import AttendeesEntry, show_picker, show_popover, show_manager


class Editor(tk.Toplevel):
    # 거래시각: 같은 날 같은 가맹점 건을 구분하고 식사·택시 등을 시간으로 알아보게 보여 준다 (읽기 전용).
    # 프로젝트: AI가 문장에 넣을 프로젝트. Concur로 가는 칸이 아니라 작업지에 넣지 않고
    # 그 기간 폴더의 ai-plan.json 에 둔다 (ai_plan 참고).
    # AI 기능(프로젝트 칸·AI 버튼)은 이 PC에 Bedrock 키가 있을 때만 보인다. 없으면 예전 표 그대로.
    COLUMNS = ['상태', '거래일', '거래시각', '금액', '가맹점명', '프로젝트', *sheet.EDITABLE]
    LOCKED = ['상태', '거래일', '거래시각', '금액', '가맹점명']

    def __init__(self, parent, source: Path, cfg: dict, on_run=None):
        model = Worksheet(source)
        super().__init__(parent)
        self.withdraw()
        self.cfg, self.model, self.on_run = dict(cfg), model, on_run
        self.plan = ai_plan.Plan.load(Path(model.target).parent)
        self.ai_on = bool(secret_store.load())
        if not self.ai_on:
            self.COLUMNS = [c for c in type(self).COLUMNS if c != '프로젝트']
        self.pending = None
        self.loading = False
        # AI가 넣은 칸 {(행, 칼럼이름)}. 사람이 고치면 빠지고, 남은 칸은 보라색으로 보인다.
        self.ai_cells = set()
        self.applying_ai = False
        self.attendee_picker = None
        self.title('경비 입력 · Auto-Concur')
        width, height = min(1240, self.winfo_screenwidth()-60), min(700, self.winfo_screenheight()-100)
        self.geometry(f'{width}x{height}')
        self.minsize(min(820, width), min(520, height))
        self.resizable(True, True)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        head = ttk.Frame(self, padding=(16, 8, 16, 4))
        head.grid(row=0, column=0, sticky='ew')
        head.columnconfigure(0, weight=1)
        title = ttk.Label(head, text='경비 입력', font=('맑은 고딕', 17, 'bold'))
        title.grid(row=0, column=0, sticky='w')
        title.bind('<Double-Button-1>', self.toggle_maximize)
        self.guide_summary = tk.StringVar(self, '')
        ttk.Button(head, text='도움말', command=self.show_help).grid(row=0, column=1, sticky='e')

        tools = ttk.Frame(self, padding=(16, 0, 16, 4))
        tools.grid(row=1, column=0, sticky='ew')
        for index, (label, command) in enumerate([
                ('한 건 상세 편집', self.edit_row), ('실행 취소', lambda: self.table.undo()),
                ('숙박 날짜', self.pick_stay_dates), ('여러 행 입력', self.bulk), ('찾기·바꾸기', self.find_replace)]):
            ttk.Button(tools, text=label, command=command).grid(row=0, column=index, sticky='ew', padx=(0, 5), pady=3)
        ttk.Button(tools, text='차량 마일리지 추가', command=self.add_mileage).grid(row=0, column=5, sticky='ew', padx=(0, 5), pady=3)
        more = ttk.Menubutton(tools, text='더 보기')
        menu = tk.Menu(more, tearoff=False)
        for label, command in [('복사', lambda: self.table.copy()), ('붙여넣기', lambda: self.table.paste()),
                ('다시 실행', lambda: self.table.redo()), ('유형 입력 안내', self.show_input_guide),
                ('다시 불러오기', self.reload), ('이전 저장 복원', self.restore),
                ('가져오기', self.import_file), ('내보내기', self.export_file)]:
            menu.add_command(label=label, command=command)
        more.configure(menu=menu)
        more.grid(row=0, column=6, sticky='ew', padx=3)
        ttk.Button(tools, text='추가 참석자 선택', command=self.pick_extra_attendees).grid(row=1, column=0, sticky='ew', padx=(0, 5), pady=3)
        ttk.Button(tools, text='자주 쓰는 참석자 관리', command=lambda: show_manager(self)).grid(row=1, column=1, columnspan=2, sticky='w', pady=3)
        if self.ai_on:
            ttk.Button(tools, text='AI로 빈칸 채우기', command=self.ai_fill).grid(row=1, column=3, sticky='ew', padx=(0, 5), pady=3)
        filters = ttk.Frame(self, padding=(16, 0, 16, 5))
        filters.grid(row=2, column=0, sticky='ew')
        ttk.Label(filters, text='검색').pack(side='left')
        self.query = tk.StringVar()
        ttk.Entry(filters, textvariable=self.query, width=32).pack(side='left', padx=(6, 14))
        self.filter = tk.StringVar(value='전체')
        ttk.Combobox(filters, textvariable=self.filter, values=['전체', '숙박비', '식음료', '입력 있음', '영수증만', '입력 확인', '안내 미등록'],
                     state='readonly', width=15).pack(side='left')
        self.count = ttk.Label(filters)
        self.count.pack(side='right')

        self.text_size = tk.StringVar(value='11')
        ttk.Combobox(filters, textvariable=self.text_size, values=['10', '11', '12', '14'],
                     state='readonly', width=3).pack(side='left')
        ttk.Label(filters, text='pt').pack(side='left')

        self.tables = tk.PanedWindow(self, orient='vertical', opaqueresize=False,
                                     sashwidth=7, sashrelief='raised', borderwidth=0,
                                     background='#d6dbe3')
        self.tables.grid(row=3, column=0, sticky='nsew', padx=16)
        cards = ttk.Frame(self.tables)
        cards.columnconfigure(0, weight=1)
        cards.rowconfigure(0, weight=1)
        self.tables.add(cards, minsize=120, stretch='always')
        self.mileage_panel = None
        self.table = Sheet(cards, headers=self.COLUMNS, theme='light blue',
                           font=('맑은 고딕', 11, 'normal'), header_font=('맑은 고딕', 11, 'bold'),
                           table_fg='#17212e', table_bg='#ffffff',
                           scrollbar_theme_inheritance='clam',
                           vertical_scroll_arrowsize=14, horizontal_scroll_arrowsize=14,
                           default_column_width=135, default_row_height=30,
                           paste_can_expand_x=False, paste_can_expand_y=False)
        self.table.grid(row=0, column=0, sticky='nsew')
        self.table.enable_bindings('single_select', 'drag_select', 'column_select', 'row_select',
                                   'column_width_resize', 'row_height_resize', 'double_click_column_resize',
                                   'arrowkeys', 'copy', 'cut', 'paste', 'delete', 'undo', 'edit_cell',
                                   'right_click_popup_menu', 'rc_select', 'select_all', 'ctrl_select')
        locked = [self.COLUMNS.index(name) for name in self.LOCKED]
        self.table.readonly_columns(locked)
        self.table.highlight_columns(locked, bg='#f1f4f8')
        self.attendee_defaults = AttendeeDefaults(self)
        self.table.bind('<<SheetModified>>', self.modified)
        self.table.extra_bindings('begin_edit_cell', self.begin_cell_edit)
        self.table.bind('<F4>', lambda event: (self.pick_extra_attendees_if_selected(), 'break')[1])
        self.table.bind('<Alt-Down>', lambda event: (self.pick_extra_attendees_if_selected(), 'break')[1])
        self.text_size.trace_add('write', lambda *a: self.resize_text())
        self.query.trace_add('write', lambda *a: self.apply_filter())
        self.filter.trace_add('write', lambda *a: self.apply_filter())
        foot = ttk.Frame(self, padding=(12, 6))
        foot.grid(row=4, column=0, sticky='ew')
        self.status = ttk.Label(foot, wraplength=900)
        self.status.pack(fill='x', pady=(0, 8))
        foot.bind('<Configure>', lambda event: self.status.configure(wraplength=max(300, event.width - 30)))
        actions = ttk.Frame(foot)
        actions.pack(fill='x')
        ttk.Label(actions, text='입력 상태 ≠ Concur 반영 결과', foreground='#536273').pack(side='left')
        ttk.Button(actions, text='닫기', command=self.close).pack(side='right', padx=(8, 0))
        if on_run:
            ttk.Button(actions, text='저장 후 반영 대상 확인', command=self.run).pack(side='right', padx=(8, 0))
        ttk.Button(actions, text='작업지 저장', command=self.save).pack(side='right')
        self.bind('<Control-s>', lambda event: (self.save(), 'break')[1])
        self.bind('<Control-e>', lambda event: (self.edit_row(), 'break')[1])
        self.bind('<Control-h>', lambda event: (self.find_replace(), 'break')[1])
        recovered = False
        warning = ''
        try:
            recovered = self.model.recover_draft()
        except Exception as exc:
            warning = str(exc)
        self.refresh()
        self.apply_view()
        from .mileage import BOOK_NAME
        has_mileage = (self.model.target.parent / BOOK_NAME).exists()
        self.status.configure(text=warning or ('임시 저장 내용을 복원했습니다. 확인 후 저장하세요.' if recovered else '거래일·금액·가맹점은 원본 보호를 위해 수정할 수 없습니다.'))
        self.deiconify()
        self.grab_set()
        if has_mileage:
            self.after_idle(self.show_mileage)

    def show_mileage(self):
        if self.mileage_panel is None:
            from .mileage_ui import MileagePanel
            try:
                self.mileage_panel = MileagePanel(self.tables, self.model.target.parent)
                self.tables.add(self.mileage_panel, minsize=145, stretch='always')
                def place_initial_sash():
                    try:
                        if len(self.tables.panes()) > 1 and self.tables.winfo_height() > 320:
                            self.tables.sash_place(0, 1, int(self.tables.winfo_height() * 0.62))
                    except tk.TclError:
                        pass
                self.after_idle(place_initial_sash)
            except (ValueError, OSError) as exc:
                messagebox.showerror('마일리지 데이터 확인', str(exc), parent=self)
                return None
        return self.mileage_panel

    def add_mileage(self):
        panel = self.show_mileage()
        if panel is not None:
            return panel.add()

    def toggle_maximize(self, event=None):
        self.state('normal' if self.state() == 'zoomed' else 'zoomed')
        return 'break'

    def apply_view(self):
        """열은 항상 전부 표시한다."""
        names = self.COLUMNS
        self.table.display_columns('all', redraw=False)
        widths = {'상태': 95, '거래일': 110, '거래시각': 85, '금액': 100, '가맹점명': 180, '프로젝트': 150,
                  '경비유형': 200, '비즈니스목적': 180, '코멘트': 200, '참석자': 200, '추가 참석자': 200,
                  'Booking Channel': 170}
        for i, name in enumerate(names):
            self.table.column_width(i, widths.get(name, 125), redraw=False)
        self.table.set_xview(0)
        self.table.refresh()

    def resize_text(self):
        size = int(self.text_size.get())
        self.table.set_options(font=('맑은 고딕', size, 'normal'),
                               header_font=('맑은 고딕', size, 'bold'))
        self.table.set_all_row_heights(height=max(30, size * 3), redraw=True)

    def pick_stay_dates(self, row_index=None, date_column=None):
        from .stay_calendar import StayCalendar
        self.table.close_text_editor(set_data=True)
        selected = self.table.get_currently_selected()
        if row_index is None and not selected:
            messagebox.showinfo('행 선택', '날짜를 입력할 경비 행을 먼저 선택해 주세요.', parent=self)
            return
        if row_index is None:
            row_index = self.table.displayed_row_to_data(selected.row)
        row = self._row_from_table(row_index)
        anchor = sheet._as_date(row.get('거래일'))
        if anchor is None:
            messagebox.showerror('거래일 확인', '원본 거래일을 읽지 못했습니다.', parent=self)
            return
        def apply(start, end):
            data = deepcopy(self.table.get_sheet_data())
            data[row_index][self.COLUMNS.index('입실날짜')] = start
            data[row_index][self.COLUMNS.index('퇴실날짜')] = end
            self.table.set_data(0, 0, data=data, undo=True, emit_event=True)
        dialog = StayCalendar(self, anchor, sheet._as_date(row.get('입실날짜'), anchor.year),
                              sheet._as_date(row.get('퇴실날짜'), anchor.year), apply)
        if date_column == '퇴실날짜':
            dialog.mode.set('퇴실')

    def _attendee_anchor(self, row_index, column):
        try:
            shown = list(self.table.display_rows())
            display_row = shown.index(row_index)
            mt = self.table.MT
            self.table.see(display_row, column)
            self.update_idletasks()
            x = (mt.winfo_rootx() - self.winfo_rootx()
                 + mt.col_positions[column] - mt.canvasx(0))
            top = (mt.winfo_rooty() - self.winfo_rooty()
                   + mt.row_positions[display_row] - mt.canvasy(0))
            bottom = (mt.winfo_rooty() - self.winfo_rooty()
                      + mt.row_positions[display_row + 1] - mt.canvasy(0))
            width = mt.col_positions[column + 1] - mt.col_positions[column]
            return (int(x), int(top), int(bottom), int(width))
        except (ValueError, IndexError, tk.TclError, AttributeError):
            return None

    def pick_extra_attendees(self, row_index=None):
        self.table.close_text_editor(set_data=True)
        if row_index is None:
            selected = self.table.get_currently_selected()
            if not selected:
                messagebox.showinfo('행 선택', '추가 참석자를 입력할 경비 한 행을 선택하세요.', parent=self)
                return
            row_index = self.table.displayed_row_to_data(selected.row)
        column = self.COLUMNS.index(sheet.EXTRA_ATTENDEE_COLUMN)
        original = self.table.get_sheet_data()[row_index][column]
        if self.attendee_picker is not None and self.attendee_picker.winfo_exists():
            self.attendee_picker.close()
        def apply(value):
            if self.table.get_sheet_data()[row_index][column] != original:
                messagebox.showerror('입력 변경', '참석자 값이 변경되었습니다. 닫고 다시 열어 주세요.', parent=self)
                return False
            if value != original:
                self.table.set_data(row_index, column, data=value, undo=True, emit_event=True)
            return True
        anchor = self._attendee_anchor(row_index, column)
        if anchor is None:
            return show_picker(self, original, apply)
        def closed():
            self.attendee_picker = None
            try:
                self.grab_set()
                self.after_idle(self.table.MT.focus_set)
            except tk.TclError:
                pass
        picker = show_popover(self, original, apply, anchor, on_close=closed)
        self.attendee_picker = picker
        return picker

    def pick_extra_attendees_if_selected(self):
        selected = self.table.get_currently_selected()
        if not selected:
            return
        column = self.table.displayed_column_to_data(selected.column)
        if self.COLUMNS[column] != sheet.EXTRA_ATTENDEE_COLUMN:
            return
        self.pick_extra_attendees(self.table.displayed_row_to_data(selected.row))

    def begin_cell_edit(self, event):
        column = self.table.displayed_column_to_data(event.column)
        if self.COLUMNS[column] == sheet.EXTRA_ATTENDEE_COLUMN:
            # Keep the established interaction: double-click/Enter opens the LOV.
            # Typing/F2 stays as direct cell editing and always works after LOV close.
            if event.key in ('??', 'Return'):
                row = self.table.displayed_row_to_data(event.row)
                if self.attendee_picker is None or not self.attendee_picker.winfo_exists():
                    self.after_idle(lambda: self.pick_extra_attendees(row))
                return None
            if self.attendee_picker is not None and self.attendee_picker.winfo_exists():
                self.attendee_picker.close()
            return event.value
        if self.COLUMNS[column] in sheet.DATE_COLUMNS:
            row = self.table.displayed_row_to_data(event.row)
            name = self.COLUMNS[column]
            self.after_idle(lambda: self.pick_stay_dates(row, name))
            return None
        return event.value

    def find_replace(self):
        from . import replacements
        self.table.close_text_editor(set_data=True)
        dialog = tk.Toplevel(self)
        dialog.title('찾기·바꾸기')
        dialog.transient(self)
        box = ttk.Frame(dialog, padding=16)
        box.pack(fill='both', expand=True)
        find, replacement = tk.StringVar(), tk.StringVar()
        field, scope = tk.StringVar(value='모든 입력 열'), tk.StringVar(value='현재 표시 행')
        case, whole = tk.BooleanVar(), tk.BooleanVar()
        for label, variable in [('찾을 내용', find), ('바꿀 내용', replacement)]:
            ttk.Label(box, text=label).pack(anchor='w')
            ttk.Entry(box, textvariable=variable, width=52).pack(fill='x', pady=4)
        ttk.Combobox(box, textvariable=field, values=['모든 입력 열', *sheet.EDITABLE], state='readonly').pack(fill='x')
        ttk.Combobox(box, textvariable=scope, values=['현재 표시 행', '전체 행'], state='readonly').pack(fill='x', pady=6)
        ttk.Checkbutton(box, text='대소문자 구분', variable=case).pack(anchor='w')
        ttk.Checkbutton(box, text='셀 내용 전체 일치', variable=whole).pack(anchor='w')
        info = ttk.Label(box, text='거래일·금액·가맹점은 교체하지 않습니다. 빈 값으로 교체할 수 있습니다.')
        info.pack(pady=8)
        current = [None]

        def search():
            rows = (self.table.display_rows() if scope.get() == '현재 표시 행'
                    else list(range(len(self.model.rows))))
            return replacements.matches(self.table.get_sheet_data(), self.COLUMNS, rows, find.get(),
                None if field.get() == '모든 입력 열' else field.get(), case.get(), whole.get())

        def next_match():
            try:
                _, cells = search()
                if not cells:
                    current[0] = None
                    info.configure(text='일치하는 셀이 없습니다.')
                    return
                cell = next((cell for cell in cells if current[0] is None or cell > current[0]), cells[0])
                current[0] = cell
                r, c = cell
                if r in self.table.display_rows():
                    display_r = self.table.display_rows().index(r)
                    self.table.select_cell(display_r, c)
                    self.table.see(display_r, c)
                info.configure(text=f'{len(cells)}개 셀 일치 · 원본 {r + 1}행 / {self.COLUMNS[c]}: {self.table.get_sheet_data()[r][c]}')
            except ValueError as exc:
                info.configure(text=str(exc))

        def change(all_cells=False):
            try:
                pattern, cells = search()
                if not all_cells:
                    if current[0] not in cells:
                        next_match()
                        return
                    cells = [current[0]]
                if not cells:
                    info.configure(text='일치하는 셀이 없습니다.')
                    return
                if all_cells and not messagebox.askyesno('모두 바꾸기',
                        f'{scope.get()}의 {len(cells)}개 셀에서\n{find.get()!r} → {replacement.get()!r}\n바꿀까요? 실행 취소할 수 있습니다.', parent=dialog):
                    return
                data = replacements.replaced(self.table.get_sheet_data(), pattern, cells, replacement.get())
                self.table.set_data(0, 0, data=data, undo=True, emit_event=True)
                info.configure(text=f'{len(cells)}개 셀을 바꿨습니다. Ctrl+Z로 실행 취소할 수 있습니다.')
            except ValueError as exc:
                info.configure(text=str(exc))

        buttons = ttk.Frame(box)
        buttons.pack(fill='x')
        for label, command in [('다음 찾기', next_match), ('바꾸기', change), ('모두 바꾸기', lambda: change(True))]:
            ttk.Button(buttons, text=label, command=command).pack(side='left', padx=3)
        def close():
            dialog.destroy()
            self.grab_set()
        ttk.Button(buttons, text='닫기', command=close).pack(side='left', padx=3)
        dialog.protocol('WM_DELETE_WINDOW', close)
        dialog.grab_set()

    def row_status(self, row):
        try:
            normalize(row, self.cfg)
        except (ValueError, sheet.SheetError):
            return '입력 확인'
        return '입력 있음' if any(row.get(key, '').strip() for key in sheet.EDITABLE) else '영수증만'

    def shown(self, row, column):
        if column == '프로젝트':
            return self.plan.project_for(row)[0]
        value = row.get(column, '')
        # 14:32:05 -> 14:32. 초까지는 필요 없고 칸만 넓어진다.
        return str(value)[:5] if column == '거래시각' else value

    def refresh(self):
        self.loading = True
        self.table.set_sheet_data([[self.row_status(row), *[self.shown(row, c) for c in self.COLUMNS[1:]]]
                                  for row in self.model.rows], redraw=False)
        if self.ai_on:
            project = self.COLUMNS.index('프로젝트')
            self.table.dropdown(self.table.span(None, project, None, project + 1),
                                values=['', ai_plan.NONE, *[p['name'] for p in projects.load()]],
                                edit_data=False, state='readonly')
        for name, choices in settings.choices(self.cfg).items():
            self.table.dropdown(self.table.span(None, self.COLUMNS.index(name), None, self.COLUMNS.index(name) + 1),
                                values=['', *choices], edit_data=False, state='normal', validate_input=False)
        self.table.reset_undos()
        self.loading = False
        self.apply_filter(redraw=False)
        self.highlight_inputs(redraw=False)
        self.table.refresh()

    def _row_from_table(self, index):
        data = self.table.get_sheet_data()[index]
        row = dict(self.model.rows[index])
        for name in sheet.EDITABLE:
            row[name] = str(data[self.COLUMNS.index(name)] if data[self.COLUMNS.index(name)] is not None else '').strip()
        return row

    def sync_row(self, index):
        self.model.rows[index] = self._row_from_table(index)
        self.model.dirty = any(a != b for a, b in zip(self.model.rows, self.model.original))

    def sync(self):
        data = self.table.get_sheet_data()
        self.model.replace_edits([dict(zip(self.COLUMNS, row)) for row in data])

    def modified(self, event=None):
        if self.loading:
            return
        filled = self.attendee_defaults.apply(event)
        # Keep the full model synchronized for save/undo correctness. Dialog opening
        # no longer calls this path, and highlight recomputation is skipped unless the
        # expense type changed.
        self.sync()
        changed_cells = (event.get('cells', {}).get('table', {})
                         if isinstance(event, dict) else {})
        changed_rows = {r for r, _ in changed_cells}
        project_col = self.COLUMNS.index('프로젝트') if self.ai_on else -1
        if self.ai_on and any(c == project_col for _, c in changed_cells):
            self.project_edited([r for r, c in changed_cells if c == project_col])
        if not self.applying_ai:
            self.ai_cells -= {(r, self.COLUMNS[c]) for r, c in changed_cells if 0 <= c < len(self.COLUMNS)}
        targets = changed_rows or range(len(self.model.rows))
        for row_index in targets:
            if 0 <= row_index < len(self.model.rows):
                self.table.set_cell_data(row_index, 0, self.row_status(self.model.rows[row_index]), redraw=False)

        type_col = self.COLUMNS.index('경비유형')
        if not changed_cells or any(c == type_col for _, c in changed_cells) or self.applying_ai:
            self.highlight_inputs(redraw=False)
        self.table.refresh()
        if self.pending:
            self.after_cancel(self.pending)
        self.pending = self.after(800, self.autosave)
        self.status.configure(text=(f'내부 직원간 식음료 {filled}건의 빈 참석자에 기본 참석자를 채웠습니다. Ctrl+Z로 함께 되돌릴 수 있습니다.' if filled else '편집 중 · 잠시 후 임시 저장합니다. 저장된 입력만 Concur에 반영됩니다.'))

    def highlight_inputs(self, redraw=True):
        self.table.dehighlight_cells(all_=True, redraw=False)
        for r, row in enumerate(self.model.rows):
            kind = row.get('경비유형', '').strip()
            fields, known = input_guide(kind, self.cfg.get('expense_type_codes', {}).get(kind))
            if kind and not known:
                self.table.highlight_cells(row=r, column=self.COLUMNS.index('경비유형'),
                                           bg='#fff0c2', fg='#604b08', redraw=False)
            for name in fields:
                self.table.highlight_cells(row=r, column=self.COLUMNS.index(name),
                                           bg='#d9efdc', fg='#173d22', redraw=False)
        project_col = self.COLUMNS.index('프로젝트') if self.ai_on else None
        for r, row in enumerate(self.model.rows if self.ai_on else ()):
            source = self.plan.project_for(row)[1]
            if source == 'row':
                self.table.highlight_cells(row=r, column=project_col, bg='#ffe4c4', fg='#7a3e00', redraw=False)
            elif source in ('period', 'default'):
                self.table.highlight_cells(row=r, column=project_col, bg='#eef4f1', fg='#14634b', redraw=False)
        for r, name in self.ai_cells:
            if r < len(self.model.rows):
                self.table.highlight_cells(row=r, column=self.COLUMNS.index(name),
                                           bg='#e9e3ff', fg='#3b2a7a', redraw=False)
        unregistered = sum(bool(row.get('경비유형', '').strip()) and not input_guide(
            row.get('경비유형'), self.cfg.get('expense_type_codes', {}).get(row.get('경비유형', '').strip()))[1]
            for row in self.model.rows)
        self.guide_summary.set(f'초록: 입력 안내 · 노랑: 안내 미등록 {unregistered}건 (필수 여부 미확인)')
        if redraw:
            self.table.refresh()

    # --- 프로젝트 칸 ---------------------------------------------------------
    def project_edited(self, rows):
        """표에서 프로젝트를 고르면 그 줄만 직접 지정. 빈칸으로 지우면 일정·기본으로 돌아간다."""
        column = self.COLUMNS.index('프로젝트')
        data = self.table.get_sheet_data()
        for r in rows:
            if 0 <= r < len(self.model.rows):
                self.plan.set_row(str(self.model.rows[r].get('파일명', '')), str(data[r][column] or ''))
                self.table.set_cell_data(r, column, self.plan.project_for(self.model.rows[r])[0], redraw=False)
        try:
            self.plan.save(Path(self.model.target).parent)
        except OSError as exc:
            messagebox.showerror('프로젝트 저장', str(exc), parent=self)
        self.highlight_inputs(redraw=False)

    def refresh_projects(self):
        """AI 채우기 창에서 기본 프로젝트·일정을 바꾸면 표의 프로젝트 칸을 다시 그린다."""
        self.plan = ai_plan.Plan.load(Path(self.model.target).parent)
        column = self.COLUMNS.index('프로젝트')
        self.table.dropdown(self.table.span(None, column, None, column + 1),
                            values=['', ai_plan.NONE, *[p['name'] for p in projects.load()]],
                            edit_data=False, state='readonly')
        for r, row in enumerate(self.model.rows):
            self.table.set_cell_data(r, column, self.plan.project_for(row)[0], redraw=False)
        self.highlight_inputs()

    # --- AI 빈칸 채우기 ----------------------------------------------------
    def ai_fill(self):
        from .ai_ui import AIFill
        self.table.close_text_editor(set_data=True)
        self.sync()
        return AIFill(self)

    def ai_settings(self):
        from .ai_ui import AISettings
        return AISettings(self, self.cfg, self.ai_settings_saved)

    def manage_projects(self):
        from .ai_ui import ProjectManager
        return ProjectManager(self)

    def ai_settings_saved(self, values):
        self.cfg.update(values)
        master_cfg = getattr(self.master, 'cfg', None)
        if isinstance(master_cfg, dict):
            master_cfg.update(values)  # 첫 화면이 설정을 다시 쓸 때 옛 값으로 덮지 않게

    def ai_target_rows(self, selected_only):
        if not selected_only:
            return list(range(len(self.model.rows)))
        rows = {self.table.displayed_row_to_data(r) for r in self.table.get_selected_rows()}
        current = self.table.get_currently_selected()
        if current:
            rows.add(self.table.displayed_row_to_data(current.row))
        return sorted(rows) or None

    def apply_ai(self, values, asked_rows=None):
        """제안을 빈칸에만 넣는다. 기다리는 사이 사람이 적은 칸은 건너뛴다. 넣은 칸 수."""
        self.table.close_text_editor(set_data=True)
        data = deepcopy(self.table.get_sheet_data())
        placed = []
        for r, fields in values.items():
            if not (0 <= r < len(data)):
                continue
            for name, value in fields.items():
                c = self.COLUMNS.index(name)
                if str(data[r][c] or '').strip():
                    continue
                data[r][c] = value
                placed.append((r, name))
        if not placed:
            return 0
        self.applying_ai = True
        try:
            self.ai_cells |= set(placed)
            self.table.set_data(0, 0, data=data, undo=True, emit_event=True)
        finally:
            self.applying_ai = False
        self.highlight_inputs()
        self.status.configure(text=f'AI 제안 {len(placed)}칸을 넣었습니다(보라색). 확인하고 고칠 것은 고친 뒤 [작업지 저장]하세요. '
                                   'Ctrl+Z 한 번이면 모두 되돌립니다.')
        return len(placed)

    def show_help(self):
        text = (
            '작업지 사용 안내\n\n'
            '• 빈칸은 기존 Concur 값을 유지합니다.\n'
            + ('• 프로젝트 칸: AI가 목적·코멘트 문장에 넣을 프로젝트입니다. Concur에는 보내지 않습니다.\n'
               '  초록 = [AI로 빈칸 채우기]에서 정한 기본·일정 프로젝트, 주황 = 이 줄만 직접 고른 것.\n'
               '  칸을 지우면 기본·일정 프로젝트로 돌아갑니다. (없음)을 고르면 그 줄은 프로젝트 없이 씁니다.\n'
               if self.ai_on else '') +
            '• 초록색은 입력 안내이며 Concur 필수값 확정을 뜻하지 않습니다.\n'
            f'• {self.guide_summary.get()}\n'
            '• 입실·퇴실: 셀 더블클릭/Enter → 달력\n'
            '• 추가 참석자: 더블클릭/Enter/F4/Alt+↓ → 선택 셀 바로 아래 체크박스 LOV\n'
            '  문자 입력/F2는 셀 직접 편집 · LOV에서도 여러 명/직접 입력 가능\n'
            '• Ctrl+C/V: 복사/붙여넣기 · Ctrl+Z/Y: 실행 취소/다시 실행 · Ctrl+S: 저장\n\n'
            'Concur 반영은 저장된 전체 작업지를 기준으로 합니다.\n'
            '현재 필터나 선택 행은 실행 범위를 제한하지 않습니다.'
        )
        messagebox.showinfo('경비 입력 도움말', text, parent=self)

    def show_input_guide(self):
        self.table.close_text_editor(set_data=True)
        selected = self.table.get_currently_selected()
        if not selected:
            messagebox.showinfo('유형 입력 안내', '경비 행을 먼저 선택해 주세요.', parent=self)
            return
        row_index = self.table.displayed_row_to_data(selected.row)
        row = self._row_from_table(row_index)
        kind = row.get('경비유형', '').strip()
        fields, known = input_guide(kind, self.cfg.get('expense_type_codes', {}).get(kind))
        detail = ('초록색 안내 항목: '+', '.join(fields) if known else '이 유형의 안내 규칙은 아직 등록되지 않았습니다.')
        messagebox.showinfo('유형 입력 안내', (kind or '경비유형 미선택')+'\n\n'+detail+
            '\n\n초록색은 Concur 필수값 확정을 뜻하지 않습니다. 빈칸은 기존 값을 유지합니다.\n미등록 유형은 임의로 필수값을 정하지 않습니다.', parent=self)

    def autosave(self):
        self.pending = None
        try:
            self.model.save_draft()
            self.status.configure(text='임시 저장했습니다. 입력 확인 후 저장하거나 Concur 반영을 누르세요.')
        except OSError as exc:
            self.status.configure(text=f'임시 저장 실패: {exc}')

    def apply_filter(self, redraw=True):
        if not hasattr(self, 'table'):
            return
        query, mode = self.query.get().casefold().strip(), self.filter.get()
        shown = []
        for i, row in enumerate(self.model.rows):
            status = self.row_status(row)
            text = ' '.join(str(row.get(c, '')) for c in self.COLUMNS[1:]).casefold()
            kind = row.get('경비유형', '')
            if query and query not in text:
                continue
            if mode in ('입력 있음', '영수증만', '입력 확인') and status != mode:
                continue
            if mode == '안내 미등록' and (not kind.strip() or input_guide(kind, self.cfg.get('expense_type_codes', {}).get(kind.strip()))[1]):
                continue
            if mode == '숙박비' and '숙박비' not in kind:
                continue
            if mode == '식음료' and '식음료' not in kind:
                continue
            shown.append(i)
        self.table.display_rows(rows=shown, all_rows_displayed=False, redraw=redraw)
        self.count.configure(text=f'표시 {len(shown)} / 전체 {len(self.model.rows)}건')

    def bulk(self):
        cells = self.table.get_selected_cells(get_rows=True, get_columns=True)
        selected = sorted({self.table.displayed_row_to_data(r) for r, c in cells})
        if not selected:
            messagebox.showinfo('행 선택', '먼저 입력할 행이나 셀 범위를 선택해 주세요.', parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title(f'선택한 {len(selected)}개 행에 입력')
        dialog.transient(self)
        box = ttk.Frame(dialog, padding=18)
        box.pack()
        name, value = tk.StringVar(value='코멘트'), tk.StringVar()
        ttk.Combobox(box, textvariable=name, values=sheet.EDITABLE, state='readonly', width=25).pack(fill='x')
        value_box = ttk.Frame(box)
        value_box.pack(fill='x', pady=10)
        entry = ttk.Combobox(value_box, textvariable=value, width=60)
        entry.pack(fill='x')
        date_entry = DateEntry(value_box, value, '선택 행에 입력할 날짜', separator='-')
        people_entry = AttendeesEntry(value_box, value)
        def change_field(*args):
            value.set('')
            entry.pack_forget()
            date_entry.pack_forget()
            people_entry.pack_forget()
            if name.get() == sheet.EXTRA_ATTENDEE_COLUMN:
                people_entry.pack(fill='x')
            elif name.get() in sheet.DATE_COLUMNS:
                date_entry.pack(fill='x')
            else:
                entry.configure(values=['', *settings.choices(self.cfg).get(name.get(), [])])
                entry.pack(fill='x')
        name.trace_add('write', change_field)
        ttk.Label(box, text='기존 값도 바뀝니다. 빈 값은 해당 필드를 미입력으로 만듭니다.').pack()
        if self.cfg.get('attendee_default'):
            def fill_mine():
                name.set('참석자')
                value.set(self.cfg['attendee_default'])
            ttk.Button(box, text='설정한 내 참석자 불러오기', command=fill_mine).pack(pady=(8, 0))
        def finish():
            dialog.destroy()
            self.grab_set()
        def apply():
            column = self.COLUMNS.index(name.get())
            data = deepcopy(self.table.get_sheet_data())
            for r in selected:
                data[r][column] = value.get().strip()
            self.table.set_data(0, 0, data=data, undo=True, emit_event=True)
            finish()
        ttk.Button(box, text='선택 행에 적용', command=apply).pack(pady=(12, 0))
        dialog.protocol('WM_DELETE_WINDOW', finish)
        dialog.grab_set()

    def save(self):
        self.table.close_text_editor(set_data=True)
        self.sync()
        try:
            self.model.save(self.cfg)
        except Exception as exc:
            self.status.configure(text=str(exc))
            messagebox.showerror('입력 또는 저장 확인', str(exc), parent=self)
            return False
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        self.refresh()
        self.status.configure(text='저장했습니다. [저장 후 반영 대상 확인] 또는 첫 화면의 [카드 + 마일리지 Concur 반영]으로 반영할 수 있습니다.')
        return True

    def edit_row(self):
        from .row_editor import RowEditor
        self.table.close_text_editor(set_data=True)
        selected = self.table.get_currently_selected()
        if not selected:
            messagebox.showinfo('행 선택', '편집할 경비 행을 선택한 뒤 한 건 상세 편집을 눌러 주세요.', parent=self)
            return
        index = self.table.displayed_row_to_data(selected.row)
        self.sync_row(index)
        return RowEditor(self, index)

    def run(self):
        shown = len(self.table.display_rows())
        total = len(self.model.rows)
        text = (f'표시 {shown}건 / 작업지 전체 {total}건\n\n'
                '필터나 선택 행에 관계없이 저장된 전체 작업지를 기준으로 매칭합니다.\n'
                '첫 화면의 앞 N건 제한은 각 작업 종류별로 따로 적용됩니다.\n'
                '영수증만 첨부되는 거래도 있을 수 있으며 실제 대상 건수는 다음 리포트 확인창에서 결정됩니다.\n\n'
                '입력을 저장한 뒤 Concur 대상 확인 단계로 이동할까요?')
        if self.mileage_panel is not None:
            rows = self.mileage_panel.book.rows
            pending = sum(r.get('concur_state') not in ('verified', 'needs_review') for r in rows)
            verified = sum(r.get('concur_state') == 'verified' for r in rows)
            review = sum(r.get('concur_state') == 'needs_review' for r in rows)
            text += (f'\n\n마일리지 전체 {len(rows)}건 · 이번 신규 생성 대상 {pending}건'
                     f' · 기존 생성 확인 {verified}건 · 확인 필요 {review}건'
                     '\n저장 후 카드 경비 처리 다음에 같은 Concur 세션에서 이어서 생성합니다.'
                     '\n기존 생성 확인/확인 필요 행은 자동으로 다시 생성하지 않습니다.')
        if not messagebox.askokcancel('실제 처리 범위 확인', text, parent=self):
            return
        if self.mileage_panel is not None and not self.mileage_panel.confirm_close():
            return
        if self.save():
            callback = self.on_run
            self.destroy()
            self.master.after_idle(callback)

    def restore(self):
        if self.model.dirty and not messagebox.askyesno('이전 저장 복원', '현재 편집을 이전 저장 값으로 바꿀까요?', parent=self):
            return
        try:
            self.model.restore_previous()
            self.refresh()
            self.modified()
        except Exception as exc:
            messagebox.showerror('복원 실패', str(exc), parent=self)

    def reload(self):
        if self.model.dirty and not messagebox.askyesno('다시 불러오기', '저장하지 않은 변경을 버릴까요?', parent=self):
            return
        try:
            if self.pending:
                self.after_cancel(self.pending)
                self.pending = None
            self.model.draft_path.unlink(missing_ok=True)
            self.model = Worksheet(self.model.target if self.model.target.exists() else self.model.source)
            self.refresh()
            self.status.configure(text='저장된 입력을 다시 불러왔습니다.')
        except Exception as exc:
            messagebox.showerror('불러오기 실패', str(exc), parent=self)

    def import_file(self):
        if self.model.dirty and not messagebox.askyesno('입력 가져오기', '현재 편집을 가져온 값으로 바꿀까요?', parent=self):
            return
        name = filedialog.askopenfilename(parent=self, title='입력 가져오기', filetypes=[('작업 데이터', '*.xlsx *.csv *.json')])
        if not name:
            return
        try:
            incoming = sheet.read_raw(Path(name))
            key = lambda row: (row.get('승인번호'), str(row.get('거래일', ''))[:10], row.get('금액') or row.get('합계'))
            mapping = {key(row): row for row in incoming}
            if len(mapping) != len(incoming) or any(key(row) not in mapping for row in self.model.rows):
                raise sheet.SheetError('현재 전표와 날짜·금액·승인번호가 일치하는 입력만 가져올 수 있습니다.')
            self.model.replace_edits([mapping[key(row)] for row in self.model.rows])
            self.refresh()
            self.modified()
        except Exception as exc:
            messagebox.showerror('가져오기 실패', str(exc), parent=self)

    def export_file(self):
        name = filedialog.asksaveasfilename(parent=self, title='현재 입력을 엑셀로 내보내기',
                                          defaultextension='.xlsx', filetypes=[('엑셀', '*.xlsx')])
        if name:
            self.table.close_text_editor(set_data=True)
            self.sync()
            try:
                sheet.write_xlsx(self.model.columns, self.model.rows, Path(name), settings.choices(self.cfg))
            except Exception as exc:
                messagebox.showerror('내보내기 실패', str(exc), parent=self)

    def close(self):
        if self.mileage_panel is not None and not self.mileage_panel.confirm_close():
            return
        self.table.close_text_editor(set_data=True)
        self.sync()
        if self.model.dirty:
            answer = messagebox.askyesnocancel('입력 저장', '변경한 내용을 저장하고 닫을까요?', parent=self)
            if answer is None or (answer and not self.save()):
                return
            if not answer:
                self.model.draft_path.unlink(missing_ok=True)
        if self.pending:
            self.after_cancel(self.pending)
        self.destroy()
