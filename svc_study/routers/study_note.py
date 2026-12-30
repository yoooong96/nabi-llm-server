import contextvars
import json
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Callable, List, Optional
from ..common.ai import ai_call
from ..common.text import NUM_RE, fill_template
from .suggest import _check_text

router = APIRouter()


# ───────────────────────── 할 일 설명 (내 학습: 이유·태그·단계) ─────────────────────────
# 날짜별 할 일(study)은 "항목 × 구간" 묶음마다 같은 이유·태그·단계를 쓴다. 스프링은 과목마다 한 번 부른다
# 빠르게 하려고 한 과목을 이렇게 나눠 동시에 부른다 (2026-12-18, 전에는 한 번에 불러 긴 플랜이 37~49초, 다시 부르면 98초)
#   - 단계: 교재·하는 일·진도/점검이 같으면 단계도 같으니 그 조합마다 한 번만 쓴다 (STEP)
#   - 이유·태그: 묶음 NOTE_CHUNK개씩 나눠 쓴다 (REASON)
#   - 검사에 걸리면 그 조각만 다시 부르고, 또 걸리면 그 조각만 대체 문구를 쓴다
NOTE_CHUNK = 10              # 이유·태그 한 번에 쓰는 묶음 수
STEP_CHUNK = 12              # 단계 한 번에 쓰는 조합 수
NOTE_CALL_TIMEOUT = 25.0     # 호출 하나 최대 시간. 두 번 불러도 스프링이 기다리는 60초(NOTE_TIMEOUT_SEC) 안에 끝나게
NOTE_WORKERS = 6             # 한 과목에서 동시에 보내는 호출 수

STUDY_NOTE_SYSTEM = """너는 한국 중·고등학생의 학습 플래너에서 학생이 직접 넣은 공부 항목의 할 일 설명을 쓰는 도우미다.
넣은 이유와 태그만 쓴다. 제목, 시간, 날짜, 범위, 하는 방법은 다른 곳에서 정한다."""

STUDY_NOTE_USER = """[입력]
- 플랜 종류: {{planType}} (NAESIN 내신, JEONGSI 정시), 과목: {{subject}}
- 할 일 묶음: {{groups}}

[묶음의 뜻]
- 묶음 하나는 한 교재·자료(itemName)를 한 구간(section) 동안 여러 날에 나눠 하는 할 일이다. 같은 묶음의 할 일은 모두 같은 설명을 쓴다.
- verb는 하는 일(읽기, 풀기, 듣기, 암기, 복습, 정리), section.kind는 "진도" 또는 "시험 직전 점검", rangeText는 이 구간에 할 범위, tocUnits는 그 범위에 든 목차 단원 이름이다.

[규칙]
1. groups의 원소마다 하나씩, 같은 순서로 쓴다. groupId는 그대로 돌려준다.
2. reason은 이 할 일을 이 구간에 넣은 이유로, 1문장 60자 이내의 해요체다. facts에 있는 사실만 쓴다. 성적이 오른다는 약속이나 예측은 쓰지 않는다.
   - 범위와 날짜 수를 되풀이하지 말고 "왜 이 구간에 이걸 하는지"를 쓴다. 예: 앞 단원부터 차례로 끝내 두려고, 시험 전에 범위를 한 번 다 보려고, 앞 구간에 이어서, 시험 직전이라 새로 나가지 않고 다시 보려고.
   - 첫 구간, 중간 구간, 마지막 구간인지(facts의 구간 순서)에 맞게 쓴다. 남은 날은 facts에 있을 때만, 이유와 이어질 때 한 문장 안에 쓴다. "시험까지 N일 남아요."를 따로 덧붙이지 않는다(태그가 이미 보여 준다).
   - 묶음마다 같은 문장 틀을 되풀이하지 않는다. "~하도록 넣었어요"를 매번 쓰지 않는다.
3. tags는 tagFacts에서 글자 그대로 1~2개를 고른다. 이 묶음을 가장 잘 설명하는 것을 고른다. tagFacts가 비어 있으면 빈 배열이다.
4. itemName, rangeText, tocUnits, facts에 없는 숫자, 교재, 단원을 만들지 않는다.
5. 말투는 해요체이고 눈높이는 고1이다. 학생을 평가하거나 걱정을 부추기는 말은 쓰지 않는다.
6. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"groups":[{"groupId":"입력의 groupId 그대로","reason":"문자열, 60자 이내","tags":["tagFacts에 있는 문구"]}]}
- groups는 입력과 같은 개수, 같은 순서다. tags는 최대 2개다.
- 정해진 키 외의 키는 쓰지 않는다."""

