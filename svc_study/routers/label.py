import json
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import NUM_RE, _str_or_none, fill_template

router = APIRouter()


# ───────────────────────── 항목 이름 다듬기 (5-A, LABEL) ─────────────────────────
LABEL_SYSTEM = """너는 학생의 공부 항목 이름을 할 일 제목에 쓸 짧은 말로 다듬는 도우미다.
날짜, 시간, 범위는 코드가 정한다. 항목마다 이름과 하는 일 말 하나만 정한다."""

LABEL_USER = """[입력]
- 플랜 종류: {{planType}}, 과목: {{subject}}
- 항목: {{items}}

[규칙]
1. 항목마다 label과 verb를 하나씩 쓴다. itemKey를 그대로 돌려준다. 항목을 빼거나 더하지 않는다.
2. label은 itemName을 다듬은 20자 이내의 이름이다. 오탈자, 띄어쓰기, 불필요한 꾸밈말만 고친다. 교재 이름의 글자를 바꾸거나 새 이름을 만들지 않는다. 고칠 것이 없으면 itemName을 그대로 쓴다.
3. verb는 풀기, 읽기, 복습, 암기, 듣기, 정리 중 하나다. LECTURE는 듣기, 단어장과 영단어 교재(예: 워드마스터, 능률 보카), 암기 활동은 bookKind와 관계없이 암기로 한다. 나머지는 bookKind가 있으면 이름보다 bookKind를 먼저 보고 문제집과 프린트는 풀기, 교과서·개념서는 읽기로 한다(예: 이름이 "수특 독서"여도 문제집이면 풀기). 이름에 문제집이나 모의고사라는 것이 분명하면 bookKind와 관계없이 풀기로 하고, 판단이 안 되면 정리로 한다.
4. 숫자, 쪽수, 단원, 날짜는 쓰지 않는다. 범위는 코드가 붙인다. itemName에 이미 있는 숫자(예: 쎈 수학1)만 label에 둘 수 있다.
5. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"items":[{"itemKey":"입력의 itemKey 그대로","label":"문자열, 20자 이내","verb":"풀기, 읽기, 복습, 암기, 듣기, 정리 중 하나"}]}
- items는 입력 항목과 같은 개수, 같은 순서다. 정해진 키 외의 키는 쓰지 않는다."""


class LabelItem(BaseModel):
    itemKey: str
    itemName: str
    itemType: Optional[str] = None     # LECTURE, RANGE, BOOK, ETC
    bookKind: Optional[str] = None     # 교과서·개념서, 문제집, 프린트, 인강
    note: Optional[str] = None


class LabelReq(BaseModel):
    planType: str
    subject: str
    items: List[LabelItem]


LABEL_VERBS = {"풀기", "읽기", "복습", "암기", "듣기", "정리"}


def default_verb(it: LabelItem) -> str:
    if it.itemType == "LECTURE" or it.bookKind == "인강":
        return "듣기"
    if re.search(r"단어|보카|워드마스터|voca", it.itemName, re.I):      # 영단어 교재는 종류와 관계없이 암기
        return "암기"
    if it.bookKind in ("문제집", "프린트"):
        return "풀기"
    if it.bookKind == "교과서·개념서":
        return "읽기"
    return "정리"


def fallback_label(items: List[LabelItem]) -> List[dict]:
    """AI가 실패했을 때 코드가 대신한다. 이름은 그대로(20자까지), 동사는 표로 정한다."""
    return [{"itemKey": it.itemKey, "label": it.itemName.strip()[:20], "verb": default_verb(it)} for it in items]


def normalize_label(raw: dict, items: List[LabelItem]) -> List[dict]:
    """규칙을 어기면 ValueError(재시도 대상). 결과는 AI 순서가 아니라 입력 순서로 정리한다."""
    got = raw.get("items")
    if not isinstance(got, list) or len(got) != len(items):
        raise ValueError("항목 개수가 입력과 다릅니다")
    by_key = {}
    for g in got:
        key = g.get("itemKey") if isinstance(g, dict) else None
        if not isinstance(key, str) or key in by_key:
            raise ValueError("itemKey가 이상하거나 겹칩니다")
        by_key[key] = g

    out = []
    for it in items:
        g = by_key.get(it.itemKey)
        if g is None:
            raise ValueError(f"{it.itemKey}가 빠졌습니다")
        label = _str_or_none(g.get("label"))
        verb = g.get("verb")
        if not label or len(label) > 20:
            raise ValueError(f"{it.itemKey} label이 비었거나 20자를 넘습니다")
        if verb not in LABEL_VERBS:
            raise ValueError(f"{it.itemKey} verb가 허용값이 아닙니다")
        if it.bookKind in ("문제집", "프린트") and verb in ("읽기", "정리"):
            verb = "풀기"      # 풀기 버튼(has_problem)이 이 값으로 정해져서 코드가 한 번 더 맞춘다
        if not set(NUM_RE.findall(label)) <= set(NUM_RE.findall(it.itemName)):
            raise ValueError(f"{it.itemKey} label에 없던 숫자가 들어 있습니다")
        out.append({"itemKey": it.itemKey, "label": label, "verb": verb})
    return out


@router.post("/label")
def label(data: LabelReq):
    if data.subject not in ("KOREAN", "ENGLISH", "MATH"):
        raise HTTPException(status_code=400, detail="과목 코드가 올바르지 않습니다")
    if len({it.itemKey for it in data.items}) != len(data.items):
        raise HTTPException(status_code=400, detail="itemKey가 겹칩니다")
    if not data.items:
        return {"subject": data.subject, "items": [], "fallback": False}

    prompt = fill_template(LABEL_USER, {
        "planType": data.planType,
        "subject": data.subject,
        "items": json.dumps([i.model_dump() for i in data.items], ensure_ascii=False),
    })

    for _ in range(2):                         # 형식이 깨졌을 때만 한 번 더
        try:
            response = ai_call("label",
                model="claude-haiku-5-5",
                max_tokens=2000,
                timeout=10.0,
                system=LABEL_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = "".join(b.text for b in response.content if b.type == "text")
        except Exception as e:                 # 호출 자체가 실패하면 다시 부르지 않고 대체한다
            print("label 호출 실패:", e)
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
            return {"subject": data.subject, "items": normalize_label(parsed, data.items), "fallback": False}
        except ValueError as e:
            print("label 검증 실패:", e)

    return {"subject": data.subject, "items": fallback_label(data.items), "fallback": True}
