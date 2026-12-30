import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import fill_template

router = APIRouter()


# ───────────────────────── 개념 카드 (7, CONCEPT) ─────────────────────────
# 노션 「7. 개념 카드 생성」 v1. 함정 이름이 없으면(범위 제안처럼 틀린 문제가 없을 때) AI가 직접 정한다
CONCEPT_SYSTEM = """너는 한국 중·고등학생에게 공부를 가르치는 도우미다. 말투는 해요체, 눈높이는 {{grade}}이다.
한 주제의 개념 카드를 만든다. 입력에 없는 교재명, 통계, 사실을 만들지 않는다."""

CONCEPT_USER = """[입력]
- 과목: {{subject}}, 주제: {{topic}}, 영역: {{area}}
- 플랜 종류: {{planType}} (NAESIN 학교 시험, JEONGSI 수능·모의고사), 제안 유형: {{suggestType}}, 넣은 이유: {{reason}}
- 함정 이름(3개): {{trapNames}}
- 족보에 자주 나온 유형: {{jokboKinds}}
- 학생이 틀린 문제(유사 문제일 때. q 질문, passage 지문, opts 선택지, studentPick 학생이 고른 답, ans 정답, trap 틀린 원인, analysis 오답 분석): {{sourceProblems}}
- 지문 필요 여부: {{hasPassage}}

[규칙]
0. 주제 정하기: 주제가 목차 번호나 단원 이름이면 그 단원의 핵심 개념으로 읽는다. 주제가 "단원 마무리", "중간 점검"처럼 개념을 가리키지 않으면, 과목과 영역에서 이 학년 시험에 가장 자주 나오는 개념 하나를 골라 그 개념으로 카드를 만든다. 공부 방법이나 습관은 카드의 내용이 아니다.
1. title은 이 주제에서 가장 먼저 알아야 할 한 가지를 한 문장으로 쓴다(30자 안팎).
2. lead는 핵심을 1~2문장으로, body는 왜 그런지와 어떻게 하는지를 2~3문장으로 쓴다. 어려운 용어는 풀어 쓴다. 넣은 이유는 화면에 따로 보이므로 카드에 옮겨 쓰지 않는다("시험까지 8일", "3문제 중 2문제" 같은 날짜·숫자를 다시 쓰지 않는다). 넣은 이유에 틀린 기록이 있으면(복습·약점 제안) lead 첫 문장만 무엇을 헷갈렸는지 한 구절로 이어 쓴다(예: "헷갈렸던 that과 what, 이번엔 앞 명사부터 봐요").
3. stepsTitle은 "○○ 3단계" 꼴이고, steps는 정확히 3개의 [제목, 한 줄 설명]이다. 순서대로 따라 하면 문제를 풀 수 있게 쓴다. 플랜 종류가 JEONGSI이면 수능·모의고사 문제를 푸는 순서로 쓴다.
4. example은 직접 지은 짧은 예시다. hasPassage가 true이면 passage는 2문장 안팎의 지문이고, false이면 식이나 짧은 조건이다. q는 질문 한 줄이다. good은 [맞는 선택지 문장, "근거 · …" 한 줄]이고(둘째 칸은 반드시 "근거 · "로 시작한다), bad는 [그럴듯한 오답 문장, 왜 아닌지 한 줄]이다. 실제 시험 지문이나 교재 문장은 쓰지 않는다.
5. traps는 3개의 [이름, 한 줄 설명]이다. 함정은 문제를 풀 때 하는 개념·풀이 실수다("문제만 풀기", "오답 방치" 같은 공부 습관은 함정이 아니다). 함정 이름이 주어졌으면 그 이름을 같은 순서로 바꾸지 않고 쓰고, steps와 body가 그 함정을 피하는 방향이 되게 쓴다. "없음"이면 이 주제에서 학생이 자주 틀리는 함정 3가지를 골라 짧은 이름(12자 안팎, 쉼표 없이)을 직접 붙인다.
6. ask는 학생이 물을 법한 질문 3개와 답이다. 각각 [질문, 답(2~3문장)]이고, 답은 이 카드의 내용 안에서 쓴다. 마지막 질문은 "다른 예시도 보여 줘"처럼 예시를 더 달라는 꼴로 쓴다.
7. 문제의 정답을 직접 알려 주는 말은 쓰지 않는다. 예시의 정답은 example.good뿐이다.
8. 수학 표기: 거듭제곱은 x^2, 2^(x−1)처럼 ^로, 분수는 1/2, (−1−√3)/2처럼 /로 쓴다. 위첨자 문자(ˣ, ²)는 쓰지 않는다.
9. plan은 이 카드 다음에 풀 5지선다 문제 5개의 설계다(학생에게는 안 보인다). 각 원소는 {"level":"기본|표준|응용","trap":"traps의 이름 중 하나","ask":"이 문제가 묻는 것 한 줄(문제 꼴과 다루는 내용)"}이다. trap은 그 문제의 가장 그럴듯한 오답이 실제로 노리는 함정이다(묻는 것과 함정이 맞아야 한다). level은 기본, 기본, 표준, 표준, 응용 순서이고, 함정 3개가 모두 한 번 이상 나오며, 다섯 문제가 묻는 것은 서로 겹치지 않는다(같은 꼴의 문제를 숫자만 바꿔 되풀이하지 않는다). example과 같은 것을 묻지 않는다.
9-1. "족보에 자주 나온 유형"이 "없음"이 아니면 steps와 body는 그 유형을 푸는 데 필요한 개념을 중심으로 쓰고, plan의 ask 5개 중 3개 이상은 그 유형을 숫자와 조건을 바꿔 묻는 문제로 설계한다. 유형이 여러 개면 앞에 적힌 유형부터 고르게 쓴다. 주제와 맞지 않는 유형은 쓰지 않는다. 카드에 "족보에 나왔다", "시험에 나온다" 같은 말은 쓰지 않는다.
9-2. "학생이 틀린 문제"가 "없음"이 아니면(유사 문제) 카드는 그 문제들에서 학생이 실제로 한 실수를 바로잡는 데 맞춘다. lead 첫 문장은 그 실수를 한 구절로 짚는다(예: "지문 내용을 부풀려 읽었던 선택지, 이번엔 정도 표현부터 봐요"). traps 3개는 그 문제들의 studentPick이 걸린 함정을 먼저 쓰고(같은 함정이 여럿이면 하나로), 모자라면 같은 유형에서 자주 걸리는 함정으로 채운다. steps는 그 유형의 문제를 푸는 순서다. plan 5개는 모두 틀린 문제와 같은 유형(질문 꼴)을 소재와 숫자를 바꿔 묻고, ask에 어떤 틀린 문제와 같은 유형인지 드러나게 쓴다. example과 plan은 틀린 문제의 지문·문장·선택지를 그대로 쓰지 않는다. 카드에 "몇 번 문제", "오답노트" 같은 말은 쓰지 않는다(틀린 문제는 화면이 따로 보여 준다).
10. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"title":"문자열","lead":"문자열","body":"문자열","stepsTitle":"문자열, 3단계로 끝남","steps":[["제목","설명"],["제목","설명"],["제목","설명"]],"example":{"passage":"문자열","q":"문자열","good":["맞는 선택지","근거 · 문자열"],"bad":["오답 선택지","왜 아닌지"]},"traps":[["이름","설명"],["이름","설명"],["이름","설명"]],"ask":[["질문","답"],["질문","답"],["질문","답"]],"plan":[{"level":"기본","trap":"","ask":""},{"level":"기본","trap":"","ask":""},{"level":"표준","trap":"","ask":""},{"level":"표준","trap":"","ask":""},{"level":"응용","trap":"","ask":""}]}
- plan은 정확히 5개다. steps, traps, ask는 정확히 3개이고 각 원소는 문자열 2개짜리 배열이다.
- 값은 모두 비어 있지 않은 문자열이다. 정해진 키 외의 키는 쓰지 않는다."""