STUDY_STEP_SYSTEM = """너는 한국 중·고등학생의 학습 플래너에서 공부 자료마다 하는 방법 단계를 쓰는 도우미다.
하는 방법 단계만 쓴다."""

STUDY_STEP_USER = """[입력]
- 플랜 종류: {{planType}} (NAESIN 내신, JEONGSI 정시), 과목: {{subject}}
- 자료: {{items}}

[자료의 뜻]
- 원소 하나는 한 교재·자료(itemName)를 하는 한 가지 방식이다. verb는 하는 일(읽기, 풀기, 듣기, 암기, 복습, 정리), bookKind는 교재 종류, kind는 "진도" 또는 "시험 직전 점검"이다.
- 같은 단계가 이 자료의 모든 날짜 할 일에 붙으므로, 특정 범위나 단원에만 맞는 말은 쓰지 않는다.

[규칙]
1. items의 원소마다 하나씩, 같은 순서로 쓴다. stepKey는 그대로 돌려준다.
2. steps는 이 자료를 하는 방법 2~3단계다. title은 띄어쓰기를 포함해 12자 이내의 짧은 이름(예: 훑어 읽기, 틀린 문제 표시), desc는 40자 이내의 해요체다.
   - verb와 bookKind에 맞게 쓴다. 예: 교과서 읽기는 훑어 읽기 → 핵심 정리 → 확인, 문제집 풀기는 풀기 → 채점 → 틀린 문제 표시, 인강은 듣기 → 필기 정리.
   - kind가 "시험 직전 점검"이면 새로 나가는 진도가 아니라 복습·점검 단계로 쓴다.
3. 시간(분), 날짜, 숫자, 단원 이름은 쓰지 않는다. itemName에 없는 교재를 만들지 않는다.
4. 말투는 해요체이고 눈높이는 고1이다.
5. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다.

[출력 형식]
{"items":[{"stepKey":"입력의 stepKey 그대로","steps":[{"title":"12자 이내","desc":"40자 이내"}]}]}
- items는 입력과 같은 개수, 같은 순서다. steps는 2~3개다.
- 정해진 키 외의 키는 쓰지 않는다."""


class NoteSection(BaseModel):
    no: int
    kind: str                       # 진도, 시험 직전 점검
    period: str
    goal: Optional[str] = None


class NoteGroup(BaseModel):
    groupId: str
    itemName: str
    verb: str
    itemType: Optional[str] = None
    bookKind: Optional[str] = None
    section: NoteSection
    rangeText: Optional[str] = None
    tocUnits: List[str] = []
    days: int
    facts: List[str]
    tagFacts: List[str] = []


class StudyNoteReq(BaseModel):
    planType: str
    subject: str
    groups: List[NoteGroup]


# AI가 실패했을 때 쓰는 단계: 동사별 고정 문구. 시험 직전 점검은 REVIEW
NOTE_STEPS = {
    "읽기": [("훑어 읽기", "범위를 처음부터 끝까지 훑어 읽어요"), ("핵심 정리", "중요한 개념에 표시하고 정리해요"), ("확인하기", "정리한 내용을 보지 않고 떠올려 봐요")],
    "풀기": [("문제 풀기", "정한 범위의 문제를 풀어요"), ("채점하기", "답을 맞춰 보고 채점해요"), ("틀린 문제 표시", "틀린 문제에 표시해 두고 다시 봐요")],
    "듣기": [("강의 듣기", "정한 강의를 끝까지 들어요"), ("필기 정리", "강의에서 중요한 내용을 정리해요")],
    "암기": [("외우기", "정한 범위를 소리 내어 외워요"), ("스스로 확인", "가리고 떠올려 보며 확인해요"), ("다시 외우기", "틀린 것만 모아 다시 외워요")],
    "복습": [("다시 보기", "지난번에 한 내용을 다시 봐요"), ("헷갈린 곳 정리", "헷갈린 부분을 따로 정리해요")],
    "정리": [("내용 정리", "범위의 내용을 내 말로 정리해요"), ("확인하기", "정리한 내용을 보지 않고 떠올려 봐요")],
    "REVIEW": [("범위 훑기", "시험 범위를 처음부터 빠르게 훑어요"), ("틀린 문제 다시", "전에 틀린 문제를 다시 풀어요"), ("헷갈린 곳 정리", "헷갈린 부분을 한 번 더 정리해요")],
}


