import json
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import CODE_RE, NUM_RE, _str_or_none, fill_template

router = APIRouter()


# ───────────────────────── 학습 제안 (6번, SUGGEST) ─────────────────────────
SUGGEST_SYSTEM = """너는 한국 중·고등학생의 학습 플래너에 넣을 학습 제안의 글을 쓰는 도우미다.
넣은 이유, 태그, 단계 설명만 쓴다. 제목, 시간, 날짜, 제안 개수, 단계 제목은 정하지 않는다."""

SUGGEST_USER = """[입력]
- 플랜 종류: {{planType}} (NAESIN 내신, JEONGSI 정시)
- 제안 유형: {{suggestType}}
- 제안 재료: {{seeds}}
- 단계(코드가 정함, 순서대로. 제목과 그 단계에서 앱이 해 주는 일): {{stepTitles}}

[규칙]
1. seeds의 원소마다 제안을 하나씩, 같은 순서로 쓴다. seedId는 그대로 돌려준다.
2. topic, facts, tagFacts, wrongCount에 없는 숫자, 순위, 교재, 단원을 만들지 않는다. topic은 교재 목차의 단원 이름이고, 그 이름의 글자를 바꾸지 않는다. 다만 이유와 단계 설명에 단원 이름을 쓸 때 앞의 목차 번호("1.", "Ⅱ.", "3단원")는 붙이지 않는다.
   - "1~3단원 가운데 3단원"처럼 범위 번호로 단원을 가리키지 말고 단원 이름으로 말한다.
3. 제목(title)은 쓰지 않는다. 코드가 유형별로 만든다(아래는 코드가 쓰는 꼴, 참고용). 기간을 나눈 표시 (2/3)은 쓰지 않는다.
   - 약점 제안, 범위 제안: "{topic} 개념 + 점검"
   - 유사 문제: "{topic} 오답 {wrongCount}문제 유사 문제"
   - 복습 제안: "{topic} 오답 복습"
   - 족보 연계: "{topic} 족보 변형 연습"
4. reason은 이 제안을 넣은 이유로, 1~2문장 100자 이내의 해요체다. facts에 있는 사실만 쓴다. 성적이 오른다는 약속이나 예측은 쓰지 않는다.
   - 첫 문장은 왜 이 단원을 따로 짚는지(시험 범위인데 따로 점검할 시간이 없다, 남은 날 등), 둘째 문장은 이 제안으로 무엇을 확인하는지 쓴다.
   - 교재 이름과 교재 범위는 facts에 있어도 이유의 중심으로 쓰지 않는다. "범위에 맞춰 준비해요"처럼 뜻이 흐린 말은 쓰지 않는다.
   - 족보 연계는 첫 문장에 우리 학교 족보에서 이 단원이 얼마나 나왔는지(facts의 시험 수나 문항 수)를 쓴다. 문항 수는 이 단원에서 나온 문항 수다("족보 전체 13문제"처럼 족보 전체의 수로 쓰지 않는다). 둘째 문장에는 facts의 유형 이름 하나를 들어 무엇을 연습하는지 쓴다. 두 문장을 합쳐 80자를 넘기지 않는다. 이번 시험에 나온다고 말하거나 예측하지 않는다("나왔어요"는 되고 "나와요", "나올 거예요"는 안 된다).
   - 제안마다 같은 문장 틀을 되풀이하지 않는다.
   - 유사 문제는 첫 문장에 오답노트에 이 단원 틀린 문제가 남아 있다는 것과 이번에 그중 몇 문제를 다시 보는지를 쓴다. 이번에 다시 보는 수는 wrongCount이고 제목에도 이 수가 나오니, 개수를 하나만 쓸 때는 wrongCount를 쓴다. 남은 오답 수가 wrongCount보다 많으면 "남은 오답 4개 중 3개"처럼 둘을 나눠 쓴다. 둘째 문장에 facts의 틀린 원인이나 오답 분석을 짧게 들어 같은 유형을 다시 풀며 무엇을 확인하는지 쓴다. 오답 분석을 길게 옮겨 쓰지 않는다. 두 문장을 합쳐 80자를 넘기지 않는다.
   - 약점 제안은 첫 문장에 문제풀이에서 이 단원을 몇 문제 중 몇 문제 틀렸는지(facts)를, 둘째 문장에 facts의 틀린 원인이 있으면 그것을 들어 무엇을 다시 확인하는지 쓴다. facts에 "더 풀어 보며 확인"이 있으면 아직 푼 문제가 적다는 것을 부드럽게 밝힌다. 틀린 원인을 지어내지 않는다. 두 문장을 합쳐 80자를 넘기지 않는다.
5. tags는 tagFacts에서 글자 그대로 2개를 고른다. tagFacts가 2개보다 적으면 있는 만큼만 쓴다.
6. steps는 "오늘 이렇게 해요" 단계 설명으로, 단계마다 하나씩 같은 순서로 쓴다. 각 40자 이내의 해요체다.
   - 학생은 이 제안을 앱의 학습 화면에서 한다. 개념 카드와 문제는 앱이 이 topic으로 만들어 준다. 교과서, 문제집, 노트 같은 바깥 자료를 쓰라고 하지 않는다.
   - 각 단계에서 앱이 해 주는 일에 맞춰, 이 topic에서 무엇을 보면 좋은지 구체적으로 쓴다. topic의 대표 개념 이름(예: 삼각함수의 정의, 등차수열의 일반항)은 써도 된다.
   - 단계 제목, 시간(분), 날짜는 쓰지 않는다. facts와 topic에 없는 숫자는 쓰지 않는다.
   - 족보 연계는 facts의 유형에 맞춰 각 30자 안팎으로 쓴다. 족보 시험지나 원래 문제를 보여 준다고 쓰지 않는다(앱은 새로 만든 변형 문제를 낸다).
7. 말투는 해요체이고 눈높이는 고1이다. 학생을 평가하거나 걱정을 부추기는 말은 쓰지 않는다.
8. clear는 topic의 글자만 보고 무엇을 배우는 단원인지 알 수 있으면 true, 아니면 false다. 학생의 교과서는 볼 수 없으니, 짐작해서 내용을 지어내야 하면 false다.
   - true: 개념, 문법, 공식, 갈래, 작품 이름처럼 배울 내용이 드러난다. 예) 1단원 다항식, 문장 성분, 4단원 소설의 시점, 관계대명사, 홍길동전
   - false: 번호나 순서뿐이거나, 지문의 주제·분위기만 있거나, 내용이 없는 묶음 이름이다. 예) 1강, Lesson 3 A Trip to Jeju, 2단원 함께 나누는 마음, 실전 연습
   - false여도 나머지 칸은 똑같이 쓴다. 이때 topic에 없는 문법이나 개념 이름을 지어내지 않는다.
9. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"suggestions":[{"seedId":"입력의 seedId 그대로","clear":true 또는 false,"reason":"문자열, 100자 이내","tags":["tagFacts에 있는 문구"],"steps":["단계 설명, 40자 이내"]}]}
- suggestions는 입력 seeds와 같은 개수, 같은 순서다. tags는 최대 2개다. steps는 단계 제목과 같은 개수다.
- 정해진 키 외의 키는 쓰지 않는다."""


