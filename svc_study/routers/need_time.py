import json
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import _is_int, fill_template
from .plan import PLAN_TYPES
from .ratio import RatioItem

router = APIRouter()


# ───────────────────────── 범위에 필요한 시간 어림 (NEED TIME) ─────────────────────────
# 2단계 [다음]에서 부른다. 3단계에서 학생이 고른 시간과 비교해 모자라면 안내만 한다(막지 않음)
NEED_SYSTEM = """너는 한국 고등학생의 공부 자료마다 시험 전까지 남은 분량을 세는 도우미다.
자료마다 분량과 단위만 쓴다. 시간, 비율, 날짜, 할 일은 정하지 않는다."""

NEED_USER = """[입력]
- 플랜 종류: {{planType}} (NAESIN 내신 시험 대비, JEONGSI 모의고사·수능 대비)
- 과목과 자료(JSON): {{subjects}}
  · subject: 과목 코드
  · items: no 자료 번호, itemType 자료 종류, name 이름, scopeText 할 범위, progressText 진행 상황. 값이 null이거나 비어 있을 수 있다

[규칙]
1. 자료마다 시험 전까지 남은 분량(amount)과 단위(unit)를 쓴다. unit은 아래 중 하나다.
   - 단원: 단원, 과, Lesson, Unit, Chapter로 적힌 범위
   - 개념쪽: 쪽수로 적힌 교과서, 개념서, 읽기 자료
   - 문제쪽: 쪽수로 적힌 문제집, 기출 문제집
   - 강: 인강
   - 회: 모의고사, 실전 문제의 회차
   - Day: 단어장의 Day
   - 장: 프린트, 학습지의 장 수
2. 범위에 숫자가 있으면 그 숫자로 센다. 예: 3~5단원 → 단원 3, p.60~110 → 51쪽, 1~30강 → 강 30, Day 1~10 → Day 10, Lesson 3~4 → 단원 2.
3. progressText에 이미 한 부분이 있으면 남은 분량만 센다. 다 끝났다는 뜻이면 amount는 0이다.
4. 범위에 숫자가 없으면(예: 전체, 학교 프린트, 본문) 자료 이름과 플랜 종류를 보고 보통 분량을 어림해 가장 알맞은 단위로 쓴다.
5. amount는 0 이상의 정수다. 시간(분)은 계산하지 않는다.
6. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"subjects":[{"subject":"입력과 같은 과목 코드","items":[{"no":입력의 no,"unit":"위 단위 중 하나","amount":정수}]}]}
- subjects는 입력 과목마다 정확히 1개, items는 그 과목의 입력 자료마다 정확히 1개이고 입력과 같은 순서다.
- 정해진 키 외의 키는 쓰지 않는다."""

# 단위 하나에 드는 시간(분). 숫자를 바꾸면 안내 시간이 바로 바뀐다
NEED_MINUTES = {
    "단원": 120,     # 교과서·개념서 한 단원 읽고 정리
    "개념쪽": 6,     # 개념 읽기 한 쪽
    "문제쪽": 15,    # 문제 풀고 채점·오답 한 쪽
    "강": 50,        # 인강 한 강
    "회": 100,       # 모의고사·실전 한 회 풀고 채점
    "Day": 30,       # 단어장 하루치
    "장": 20,        # 프린트·학습지 한 장
}
NEED_REVIEW = 1.1        # 시험 직전 복습·점검 몫으로 10% 더함
NEED_AMOUNT_MAX = 3000


class NeedSubject(BaseModel):
    subject: str
    daysLeft: Optional[int] = None
    items: List[RatioItem] = []


class NeedReq(BaseModel):
    planType: str = "NAESIN"
    subjects: List[NeedSubject]


def _has_amount(s: NeedSubject) -> bool:
    """모든 자료의 범위·진도에 숫자가 있으면 True. 하나라도 없으면 분량을 AI가 어림한 것이라 '대략'으로 안내한다"""
    return all(re.search(r"\d", f"{it.scopeText or ''}{it.progressText or ''}") for it in s.items)


def normalize_need(raw: dict, asked: List[NeedSubject]) -> dict:
    """AI가 센 분량에 NEED_MINUTES를 곱해 과목별 시간을 만든다. 규칙을 어기면 ValueError(재시도 대상)"""
    subs = raw.get("subjects") or []
    got = {r.get("subject"): r for r in subs if isinstance(r, dict)}
    codes = [s.subject for s in asked]
    if len(subs) != len(codes) or set(got) != set(codes):
        raise ValueError("과목이 입력과 다릅니다")
    out = {}
    for s in asked:
        items = got[s.subject].get("items") or []
        if len(items) != len(s.items):
            raise ValueError(f"{s.subject} 자료 개수가 입력과 다릅니다")
        minutes = 0
        for it in items:
            unit, amount = it.get("unit"), it.get("amount")
            if unit not in NEED_MINUTES:
                raise ValueError(f"{s.subject} 단위가 이상합니다: {unit}")
            if not _is_int(amount) or not 0 <= amount <= NEED_AMOUNT_MAX:
                raise ValueError(f"{s.subject} 분량이 0~{NEED_AMOUNT_MAX} 정수가 아닙니다")
            minutes += NEED_MINUTES[unit] * amount
        hours = max(1, round(minutes * NEED_REVIEW / 60))
        out[s.subject] = {"subject": s.subject, "hours": hours, "rough": not _has_amount(s),
                          "items": [{"name": src.name, "unit": it["unit"], "amount": it["amount"]}
                                    for src, it in zip(s.items, items)]}
    return out


@router.post("/needTime")
def need_time(data: NeedReq):
    if data.planType not in PLAN_TYPES:
        raise HTTPException(status_code=400, detail="planType은 NAESIN 또는 JEONGSI입니다")
    codes = [s.subject for s in data.subjects]
    if not 1 <= len(codes) <= 3 or len(set(codes)) != len(codes):
        raise HTTPException(status_code=400, detail="과목은 서로 다른 1~3개여야 합니다")

    asked = [s for s in data.subjects if s.items]      # 자료가 없는 과목은 어림하지 않는다(hours null)
    result = {}
    if asked:
        prompt = fill_template(NEED_USER, {
            "planType": data.planType,
            "subjects": json.dumps([{"subject": s.subject, "items": [{"no": i + 1, **it.model_dump()} for i, it in enumerate(s.items)]}
                                     for s in asked], ensure_ascii=False),
        })
        last_error = "AI 응답이 올바르지 않습니다"
        for _ in range(2):                     # 형식이 깨졌을 때만 한 번 더
            try:
                response = ai_call("needTime",
                    model="claude-haiku-5-5",
                    max_tokens=4000,
                    timeout=20.0,
                    output_config={"effort": "medium"},
                    system=NEED_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                )
                raw = "".join(b.text for b in response.content if b.type == "text")
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))
            if response.stop_reason == "max_tokens":
                last_error = "결과가 너무 길어 중간에 잘렸습니다"
                continue
            try:
                result = normalize_need(json.loads(raw[raw.index("{"):raw.rindex("}") + 1]), asked)
                break
            except (ValueError, json.JSONDecodeError) as e:
                last_error = str(e)
        else:
            raise HTTPException(status_code=502, detail=last_error)
    return {"subjects": [result.get(c, {"subject": c, "hours": None, "rough": True}) for c in codes]}
