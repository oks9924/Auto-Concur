"""AI 빈칸 채우기: 보내는 것, 받은 것 확인, Bedrock 호출, 키 보관, 표에 넣기.

네트워크는 쓰지 않는다. Bedrock 응답은 가짜 전송(MockTransport)으로 흉내 낸다.
"""
import json

import pytest

from src import ai_fill, ai_plan, organize, projects, secret_store, settings, taxi_route
from src.worksheet import write_json

CODES = settings.DEFAULTS["expense_type_codes"]
TYPES = list(CODES)
PARKING = "주차비"
MEAL = "내부 직원간 식음료"


def _row(**kw):
    row = dict.fromkeys(organize.MANIFEST_COLUMNS, "")
    row.update({"거래일": "2026-11-03", "거래시각": "12:31:05", "금액": "12000", "가맹점명": "샘플 주차장",
                "카드번호": "1234-****-****-5678", "승인번호": "00000001", "사업자등록번호": "123-45-67890"})
    row.update(kw)
    return row


def test_보내는_내용에_카드번호_승인번호가_없다():
    rows = [_row(), _row(경비유형=PARKING, 코멘트="외근 주차")]
    text, count = ai_fill.build_request(rows, [0, 1], TYPES, [{"name": "X", "note": "A사"}], ai_plan.Plan(default="X"))
    assert "1234-" not in text and "00000001" not in text and "123-45-67890" not in text
    body = json.loads(text)
    assert count == 2
    assert body["채울_거래"][0]["채울_칸"] == ["경비유형", "비즈니스목적", "코멘트"]
    assert body["채울_거래"][0]["시각"] == "12:31" and body["채울_거래"][0]["요일"] == "화"
    assert body["이미_적은_예"] == [{"가맹점": "샘플 주차장", "경비유형": PARKING, "비즈니스목적": "", "코멘트": "외근 주차"}]


def test_다_채운_줄은_보내지_않는다():
    rows = [_row(경비유형=PARKING, 비즈니스목적="a", 코멘트="b")]
    assert ai_fill.build_request(rows, [0], TYPES, [], ai_plan.Plan())[1] == 0


def _result(**kw):
    item = {"id": 0, "expense_type": None, "purpose": None, "comment": None,
            "route_from": None, "route_to": None, "reason": "r"}
    item.update(kw)
    return ai_fill.Suggestions(rows=[item])


def test_목록에_없는_유형은_버린다():
    values, dropped = ai_fill.check([_row()], _result(expense_type="회식비"), TYPES, CODES)
    assert values == {} and "회식비" in dropped[0]


def test_이미_적은_칸은_덮지_않는다():
    rows = [_row(경비유형=PARKING, 코멘트="사람이 적음")]
    values, _ = ai_fill.check(rows, _result(expense_type=MEAL, comment="AI"), TYPES, CODES)
    assert values == {}


def test_그_유형에서_안_쓰는_칸은_넣지_않는다():
    # 주차비는 코멘트만 쓴다 - 비즈니스목적 제안은 버린다
    values, _ = ai_fill.check([_row()], _result(expense_type=PARKING, purpose="X 프로젝트", comment="외근 주차"), TYPES, CODES)
    assert values == {0: {"경비유형": PARKING, "코멘트": "외근 주차"}}


def test_긴_글과_줄바꿈은_정리한다():
    values, _ = ai_fill.check([_row(경비유형=MEAL)], _result(purpose="가\n나" + "다" * 300), TYPES, CODES)
    assert "\n" not in values[0]["비즈니스목적"] and len(values[0]["비즈니스목적"]) == ai_fill.MAX_TEXT


def _api(responses, seen=None):
    import anthropic
    import httpx2

    def handler(request):
        if seen is not None:
            seen.append((dict(request.headers), json.loads(request.content)))
        status, body = responses.pop(0)
        return httpx2.Response(status, json=body)
    return anthropic.Anthropic(base_url="https://bedrock-mantle.ap-northeast-2.api.aws/anthropic", api_key="k-test",
                               max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))


