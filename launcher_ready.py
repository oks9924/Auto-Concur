"""Windows 단일 EXE/폴더 배포의 진입점. --smoke-test는 빌드 검증 전용이다.

화면은 PySide6(src.qt). 기존 Tk 화면은 소스 실행의 run_old.bat 으로만 남는다.
"""
import json
import sys
import traceback
from pathlib import Path


def smoke_test():
    """창을 띄우지 않고 첫 화면·경비 입력·숙박 날짜가 묶여 들어왔는지 본다. Concur에 접속하지 않는다."""
    import tempfile
    from src import gui, settings, organize
    from src.worksheet import write_json
    from src.qt import main_window
    from src.qt.editor import ExpenseEditor
    gui._preload = lambda: None
    app = main_window.create_app(sys.argv)
    window = main_window.MainWindow()
    window.from_date.set_text('2026.09.01')
    window.to_date.set_text('2026.09.30')
    assert window.work_folder(quiet=True) is not None
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / 'workbook.json'
        row = {**dict.fromkeys(organize.MANIFEST_COLUMNS, ''), '거래일': '2026-09-17',
               '금액': '1000', '승인번호': 'TEST', '파일명': 'test.pdf', '가맹점명': 'Test'}
        write_json(path, {'version': 1, 'rows': [row]})
        editor = ExpenseEditor(path, settings.DEFAULTS)
        editor.set_cells([(0, '입실날짜', '2026-09-01'), (0, '퇴실날짜', '2026-09-03')], '숙박 날짜')
        assert editor.model.value(0, '퇴실날짜') == '2026-09-03'
        editor.undo.undo()
        assert editor.model.value(0, '퇴실날짜') == ''
        editor.ws.dirty = False
        editor.deleteLater()
    window.deleteLater()
    app.processEvents()
    return {'smoke_test': 'passed', 'ui': 'pyside6', 'worksheet_editor': True, 'concur_contacted': False}


if __name__ == '__main__':
    home = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
    try:
        if '--smoke-test' in sys.argv:
            (home / 'smoke-result.json').write_text(json.dumps(smoke_test(), indent=2), encoding='utf-8')
        else:
            from src.qt.main_window import main
            raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        detail = traceback.format_exc()
        (home / 'startup-error.txt').write_text(detail, encoding='utf-8')
        if '--smoke-test' not in sys.argv:
            # Qt 자체가 못 뜬 경우에도 보이도록 표준 라이브러리 창을 쓴다.
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror('Auto-Concur 실행 오류', '프로그램을 시작하지 못했습니다. 빌드한 실행파일과 사용 폴더의 쓰기 권한을 확인해 주세요.\n\n' + detail[-1600:])
            root.destroy()
        raise SystemExit(1)
