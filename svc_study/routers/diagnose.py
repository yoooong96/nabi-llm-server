import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import _str_or_none, fill_template

router = APIRouter()


# ───────────────────────── 예제 결과 한 줄 진단 (10, DIAGNOSE) ─────────────────────────
# 예제 5문제를 제출하면 결과 화면의 "AI 한 줄 진단"을 만든다. 고른 선택지로 확인된 실수만 보고 무엇을 조심할지 알려 준다.
# 정답은 넘기지 않는다(학생이 다시 풀 수 있게)
DIAGNOSE_SYSTEM = """너는 한국 중·고등학생의 예제 풀이 결과를 보고 짧게 진단하는 도우미다. 말투는 해요체, 눈높이는 {{grade}}이다."""

DIAGNOSE_USER = """[입력]
- 과목·영역: {{area}}
- 주제: {{topic}}
- 맞힌 수: {{correct}} / {{total}}
- 문제별 결과: {{items}}
  (result: CORRECT 맞음, WRONG 틀림, UNKNOWN 모르겠어요, UNANSWERED 안 풂. 맞히지 못한 문제에는 문제(q)와 학생이 고른 선택지(picked)가 있다.
   mistake는 학생이 고른 선택지가 나오는 실수로, 확인된 것이다. mistake가 null이면 어떤 실수인지 알 수 없다)

[규칙]
1. 두 문장, 120자 이내로 쓴다. 첫 문장은 결과를 묶어서 말하고, 둘째 문장은 다음에 할 구체적인 확인 방법을 말한다.
2. 실수는 mistake에 있는 것만 말한다. mistake가 null인 문제, 모르겠어요, 안 푼 문제에서 실수를 짐작하지 않는다. 그런 문제는 "개념을 다시 확인해 보세요"처럼 개념 카드로 돌아가게 안내한다.
3. 정답, 정답 선택지의 내용, 정답 값을 말하지 않는다. 학생이 다시 풀어 볼 수 있어야 한다. 문제를 푸는 방법도 이 문제의 답이 드러날 만큼 구체적으로 쓰지 않는다.
4. 다 맞혔으면 잘한 점을 한 문장, 다음 단계로 할 일을 한 문장으로 쓴다.
5. 문제 번호, 선택지 번호, 퍼센트는 쓰지 않는다. 입력에 없는 사실, 교재명, 점수 예측을 만들지 않는다. 학생을 나무라지 않는다.
6. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다.

[출력 형식]
{"diagnosis":"문자열, 120자 이내"}"""

DIAGNOSE_RESULTS = {"CORRECT", "WRONG", "UNKNOWN", "UNANSWERED"}


class DiagnoseItem(BaseModel):
    no: int
    level: Optional[str] = None
    result: str
    q: Optional[str] = None
    picked: Optional[str] = None
    mistake: Optional[str] = None       # 고른 선택지가 나오는 실수(확인된 것만). 모르면 null


class DiagnoseReq(BaseModel):
    grade: str
    area: str
    topic: str
    items: List[DiagnoseItem]


def fallback_diagnosis(items: List[DiagnoseItem]) -> str:
    if all(it.result == "CORRECT" for it in items):
        return "예제를 모두 맞혔어요. 다음 학습으로 넘어가도 좋아요."
    mistakes = []
    for it in items:
        if it.result != "CORRECT" and it.mistake and it.mistake not in mistakes:
            mistakes.append(it.mistake)
    if not mistakes:
        return "맞히지 못한 문제가 있어요. 개념 카드를 다시 보고 틀린 문제를 다시 풀어 보세요."
    return "고른 답에서 " + ", ".join(mistakes[:2]) + " 실수가 보여요. 개념 카드에서 이 부분을 다시 확인해 보세요."


@router.post("/diagnose")
def diagnose(data: DiagnoseReq):
    if not data.items or any(it.result not in DIAGNOSE_RESULTS for it in data.items):
        raise HTTPException(status_code=400, detail="문제별 결과가 올바르지 않습니다")
    correct = sum(1 for it in data.items if it.result == "CORRECT")
    items = []
    for it in data.items:
        one = {"no": it.no, "level": it.level, "result": it.result}
        if it.result != "CORRECT":
            one.update({"q": (it.q or "")[:200], "picked": it.picked, "mistake": it.mistake})
        items.append(one)
    system = fill_template(DIAGNOSE_SYSTEM, {"grade": data.grade})
    prompt = fill_template(DIAGNOSE_USER, {
        "area": data.area, "topic": data.topic,
        "correct": str(correct), "total": str(len(data.items)),
        "items": json.dumps(items, ensure_ascii=False),
    })
    for _ in range(2):                         # 형식이 깨졌을 때 한 번 더
        try:
            response = ai_call("diagnose",
                model="claude-haiku-5-5",
                max_tokens=1500,
                timeout=15.0,
                output_config={"effort": "low"},
                system=system,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as e:
            print("diagnose 호출 실패:", e)
            break
        if response.stop_reason in ("max_tokens", "refusal"):
            continue
        raw = "".join(b.text for b in response.content if b.type == "text")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        text = _str_or_none(parsed.get("diagnosis")) if isinstance(parsed, dict) else None
        if not text or len(text) > 150:
            print("diagnose 검증 실패:", len(text or ""))
            continue
        return {"diagnosis": text, "fallback": False,
                "usage": {"in": response.usage.input_tokens, "out": response.usage.output_tokens}}
    return {"diagnosis": fallback_diagnosis(data.items), "fallback": True}