def _message(stop="end_turn", model=ai_fill.DEFAULT_MODEL, rows=None):
    text = json.dumps({"rows": rows or []}, ensure_ascii=False)
    return {"id": "msg", "type": "message", "role": "assistant", "model": model, "stop_reason": stop, "stop_sequence": None,
            "content": [{"type": "text", "text": text}] if stop != "refusal" else [],
            "usage": {"input_tokens": 1, "output_tokens": 1}}


def test_bedrock_요청_모양():
    seen = []
    api = _api([(200, _message(rows=[{"id": 0, "expense_type": PARKING, "purpose": None, "comment": "외근",
                                                 "route_from": None, "route_to": None, "reason": "r"}]))], seen)
    result, used = ai_fill.ask(api, ai_fill.DEFAULT_MODEL, "{}")
    headers, body = seen[0]
    assert headers["authorization"] == "Bearer k-test"
    assert body["model"] == "anthropic.claude-opus-5-5"
    assert body["output_config"]["effort"] == "low" and body["output_config"]["format"]["type"] == "json_schema"
    assert result.rows[0].expense_type == PARKING and used == ai_fill.DEFAULT_MODEL


def _runtime_api(responses, seen):
    import anthropic
    import httpx2

    def handler(request):
        seen.append((request.url.path, request.headers.get("authorization"), json.loads(request.content)))
        status, body = responses.pop(0)
        return httpx2.Response(status, json=body)
    return anthropic.AnthropicBedrock(api_key="k-test", aws_region="ap-northeast-2", max_retries=0,
                                      http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))


NOT_FOUND = (404, {"type": "error", "error": {"type": "not_found_error", "message": "model not found for account"}})


def test_mantle_에서_모델을_못_찾으면_runtime_으로(monkeypatch):
    runtime_seen = []
    rows = [{"id": 0, "expense_type": PARKING, "purpose": None, "comment": "외근",
             "route_from": None, "route_to": None, "reason": "r"}]
    apis = {"mantle": _api([NOT_FOUND]),
            "runtime": _runtime_api([(200, _message(rows=rows))], runtime_seen)}
    monkeypatch.setattr(ai_fill, "client", lambda key, region, endpoint="mantle": apis[endpoint])
    result, used = ai_fill.on_any_endpoint("k-test", "ap-northeast-2", ai_fill.DEFAULT_MODEL,
                                           lambda api, prefix: ai_fill.ask(api, ai_fill.DEFAULT_MODEL, "{}", prefix))
    path, auth, body = runtime_seen[0]
    assert path == "/model/global.anthropic.claude-opus-5-5/invoke" and auth == "Bearer k-test"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert result.rows[0].expense_type == PARKING and used == ai_fill.DEFAULT_MODEL


def test_둘_다_못_찾으면_bedrock_의_말을_보여_준다(monkeypatch):
    apis = {"mantle": _api([NOT_FOUND]), "runtime": _runtime_api([NOT_FOUND], [])}
    monkeypatch.setattr(ai_fill, "client", lambda key, region, endpoint="mantle": apis[endpoint])
    with pytest.raises(ai_fill.AIError, match="mantle: .*model not found.* / runtime: "):
        ai_fill.test("k-test", "ap-northeast-2", ai_fill.DEFAULT_MODEL)


def test_거절되면_다른_모델로_한_번_더():
    seen = []
    api = _api([(200, _message(stop="refusal")), (200, _message(model=ai_fill.FALLBACK_MODEL))], seen)
    _, used = ai_fill.ask(api, ai_fill.DEFAULT_MODEL, "{}")
    assert used == ai_fill.FALLBACK_MODEL and [b["model"] for _, b in seen] == [ai_fill.DEFAULT_MODEL, ai_fill.FALLBACK_MODEL]


