"""
족보 출제 경향 분석 (승인된 족보만)
- Spring이 관리자 승인 때 시험지 사진 + 문항 목록(위치 · 학생 답 · 정답)을 보내면
  문항마다 단원 · 유형 · 서술형 주제 · 난이도, 틀린 문항은 오답 원인을 돌려줌
- 집계가 갈라지지 않게, 그 과목에서 이미 쓰인 이름 목록을 같이 받아서 있으면 그대로 쓰게 함
"""
import json
import re
from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .consult_util import load_json            # json 깨졌을 때 json_repair로 한 번 더
from .jokbo_recog import JokboPage, shrink     # 인식에서 쓴 사진 모양 · 줄이기 그대로
from .llm import call_claude, HAIKU

router = APIRouter()

# 단원 · 유형 분류가 자주 엉뚱하면 SONNET으로
ANALYZE_MODEL = HAIKU

# 오답 원인 기본 목록 - DB에 쌓인 원인과 합쳐서 보냄 (과목 상관없이 쓸 수 있는 것만)
BASE_MISTAKES = ["계산 실수", "개념 혼동", "조건 누락", "문제 잘못 읽음", "풀이 미완성", "선지 판단 오류"]


# ========================================
# 1. 요청 모양
# ========================================
class AnalyzeItem(BaseModel):
    itemId: int
    no: str
    type: str                          # CHOICE / ESSAY
    page: Optional[int] = None
    region: Optional[Any] = None       # Spring이 JSON 문자열로 보냄
    answer: Optional[str] = None       # 확인된 정답
    pick: Optional[str] = None         # 학생 답
    isCorrect: Optional[bool] = None


class JokboAnalyzeReq(BaseModel):
    subject: str
    grade: Optional[int] = None
    semester: Optional[int] = None
    examType: Optional[str] = None
    units: List[str] = []              # 이 과목에서 이미 쓰인 단원 이름
    kinds: List[str] = []              # 이미 쓰인 유형 이름
    topics: List[str] = []             # 이미 쓰인 서술형 주제
    mistakes: List[str] = []           # 이미 쓰인 오답 원인
    pages: List[JokboPage]
    items: List[AnalyzeItem]


