"""legacy.py 로 기존 Tk 창을 별도 프로세스로 띄우고, 닫히면 종료 코드를 돌려준다."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment

ROOT = Path(__file__).resolve().parents[2]


def start(parent, kind: str, args: list[str], on_finished) -> QProcess:
    """on_finished(code, stderr 문구). 프로세스는 부모가 정리한다."""
    process = QProcess(parent)
    env = QProcessEnvironment.systemEnvironment()
    env.insert('PYTHONUTF8', '1')
    process.setProcessEnvironment(env)
    process.setWorkingDirectory(str(ROOT))
    process.setProgram(sys.executable)
    if getattr(sys, 'frozen', False):
        process.setArguments(['--legacy', kind, *args])
    else:
        process.setArguments(['-m', 'src.qt', '--legacy', kind, *args])

    def done(code, _status) -> None:
        error = bytes(process.readAllStandardError()).decode('utf-8', 'replace').strip()
        process.deleteLater()
        on_finished(code, error)
    process.finished.connect(done)
    process.start()
    return process