def test_둘_다_거절하면_알린다():
    api = _api([(200, _message(stop="refusal")), (200, _message(stop="refusal"))])
    with pytest.raises(ai_fill.AIError, match="거절"):
        ai_fill.ask(api, ai_fill.DEFAULT_MODEL, "{}")


def test_키가_틀리면_알아들을_말로():
    api = _api([(403, {"type": "error", "error": {"type": "permission_error", "message": "denied"}})])
    with pytest.raises(ai_fill.AIError, match="API 키"):
        ai_fill.ask(api, ai_fill.DEFAULT_MODEL, "{}")


@pytest.fixture
def key_home(tmp_path, monkeypatch):
    # 진짜 사용자 폴더(%APPDATA%)를 건드리지 않게 어느 OS에서든 임시 폴더로 돌린다.
    home = tmp_path / "auto-concur"
    monkeypatch.setattr(secret_store, "folder", lambda: home)
    monkeypatch.delenv(secret_store.ENV, raising=False)
    return home


def test_키는_사용자_폴더에_저장되고_화면엔_끝_4자리만(key_home):
    assert secret_store.load() == ""
    secret_store.save("  ABCDEFGH12345678  ")
    assert secret_store.load() == "ABCDEFGH12345678"
    assert secret_store.hint(secret_store.load()) == "…5678"
    secret_store.clear()
    assert secret_store.load() == ""


def test_기본_위치는_프로그램_폴더_밖(monkeypatch):
    monkeypatch.setenv("APPDATA", "C:/Users/me/AppData/Roaming")
    assert "Auto-Concur" in str(secret_store.folder()) or "auto-concur" in str(secret_store.folder())
    from src import paths
    assert paths.base() not in secret_store.folder().parents


@pytest.mark.skipif(not __import__("sys").platform.startswith("win"), reason="DPAPI 는 Windows 에만")
def test_윈도우에서는_파일에_키가_그대로_남지_않는다(key_home):
    secret_store.save("PLAINTEXT-KEY-123456")
    assert b"PLAINTEXT-KEY" not in (key_home / "bedrock-key.bin").read_bytes()
    assert secret_store.load() == "PLAINTEXT-KEY-123456"


def test_키가_없으면_환경변수를_쓴다(key_home, monkeypatch):
    monkeypatch.setenv(secret_store.ENV, "from-env")
    assert secret_store.load() == "from-env"


def test_프로젝트_목록(tmp_path, monkeypatch):
    monkeypatch.setattr(projects.paths, "base", lambda: tmp_path)
    assert projects.load() == []
    projects.save([{"name": " X ", "note": "A사 공장"}, {"name": "", "note": "빈 이름은 버림"}])
    assert projects.load() == [{"name": "X", "site": "", "note": "A사 공장"}]
    with pytest.raises(ValueError):
        projects.clean([{"name": "X"}, {"name": "x"}])


def _open_editor(tmp_path, monkeypatch, tk_window, key):
    import tkinter as tk
    from src.worksheet_editor import Editor
    monkeypatch.setattr(secret_store, "load", lambda: key)
    tk_window.withdraw()
    rows = [_row(가맹점명=f"가게 {i}", 승인번호=str(i), 파일명=f"{i}.pdf") for i in (1, 2)]
    rows[1]["코멘트"] = "사람이 적음"
    path = tmp_path / "workbook.json"
    write_json(path, {"version": 1, "rows": rows})
    monkeypatch.setattr(tk.Toplevel, "deiconify", lambda self: None)
    window = Editor(tk_window, path, settings.DEFAULTS)
    tk_window.update()
    return window


@pytest.fixture
def editor(tmp_path, monkeypatch, tk_window):
    window = _open_editor(tmp_path, monkeypatch, tk_window, "KEY-1234")
    yield window
    if window.pending:
        window.after_cancel(window.pending)
    window.destroy()


def _buttons(widget):
    from tkinter import ttk
    for child in widget.winfo_children():
        if isinstance(child, ttk.Button):
            yield child.cget("text")
        yield from _buttons(child)


