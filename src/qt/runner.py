"""단계(다운로드·작업지 생성·Concur 반영)를 작업 스레드에서 돌리고 화면과 잇는다.

src.gui 의 방식 그대로다: 브라우저 작업은 오래 걸리므로 별도 스레드에서 돌리고,
스레드는 화면을 직접 건드리지 않는다. Tk 에서는 큐 + after() 였고 여기서는 Qt 시그널이
그 역할을 한다 - 다른 스레드에서 emit 하면 Qt가 화면 스레드로 넘겨 준다.

사람이 눌러야 할 때(카드 인증, 리포트 시작 확인)는 console.set_prompt/set_confirmation
으로 화면이 묻게 하고, 작업 스레드는 사람이 누를 때까지 기다린다.
"""
from __future__ import annotations

import sys
import threading
import traceback

from PySide6.QtCore import QObject, Signal

from .. import console


class _Writer:
    """print() 출력을 시그널로 보낸다."""

    def __init__(self, signal) -> None:
        self.signal = signal

    def write(self, text: str) -> int:
        if text:
            self.signal.emit(text)
        return len(text)

    def flush(self) -> None:
        pass


class StepRunner(QObject):
    log = Signal(str)
    note = Signal(str)
    finished = Signal(str, bool)  # (마지막 문구, 오류·실패 없이 끝났나)
    ask = Signal(object)      # (message, threading.Event)
    confirm = Signal(object)  # (message, action, threading.Event, answer list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.busy = False

    # 작업 스레드에서 부른다 -------------------------------------------------
    def _ask(self, message: str) -> None:
        done = threading.Event()
        self.ask.emit((message.strip(), done))
        done.wait()

    def _confirm(self, message: str, action: str) -> bool:
        done, answer = threading.Event(), []
        self.confirm.emit((message, action, done, answer))
        done.wait()
        return bool(answer and answer[0])

    # 화면 스레드에서 부른다 -------------------------------------------------
    def start(self, title: str, work, note: str = '') -> bool:
        if self.busy:
            return False
        self.busy = True

        def run() -> None:
            writer = _Writer(self.log)
            sys.stdout = sys.stderr = writer
            console.set_prompt(self._ask)
            console.set_confirmation(self._confirm)
            ok = False
            try:
                result = work()
                ok = not result  # 단계 함수는 성공하면 0/None, 실패·보류가 있으면 참 값을 돌려준다
                suffix = getattr(result, 'summary', None) or (
                    '일부 작업이 실패했습니다. 위 오류를 확인해 주세요.' if result else '마쳤습니다.')
                end = f'\n{title}: {suffix}\n'
                if note and not result:
                    self.note.emit(f'\n{note}\n')
            except Exception as exc:
                writer.write('\n' + traceback.format_exc())
                end = f'\n{title} 중에 멈췄습니다: {exc}\n'
            finally:
                console.set_prompt(None)
                console.set_confirmation(None)
                sys.stdout = sys.__stdout__
                sys.stderr = sys.__stderr__
            self.busy = False
            self.finished.emit(end, ok)

        threading.Thread(target=run, daemon=True).start()
        return True
