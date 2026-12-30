"""
족보 시험지 문항 인식
- Spring이 시험지 사진(쪽 순서대로)을 base64로 보내면
  문항마다 번호 · 유형 · 위치(쪽 + 영역) · 학생 답 · 정답을 찾아서 돌려줌
- 확실하지 않은 값은 null (틀린 값을 채우는 것보다 비워 두고 학생이 고르게)
- 과목별 규칙 - 팀 문제 인식 프롬프트(prompts/*_recognition_prompt.py)에서
  족보에 필요한 것만 가져옴 (답 표시 인정 기준 · 지문 안 번호 · <보기> 구분 등)
  족보는 문제 글자를 옮겨 적지 않고 "어디에 있는지"만 찾으니까, 문제 본문 옮겨 적기 규칙은 뺌
"""
import base64
import io
import json
import re
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from PIL import Image, ImageOps
from pydantic import BaseModel

from .consult_util import load_json  # json 깨졌을 때 json_repair로 한 번 더
from .llm import call_claude, HAIKU   # 공용 호출 - 재시도 · 스트리밍 · 비용 로그

router = APIRouter()

# 테스트 시험지 12문항 모두 정확 → Haiku (실제 폰 사진에서 자주 틀리면 SONNET으로)
JOKBO_MODEL = HAIKU

# 긴 변 1568px로 줄여서 보냄 - API가 어차피 이 크기로 줄이고, 폰 사진 원본은 5MB 제한에 걸림
MAX_EDGE = 1568


# ========================================
# 1. 요청 모양
# ========================================
class JokboPage(BaseModel):
    page: int        # 쪽 번호 (1부터, file_name 순서)
    mediaType: str   # image/jpeg, image/png
    data: str        # base64


class JokboRecogReq(BaseModel):
    subject: str                       # 과목 이름 (예: 수학)
    subjectCode: Optional[str] = None  # 과목 코드 (예: MATH) - 과목별 규칙 고를 때 씀, 없으면 이름으로 찾음
    pages: List[JokboPage]