def test_키가_없으면_예전_표_그대로(tmp_path, monkeypatch, tk_window):
    window = _open_editor(tmp_path, monkeypatch, tk_window, "")
    try:
        assert "프로젝트" not in window.COLUMNS and "AI로 빈칸 채우기" not in set(_buttons(window))
        window.modified({"cells": {"table": {(0, window.COLUMNS.index("코멘트")): ""}}})  # 프로젝트 칸 없이도 돈다
    finally:
        if window.pending:
            window.after_cancel(window.pending)
        window.destroy()


def test_키가_있으면_AI_기능이_보인다(editor):
    assert "프로젝트" in editor.COLUMNS and "AI로 빈칸 채우기" in set(_buttons(editor))


def test_표에는_빈칸에만_넣고_한_번에_되돌린다(editor):
    col = editor.COLUMNS.index
    filled = editor.apply_ai({0: {"경비유형": PARKING, "코멘트": "외근 주차"}, 1: {"코멘트": "AI가 덮으면 안 됨"}})
    assert filled == 2
    data = editor.table.get_sheet_data()
    assert data[0][col("경비유형")] == PARKING and data[0][col("코멘트")] == "외근 주차"
    assert data[1][col("코멘트")] == "사람이 적음"
    assert editor.ai_cells == {(0, "경비유형"), (0, "코멘트")}
    assert editor.model.rows[0]["코멘트"] == "외근 주차"
    editor.table.undo()
    editor.update()
    data = editor.table.get_sheet_data()
    assert data[0][col("경비유형")] == "" and data[0][col("코멘트")] == ""


def test_사람이_고친_칸은_보라색에서_빠진다(editor):
    editor.apply_ai({0: {"코멘트": "AI"}})
    editor.table.set_cell_data(0, editor.COLUMNS.index("코멘트"), "내가 고침")
    editor.modified({"cells": {"table": {(0, editor.COLUMNS.index("코멘트")): "AI"}}})
    assert (0, "코멘트") not in editor.ai_cells


# --- 프로젝트는 프로그램이 정한다 (ai_plan) -----------------------------------
def _dated(day, name="1.pdf"):
    return _row(거래일=day, 파일명=name)


def test_날짜_없이_하나만_넣으면_전체가_그_프로젝트():
    plan = ai_plan.Plan(default="A")
    assert plan.project_for(_dated("2026-11-03")) == ("A", "default")
    assert plan.project_for(_dated("2026-11-30")) == ("A", "default")


def test_날짜_일정이_기본보다_먼저_직접_지정이_가장_먼저():
    plan = ai_plan.Plan(default="A")
    plan.add_period("2026-11-17", "2026-11-20", "B")
    assert plan.project_for(_dated("2026-11-18")) == ("B", "period")
    assert plan.project_for(_dated("2026-11-21")) == ("A", "default")
    plan.set_row("1.pdf", "C")
    assert plan.project_for(_dated("2026-11-18")) == ("C", "row")
    plan.set_row("1.pdf", ai_plan.NONE)
    assert plan.project_for(_dated("2026-11-18")) == ("", "row")
    plan.set_row("1.pdf", "")  # 지우면 일정으로 돌아간다
    assert plan.project_for(_dated("2026-11-18")) == ("B", "period")


def test_아무것도_없으면_프로젝트_없음():
    assert ai_plan.Plan().project_for(_dated("2026-11-03")) == ("", "none")


def test_겹치는_일정과_잘못된_날짜는_받지_않는다():
    plan = ai_plan.Plan()
    plan.add_period("2026-11-03", "2026-11-05", "A")
    with pytest.raises(ValueError, match="겹칩니다"):
        plan.add_period("2026-11-05", "2026-11-07", "B")
    with pytest.raises(ValueError, match="종료일"):
        plan.add_period("2026-11-09", "2026-11-08", "B")
    with pytest.raises(ValueError, match="프로젝트"):
        plan.add_period("2026-11-09", "2026-11-09", "")


