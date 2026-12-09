"""아직 PySide6로 옮기지 않은 Tk 창을 별도 프로세스로 띄운다.

Qt와 Tk 이벤트 루프를 한 프로세스에 같이 돌리지 않기 위해서다. 창이 닫히면 프로세스가
끝나고, 종료 코드로 결과를 알린다. 해당 화면을 Qt로 옮기면 여기서 지운다.

    python -m src.qt --legacy editor <작업지 경로> <기본 참석자>
    python -m src.qt --legacy favorites | ai-settings | projects
"""
from __future__ import annotations

import sys
from pathlib import Path

RUN_REQUESTED = 10  # 작업지 편집창에서 [저장 후 반영 대상 확인]을 눌렀다
FAILED = 2
KINDS = ('editor', 'favorites', 'ai-settings', 'projects', 'mileage')


def _mileage_window(root, folder: Path):
    """차량 마일리지 표만 따로 연다. 닫을 때 저장하지 않은 변경을 묻는다."""
    import tkinter as tk
    from tkinter import ttk
    from ..mileage_ui import MileagePanel
    window = tk.Toplevel(root)
    window.title('차량 마일리지 · Auto-Concur')
    window.geometry(f'{min(1180, window.winfo_screenwidth() - 60)}x{min(560, window.winfo_screenheight() - 100)}')
    panel = MileagePanel(window, folder)
    panel.pack(fill='both', expand=True, padx=10, pady=(10, 0))

    def close():
        if panel.confirm_close():
            window.destroy()
    ttk.Button(window, text='닫기', command=close).pack(anchor='e', padx=10, pady=10)
    window.protocol('WM_DELETE_WINDOW', close)
    return window


def _dpi() -> None:
    if sys.platform == 'win32':
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


def _detach(window) -> None:
    """숨긴 root 에 transient 로 붙은 대화상자는 root 를 따라 숨겨진다. 떼어서 보인다."""
    window.wm_transient('')
    window.deiconify()
    window.lift()
    window.focus_force()


def run(kind: str, args: list[str]) -> int:
    if kind not in KINDS:
        print(f'알 수 없는 화면: {kind}', file=sys.stderr)
        return FAILED
    from .. import console, settings
    console.setup()
    _dpi()
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root.title('Auto-Concur')
    root.cfg = settings.load()
    requested = []
    try:
        if kind == 'editor':
            from ..worksheet_editor import Editor
            source, attendee = Path(args[0]), (args[1] if len(args) > 1 else '')
            cfg = {**root.cfg, 'attendee_default': attendee}
            window = Editor(root, source, cfg, on_run=lambda: requested.append(True))
        elif kind == 'favorites':
            from ..attendee_picker import show_manager
            window = show_manager(root)
        elif kind == 'ai-settings':
            from ..ai_ui import AISettings
            window = AISettings(root, root.cfg)
        elif kind == 'mileage':
            window = _mileage_window(root, Path(args[0]))
        else:
            from ..ai_ui import ProjectManager
            window = ProjectManager(root)
    except Exception as exc:
        print(str(exc) or type(exc).__name__, file=sys.stderr)
        root.destroy()
        return FAILED
    if window is None:  # 열지 못했고 이유는 이미 안내창으로 보였다
        root.destroy()
        return 0
    if kind not in ('editor', 'mileage'):
        _detach(window)
    root.wait_window(window)
    root.update()  # 편집창은 닫힌 뒤 after_idle 로 반영 요청을 넘긴다
    root.destroy()
    return RUN_REQUESTED if requested else 0