# ========================================
# 2. 프롬프트
# ========================================
RECOG_PROMPT = """너는 고등학교 시험지 사진에서 문항을 찾아 정리하는 도우미야.
문제를 풀거나 정답을 계산하지 마. 사진에 실제로 있는 것만 찾아.
과목: {subject}
사진은 {page_count}장이고, 각 사진 앞에 [n쪽]이 붙어 있어.

[찾을 것]
시험지에 인쇄된 문항 하나하나를 찾아서 아래 값을 채워.
- no: 시험지에 적힌 문항 번호 그대로 (예: 1, 2 … 또는 "서술형 1", "서답형 2")
  한 문항 안에 (1), (2)처럼 따로 답을 쓰는 하위 문항이 있으면 "3-1", "3-2"처럼 나눠
- type: 보기(①~⑤ 등)를 고르는 문항이면 "CHOICE", 직접 쓰는 문항(단답형 포함)이면 "ESSAY"
- choiceCount: CHOICE일 때 실제 보기 개수 (보통 5, 4지선다면 4), ESSAY면 null
- page: 문항 번호가 있는 쪽 번호
- region: 그 쪽 사진 안에서 문항 번호부터 마지막 보기(또는 답 쓰는 칸)까지 감싸는 사각형
  {{"x":왼쪽, "y":위, "width":너비, "height":높이}} - 사진 전체를 1로 본 비율(0~1), 소수 셋째 자리까지
  글자가 잘리지 않게 위아래로 약간 여유를 둬. 위치를 확실히 모르면 null
- pick: 학생이 표시한 답 (아래 [학생 답 인정 기준]을 따라)
  CHOICE면 보기 번호(정수, 복수 정답 문항에서 여러 개면 "2,4")
  ESSAY면 학생이 쓴 최종 답만 (풀이 과정·식은 빼고 답 부분만, 예: "2", "x=-6", 40자 이내)
- answer: 채점 흔적으로 알 수 있는 정답
  빨간 펜 등으로 정답 번호를 고쳐 쓰거나 동그라미 친 경우, 또는 O 표시로 학생 답이 맞은 경우
  CHOICE면 보기 번호(정수), ESSAY면 짧게. 정답을 알 수 없으면 null (추측 금지 - 직접 풀어서 채우지 마)
- isCorrect: O/X, 동그라미/빗금 같은 채점 표시가 있으면 true/false, 없으면 null
- confidence: 번호·유형·위치·답을 확실히 읽었으면 "high", 아래 경우는 "low"
  사진이 흐리거나 잘림 / 답 표시가 애매함 / 학생 표시와 채점 표시를 구분하기 어려움
- reason: confidence가 low일 때만 이유를 짧게 (20자 이내, 예: "답 표시 두 개", "문항 아래 잘림"), 아니면 null

[학생 답 인정 기준] - 객관식(CHOICE)
아래 네 가지만 학생 답으로 인정해.
1. 보기 번호에 동그라미   2. 보기 번호나 보기 옆에 V 체크
3. 보기 번호를 색칠         4. 문항 옆 빈 곳에 답 번호를 직접 씀
아래 표시만 있으면 답으로 정하지 마 (pick은 null):
밑줄 · 별표 · X · 화살표 · 보기 내용에만 형광펜 · 물음표 · 알아보기 힘든 낙서
- 인쇄된 보기 번호(①~⑤) 자체를 학생 표시로 착각하지 마
- 빈 곳에 쓴 숫자가 계산 중간값인지 최종 답 번호인지 구분해. 계산 숫자를 답으로 추측하지 마
- 지우거나 두 줄 그은 표시는 빼. 표시가 두 개 이상이라 최종 답을 모르겠으면 pick null + confidence low
- 학생 답이 틀렸어도 고치지 마. 학생이 고른 번호 그대로

[학생 표시 vs 채점 표시]
- 학생 표시(보통 연필·검정펜)는 pick, 채점 표시(보통 빨간펜 O·X·빗금, 고쳐 쓴 정답 번호)는 answer · isCorrect 근거야
- 둘을 구분할 수 없으면 pick · answer 모두 null + confidence low

[규칙]
1. 문항이 아닌 것은 넣지 마: 시험 안내문, 표지, 답안지 칸, 학생 이름·학번 칸
2. "[1~3] 다음 글을 읽고 물음에 답하시오" 같은 공통 지문 · 공통 조건은 문항이 아니야
   그 지문에 딸린 각 문항만 넣고, region은 지문 말고 그 문항 부분만 잡아
3. 한 문항이 다음 쪽으로 넘어가면 문항 번호가 있는 쪽 부분만 잡아
4. 확실하지 않은 값은 꼭 null. 학생 답·정답을 추측해서 채우면 절대 안 돼
5. 답을 안 쓴 문항도 빼지 말고 넣어 (pick null). 답이 없는 건 확인 필요가 아니야
6. 문항 번호 순서대로
{subject_rules}
[출력]
설명 없이 아래 태그 안에 JSON 배열만 써.
<items>
[{{"no":1,"type":"CHOICE","choiceCount":5,"page":1,"region":{{"x":0.05,"y":0.12,"width":0.42,"height":0.18}},"pick":3,"answer":null,"isCorrect":null,"confidence":"high","reason":null}},
 {{"no":"서술형 1","type":"ESSAY","choiceCount":null,"page":3,"region":{{"x":0.05,"y":0.30,"width":0.9,"height":0.2}},"pick":"x=2","answer":null,"isCorrect":null,"confidence":"high","reason":null}}]
</items>"""