def test_일정은_그_기간_폴더에_남는다(tmp_path):
    plan = ai_plan.Plan(default="A", rows={"1.pdf": "B"})
    plan.add_period("2026-11-17", "2026-11-20", "C")
    plan.save(tmp_path)
    again = ai_plan.Plan.load(tmp_path)
    assert (again.default, again.periods, again.rows) == (plan.default, plan.periods, plan.rows)


def test_들어갈_프로젝트를_말로():
    rows = [_dated("2026-11-03"), _dated("2026-11-18"), _dated("2026-11-19")]
    plan = ai_plan.Plan(default="A")
    assert ai_plan.describe(rows, plan) == "모두 'A'"
    plan.add_period("2026-11-18", "2026-11-19", "B")
    assert ai_plan.describe(rows, plan) == "'B' 2줄 · 'A' 1줄"
    assert ai_plan.describe(rows, ai_plan.Plan()) == "모두 없음"
    assert ai_plan.counts(rows, ai_plan.Plan()) == {"": 3}


def test_그_유형에서_안_쓰는_빈칸은_채울_칸으로_세지_않는다():
    parking = _row(경비유형=PARKING)           # 주차비: 코멘트만 쓴다
    assert ai_fill.targets_for(parking, CODES) == ["코멘트"]
    assert ai_fill.targets_for(_row(경비유형=PARKING, 코멘트="외근"), CODES) == []
    assert ai_fill.targets_for(_row(), CODES) == ["경비유형", "비즈니스목적", "코멘트"]


def test_줄마다_정해진_프로젝트를_보낸다():
    rows = [_dated("2026-11-03", "1.pdf"), _dated("2026-11-18", "2.pdf")]
    plan = ai_plan.Plan(default="A")
    plan.add_period("2026-11-18", "2026-11-18", "B")
    body = json.loads(ai_fill.build_request(rows, [0, 1], TYPES, [{"name": "A", "note": "평택"}, {"name": "B", "note": "울산"}, {"name": "C", "note": ""}], plan)[0])
    assert [t["프로젝트"] for t in body["채울_거래"]] == ["A", "B"]
    assert {p["이름"] for p in body["프로젝트_설명"]} == {"A", "B"}


def test_다른_프로젝트명을_쓴_문장은_버린다():
    rows = [_row(경비유형=MEAL)]
    plan = ai_plan.Plan(default="A사 공장 자동화")
    result = _result(purpose="B사 설비 진단 회의", comment="A사 공장 자동화 출장 식사")
    values, dropped = ai_fill.check(rows, result, TYPES, CODES, plan, ["A사 공장 자동화", "B사 설비 진단"])
    assert values == {0: {"코멘트": "A사 공장 자동화 출장 식사"}}
    assert "다른 프로젝트명" in dropped[0]


def test_표의_프로젝트_칸(editor, tmp_path):
    col = editor.COLUMNS.index("프로젝트")
    plan = ai_plan.Plan(default="A")
    plan.save(tmp_path)
    editor.refresh_projects()
    assert [r[col] for r in editor.table.get_sheet_data()] == ["A", "A"]
    # 한 줄만 직접 고른다
    editor.table.set_cell_data(1, col, "B")
    editor.modified({"cells": {"table": {(1, col): "A"}}})
    assert [r[col] for r in editor.table.get_sheet_data()] == ["A", "B"]
    assert ai_plan.Plan.load(tmp_path).rows == {"2.pdf": "B"}
    # 지우면 기본으로 돌아간다
    editor.table.set_cell_data(1, col, "")
    editor.modified({"cells": {"table": {(1, col): "B"}}})
    assert editor.table.get_sheet_data()[1][col] == "A" and ai_plan.Plan.load(tmp_path).rows == {}
    # 작업지(Concur로 가는 값)에는 들어가지 않는다
    assert "프로젝트" not in editor.model.rows[1] or not editor.model.rows[1].get("프로젝트")