def _is_review(g: NoteGroup) -> bool:
    return g.section.kind == "시험 직전 점검"


def _step_item(g: NoteGroup) -> dict:
    """단계를 정하는 재료. 이것이 같은 묶음은 단계도 같다"""
    return {"itemName": g.itemName, "verb": g.verb, "itemType": g.itemType, "bookKind": g.bookKind,
            "kind": "시험 직전 점검" if _is_review(g) else "진도"}


def fallback_steps(it: dict) -> List[dict]:
    key = "REVIEW" if it["kind"] == "시험 직전 점검" else (it["verb"] if it["verb"] in NOTE_STEPS else "정리")
    return [{"title": t, "desc": d} for t, d in NOTE_STEPS[key]]


def fallback_reason(groups: List[NoteGroup]) -> List[dict]:
    return [{"groupId": g.groupId, "reason": g.facts[0].strip()[:60], "tags": g.tagFacts[:2]} for g in groups]


def normalize_reason(raw: dict, groups: List[NoteGroup], lenient: bool = False) -> tuple:
    """(결과, 대체한 묶음 수). lenient면 글이 틀린 묶음만 대체 문구로 바꾸고 나머지는 쓴다 (개수·순서가 틀리면 그래도 예외)"""
    got = raw.get("groups")
    if not isinstance(got, list) or len(got) != len(groups):
        raise ValueError("묶음 개수가 입력과 다릅니다")
    out, replaced = [], 0
    for grp, g in zip(groups, got):
        if not isinstance(g, dict) or g.get("groupId") != grp.groupId:
            raise ValueError("groupId가 입력과 다르거나 순서가 다릅니다")
        try:
            out.append(_reason_one(grp, g))
        except ValueError as e:
            if not lenient:
                raise
            print("studyNote 이 묶음만 대체:", e)
            out.append(fallback_reason([grp])[0])
            replaced += 1
    return out, replaced


def _reason_one(grp: NoteGroup, g: dict) -> dict:
    allowed = set(NUM_RE.findall(json.dumps(grp.model_dump(), ensure_ascii=False)))
    reason = _check_text(g.get("reason"), 60, allowed, f"{grp.groupId} reason")

    tags = g.get("tags")
    if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
        raise ValueError(f"{grp.groupId} tags 모양이 이상합니다")
    tags = list(dict.fromkeys(t for t in tags if t in grp.tagFacts))[:2]   # 재료에 없는 태그는 버리고 쓴다
    if grp.tagFacts and not tags:
        tags = grp.tagFacts[:2]
    return {"groupId": grp.groupId, "reason": reason, "tags": tags}


def normalize_steps(raw: dict, items: List[dict], lenient: bool = False) -> tuple:
    """(결과, 대체한 자료 수). lenient는 normalize_reason과 같다"""
    got = raw.get("items")
    if not isinstance(got, list) or len(got) != len(items):
        raise ValueError("자료 개수가 입력과 다릅니다")
    out, replaced = [], 0
    for it, g in zip(items, got):
        if not isinstance(g, dict) or g.get("stepKey") != it["stepKey"]:
            raise ValueError("stepKey가 입력과 다르거나 순서가 다릅니다")
        try:
            out.append(_steps_one(it, g))
        except ValueError as e:
            if not lenient:
                raise
            print("studyNote.steps 이 자료만 대체:", e)
            out.append(fallback_steps(it))
            replaced += 1
    return out, replaced


def _steps_one(it: dict, g: dict) -> List[dict]:
    allowed = set(NUM_RE.findall(it["itemName"]))
    steps = g.get("steps")
    if not isinstance(steps, list) or not 2 <= len(steps) <= 3:
        raise ValueError(f"{it['stepKey']} steps가 2~3개가 아닙니다")
    clean = []
    for st in steps:
        if not isinstance(st, dict):
            raise ValueError(f"{it['stepKey']} steps 모양이 이상합니다")
        clean.append({"title": _check_text(st.get("title"), 12, allowed, f"{it['stepKey']} step title"),
                      "desc": _check_text(st.get("desc"), 40, allowed, f"{it['stepKey']} step desc")})
    return clean


