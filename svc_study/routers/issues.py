import json
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List
from ..common.ai import ai_call
from ..common.text import CODE_RE, NUM_RE, _str_or_none, fill_template

router = APIRouter()


# ───────────────────────── 확인해 볼 점 (5-B, ISSUES) ─────────────────────────
ISSUES_SYSTEM = """너는 학생의 학습 플랜 초안에서 확인해 볼 점을 쓰는 도우미다.
날짜, 시간, 개수를 새로 계산하거나 정하지 않는다. 입력의 사실만 쓴다."""

ISSUES_USER = """[입력]
- 플랜 종류: {{planType}}, 과목: {{subjects}}
- 확인할 점: {{issues}}

[규칙]
1. notes는 issues마다 하나씩, 같은 순서로 쓴다. kind를 그대로 돌려준다.
2. title은 공백 포함 30자 이내의 한 문장이고, desc는 공백 포함 60자 이내의 해요체다. 쓰고 세어 본 뒤 넘으면 줄여서 출력한다. title에는 날짜와 숫자(예: 3일, 2개)를 쓰지 않고 desc에만 쓴다(예: title "쉬는 날을 빼고 나눴어요"). facts에 있는 날짜, 숫자, 과목만 쓴다. 해결 방법을 지시하지 않고 학생이 확인해 볼 내용으로 쓴다.
3. 성적 예측, 걱정을 부추기는 말, 학생 평가는 쓰지 않는다.
4. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"notes":[{"kind":"입력 issues의 kind 그대로","title":"문자열, 30자 이내","desc":"문자열, 60자 이내"}]}
- notes는 입력 issues와 같은 개수, 같은 순서다. issues가 비어 있으면 빈 배열 []이다. AI를 부르지 않아도 된다.
- 정해진 키 외의 키는 쓰지 않는다."""


class IssueIn(BaseModel):
    kind: str
    facts: List[str]


class IssuesReq(BaseModel):
    planType: str
    subjects: List[str]              # 과목 이름(국어, 영어, 수학)
    issues: List[IssueIn]


ISSUE_KINDS = {"EXAM_SCHEDULE", "OFF_DAYS", "TIME_SHORT", "OVERLAP", "UNBOUGHT", "LECTURE_TIME"}
ISSUE_TITLE = {                      # AI가 실패했을 때 쓰는 고정 제목
    "EXAM_SCHEDULE": "시험 일정을 확인해 보세요",
    "OFF_DAYS": "쉬는 날을 확인해 보세요",
    "TIME_SHORT": "공부 시간을 확인해 보세요",
    "OVERLAP": "같은 날 몰린 과목이 있어요",
    "UNBOUGHT": "아직 사지 않은 교재가 있어요",
    "LECTURE_TIME": "인강 시간을 확인해 보세요",
}
TITLE_DATE_RE = re.compile(r"\d+\s*월|\d+\s*일")


def fallback_issues(issues: List[IssueIn]) -> List[dict]:
    """AI가 실패했을 때 코드가 대신한다. 설명은 facts 첫 문장, 제목은 종류별 고정 문구."""
    return [{"kind": i.kind, "title": ISSUE_TITLE[i.kind], "desc": i.facts[0].strip()[:60]} for i in issues]


def normalize_issues(raw: dict, issues: List[IssueIn]) -> List[dict]:
    """규칙을 어기면 ValueError(재시도 대상). kind는 입력과 같은 순서여야 한다."""
    got = raw.get("notes")
    if not isinstance(got, list) or len(got) != len(issues):
        raise ValueError("노트 개수가 입력과 다릅니다")
    out = []
    for iss, g in zip(issues, got):
        if not isinstance(g, dict) or g.get("kind") != iss.kind:
            raise ValueError("kind가 입력과 다르거나 순서가 다릅니다")
        title = _str_or_none(g.get("title"))
        desc = _str_or_none(g.get("desc"))
        if not title or len(title) > 30:
            raise ValueError(f"{iss.kind} title이 비었거나 30자를 넘습니다")
        if not desc or len(desc) > 60:
            raise ValueError(f"{iss.kind} desc가 비었거나 60자를 넘습니다")
        if TITLE_DATE_RE.search(title):
            raise ValueError(f"{iss.kind} title에 날짜가 들어 있습니다")
        text = f"{title} {desc}"
        if CODE_RE.search(text) or any(k in text for k in ISSUE_KINDS):
            raise ValueError(f"{iss.kind} 글에 내부 코드가 들어 있습니다")
        allowed = set(NUM_RE.findall(" ".join(iss.facts)))
        if not set(NUM_RE.findall(text)) <= allowed:
            raise ValueError(f"{iss.kind} 글에 facts에 없던 숫자가 들어 있습니다")
        out.append({"kind": iss.kind, "title": title, "desc": desc})
    return out


@router.post("/issues")
def issues_notes(data: IssuesReq):
    for i in data.issues:
        if i.kind not in ISSUE_KINDS:
            raise HTTPException(status_code=400, detail=f"확인할 점 종류가 올바르지 않습니다: {i.kind}")
        if not i.facts:
            raise HTTPException(status_code=400, detail="facts가 빈 항목이 있습니다")
    if not data.issues:                        # 확인할 점이 없으면 AI를 부르지 않는다
        return {"notes": [], "fallback": False}

    prompt = fill_template(ISSUES_USER, {
        "planType": data.planType,
        "subjects": ", ".join(data.subjects),
        "issues": json.dumps([i.model_dump() for i in data.issues], ensure_ascii=False),
    })

    for _ in range(2):                         # 형식이 깨졌을 때만 한 번 더
        try:
            response = ai_call("issues",
                model="claude-sonnet-5-5",
                max_tokens=2000,
                timeout=10.0,
                system=ISSUES_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = "".join(b.text for b in response.content if b.type == "text")
        except Exception as e:                 # 호출 자체가 실패하면 다시 부르지 않고 대체한다
            print("issues 호출 실패:", e)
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
            return {"notes": normalize_issues(parsed, data.issues), "fallback": False}
        except ValueError as e:
            print("issues 검증 실패:", e)

    return {"notes": fallback_issues(data.issues), "fallback": True}