class SuggestSeed(BaseModel):
    seedId: str
    subject: str
    topic: str
    facts: List[str]
    tagFacts: List[str] = []
    wrongCount: Optional[int] = None


class SuggestReq(BaseModel):
    planType: str
    suggestType: str
    seeds: List[SuggestSeed]


SUGGEST_TYPES = {"약점 제안", "유사 문제", "범위 제안", "복습 제안", "족보 연계"}

# 제안 종류별 "오늘 이렇게 해요" 단계: (제목, AI가 실패했을 때 쓰는 설명). 설명의 {topic}은 단원 이름으로 바뀐다
# STEP_ROLE: 프롬프트에 넘기는, 그 단계에서 앱이 해 주는 일
# 학습 진행 화면 흐름(개념 카드 → 점검 문제 → 결과·다시 풀기)에 맞춘다
SUGGEST_STEPS = {
    "범위 제안": [("개념 정리", "{topic} 개념 카드를 읽고 궁금한 건 물어봐요"),
                ("점검 문제", "점검 문제를 풀고 한꺼번에 제출해요"),
                ("틀린 문제 다시 풀기", "틀린 문제를 힌트를 보며 다시 풀어요")],
    "약점 제안": [("개념 읽기", "{topic}에서 헷갈린 개념을 다시 읽어요"),
                ("점검 문제", "점검 문제를 풀고 한꺼번에 제출해요"),
                ("틀린 문제 다시 풀기", "틀린 문제를 힌트를 보며 다시 풀어요")],
    "유사 문제": [("틀린 이유 보기", "{topic}에서 틀린 유형을 먼저 확인해요"),
                ("유사 문제 풀기", "비슷한 문제를 풀고 한꺼번에 제출해요"),
                ("다시 확인하기", "또 틀린 문제는 해설로 확인해요")],
    "복습 제안": [("정리 노트 훑기", "{topic} 정리 노트를 훑어봐요"),
                ("복습 문제", "복습 문제를 풀고 한꺼번에 제출해요"),
                ("해설 확인", "틀린 문제는 해설로 확인해요")],
    "족보 연계": [("족보 유형 개념 읽기", "족보에 자주 나온 유형의 개념을 먼저 읽어요"),
                ("변형 문제 풀기", "변형 문제를 풀고 한꺼번에 제출해요"),
                ("틀린 문제 다시 풀기", "틀린 문제를 힌트를 보며 다시 풀어요")],
}