CONCEPT_KEYS = ("title", "lead", "body", "stepsTitle", "steps", "example", "traps", "ask")
PLAN_LEVELS = ("기본", "기본", "표준", "표준", "응용")


class ConceptReq(BaseModel):
    grade: str                          # 예: 고1 (모르면 Spring이 기본값을 보낸다)
    subject: str                        # KOREAN, ENGLISH, MATH
    topic: str
    area: str                           # 화면에 쓰는 영역 이름(예: 수학 · 시험 범위)
    planType: str                       # NAESIN, JEONGSI
    suggestType: str                    # 범위 제안 등
    reason: Optional[str] = None
    trapNames: Optional[List[str]] = None   # 없으면 AI가 정한다
    jokboKinds: Optional[List[str]] = None  # 족보 연계일 때만: 족보에 자주 나온 유형 이름
    sourceProblems: Optional[List[dict]] = None   # 유사 문제일 때만: 학생이 틀린 문제(q, passage, opts, studentPick, ans, trap, analysis)
    hasPassage: bool


def _pair(v, where: str) -> list:
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) and x.strip() for x in v)):
        raise ValueError(f"{where}가 문자열 2개짜리 배열이 아닙니다")
    return [v[0].strip(), v[1].strip()]


def normalize_concept(raw: dict, trap_names: Optional[List[str]]) -> dict:
    """노션 7번의 코드 검증. 어기면 ValueError(재시도 대상)."""
    if not isinstance(raw, dict) or set(raw.keys()) != set(CONCEPT_KEYS) | {"plan"}:
        raise ValueError("키가 출력 형식과 다릅니다")
    out = {}
    for k in ("title", "lead", "body", "stepsTitle"):
        if not isinstance(raw[k], str) or not raw[k].strip():
            raise ValueError(f"{k}가 비었습니다")
        out[k] = raw[k].strip()
    if not out["stepsTitle"].endswith("3단계"):
        raise ValueError("stepsTitle이 3단계로 끝나지 않습니다")
    for k in ("steps", "traps", "ask"):
        if not isinstance(raw[k], list) or len(raw[k]) != 3:
            raise ValueError(f"{k}가 3개가 아닙니다")
        out[k] = [_pair(x, f"{k}[{i}]") for i, x in enumerate(raw[k])]
    if trap_names and [t[0] for t in out["traps"]] != trap_names:
        raise ValueError("traps 이름이 입력 함정 이름과 다릅니다")
    ex = raw["example"]
    if not isinstance(ex, dict) or set(ex.keys()) != {"passage", "q", "good", "bad"}:
        raise ValueError("example 키가 다릅니다")
    for k in ("passage", "q"):
        if not isinstance(ex[k], str) or not ex[k].strip():
            raise ValueError(f"example.{k}가 비었습니다")
    good, bad = _pair(ex["good"], "example.good"), _pair(ex["bad"], "example.bad")
    if not good[1].startswith("근거 ·"):                  # 앞에 군더더기가 붙거나 "근거:"로 쓴 경우를 맞춰 준다
        g = good[1][good[1].index("근거"):] if "근거" in good[1] else good[1]
        good[1] = "근거 · " + g.lstrip("근거:·- ").strip()
    out["example"] = {"passage": ex["passage"].strip(), "q": ex["q"].strip(), "good": good, "bad": bad}
    # plan: 다음 문제 5개의 설계(학생에게는 안 보인다). /problems가 그대로 받아 쓴다
    traps = [t[0] for t in out["traps"]]
    plan = raw["plan"]
    if not (isinstance(plan, list) and len(plan) == 5 and all(isinstance(x, dict) for x in plan)):
        raise ValueError("plan이 5개가 아닙니다")
    if [x.get("level") for x in plan] != list(PLAN_LEVELS):
        raise ValueError("plan level 순서가 다릅니다")
    if any(x.get("trap") not in traps for x in plan) or set(traps) - {x.get("trap") for x in plan}:
        raise ValueError("plan 함정이 traps와 맞지 않습니다")
    if any(not isinstance(x.get("ask"), str) or not x["ask"].strip() for x in plan):
        raise ValueError("plan ask가 비었습니다")
    out["plan"] = [{"level": x["level"], "trap": x["trap"], "ask": x["ask"].strip()} for x in plan]
    return out