def _call_json(label: str, system: str, prompt: str, max_tokens: int, normalize: Callable):
    """한 조각을 부르고 검사한다. 걸리면 한 번 더 부른다. 두 번째는 글이 틀린 것만 대체 문구로 바꾸고 나머지는 쓴다.
    반환 (결과, 대체한 수). 개수·형식이 두 번 다 깨지면 (None, 0)이고 그 조각 전체를 대체 문구로 쓴다"""
    for attempt in range(2):
        try:
            response = ai_call(label,
                model="claude-haiku-5-5",
                max_tokens=max_tokens,
                timeout=NOTE_CALL_TIMEOUT,
                system=system,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = "".join(b.text for b in response.content if b.type == "text")
        except Exception as e:                 # 호출 자체가 실패하면 다시 부르지 않고 대체한다
            print(f"{label} 호출 실패:", e)
            return None, 0
        if response.stop_reason == "max_tokens":
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        try:
            return normalize(parsed, attempt == 1)
        except ValueError as e:
            print(f"{label} 검증 실패:", e)
    return None, 0


def _chunks(xs: list, n: int) -> List[list]:
    return [xs[i:i + n] for i in range(0, len(xs), n)]


@router.post("/studyNote")
def study_note(data: StudyNoteReq):
    if data.subject not in ("KOREAN", "ENGLISH", "MATH"):
        raise HTTPException(status_code=400, detail="과목 코드가 올바르지 않습니다")
    if len({g.groupId for g in data.groups}) != len(data.groups):
        raise HTTPException(status_code=400, detail="groupId가 겹칩니다")
    if any(not g.facts for g in data.groups):
        raise HTTPException(status_code=400, detail="facts가 빈 묶음이 있습니다")
    if not data.groups:
        return {"subject": data.subject, "groups": [], "fallback": False}

    # 단계 재료: 교재·하는 일·진도/점검이 같은 묶음끼리 하나로
    step_items, step_of = [], {}             # step_of: groupId → stepKey
    seen = {}
    for g in data.groups:
        it = _step_item(g)
        k = json.dumps(it, ensure_ascii=False, sort_keys=True)
        if k not in seen:
            seen[k] = f"s{len(seen) + 1}"
            step_items.append({"stepKey": seen[k], **it})
        step_of[g.groupId] = seen[k]

    def reason_job(part: List[NoteGroup]):
        prompt = fill_template(STUDY_NOTE_USER, {
            "planType": data.planType, "subject": data.subject,
            "groups": json.dumps([g.model_dump() for g in part], ensure_ascii=False),
        })
        got = _call_json("studyNote", STUDY_NOTE_SYSTEM, prompt, 4000, lambda raw, lenient: normalize_reason(raw, part, lenient))
        return ("reason", part, got)

    def step_job(part: List[dict]):
        prompt = fill_template(STUDY_STEP_USER, {
            "planType": data.planType, "subject": data.subject,
            "items": json.dumps(part, ensure_ascii=False),
        })
        got = _call_json("studyNote.steps", STUDY_STEP_SYSTEM, prompt, 4000, lambda raw, lenient: normalize_steps(raw, part, lenient))
        return ("step", part, got)

    jobs = [(step_job, p) for p in _chunks(step_items, STEP_CHUNK)] + [(reason_job, p) for p in _chunks(data.groups, NOTE_CHUNK)]
    ctxs = [contextvars.copy_context() for _ in jobs]   # 요청의 AI 사용량 합계(X-AI-* 헤더)를 스레드에서도 이어 쓴다
    with ThreadPoolExecutor(min(NOTE_WORKERS, len(jobs))) as ex:
        results = list(ex.map(lambda jc: jc[1].run(jc[0][0], jc[0][1]), zip(jobs, ctxs)))

    reasons, steps, fallback = {}, {}, False
    for kind, part, (got, replaced) in results:
        if replaced:
            fallback = True
        if kind == "step":
            if got is None:
                fallback = True
                got = [fallback_steps(it) for it in part]
            for it, st in zip(part, got):
                steps[it["stepKey"]] = st
        else:
            if got is None:
                fallback = True
                got = fallback_reason(part)
            for r in got:
                reasons[r["groupId"]] = r

    groups = [{**reasons[g.groupId], "steps": steps[step_of[g.groupId]]} for g in data.groups]
    return {"subject": data.subject, "groups": groups, "fallback": fallback}