# ========================================
# 2. 프롬프트
# ========================================
ANALYZE_PROMPT = """너는 고등학교 내신 시험지를 분석해서 출제 경향 자료를 만드는 도우미야.
시험: {exam_info}
사진은 {page_count}장이고, 각 사진 앞에 [n쪽]이 붙어 있어.

[분석할 문항]
영역은 그 쪽 사진 전체를 1로 본 비율(x, y, 너비, 높이)이야. 영역이 없으면 문항 번호로 찾아.
{item_lines}

[채울 값]
- itemId: 위 목록의 itemId 그대로
- unit: 이 문항이 속한 단원 - 교과서 소단원 수준으로 잘게 (한 시험이 4~8개 단원으로 나뉠 정도)
  대단원 이름("함수", "경우의 수", "방정식과 부등식")으로 뭉뚱그리지 마
  예: "다항식의 연산", "나머지정리", "복소수", "이차방정식", "이차함수의 최대·최소", "합성함수", "역함수", "유리함수", "무리함수", "순열", "조합"
- kind: 무엇을 묻는 문제인지 일반적인 유형 이름 (12자 이내)
  문제 속 숫자 · 사람 · 물건(여학생, 공, 과일 등)은 빼고, 다른 시험에도 그대로 쓸 수 있는 이름으로
  예: "함숫값 계산", "역함수 구하기", "점근선", "정의역·치역", "평행이동", "그래프와 직선의 교점", "이웃 조건 순열", "조건 있는 조합", "도형 개수 세기"
- topic: ESSAY 문항만, 어떤 개념 · 풀이법을 쓰는 서술형인지 (15자 이내). CHOICE는 null
  문제 상황(여학생, 공 등)이나 숫자는 빼고 개념으로. 예: "이웃하지 않는 순열", "여사건 활용", "역함수와 교점", "분할(묶음 나누기)"
- difficulty: 내신 기준 난이도 1~5 (1 매우 쉬움, 3 보통, 5 매우 어려움)
- mistake / mistakeDetail / mistakeFix: 목록에서 "틀림"인 문항만 채우고, 나머지는 셋 다 null
  - mistake: 아래 오답 원인 목록에서 가장 가까운 것 하나 (통계용 분류)
  - mistakeDetail: 이 학생이 실제로 어디서 왜 틀렸는지 한 문장 (40자 이내)
    객관식에서 학생 답 · 정답은 보기 번호야. 문장에 쓸 때는 "③번(값 0)"처럼 번호와 그 보기의 값을 같이 써
    학생 답 · 정답 · 시험지에 남은 풀이 흔적을 근거로 구체적으로. "계산 실수" 같은 분류 이름만 쓰지 마
    예: "여사건에서 세 명이 모두 붙은 경우만 빼서 4320이 나옴", "묶음끼리 구분이 없는데 3!로 나누지 않음"
  - mistakeFix: 이 유형에서 같은 실수를 안 하려면 무엇을 하면 되는지 한 문장 (50자 이내)
    "다시 확인해요" 같은 일반론 말고 이 유형의 풀이법으로. 학생에게 말하듯 "~해요"체로 끝내
    예: "'이웃하지 않게'는 나머지를 먼저 세우고 그 사이사이에 넣어서 세요"
  근거가 부족해 짐작이 어렵다면 mistake만 쓰고 mistakeDetail · mistakeFix는 null

[이름 맞추기 - 중요]
같은 걸 다르게 쓰면 통계가 갈라져. 아래 목록에 뜻이 같은 게 있으면 글자 하나 바꾸지 말고 그대로 써.
맞는 게 없을 때만 새로 만들어.
- 기존 단원: {units}
- 기존 유형: {kinds}
- 기존 서술형 주제: {topics}
- 오답 원인: {mistakes}

[출력]
생각 과정 · 설명 없이 바로 아래 태그 안에 JSON 배열만 써. 목록의 문항 하나도 빼지 마.
<items>
[{{"itemId":12,"unit":"이차방정식","kind":"판별식 조건","topic":null,"difficulty":3,"mistake":"조건 누락","mistakeDetail":"서로 다른 두 실근인데 D≥0으로 써서 k=1을 포함함","mistakeFix":"'서로 다른'은 D>0, '실근'만 있으면 D≥0으로 조건부터 적고 풀어요"}}]
</items>"""


def exam_info(req: JokboAnalyzeReq):
    parts = [req.subject]
    if req.grade:
        parts.append(f"{req.grade}학년")
    if req.semester:
        parts.append(f"{req.semester}학기")
    if req.examType:
        parts.append(req.examType)
    return " · ".join(parts)


def region_text(region):
    """{"x":0.05,...} 또는 그 JSON 문자열 → '영역 x0.05 y0.12 w0.42 h0.18'"""
    if isinstance(region, str):
        try:
            region = json.loads(region)
        except ValueError:
            return "영역 없음"
    if not isinstance(region, dict):
        return "영역 없음"
    try:
        return "영역 x{:.2f} y{:.2f} w{:.2f} h{:.2f}".format(
            float(region["x"]), float(region["y"]), float(region["width"]), float(region["height"]))
    except (KeyError, TypeError, ValueError):
        return "영역 없음"


def item_line(it: AnalyzeItem):
    """한 줄 요약 - 예: itemId 12 | 3번 | CHOICE | 1쪽 영역 ... | 학생 답 4 | 정답 3 | 틀림"""
    no = it.no if not it.no.isdigit() else f"{it.no}번"
    result = {True: "맞음", False: "틀림"}.get(it.isCorrect, "채점 모름")
    return " | ".join([
        f"itemId {it.itemId}",
        no,
        "ESSAY" if it.type == "ESSAY" else "CHOICE",
        f"{it.page}쪽 {region_text(it.region)}" if it.page else "쪽 모름",
        f"학생 답 {it.pick or '없음'}",
        f"정답 {it.answer or '모름'}",
        result,
    ])


def name_list(names):
    return ", ".join(f'"{n}"' for n in names) if names else "(아직 없음)"