# 과목별 추가 규칙 - 팀 인식 프롬프트(국어 · 영어 · 수학)에서 족보에 필요한 부분만
# 여기 없는 과목(과학 · 사회 등)은 공통 규칙만 씀
SUBJECT_RULES = {
    "KOR": """
[국어 추가 규칙]
- (가)(나) 지문, 시·소설 본문은 공통 지문이라 문항이 아니야. 지문 아래 각 문항만 넣어
- 문항 안 <보기> 자료의 ㄱ·ㄴ·ㄷ은 선택지가 아니야. 실제로 고르는 ①~⑤만 보기로 세
- 지문 안 ㉠·㉡, ⓐ·ⓑ, [A]·[B] 표시를 학생 답으로 착각하지 마
- 학생이 지문에 그은 밑줄 · 메모는 답이 아니야
- 서술형 pick은 답란에 쓴 내용만 (맞춤법이 틀려도 고치지 마)
""",
    "ENG": """
[영어 추가 규칙]
- 장문 지문은 공통 지문이라 문항이 아니야. 지문에 딸린 각 문항만 넣어
- 어법 · 어휘 · 무관한 문장 · 문장 삽입처럼 ①~⑤가 지문 안에 붙어 있고 따로 보기가 없으면
  그 번호들이 선택지야 → type CHOICE, region은 번호가 들어 있는 지문까지 포함해서 잡아
- 지문에 학생이 쓴 한국어 해석 · 단어 뜻 메모 · 밑줄은 답이 아니야
- 서술형(영작) pick은 학생이 쓴 그대로 (철자 · 대소문자를 고치지 마)
""",
    "MATH": """
[수학 추가 규칙]
- 문항 옆 여백의 풀이 계산 숫자를 객관식 답 번호로 착각하지 마
- 풀이 결과가 맞아도 학생이 실제로 표시한 보기가 다르면 표시한 보기를 pick으로
- 서술형 pick은 최종 답만 (풀이 과정 · 마지막 계산 줄을 답으로 정하지 마). 최종 답이 따로 없으면 null
- 공통 조건 · 그래프 · 표만 있는 부분은 문항이 아니야. 그걸 쓰는 각 문항만 넣어
""",
}

# 과목 이름 → 코드 (subjectCode가 안 왔을 때)
NAME_TO_CODE = {"국어": "KOR", "영어": "ENG", "수학": "MATH"}


def subject_rules(req: JokboRecogReq):
    """과목 코드(없으면 이름)로 과목별 규칙 고르기 - 없는 과목은 빈 글자"""
    code = (req.subjectCode or "").upper()
    if code not in SUBJECT_RULES:
        # 이름에 국어 · 영어 · 수학이 들어 있으면 그 규칙 (예: "수학Ⅰ", "공통수학")
        code = next((c for n, c in NAME_TO_CODE.items() if n in (req.subject or "")), "")
    return SUBJECT_RULES.get(code, "")


# ========================================
# 3. 사진 줄이기
# ========================================
def shrink(page: JokboPage):
    """긴 변 MAX_EDGE로 줄인 jpeg base64 - 비율 좌표라 줄여도 위치는 그대로"""
    try:
        raw = base64.b64decode(page.data)
        img = Image.open(io.BytesIO(raw))
        # 폰 사진은 회전 정보(EXIF)만 붙어 있고 픽셀은 누워 있는 경우가 많음
        # 브라우저는 회전해서 보여주니까, AI도 똑같이 바로 세운 사진을 보게 해야 좌표가 맞음
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
        w, h = img.size
        scale = MAX_EDGE / max(w, h)
        if scale < 1:
            img = img.resize((round(w * scale), round(h * scale)), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"{page.page}쪽 사진을 읽지 못했어요") from e


# ========================================
# 4. 값 다듬기
# ========================================
def to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None

# 잘린 문제 여유 - AI가 영역을 빡빡하게 잡아서 마지막 보기 줄이 잘리는 경우가 많음
# 사진 전체를 1로 본 비율 (0.025 = 사진 높이의 2.5%)
PAD_X = 0.01       # 왼쪽 · 오른쪽
PAD_TOP = 0.01     # 위
PAD_BOTTOM = 0.025 # 아래 - 잘리는 건 거의 아래쪽이라 더 넉넉히