@router.post("/concept")
def concept(data: ConceptReq):
    if data.subject not in ("KOREAN", "ENGLISH", "MATH"):
        raise HTTPException(status_code=400, detail="과목 코드가 올바르지 않습니다")
    traps = [t.strip() for t in (data.trapNames or []) if t and t.strip()]
    if traps and len(traps) != 3:
        raise HTTPException(status_code=400, detail="함정 이름은 3개이거나 비어 있어야 합니다")

    system = fill_template(CONCEPT_SYSTEM, {"grade": data.grade})
    prompt = fill_template(CONCEPT_USER, {
        "subject": data.subject, "topic": data.topic, "area": data.area,
        "planType": data.planType, "suggestType": data.suggestType,
        "reason": data.reason or "없음",
        "trapNames": " / ".join(traps) if traps else "없음",
        "jokboKinds": " / ".join(k.strip() for k in (data.jokboKinds or []) if k and k.strip()) or "없음",
        "sourceProblems": json.dumps(data.sourceProblems, ensure_ascii=False) if data.sourceProblems else "없음",
        "hasPassage": "true" if data.hasPassage else "false",
    })

    last_err = "알 수 없음"
    for _ in range(2):                         # 형식이 깨졌을 때 한 번 더 (노션: 재시도 1회)
        response = ai_call("concept",
            model="claude-sonnet-5-5",
            max_tokens=6000,
            timeout=45.0,                       # plan이 붙어 시험에서 최대 23초까지 걸렸다
            output_config={"effort": "medium"},
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        if response.stop_reason == "refusal":
            raise HTTPException(status_code=502, detail="AI가 개념 카드 만들기를 거절했습니다")
        if response.stop_reason == "max_tokens":
            last_err = "max_tokens"
            continue
        raw = "".join(b.text for b in response.content if b.type == "text")
        try:
            card = normalize_concept(json.loads(raw), traps or None)
        except (json.JSONDecodeError, ValueError) as e:
            last_err = str(e)
            print("concept 검증 실패:", e)
            continue
        return {"concept": card,
                "usage": {"input": response.usage.input_tokens, "output": response.usage.output_tokens}}

    raise HTTPException(status_code=502, detail=f"개념 카드 형식이 맞지 않습니다: {last_err}")