# ========================================
# 3. 값 다듬기
# ========================================
def squash(s):
    """비교용 - 공백 · 가운뎃점 차이는 같은 이름으로 봄"""
    return re.sub(r"[\s·・,]", "", s)


def pick_name(v, known, limit):
    """빈 값은 None, 기존 이름과 공백 정도만 다르면 기존 이름으로 바꿈"""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("null", "none"):
        return None
    s = s[:limit]
    for k in known:
        if squash(k) == squash(s):
            return k
    return s


def to_level(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 5 else None


def clean_results(raw, req: JokboAnalyzeReq):
    by_id = {it.itemId: it for it in req.items}
    mistakes = list(dict.fromkeys(BASE_MISTAKES + req.mistakes))
    result, seen = [], set()
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict):
            continue
        try:
            item_id = int(r.get("itemId"))
        except (TypeError, ValueError):
            continue
        it = by_id.get(item_id)
        if it is None or item_id in seen:   # 목록에 없는 문항 · 중복은 버림
            continue
        seen.add(item_id)
        result.append({
            "itemId": item_id,
            "unit": pick_name(r.get("unit"), req.units, 200),
            "kind": pick_name(r.get("kind"), req.kinds, 100),
            # 서술형 주제는 ESSAY만, 오답 원인은 틀린 문항만 (AI가 넣어도 버림)
            "topic": pick_name(r.get("topic"), req.topics, 200) if it.type == "ESSAY" else None,
            "difficulty": to_level(r.get("difficulty")),
            "mistake": pick_name(r.get("mistake"), mistakes, 50) if it.isCorrect is False else None,
            # 구체적인 틀린 이유 · 고치는 법 - 틀린 문항만, 통계로 묶지 않으니 그대로 저장
            "mistakeDetail": pick_name(r.get("mistakeDetail"), [], 300) if it.isCorrect is False else None,
            "mistakeFix": pick_name(r.get("mistakeFix"), [], 300) if it.isCorrect is False else None,
        })
    return result


# ========================================
# 4. 분석 API
# ========================================
@router.post("/jokbo/analyze")
def analyze(req: JokboAnalyzeReq):
    if not req.pages:
        raise HTTPException(status_code=400, detail="시험지 사진이 없어요")
    if not req.items:
        raise HTTPException(status_code=400, detail="분석할 문항이 없어요")

    pages = sorted(req.pages, key=lambda p: p.page)
    content = []
    for p in pages:
        content.append({"type": "text", "text": f"[{p.page}쪽]"})
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": shrink(p)},
        })
    content.append({"type": "text", "text": ANALYZE_PROMPT.format(
        units=name_list(req.units),
        exam_info=exam_info(req),
        page_count=len(pages),
        item_lines="\n".join(item_line(it) for it in req.items),
        kinds=name_list(req.kinds),
        topics=name_list(req.topics),
        mistakes=name_list(list(dict.fromkeys(BASE_MISTAKES + req.mistakes))),
    )})

    try:
        text = call_claude(content, model=ANALYZE_MODEL, max_tokens=12000)
    except Exception as e:
        print("[족보 분석] API 오류:", repr(e))
        raise HTTPException(status_code=502, detail="경향 분석에 실패했어요") from e

    m = re.search(r"<items>(.*?)</items>", text, re.S)
    if not m:
        print("[족보 분석] items 태그 없음:", text[:300])
        raise HTTPException(status_code=502, detail="경향 분석 결과를 읽지 못했어요")

    # 확인용 - 응답 글자 수 · 태그 앞뒤 글자 수 (출력 토큰에 비해 글자가 적으면 안 보이는 생각 토큰)
    print(f"[족보 분석] 응답 {len(text)}자 · 태그 앞 {m.start()}자 · 태그 뒤 {len(text) - m.end()}자")

    try:
        raw = load_json(m.group(1).strip())
    except Exception as e:
        print("[족보 분석] JSON 오류:", text[:300])
        raise HTTPException(status_code=502, detail="경향 분석 결과를 읽지 못했어요") from e

    items = clean_results(raw, req)
    print(f"[족보 분석] 문항 {len(req.items)}개 중 {len(items)}개 분석")
    return {"items": items}