STEP_ROLE = {
    "개념 정리": "앱이 만든 개념 카드를 읽고 AI에게 물어볼 수 있다",
    "개념 읽기": "앱이 만든 개념 카드를 읽는다",
    "점검 문제": "앱이 낸 객관식 점검 문제를 풀고 한꺼번에 제출한다",
    "틀린 문제 다시 풀기": "결과를 보고 틀린 문제만 힌트를 보며 다시 푼다",
    "틀린 이유 보기": "앱이 정리한 틀린 유형(함정)을 먼저 읽는다",
    "유사 문제 풀기": "틀린 유형과 비슷한 문제를 풀고 한꺼번에 제출한다",
    "다시 확인하기": "또 틀린 문제의 해설을 보고 오답노트에 담는다",
    "정리 노트 훑기": "앱이 정리한 이 단원 요약을 훑어본다",
    "복습 문제": "앱이 낸 복습 문제를 풀고 한꺼번에 제출한다",
    "해설 확인": "틀린 문제의 해설을 본다",
    "족보 유형 개념 읽기": "앱이 만든 개념 카드로, 족보에 자주 나온 유형을 푸는 데 필요한 개념을 읽는다",
    "변형 문제 풀기": "족보에 자주 나온 유형으로 앱이 새로 만든 변형 문제를 풀고 한꺼번에 제출한다",
}


def suggest_steps(suggest_type: str, topic: str, descs: Optional[List[str]] = None) -> List[dict]:
    frame = SUGGEST_STEPS[suggest_type]
    if descs is None:
        descs = [d.replace("{topic}", topic)[:40] for _, d in frame]
    return [{"title": t, "desc": d} for (t, _), d in zip(frame, descs)]


def fallback_suggest(seeds: List[SuggestSeed], suggest_type: str) -> List[dict]:
    """AI가 실패했을 때 코드가 대신한다. 이유는 facts 첫 문장, 태그는 tagFacts 앞 2개, 단계는 종류별 고정 문구."""
    return [{"seedId": s.seedId, "reason": s.facts[0].strip()[:100], "tags": s.tagFacts[:2],
             "steps": suggest_steps(suggest_type, s.topic), "clear": topic_clear(s)} for s in seeds]


def _check_text(v, limit: int, allowed_nums: set, label: str) -> str:
    """해요체 글 한 칸 검사: 비었거나, 길거나, 내부 코드나 재료에 없던 숫자가 있으면 ValueError"""
    t = _str_or_none(v)
    if not t or len(t) > limit:
        raise ValueError(f"{label}이 비었거나 {limit}자를 넘습니다")
    if CODE_RE.search(t):
        raise ValueError(f"{label}에 내부 코드가 들어 있습니다")
    if not set(NUM_RE.findall(t)) <= allowed_nums:
        raise ValueError(f"{label}에 재료에 없던 숫자가 들어 있습니다")
    return t


def topic_clear(seed: SuggestSeed) -> bool:
    """AI가 판단하지 못했을 때, 단원 이름만으로 배울 내용을 알 수 있는지 어림한다.
    영어 교과서의 과 제목(Art in Daily Life)은 지문 주제라 배울 내용을 알 수 없다. 한글이 있으면(관계대명사) 안다고 본다"""
    return seed.subject != "ENGLISH" or bool(re.search(r"[가-힣]{2,}", re.sub(r"단원|일째|일차", "", seed.topic)))


