import json
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import DATE_RE, _str_or_none

router = APIRouter()


# ───────────────────────── 정리본 받기 (INTERPRET) ─────────────────────────
INTERP_SYSTEM = """너는 학생이 입력한 과목별 교재 줄과 '바라는 점' 글을 공부 항목 목록으로 정리하는 도우미다.
입력에 적힌 것만 옮기고 정리한다. 교재, 범위, 날짜, 시간을 만들지 않고, 계획을 짜거나 조언하지 않는다."""

INTERP_USER = """[입력]
- 플랜 종류: {{planType}}
- 오늘: {{today}}, 플랜 기간: {{planStart}} ~ {{planEnd}}
- 과목별 입력(JSON): {{input}}
  (subject: KOREAN 국어, ENGLISH 영어, MATH 수학 / rows: 학생이 적은 교재 줄 / wish: 학생이 적은 바라는 점 / examDate: 그 과목 시험일)

[규칙]
1. rows의 줄은 하나도 빼거나 합치지 않고 항목 하나로 옮긴다. title과 range가 모두 비어 있는 줄만 건너뛴다.
2. 항목이 속한 과목은 입력 그대로 둔다. 다른 과목으로 옮기지 않는다.
3. itemType은 인강이면 LECTURE, 문제집이면 BOOK, 교과서·개념서와 프린트는 range가 있으면 RANGE, 없으면 BOOK이다. 숙제, 학원, 모의고사 세트처럼 교재가 아닌 할 일은 rows에 있든 wish에서 새로 나왔든 ETC이다.
4. name은 입력 title이다. 오탈자와 띄어쓰기만 고친다. title이 비어 있으면 range나 wish에 적힌 표현을 쓰고, 그런 것도 없으면 "이름 없는 항목"이라고 쓴다.
5. scopeText는 입력 range 그대로이고 없으면 null이다. progressText는 입력 progress나 글에 적힌 "2단원까지 함", "12강까지 들음"처럼 끝낸 곳이고 없으면 null이다. 계산하거나 보태지 않는다.
6. wish에서는 항목에 붙는 사실만 뽑는다. 끝낼 날(targetEndDate), 인강 요일(lectureDays)과 한 회 시간(lectureMinutes), 진행 상황, 새로 나온 교재나 숙제이다. 이미 rows에 있는 교재에 관한 말이면 새 항목을 만들지 않고 그 항목에 넣는다. 시리즈 이름이 같아도 권·과목이 다르면(예: "뉴런 수1"과 "뉴런 수2", "수특 문학"과 "수특 독서") 다른 교재이므로, 한 권에 대한 말(예: "뉴런 수1 다 들었고")을 다른 권의 progressText나 targetEndDate에 넣지 않는다. 그런 말이 rows에 없는 권에 관한 것이면 laterNotes에 적는다. 어느 항목인지 분명하지 않으면 새 항목으로 만들지 말고 note에 적는다.
7. targetEndDate는 "YYYY-MM-DD"이다. 글에 월·일이 있거나 "시험 전날까지"처럼 시험일 기준이 분명할 때만 쓴다. "1월 말까지"처럼 달의 끝을 말하면 그 달의 마지막 날로 쓴다. "1월 중순", "방학 동안", "6월 모평 전까지"처럼 날짜가 하나로 정해지지 않으면 null로 두고 note에 그 표현을 적는다. 연도는 플랜 기간에 맞춘다. 날짜를 짐작하지 않는다.
8. lectureDays는 "월","화","수","목","금","토","일" 중 글에 적힌 요일의 배열이고, lectureMinutes는 한 회 분 수(정수)이다. LECTURE 항목에만 쓰고, 글에 없으면 빈 배열과 null이다.
9. timeText는 입력 rows에 timesPerWeek나 minutesPerTime이 있을 때 "주 3회 1시간", "매일 30분"처럼 그 숫자를 말로 옮긴 것이고, 없으면 null이다. 두 수를 곱하지 않는다.
10. 시간 비율, 하루 몇 시간, 요일·시간 배치, 쉬는 날, 과목 간 비중처럼 계획을 정하는 말은 항목으로 만들지 않고 그 과목의 laterNotes에 글 그대로 적는다. 알아볼 수 없는 말도 laterNotes에 적는다.
11. note는 해석이 모호한 곳을 한 문장으로 알리는 말이다(예: "어느 교재에 대한 말인지 분명하지 않아요"). 모호한 것이 없으면 null이다. 조언은 쓰지 않는다.
12. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"subjects":[{"subject":"KOREAN, ENGLISH, MATH 중 하나","items":[{"itemType":"LECTURE, RANGE, BOOK, ETC 중 하나","name":"문자열","scopeText":"문자열 또는 null","progressText":"문자열 또는 null","targetEndDate":"YYYY-MM-DD 또는 null","lectureDays":["월"],"lectureMinutes":정수 또는 null,"timeText":"문자열 또는 null","note":"문자열 또는 null"}],"laterNotes":["문자열"]}]}
- 입력에 있는 과목은 항목이 없어도 빼지 말고 items를 빈 배열 []로 쓴다.
- 값이 없는 칸은 키를 빼지 말고 null이나 빈 배열로 쓴다. 정해진 키 외의 키는 쓰지 않는다."""