# ========================================
# 5. 이름 묶기 API - 경향 화면에서 같은 뜻의 단원 · 유형 이름을 하나로 모음
# ========================================
class GroupReq(BaseModel):
    subject: str
    kind: str                # "단원" / "유형" / "서술형 주제" - 프롬프트 문구용
    names: List[str]


GROUP_PROMPT = """너는 고등학교 {subject} 시험 문항 분류 이름을 정리하는 도우미야.
아래는 여러 시험지를 분석하면서 AI가 붙인 {kind} 이름들이야. 같은 걸 다르게 부른 이름이 섞여 있어.

[이름 목록]
{names}

[할 일]
뜻이 같거나 하나가 다른 하나에 포함되는 이름끼리 묶고, 묶음마다 대표 이름을 하나 정해.
- 대표 이름 기준: {kind_hint}
- 뜻이 다른 건 합치지 마
- 묶을 게 없는 이름(혼자인 이름)은 쓰지 마 - 안 쓴 이름은 그대로 둠
- 묶음 안의 이름은 목록에 있는 글자 그대로

[출력]
생각 과정 · 설명 없이 바로 아래 태그만 써. {{"대표 이름": ["원래 이름", "원래 이름"]}}
<groups>
{{"역함수 구하기": ["역함수 값 구하기", "역함수의 함숫값"]}}
</groups>"""


@router.post("/jokbo/group-names")
def group_names(req: GroupReq):
    names = list(dict.fromkeys(n.strip() for n in req.names if n and n.strip()))
    # 하나뿐이면 묶을 게 없음
    if len(names) <= 1:
        return {"groups": {n: n for n in names}}

    # 단원은 잘게 둔 걸 다시 대단원으로 합치지 않게, 유형 · 주제는 비슷한 건 과감히 하나로
    kind_hint = {
        "단원": "소단원 수준 그대로 (예: 합성함수, 역함수, 유리함수, 무리함수, 순열, 조합). 대단원(함수, 경우의 수)으로 합치지 마",
        "유형": "12자 이내 일반적인 유형 이름. 문제 속 숫자 · 사람 · 물건 이름은 빼고, 비슷한 유형은 하나로 (예: 함숫값 계산, 역함수 구하기, 이웃 조건 순열)",
        "서술형 주제": "15자 이내 개념 이름. 문제 상황은 빼고, 같은 개념이면 하나로 (예: 이웃하지 않는 순열, 여사건 활용)",
    }.get(req.kind, "너무 넓지도 좁지도 않게")
    prompt = GROUP_PROMPT.format(subject=req.subject, kind=req.kind, kind_hint=kind_hint,
                                 names="\n".join(f"- {n}" for n in names))
    try:
        text = call_claude([{"type": "text", "text": prompt}], model=ANALYZE_MODEL, max_tokens=4000)
    except Exception as e:
        print("[이름 묶기] API 오류:", repr(e))
        raise HTTPException(status_code=502, detail="이름 묶기에 실패했어요") from e

    # 닫는 태그가 없으면(길어서 잘림) 여는 태그 뒤 전부로 한 번 더 - load_json이 깨진 JSON도 고쳐 봄
    m = re.search(r"<groups>(.*?)(?:</groups>|$)", text, re.S)

    try:
        raw = load_json(m.group(1).strip()) if m else None
    except Exception:
        raw = None
    if not isinstance(raw, dict):
        # 실패를 그대로 돌려주면 Spring이 "안 묶음"을 캐시해 버림 → 에러로 알려서 다음에 다시 시도하게
        print("[이름 묶기] 결과 못 읽음 - 앞부분:", text[:300])
        raise HTTPException(status_code=502, detail="이름 묶기 결과를 읽지 못했어요")

    # {"대표": ["원래1", "원래2"]} → {"원래1": "대표", ...} / 안 나온 이름은 자기 자신
    groups = {n: n for n in names}
    for rep, members in raw.items():
        rep = str(rep).strip()[:200]
        if not rep or not isinstance(members, list):
            continue
        for n in members:
            n = str(n).strip()
            if n in groups:
                groups[n] = rep
    print(f"[이름 묶기] {req.kind} {len(names)}개 → {len(set(groups.values()))}묶음")
    return {"groups": groups}