# --- 택시: 프로그램이 사실을 정리하고, AI가 구간을 고르고, 프로그램이 확인한다 ----
TRANSIT = "대중교통비(지하철, 버스, 기차, 택시, 통행료 등)"


def _taxi_month():
    hotel = _row(경비유형="숙박비", 가맹점명="샘플 호텔", 거래일="2026-11-03", 입실날짜="2026-11-03", 퇴실날짜="2026-11-05")
    taxi = lambda day, clock: _row(가맹점명="카카오모빌리티", 거래일=day, 거래시각=clock)
    return [hotel, taxi("2026-11-03", "08:10:00"), taxi("2026-11-03", "19:20:00"),
            taxi("2026-11-04", "08:30:00"), taxi("2026-11-05", "18:00:00"), taxi("2026-11-06", "09:00:00")]


def test_택시_규칙_구간():
    rows = _taxi_month()
    stayed = taxi_route.stays(rows)
    assert [taxi_route.route(r, stayed, "평택") for r in rows[1:]] == [
        ("집", "평택"),      # 입실날 아침: 아직 집에서
        ("평택", "호텔"),    # 입실날 저녁: 호텔로
        ("호텔", "평택"),    # 중간날 아침
        ("평택", "집"),      # 퇴실날 저녁: 집으로
        ("집", "평택"),      # 숙박 없는 날
    ]
    assert taxi_route.route(_row(가맹점명="카카오T", 거래시각=""), stayed) is None
    assert not taxi_route.is_taxi(_row(가맹점명="카카오모빌리티", 경비유형=PARKING))


def test_택시는_사실을_함께_보낸다():
    rows = _taxi_month()
    plan = ai_plan.Plan(default="A")
    body = json.loads(ai_fill.build_request(rows, [1, 2, 3], TYPES, [{"name": "A", "site": "평택 공장", "note": ""}], plan)[0])
    first, second, _ = body["채울_거래"]
    assert first["택시"]["고를_수_있는_장소"] == ["집", "호텔", "평택 공장"]
    assert first["택시"]["규칙대로라면"] == "집 → 평택 공장" and first["택시"]["그날_택시"] == "2번 중 1번째"
    assert second["택시"]["오늘밤_호텔에서_잠"] is True and second["택시"]["그날_택시"] == "2번 중 2번째"
    assert "택시" not in json.loads(ai_fill.build_request([_row()], [0], TYPES, [], plan)[0])["채울_거래"][0]


def test_택시_코멘트는_프로그램이_쓴다():
    rows = [_row(가맹점명="카카오모빌리티", 경비유형=TRANSIT)]
    plan, names = ai_plan.Plan(default="A"), ["A"]
    proj = [{"name": "A", "site": "평택 공장", "note": ""}]
    result = _result(comment="AI가 쓴 글", route_from="호텔", route_to="평택 공장")
    values, _ = ai_fill.check(rows, result, TYPES, CODES, plan, names, proj)
    assert values == {0: {"코멘트": "택시 (호텔 → 평택 공장)"}}
    # 허용된 장소가 아니면 코멘트를 넣지 않는다
    values, dropped = ai_fill.check(rows, _result(route_from="사무실", route_to="평택 공장"), TYPES, CODES, plan, names, proj)
    assert values == {} and "사무실" in dropped[0]
    # 출장지를 안 적었으면 '출장지'
    values, _ = ai_fill.check(rows, _result(route_from="출장지", route_to="집"), TYPES, CODES)
    assert values == {0: {"코멘트": "택시 (출장지 → 집)"}}


def test_숙박_날짜가_빈_줄을_센다():
    rows = [_row(경비유형="숙박비"), _row(경비유형="숙박비", 입실날짜="2026-11-03", 퇴실날짜="2026-11-04")]
    assert taxi_route.lodging_without_dates(rows) == 1