def normalize_suggest(raw: dict, seeds: List[SuggestSeed], suggest_type: str) -> List[dict]:
    """개수나 seedId가 다르거나 모든 제안이 어긋나면 ValueError(재시도 대상). 일부만 어긋나면 어긋난 칸만 코드가 만든 값으로 바꾼다."""
    got = raw.get("suggestions")
    if not isinstance(got, list) or len(got) != len(seeds):
        raise ValueError("제안 개수가 입력과 다릅니다")

    out, wrong = [], set()
    for seed, base, g in zip(seeds, fallback_suggest(seeds, suggest_type), got):
        if not isinstance(g, dict) or g.get("seedId") != seed.seedId:
            raise ValueError("seedId가 입력과 다르거나 순서가 다릅니다")
        allowed = set(NUM_RE.findall(json.dumps(seed.model_dump(), ensure_ascii=False)))

        def replaced(why):
            wrong.add(seed.seedId)
            print("suggest 일부 대체:", why)

        try:
            reason = _check_text(g.get("reason"), 100, allowed, f"{seed.seedId} reason")
        except ValueError as e:
            replaced(f"{e} | {g.get('reason')}")
            reason = base["reason"]

        tags = g.get("tags")
        if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags) \
                or len(tags) != min(2, len(seed.tagFacts)) or len(set(tags)) != len(tags) \
                or any(t not in seed.tagFacts for t in tags):
            replaced(f"{seed.seedId} tags가 tagFacts에서 고른 값이 아닙니다 | {tags}")
            tags = base["tags"]

        fixed = [s["desc"] for s in base["steps"]]
        descs = g.get("steps")
        if not isinstance(descs, list) or len(descs) != len(fixed):
            replaced(f"{seed.seedId} steps 개수가 단계 제목과 다릅니다 | {descs}")
            descs = fixed
        for i, d in enumerate(descs):          # 단계 설명 하나가 어긋나면 그 줄만 고정 문구로 바꾼다
            try:
                descs[i] = _check_text(d, 40, allowed, f"{seed.seedId} steps")
            except ValueError as e:
                print("suggest 단계 문구 대체:", e, "|", d)
                descs[i] = fixed[i]

        clear = g.get("clear")
        out.append({"seedId": seed.seedId, "reason": reason, "tags": tags,
                    "steps": suggest_steps(suggest_type, seed.topic, descs),
                    "clear": clear if isinstance(clear, bool) else topic_clear(seed)})
    if len(wrong) == len(seeds):
        raise ValueError("모든 제안이 규칙에 어긋납니다")
    return out


@router.post("/suggest")
def suggest(data: SuggestReq):
    if data.suggestType not in SUGGEST_TYPES:
        raise HTTPException(status_code=400, detail="제안 유형이 올바르지 않습니다")
    if len({s.seedId for s in data.seeds}) != len(data.seeds):
        raise HTTPException(status_code=400, detail="seedId가 겹칩니다")
    if any(not s.facts for s in data.seeds):
        raise HTTPException(status_code=400, detail="facts가 빈 재료가 있습니다")
    if not data.seeds:
        return {"suggestions": [], "fallback": False}

    prompt = fill_template(SUGGEST_USER, {
        "planType": data.planType,
        "suggestType": data.suggestType,
        "seeds": json.dumps([s.model_dump() for s in data.seeds], ensure_ascii=False),
        "stepTitles": json.dumps([{"title": t, "app": STEP_ROLE[t]} for t, _ in SUGGEST_STEPS[data.suggestType]], ensure_ascii=False),
    })

    for _ in range(2):                         # 형식이 깨졌을 때만 한 번 더
        try:
            response = ai_call("suggest",
                model="claude-haiku-5-5",
                max_tokens=16000,              # 답 전에 생각하는 토큰까지 들어간다 (제안 9개면 6500~8000을 넘기기도 해서 8000에서 올림)
                timeout=120.0,
                system=SUGGEST_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = "".join(b.text for b in response.content if b.type == "text")
        except Exception as e:                 # 호출 자체가 실패하면 다시 부르지 않고 대체한다
            print("suggest 호출 실패:", e)
            break
        if response.stop_reason == "max_tokens":
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        try:
            return {"suggestions": normalize_suggest(parsed, data.seeds, data.suggestType), "fallback": False}
        except ValueError as e:
            print("suggest 검증 실패:", e)

    return {"suggestions": fallback_suggest(data.seeds, data.suggestType), "fallback": True}