def clean_region(r):
    """0~1 범위로 자르고 여유를 붙임, 이상하면 None"""
    if not isinstance(r, dict):
        return None
    try:
        x, y = float(r["x"]), float(r["y"])
        w, h = float(r["width"]), float(r["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if w <= 0.01 or h <= 0.01:
        return None
    # 여유 붙이기 - 왼쪽 위 모서리는 바깥으로, 오른쪽 아래 모서리도 바깥으로
    left, top = x - PAD_X, y - PAD_TOP
    right, bottom = x + w + PAD_X, y + h + PAD_BOTTOM
    # 사진 밖으로 나가지 않게 0~1로 자름
    left, top = max(0.0, min(left, 1.0)), max(0.0, min(top, 1.0))
    right, bottom = max(0.0, min(right, 1.0)), max(0.0, min(bottom, 1.0))
    w, h = right - left, bottom - top
    if w <= 0.01 or h <= 0.01:
        return None
    return {"x": round(left, 3), "y": round(top, 3), "width": round(w, 3), "height": round(h, 3)}


# 동그라미 숫자 → 일반 숫자 (AI가 "③"으로 답하는 경우)
CIRCLED = str.maketrans({chr(0x2460 + i): str(i + 1) for i in range(9)})


def clean_pick(v, item_type):
    """CHOICE: "2" / 2 / "2,4" → "2" / "2,4", ESSAY: 짧은 글"""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("null", "none"):
        return None
    if item_type == "CHOICE":
        s = s.translate(CIRCLED)  # ③ → 3
        nums = re.findall(r"\d+", s)
        return ",".join(nums) if nums else None
    return s[:200]


def clean_items(items, page_count):
    result, seen = [], set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        # 번호 - 숫자면 숫자로, "서술형 1" 같은 글자면 그대로 (item_no가 문자열 컬럼)
        raw_no = it.get("no")
        no = to_int(raw_no)
        if no is None:
            no = str(raw_no).strip()[:30] if raw_no not in (None, "") else None
        if no is None or str(no) in seen:  # 번호 없거나 중복이면 버림
            continue
        seen.add(str(no))

        item_type = "ESSAY" if str(it.get("type", "")).upper() == "ESSAY" else "CHOICE"
        page = to_int(it.get("page"))
        if page is None or not (1 <= page <= page_count):
            page = None
        region = clean_region(it.get("region"))
        is_correct = it.get("isCorrect") if isinstance(it.get("isCorrect"), bool) else None
        low = str(it.get("confidence", "")).lower() == "low"

        pick = clean_pick(it.get("pick"), item_type)
        answer = clean_pick(it.get("answer"), item_type)
        # 채점 O인데 정답이 안 적혀 있으면 → 학생이 고른 게 정답
        if is_correct is True and pick and not answer:
            answer = pick

        result.append({
            "no": no,
            "type": item_type,
            "choiceCount": (to_int(it.get("choiceCount")) or 5) if item_type == "CHOICE" else None,
            "page": page,
            "region": region,
            "pick": pick,
            "answer": answer,
            "isCorrect": is_correct,
            # 자신 없거나 위치를 못 잡았으면 확인 필요
            "needsReview": low or page is None or region is None,
            "reason": (str(it.get("reason"))[:40] if it.get("reason") else None)
                      or ("위치를 찾지 못했어요" if (page is None or region is None) and not low else None),
        })
    # 정렬 안 함 - 숫자·글자 번호가 섞여도 시험지에 나온 순서 그대로
    return result


# ========================================
# 5. 인식 API
# ========================================
@router.post("/jokbo/recognize")
def recognize(req: JokboRecogReq):
    # def(async 아님) → FastAPI가 별도 스레드에서 돌려서 인식 중에도 다른 요청 처리 가능
    if not req.pages:
        raise HTTPException(status_code=400, detail="시험지 사진이 없어요")

    pages = sorted(req.pages, key=lambda p: p.page)
    content = []
    for p in pages:
        content.append({"type": "text", "text": f"[{p.page}쪽]"})
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": shrink(p)},
        })
    content.append({"type": "text", "text": RECOG_PROMPT.format(
        subject=req.subject,
        page_count=len(pages),
        subject_rules=subject_rules(req),   # 과목별 규칙 (없는 과목은 빈 글자)
    )})

    try:
        text = call_claude(content, model=JOKBO_MODEL, max_tokens=8000)
    except Exception as e:
        print("[족보 인식] API 오류:", repr(e))
        raise HTTPException(status_code=502, detail="문항 인식에 실패했어요") from e

    m = re.search(r"<items>(.*?)</items>", text, re.S)
    if not m:
        print("[족보 인식] items 태그 없음:", text[:300])
        raise HTTPException(status_code=502, detail="문항 인식 결과를 읽지 못했어요")

    try:
        raw_items = load_json(m.group(1).strip())
    except Exception as e:
        print("[족보 인식] JSON 오류:", text[:300])
        raise HTTPException(status_code=502, detail="문항 인식 결과를 읽지 못했어요") from e

    items = clean_items(raw_items, len(pages))
    print(f"[족보 인식] {req.subject} · 문항 {len(items)}개 · 확인 필요 {sum(i['needsReview'] for i in items)}개")
    return {"items": items}