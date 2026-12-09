"""작업 폴더 한 곳의 현재 상태: 단계별 상태와 '다음 할 일'. Qt 없이 읽기만 한다.

화면이 보여 주는 상태는 이 PC의 파일 기준이다. Concur의 현재 값이 아니다.
반영 상태는 concur-progress.json 의 '당시' 기록이며, 지금 Concur를 다시 본 결과가 아니다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .. import sheet
from ..result_viewer import load_records
from ..worksheet import row_status

DONE, ACTIVE, REVIEW, WAIT = '완료', '진행 중', '확인 필요', '대기'


@dataclass
class Step:
    key: str
    name: str
    state: str
    detail: str


@dataclass
class NextAction:
    title: str
    detail: str
    action: str | None  # 'download' | 'organize' | 'editor' | 'results' | None
    label: str = ''


@dataclass
class Overview:
    folder: Path | None
    sheet: Path | None = None
    total: int = 0
    filled: int = 0
    receipt_only: int = 0
    invalid: int = 0
    sheet_error: str = ''
    slips: int = 0
    mileage: int = 0
    records: int = 0
    review: int = 0
    records_error: str = ''
    errors: list[str] = field(default_factory=list)

    @property
    def folder_exists(self) -> bool:
        return self.folder is not None and self.folder.is_dir()

    def steps(self) -> list[Step]:
        if self.sheet is None:
            prepare = Step('prepare', '전표 준비', WAIT,
                           f'전표 PDF {self.slips}개 · 작업지 생성 필요' if self.slips else '전표 다운로드 → 작업지 생성')
        else:
            prepare = Step('prepare', '전표 준비', DONE, f'작업지 {self.sheet.name} · 전표 {self.total}건')
        if self.sheet is None:
            entry = Step('entry', '경비 입력', WAIT, '작업지를 만든 뒤 입력합니다')
        elif self.sheet_error:
            entry = Step('entry', '경비 입력', REVIEW, f'작업지를 읽지 못했습니다: {self.sheet_error}')
        else:
            detail = f'입력 있음 {self.filled} · 영수증만 {self.receipt_only}'
            if self.invalid:
                detail += f' · 입력 확인 {self.invalid}'
            entry = Step('entry', '경비 입력', REVIEW if self.invalid else ACTIVE, detail)
        if self.records_error:
            apply = Step('apply', 'Concur 반영', REVIEW, f'검증 기록을 읽지 못했습니다: {self.records_error}')
        elif self.records:
            apply = Step('apply', 'Concur 반영', DONE, f'작업 기록 {self.records}건 (당시 기준)')
        else:
            apply = Step('apply', 'Concur 반영', WAIT, '카드 경비 + 마일리지를 한 번에 반영합니다')
        if self.records_error or self.review:
            results = Step('results', '결과 확인', REVIEW,
                           f'확인 필요 {self.review}건' if self.review else '기록을 확인하세요')
        elif self.records:
            results = Step('results', '결과 확인', DONE, '모든 기록이 당시 검증됨')
        else:
            results = Step('results', '결과 확인', WAIT, '반영 후 검증 기록을 확인합니다')
        return [prepare, entry, apply, results]

    def next_action(self) -> NextAction:
        if self.folder is None:
            return NextAction('조회 기간을 확인하세요', '시작일과 종료일을 입력하거나 달력에서 고르세요.', None)
        if self.sheet is None:
            if self.slips:
                return NextAction(f'전표 {self.slips}개로 작업지를 만드세요',
                                  '이미 받은 전표 PDF가 있습니다. 다시 받지 않아도 됩니다.', 'organize', '작업지 생성')
            return NextAction('카드 전표를 받아 작업지를 만드세요',
                              '카드 인증은 브라우저에서 직접 합니다. 안내창이 뜨면 인증 후 확인을 누르세요.',
                              'download', '전표 다운로드')
        if self.sheet_error or self.invalid:
            return NextAction(f'입력 확인이 필요한 행이 {self.invalid}건 있습니다' if self.invalid
                              else '작업지를 다시 확인하세요',
                              '날짜 형식이나 목록에 없는 값을 고친 뒤 저장해야 반영할 수 있습니다.', 'editor', '작업지 열기')
        if self.records_error or self.review:
            return NextAction(f'확인 필요한 기록이 {self.review}건 있습니다' if self.review else '검증 기록을 확인하세요',
                              'Concur 화면에서 결과를 직접 확인한 뒤 필요하면 다시 반영하세요. 자동 재전송은 하지 않습니다.',
                              'results', '결과 기록 보기')
        if self.records:
            return NextAction('반영 기록이 모두 당시 검증됨입니다',
                              '새 전표가 생겼다면 전표를 다시 받으세요. 입력한 값은 보존됩니다.', 'results', '결과 기록 보기')
        lead = f'전표 {self.total}건 중 {self.receipt_only}건은 영수증만 있습니다' if self.receipt_only else f'전표 {self.total}건이 입력돼 있습니다'
        return NextAction(f'경비 입력을 확인하고 반영하세요 — {lead}',
                          '빈칸은 Concur 값을 그대로 둡니다. 영수증만 있는 경비도 영수증은 첨부됩니다.',
                          'editor', '경비 입력 이어하기')


def load(folder: Path | None, cfg: dict) -> Overview:
    """폴더를 읽어 상태를 만든다. 읽기 실패는 화면에 적을 문구로 바꾸고 예외를 올리지 않는다."""
    result = Overview(folder)
    if folder is None or not folder.is_dir():
        return result
    from ..update_concur import pick_sheet  # 브라우저 모듈까지 따라오므로 필요할 때 부른다
    result.slips = sum(1 for _ in folder.glob('*.pdf'))
    result.sheet = pick_sheet(folder, None)
    if result.sheet is not None:
        try:
            rows = sheet.read_raw(result.sheet)
            statuses = [row_status(row, cfg) for row in rows]
            result.total = len(rows)
            result.filled = statuses.count('입력 있음')
            result.receipt_only = statuses.count('영수증만')
            result.invalid = statuses.count('입력 확인')
        except Exception as exc:  # 상태 표시는 본 작업을 막지 않는다
            result.sheet_error = str(exc) or type(exc).__name__
    try:
        from ..mileage import MileageBook
        result.mileage = len(MileageBook(folder).rows)
    except Exception as exc:
        result.errors.append(f'마일리지: {exc}')
    try:
        records = load_records(folder / 'concur-progress.json')
        result.records = len(records)
        result.review = sum(r.state != '당시 검증됨' for r in records)
    except (OSError, ValueError) as exc:
        result.records_error = str(exc)
    return result
