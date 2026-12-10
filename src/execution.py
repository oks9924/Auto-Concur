"""계획 실행과 기록. UI 동작과 검증을 분리하며 불명확한 작업은 재전송하지 않는다."""
from dataclasses import dataclass
from hashlib import sha256
import json
from datetime import datetime, timezone

from .worksheet import write_json


@dataclass
class Task:
    key: str
    label: str
    apply: object
    verify: object
    # 다시 보내도 결과가 같은 작업(필드 저장·참석자 명단 교체 등). 이전 기록이 '확인 필요'
    # 여도, 지금 조회가 '확실히 아직' 이면 이어서 반영한다. 영수증 첨부처럼 두 번 하면
    # 중복이 생기는 작업은 False 그대로 - 사람이 확인하기 전에는 다시 보내지 않는다.
    idempotent: bool = False


def task_key(report, expense, kind, intent):
    digest = sha256(json.dumps(intent, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    return '|'.join([report, expense, kind, digest])


class Journal:
    def __init__(self, path):
        self.path = path
        self.data = {'version': 1, 'tasks': {}}
        if path.exists():
            self.data = json.loads(path.read_text(encoding='utf-8'))
            if self.data.get('version') != 1 or not isinstance(self.data.get('tasks'), dict):
                raise ValueError('실행 기록 형식을 읽지 못했습니다.')

    def state(self, key):
        return self.data['tasks'].get(key, {}).get('state')

    def set(self, task, state, message=''):
        self.data['tasks'][task.key] = {'state': state, 'label': task.label, 'message': message,
            'updated': datetime.now(timezone.utc).isoformat()}
        write_json(self.path, self.data)


def _at(i, total):
    """작업 줄은 경비 줄 아래로 들여쓴다. 어느 경비의 작업인지 눈으로 보이게."""
    return '      ' + (f'[{i}/{total}] ' if total > 1 else '')


def execute(tasks, journal, guard):
    failures = 0
    for i, task in enumerate(tasks, 1):
        here = _at(i, len(tasks))
        guard()  # 다른 리포트나 로그아웃 상태에서는 다음 작업도 시작하지 않는다.
        print(f'{here}· {task.label}')
        previous = journal.state(task.key)
        try:
            before = task.verify()
        except Exception as exc:
            journal.set(task, previous if previous in ('running', 'needs_review') else 'pending', f'실행 전 조회 실패: {exc}')
            print(f'{here}  확인 필요 - {exc}')
            failures += 1
            continue
        if before is True:
            journal.set(task, 'verified')
            print(f'{here}  이미 반영됨')
            continue
        if before is False and previous in ('running', 'needs_review') and task.idempotent:
            print(f'{here}  이전 기록은 확인 필요였지만 아직 반영 전으로 확인됐습니다 · 다시 보내도 같은 결과라 이어서 반영합니다')
        elif previous in ('running', 'needs_review') or before is None:
            journal.set(task, 'needs_review' if previous in ('running', 'needs_review') else 'pending',
                        '이전 작업 또는 현재 상태를 확정할 수 없어 자동 재실행하지 않았습니다.')
            print(f'{here}  확인 필요 · 자동 재실행하지 않음')
            failures += 1
            continue
        journal.set(task, 'running')  # 기록 실패 시 쓰기 작업 자체를 시작하지 않는다.
        error = ''
        try:
            print(f'{here}  반영 중...')
            task.apply()
        except Exception as exc:
            error = str(exc)
        try:
            print(f'{here}  저장 결과 확인...')
            after = task.verify()
        except Exception as exc:
            after, error = None, f'{error} / 결과 조회: {exc}'
        if after is True:
            journal.set(task, 'verified')
            print(f'{here}  확인 완료')
        else:
            journal.set(task, 'needs_review', error or '저장 결과가 입력 계획과 일치하는지 확인하지 못했습니다.')
            print(f'{here}  결과 확인 필요 - {error}')
            failures += 1
    return 1 if failures else 0