class InterpRow(BaseModel):
    bookKind: Optional[str] = None
    title: Optional[str] = None
    range: Optional[str] = None
    progress: Optional[str] = None
    timesPerWeek: Optional[int] = None
    minutesPerTime: Optional[int] = None


class InterpSubject(BaseModel):
    subject: str
    examDate: Optional[str] = None
    rows: List[InterpRow] = []
    wish: Optional[str] = None


class InterpReq(BaseModel):
    planType: str
    today: str
    planStart: str
    planEnd: str
    subjects: List[InterpSubject]


ITEM_TYPES = {"LECTURE", "RANGE", "BOOK", "ETC"}
WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]




def _book_kind(name: str, rows: List[InterpRow]) -> Optional[str]:
    """항목 이름과 같은 교재 줄의 종류. 할 일이 "풀기"인지 "읽기"인지 정하는 데 쓴다. 같은 이름에 종류가 여럿이거나 없으면 None"""
    def key(t):
        return re.sub(r"\s+", "", t or "").lower()
    kinds = {r.bookKind for r in rows if r.bookKind and key(r.title) and key(r.title) == key(name)}
    return kinds.pop() if len(kinds) == 1 else None


def normalize_interpret(raw: dict, allowed: List[str], rows: Optional[dict] = None) -> dict:
    """AI 응답을 검사하고 모양을 맞춘다. 이상한 값은 버리거나 null로 바꾼다(에러로 막지 않는다).
    rows는 과목 코드별 교재 줄이고, 항목에 교재 종류(bookKind)를 붙이는 데 쓴다."""
    out = []
    got = {s.get("subject"): s for s in raw.get("subjects", []) if isinstance(s, dict)}
    for code in allowed:                      # 입력 과목 순서대로, 빠진 과목은 빈 목록으로
        s = got.get(code) or {}
        items = []
        for it in s.get("items", []) or []:
            if not isinstance(it, dict):
                continue
            name = _str_or_none(it.get("name"))
            if not name:
                continue
            itype = it.get("itemType")
            days = [d for d in (it.get("lectureDays") or []) if d in WEEKDAYS]
            minutes = it.get("lectureMinutes")
            end = _str_or_none(it.get("targetEndDate"))
            items.append({
                "itemKey": f"{code}-{len(items) + 1}",
                "itemType": itype if itype in ITEM_TYPES else "ETC",
                "name": name,
                "bookKind": _book_kind(name, (rows or {}).get(code, [])),
                "scopeText": _str_or_none(it.get("scopeText")),
                "progressText": _str_or_none(it.get("progressText")),
                "targetEndDate": end if end and DATE_RE.match(end) else None,
                "lectureDays": days if itype == "LECTURE" else [],
                "lectureMinutes": minutes if itype == "LECTURE" and isinstance(minutes, int) and minutes > 0 else None,
                "timeText": _str_or_none(it.get("timeText")),
                "note": _str_or_none(it.get("note")),
            })
        later = [t for t in (_str_or_none(x) for x in (s.get("laterNotes") or [])) if t]
        out.append({"subject": code, "items": items, "laterNotes": later})
    return {"subjects": out}


def _has_content(s: InterpSubject) -> bool:
    return bool((s.wish or "").strip()) or any(
        (r.title or "").strip() or (r.range or "").strip() for r in s.rows)


@router.post("/interpret")
def interpret(data: InterpReq):
    # 비어 있는 과목은 AI에 보내지 않는다 (결과에는 빈 목록으로 돌려준다)
    sending = [s for s in data.subjects if _has_content(s)]
    allowed = [s.subject for s in data.subjects]
    if not sending:
        return normalize_interpret({}, allowed)

    payload = json.dumps([s.model_dump() for s in sending], ensure_ascii=False)
    prompt = (
        INTERP_USER
        .replace("{{planType}}", data.planType)
        .replace("{{today}}", data.today)
        .replace("{{planStart}}", data.planStart)
        .replace("{{planEnd}}", data.planEnd)
        .replace("{{input}}", payload)  # 학생 글이 든 값은 맨 마지막에 바꾼다
    )

    last_error = "AI 응답이 JSON이 아닙니다"
    for _ in range(2):                         # 형식이 깨졌을 때만 한 번 더
        try:
            response = ai_call("interpret",
                model="claude-haiku-5-5",
                max_tokens=8000,             # 생각하는 토큰 포함
                system=INTERP_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = "".join(b.text for b in response.content if b.type == "text")
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))
        if response.stop_reason == "max_tokens":
            last_error = "정리 결과가 너무 길어 중간에 잘렸습니다"
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return normalize_interpret(parsed, allowed, {s.subject: s.rows for s in data.subjects})
    raise HTTPException(status_code=502, detail=last_error)
