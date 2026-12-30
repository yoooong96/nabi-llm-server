import contextvars
import json
import re
import threading
import time
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import fill_template
from .concept import PLAN_LEVELS

router = APIRouter()


# ───────────────────────── 문제 세트 (8, PROBLEMS) ─────────────────────────
# 2026-12-10 프롬프트 v4 (C:/HJS/prompt_test_20261210/보고서.md). 문제 5개(EXAMPLE·CHECK)는 개념 카드의 plan대로 한 개씩 동시에 만든다
# (한 번에 5개는 50~100초, 동시에는 20~45초). SIMILAR·REVIEW는 한 번에 count개. 정답은 haiku로 따로 풀어 맞춰 본다
# 2026-12-16 v5: 문제 하나에 드는 돈을 줄이면서 품질은 지키려고 바꾼 것
#  - 규칙·단원 목록은 system에 두고 캐시한다(학생·주제마다 다른 값은 PROB_USER에만). system에 학년·주제를 넣으면 캐시가 깨진다
#  - AI는 정답(right)과 오답 4개(wrongs)만 쓰고, 선택지 자리와 정답 번호는 코드가 정한다. 번호가 어긋나 멀쩡한 문제를 버리던 일이 없어진다
PROB_SYSTEM = """너는 한국 중·고등학생에게 공부를 가르치는 도우미다. 말투는 해요체이고, 눈높이는 입력의 학년에 맞춘다.
한 주제의 5지선다 문제를 만든다. 입력에 없는 교재명, 통계를 만들지 않는다. 실제 시험 지문과 교재 문장은 쓰지 않고 직접 지어 쓴다.

[규칙]
0. "이번 문제 지정"이 있으면 그 난이도·함정과 묻는 것을 그대로 따른다. 이때 규칙 3·4의 개수와 분포 조건은 지정이 대신한다. 지정에 소재와 글의 짜임이 있으면 지문은 그 소재와 짜임으로 쓴다(다른 문제들이 다른 소재를 쓰므로 바꾸지 않는다).
1. 문제는 count개. 한 문제에 정답은 정확히 하나다. 먼저 정답(right)과 풀이 근거(solve)를 정하고, 그 근거에 비추어 분명히 틀린 오답 4개(wrongs)를 만든다. 오답 중 다르게 읽으면 정답이 될 수 있는 것이 있으면 바꾼다. 오답은 모두 개념을 잘못 쓰면 고를 만한 것이어야 한다. 지문과 상관없는 말이거나, 글자 하나(예: "처럼", 물음표)만 찾아보면 지워지는 오답은 쓰지 않는다.
2. 모든 문제는 이 주제의 개념을 써야 풀린다. 주제와 다른 개념(예: 관계대명사 주제에서 주어·동사 수 일치)을 묻지 않는다. 개념 카드의 example과 같은 식·값·문장을 다시 쓰지 않는다.
3. 난이도: 앞 문제부터 기본(개념을 한 번 적용) → 표준(두 단계 이상) → 응용 순서로 둔다. level에 "기본", "표준", "응용" 중 하나를 쓴다. NAESIN은 학교 시험(교과서 중심) 꼴로, JEONGSI는 수능·모의고사 꼴과 길이로 낸다.
4. 함정 3개가 모두 한 번 이상 쓰이게 한다(count가 3 이상일 때). trap은 그 문제의 가장 그럴듯한 오답이 노린 함정이고, 그 오답은 정말 그 함정에 빠지면 고르게 되는 것이어야 한다.
5. right와 wrongs의 선택지 글 5개는 서로 다르고, 길이와 꼴이 비슷해 정답만 튀지 않는다. 선택지 순서와 정답 번호는 프로그램이 정한다. 그래서 선택지 앞에 번호를 붙이지 않고, 해설과 힌트에서도 "3번", "첫 번째 선택지"처럼 번호나 순서로 부르지 않고 내용으로 부른다.
6. q는 시험지 문체("~은?", "~것은?")로 쓴다. why는 정답인 이유인데, 개념 카드의 뜻과 맞는 결정적인 근거를 쓴다. wn은 많이 틀리는 까닭 한 문장, tip은 한 줄 팁(해요체)이다.
6-1. wrongs의 mistake는 학생이 그 선택지를 골랐을 때 "어떤 실수를 했는지"다. 이름대로 실수하면 바로 그 선택지가 나와야 하고, 안 맞으면 함정 이름이라도 붙이지 않는다.
  - trap을 노린 오답에는 trap 이름을 그대로 쓴다. 이런 오답이 하나 이상 있어야 한다.
  - 다른 오답이 특정한 실수를 하면 정확히 그 값·문장이 나오는 것이면 그 실수를 15자 이내 명사구로 쓴다(예: "분모 유리화 누락", "주어·동사 혼동"). 함정 이름 중 맞는 것이 있으면 그 이름을 그대로 쓴다.
  - 어떤 실수로 그 선택지가 나오는지 한 문장으로 설명할 수 없으면 null이다. 이름을 지어내지 않는다. "계산 실수", "개념 부족", "잘못 이해함"처럼 무엇을 틀렸는지 말해 주지 않는 이름도 쓰지 않고 null로 둔다.
7. hints는 정확히 3개이고 갈수록 구체적이다. 힌트는 "무엇을 어떻게 확인할지"만 말하고, 확인한 결과는 말하지 않는다.
  - 1단계: 떠올릴 개념. 2단계: 문제에서 먼저 볼 곳. 3단계: 그곳에서 스스로 해 볼 확인 방법을 묻는 말로 쓴다(예: "찾은 값의 부호가 그 사분면과 맞나요?").
  - 쓰지 않는 것: 정답이나 정답 선택지 문장, 중간 결과(부호, 값, 완성된 식, 품사 이름), 정답이나 지울 선택지의 표시·낱말 지목, "~가 아니에요"처럼 선택지를 지워 주는 말.
  - 3단계까지 읽어도 선택지가 세 개 이상 남아 있어야 한다.
8. 지문이 필요하면 passage에 직접 지은 지문, 아니면 빈 문자열. 보기가 필요하면 sub, 없으면 null. 지문 길이: 국어 시는 4~8행, 국어 설명·논설 글은 3~6문장(JEONGSI는 5~8문장), 문법은 예문 1~3문장. 영어는 NAESIN 40~100단어, JEONGSI 110~150단어. 문제마다 소재와 글의 짜임(통념→반박, 예시→결론, 원인→결과 등)을 서로 다르게 한다. 지문이나 보기 속 특정 말을 가리킬 때는 ㉠, (a) 같은 표시를 그 말 바로 앞에 붙이고, 가리키는 말을 [[ ]]로 감싼다(예: Jiwoo (a) [[felt nervous]] in the classroom). 화면은 [[ ]] 안을 밑줄로 보여 준다. [[ ]]는 지문과 보기에서 표시가 붙은 말에만 쓰고, 질문·선택지·해설에는 쓰지 않는다. 질문에서 가리킨 표시는 지문에 모두 있고, 표시 하나는 한 번만 쓴다.
8-1. 질문이 지문의 표시 여러 개 중에서 고르게 하면(예: "(a)~(e) 중 어법상 어색한 것"), 질문에 적은 표시를 지문에 빠짐없이 두고, 선택지 5개는 서로 다른 표시를 하나씩 다룬다. 같은 표시를 두 선택지에 쓰지 않는다.
9. SIMILAR는 "학생이 틀린 문제"와 같은 함정을 노리되 소재와 숫자를 바꾼 새 문제. REVIEW는 같은 개념을 다시 확인하는 문제로 질문 꼴을 바꾼다.
10. 수학은 계산 결과가 right와 정확히 같고 선택지 5개의 값이 서로 달라야 한다. 거듭제곱은 ^, 분수는 /, 음수 부호는 −로 쓰고 위첨자 문자는 쓰지 않는다.
11. JSON 하나만 출력한다.
12. unitName은 만든 문제마다 아래 [학습 단원 분류]에 따라 정한다. 목록에 맞는 단원이 없으면, 목록의 큰 단원 이름(예: 어법, 문법, 독해, 이차방정식)을 그대로 쓰고 작은 단원만 간결하게 지어 같은 꼴("큰 단원 - 작은 단원")로 쓴다(예: "어법 - 문장의 형식", "어법 - to부정사"). 큰 단원조차 정하기 어려울 때만 null이다.

{{unitRule}}

{{unitGuide}}

[출력 형식]
{"qs":[{"level":"기본|표준|응용","trap":"trapNames 중 하나","passage":"문자열","q":"문자열","sub":"문자열 또는 null","solve":"정답을 고른 근거 한 줄(화면에는 안 보임)","right":"정답 선택지","wrongs":[{"text":"오답 선택지","mistake":"실수 이름 또는 null"}, 4개],"why":"","wn":"","tip":"","hints":["","",""],"unitName":"문자열 또는 null"}]}"""

PROB_USER = """[입력]
- 학년: {{grade}}
- 과목: {{subject}}, 주제: {{topic}}, 영역: {{area}}, 플랜 종류: {{planType}} (NAESIN 학교 시험, JEONGSI 수능·모의고사)
- 목적: {{purpose}} (CHECK 점검, EXAMPLE 예제, SIMILAR 유사, REVIEW 복습), 문제 수(count): {{count}}
- 함정 이름(trapNames, 3개, / 로 구분): {{trapNames}}
- 개념 카드(학생이 방금 본 것): {{conceptBrief}}
- 학생이 틀린 문제(유사, 복습일 때): {{sourceProblems}}
- 지문 필요 여부: {{hasPassage}}
- 이번 문제 지정: {{assign}}"""

# 학습 단원 분류: 팀원 채점 AI(문제풀이·오답노트)와 같은 문구를 그대로 쓴다. 단원명이 같은 방식으로 나와야 오답노트·약점 분석에서 통일된다.
# 목록은 "참고"이고 코드에서 목록 밖 값을 걸러 내지 않는다(팀원 쪽과 같게). 목록을 바꿀 때는 팀원 프롬프트와 함께 바꾼다
UNIT_RULE = """[학습 단원 분류]

- 실제 문제 내용을 기준으로 학습 단원을 분류합니다.
- 시험지 제목만으로 단원을 판단하지 않습니다.
- 단원명은 간결하게 작성합니다.
- 학생의 학년이나 교육과정을 임의로 추정하지 않습니다.
- 정확한 단원을 판단하기 어렵다면 null로 반환합니다."""

UNIT_GUIDES = {
    "MATH": """[수학 학습 단원 분류]

다음 단원 분류를 참고합니다.

- 수와 연산 - 소인수분해
- 수와 연산 - 정수와 유리수
- 수와 연산 - 실수와 제곱근
- 문자와 식 - 일차방정식
- 문자와 식 - 연립방정식
- 문자와 식 - 다항식
- 문자와 식 - 인수분해
- 이차방정식 - 근의 공식
- 이차방정식 - 판별식
- 이차방정식 - 인수분해
- 이차함수 - 그래프
- 이차함수 - 최대와 최소
- 함수 - 일차함수
- 기하 - 삼각형의 성질
- 기하 - 피타고라스 정리
- 기하 - 원의 성질
- 기하 - 닮음
- 다항식 - 나머지정리
- 방정식과 부등식 - 복소수
- 방정식과 부등식 - 연립부등식
- 도형의 방정식 - 직선의 방정식
- 도형의 방정식 - 원의 방정식
- 집합과 명제 - 집합의 연산
- 집합과 명제 - 명제
- 함수 - 합성함수와 역함수
- 함수 - 유리함수
- 함수 - 무리함수
- 지수와 로그 - 지수함수
- 지수와 로그 - 로그함수
- 삼각함수 - 그래프
- 삼각함수 - 사인법칙과 코사인법칙
- 수열 - 등차수열
- 수열 - 등비수열
- 수열 - 수열의 합
- 수열 - 수학적 귀납법
- 미적분 - 함수의 극한
- 미적분 - 함수의 연속
- 미적분 - 미분
- 미적분 - 적분
- 확률과 통계 - 경우의 수
- 확률과 통계 - 순열과 조합
- 확률과 통계 - 조건부확률
- 확률과 통계 - 확률분포
- 확률과 통계 - 통계적 추정
- 기하 - 이차곡선
- 기하 - 벡터
- 기하 - 공간도형
- 행렬 - 행렬의 연산

실제 문항 내용을 기준으로 분류합니다.
정확한 분류가 어렵다면 null로 반환합니다.""",
    "KOREAN": """[국어 학습 단원 분류]

다음 단원 분류를 참고합니다.

- 문학 - 현대시
- 문학 - 고전시가
- 문학 - 현대소설
- 문학 - 고전소설
- 문학 - 수필
- 문학 - 희곡
- 문학 - 표현상 특징
- 독서 - 중심 내용 파악
- 독서 - 세부 내용 이해
- 독서 - 추론
- 독서 - 비판적 읽기
- 문법 - 음운
- 문법 - 형태소
- 문법 - 품사
- 문법 - 문장 성분
- 문법 - 한글 맞춤법
- 화법 - 발표
- 화법 - 토론
- 작문 - 글쓰기 계획
- 작문 - 고쳐쓰기

실제 문항 내용을 기준으로 분류합니다.
정확한 분류가 어렵다면 null로 반환합니다.""",
    "ENGLISH": """[영어 학습 단원 분류]

다음 분류를 참고합니다.

- 독해 - 주제 파악
- 독해 - 제목 추론
- 독해 - 요지 파악
- 독해 - 목적 파악
- 독해 - 주장 파악
- 독해 - 심경 및 분위기
- 독해 - 빈칸 추론
- 독해 - 문장 삽입
- 독해 - 글의 순서 배열
- 독해 - 무관한 문장
- 독해 - 요약문 완성
- 독해 - 내용 일치 및 불일치
- 독해 - 장문 독해
- 어법 - 수 일치
- 어법 - 동사 시제
- 어법 - 관계사
- 어법 - 분사
- 어법 - 접속사
- 어휘 - 문맥상 어휘
- 서술형 - 영작
- 서술형 - 조건부 영작
- 듣기 - 대화 내용 이해
- 실용문 - 안내문 이해
- 도표 - 자료 해석

실제 문항 내용을 기준으로 분류합니다.
정확한 분류가 어렵다면 null로 반환합니다.""",
}


VERIFY_USER = """아래 5지선다 문제를 각각 풀어라. 정답 번호만 0부터 센 정수로 답한다.
JSON 하나만 출력한다: {"answers": [정수, ...]} (문제 순서대로, 확신이 없으면 -1)

{{problems}}"""

PROB_PURPOSES = ("CHECK", "EXAMPLE", "SIMILAR", "REVIEW")
PROB_KEYS = ("solve", "level", "passage", "q", "sub", "opts", "ans", "trap", "optTraps", "why", "wn", "tip", "hints")
VAGUE_MISTAKES = ("계산 실수", "개념 부족", "잘못 이해", "착각", "실수")   # 무엇을 틀렸는지 말해 주지 않는 이름
# 5문제를 따로 동시에 만들면 서로를 몰라 지문 소재가 겹친다 → 코드가 소재·짜임을 골라 나눠 준다
PROB_TOPICS = {
    "ENGLISH": ["학교 축제 준비", "동아리 활동", "가족 여행", "환경 보호 캠페인", "과학 실험", "운동 경기", "반려동물 돌보기",
            "요리 대회", "도서관 봉사", "동네 시장", "우주 탐사", "음악 공연", "날씨와 계절", "전통 명절", "건강한 식습관",
            "박물관 견학", "새로 이사 온 이웃", "발명 이야기", "아르바이트 경험", "스마트폰 사용 습관"],
    "KOREAN": ["기술과 생활", "도시와 교통", "동물의 행동", "우주와 천체", "옛 물건과 전통", "음식과 문화", "기후와 날씨",
            "경제 활동", "언어의 변화", "미술 작품", "음악과 소리", "건강과 운동", "숲과 식물", "바다와 생물", "놀이와 여가",
            "가족과 이웃", "학교생활", "인터넷과 정보", "역사 속 인물", "직업과 일"],
}
PROB_SHAPES = ["일화(사건 순서대로)", "원인→결과", "통념→반박", "예시→결론", "비교·대조", "문제→해결", "정의→예시"]
LABEL_RE = re.compile(r"\([a-e]\)|[㉠-㉤]|[ⓐ-ⓔ]")


class ProblemsReq(BaseModel):
    grade: str
    subject: str                        # KOREAN, ENGLISH, MATH
    topic: str
    area: str
    planType: str                       # NAESIN, JEONGSI
    purpose: str = "EXAMPLE"            # CHECK, EXAMPLE, SIMILAR, REVIEW
    count: int = 5
    trapNames: List[str]                # 개념 카드의 traps 이름 3개
    conceptBrief: dict                  # 개념 카드의 title, lead, steps, example
    plan: Optional[List[dict]] = None   # 개념 카드의 plan (없으면 기본 배치)
    sourceProblems: Optional[List[dict]] = None   # SIMILAR·REVIEW: 학생이 틀린 문제(q, passage, opts, ans, studentPick, trap)
    hasPassage: bool


OPT_NO_RE = re.compile(r"^\s*(?:[①-⑤]|[1-5][.)]\s)")
BOGI_RE = re.compile(r"^[ㄱ-ㅁ](?:\s*,\s*[ㄱ-ㅁ])*$")


def place_options(q, ans: int):
    """right·wrongs를 선택지 5칸(opts)과 정답 번호(ans), 실수 이름(optTraps)으로 바꾼다. 정답 자리는 코드가 정한 ans.
    선택지가 (a)~(e)나 ㄱ, ㄴ 조합이면 시험지처럼 차례대로 놓고 정답 번호를 거기에 맞춘다"""
    if not isinstance(q, dict) or not isinstance(q.get("right"), str) or not isinstance(q.get("wrongs"), list) or len(q["wrongs"]) != 4:
        raise ValueError("right 또는 wrongs가 출력 형식과 다릅니다")
    if not all(isinstance(w, dict) and isinstance(w.get("text"), str) for w in q["wrongs"]):
        raise ValueError("wrongs 모양이 이상합니다")
    wrongs = [(OPT_NO_RE.sub("", w["text"]).strip(), w.get("mistake")) for w in q["wrongs"]]
    right = (OPT_NO_RE.sub("", q["right"]).strip(), None)
    rows = wrongs[:ans] + [right] + wrongs[ans:]
    labels = [LABEL_RE.findall(r[0]) for r in rows]
    if all(len(x) == 1 for x in labels) and len({x[0] for x in labels}) == 5:
        rows.sort(key=lambda r: LABEL_RE.findall(r[0])[0])
    elif all(BOGI_RE.match(r[0]) for r in rows):
        rows.sort(key=lambda r: (len(re.findall("[ㄱ-ㅁ]", r[0])), r[0]))
    out = {k: v for k, v in q.items() if k not in ("right", "wrongs")}
    out["opts"] = [r[0] for r in rows]
    out["ans"] = rows.index(right)
    out["optTraps"] = [r[1] for r in rows]
    return out


def normalize_problem(q, traps: List[str], has_passage: bool) -> dict:
    """문제 하나의 형식 검사. 어기면 ValueError(재시도 대상)."""
    if not isinstance(q, dict) or not set(PROB_KEYS) <= set(q.keys()):
        raise ValueError("문제 키가 출력 형식과 다릅니다")
    out = {k: q[k] for k in PROB_KEYS}
    for k in ("solve", "q", "why", "wn", "tip"):
        if not isinstance(q[k], str) or not q[k].strip():
            raise ValueError(f"{k}가 비었습니다")
        out[k] = q[k].strip()
    if q["level"] not in ("기본", "표준", "응용"):
        raise ValueError("level이 올바르지 않습니다")
    opts = q["opts"]
    if not (isinstance(opts, list) and len(opts) == 5 and all(isinstance(o, str) and o.strip() for o in opts)
            and len({o.strip() for o in opts}) == 5):
        raise ValueError("opts가 서로 다른 5개가 아닙니다")
    out["opts"] = [o.strip() for o in opts]
    if not isinstance(q["ans"], int) or isinstance(q["ans"], bool) or not 0 <= q["ans"] <= 4:
        raise ValueError("ans가 0~4가 아닙니다")
    if q["trap"] not in traps:
        raise ValueError("trap이 함정 이름에 없습니다")
    # optTraps는 결과 화면·진단용 덧붙임이라, 형식이 어긋나면 문제를 버리지 않고 알 수 있는 만큼만 남긴다
    ot = q["optTraps"]
    if not (isinstance(ot, list) and len(ot) == 5):
        print("problems optTraps 형식 어긋남 → 모두 null:", ot)
        ot = [None] * 5
    clean = []
    for i, t in enumerate(ot):
        t = t.strip() if isinstance(t, str) else None
        if t in ("", "null", "없음"):
            t = None
        if t is not None and (len(t) > 20 or t in VAGUE_MISTAKES):
            t = None                                   # 너무 길거나 뭉뚱그린 이름은 버린다(재시도까지는 안 함)
        clean.append(t)
    if clean[q["ans"]] is not None:
        print("problems optTraps 정답 칸 비움:", clean[q["ans"]])
        clean[q["ans"]] = None
    if q["trap"] not in clean:
        print("problems optTraps에 함정 선택지 없음:", q["trap"], clean)
    out["optTraps"] = clean
    h = q["hints"]
    if not (isinstance(h, list) and len(h) == 3 and all(isinstance(x, str) and x.strip() for x in h)):
        raise ValueError("hints가 3개가 아닙니다")
    out["hints"] = [x.strip() for x in h]
    out["passage"] = (q.get("passage") or "").strip() if isinstance(q.get("passage"), str) else ""
    if has_passage and not out["passage"]:
        raise ValueError("passage가 비었습니다")
    out["sub"] = q["sub"].strip() if isinstance(q.get("sub"), str) and q["sub"].strip() else None
    # 학습 단원: 팀원 채점과 같은 방식이라 목록 밖 값도 그대로 둔다. 비었거나 "null" 글자만 null로
    un = q.get("unitName")
    un = un.strip() if isinstance(un, str) else None
    out["unitName"] = None if not un or un.lower() in ("null", "none", "없음") else un
    # (a)~(e) 고르기: 선택지마다 표시가 하나씩이면 서로 달라야 하고, 그 표시는 지문이나 보기에 있어야 한다
    per_opt = [LABEL_RE.findall(o) for o in out["opts"]]
    if all(len(x) == 1 for x in per_opt):
        labels = [x[0] for x in per_opt]
        if len(set(labels)) < 5:
            raise ValueError("선택지가 같은 표시를 두 번 다룹니다")
        body = out["passage"] + (out["sub"] or "")
        if any(lb not in body for lb in labels):
            raise ValueError("선택지의 표시가 지문에 없습니다")
    # 밑줄 표시 [[ ]]는 지문·보기에만 둔다 (다른 칸에 섞이면 괄호만 지운다)
    for k in ("q", "why", "wn", "tip", "solve"):
        out[k] = out[k].replace("[[", "").replace("]]", "")
    out["opts"] = [o.replace("[[", "").replace("]]", "") for o in out["opts"]]
    out["hints"] = [h.replace("[[", "").replace("]]", "") for h in out["hints"]]
    return out


PROB_MODEL = "claude-opus-5-5"
# 생각하는 양. 12/16 비교(가린 채점): low는 수학·문학·독해에서 예전 방식과 품질이 같고 값은 절반쯤, 문법·어법에서는 품질이 떨어져 medium으로 둔다
GRAMMAR_RE = re.compile(r"문법|어법|품사|형태소|음운|문장 성분|맞춤법|띄어쓰기|높임|시제|피동|사동|활용|어미|조사|체언|용언|수식언|합성어|파생어"
                        r"|관계사|관계대명사|관계부사|선행사|분사|동명사|부정사|가정법|수동태|접속사|전치사|조동사|수 일치|도치|비교급|문장의 형식|5형식|grammar", re.I)


def _prob_effort(subject: str, *texts) -> str:
    return "medium" if subject != "MATH" and GRAMMAR_RE.search(" ".join(t or "" for t in texts)) else "low"


_prob_warm = {}                          # 과목 → 마지막으로 규칙을 캐시한 때
_prob_warm_lock = threading.Lock()


def _prob_system(subject: str) -> list:
    text = fill_template(PROB_SYSTEM, {"unitRule": UNIT_RULE, "unitGuide": UNIT_GUIDES[subject]})
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def _warm_prob_cache(subject: str, system: list):
    """5문제를 동시에 부르면 서로의 캐시를 못 쓴다 → 먼저 규칙만 한 번 올려 둔다(1~2초). 캐시는 5분 가고, 실패해도 문제 만들기는 그대로 한다"""
    with _prob_warm_lock:
        if time.time() - _prob_warm.get(subject, 0) < 240:
            return
        try:
            ai_call("problems 캐시", model=PROB_MODEL, max_tokens=0, timeout=15.0, output_config={"effort": "low"},
                    system=system, messages=[{"role": "user", "content": "준비"}])
            _prob_warm[subject] = time.time()
        except Exception as e:
            print("problems 캐시 준비 실패(그냥 진행):", e)


def _prob_call(system: list, prompt: str, max_tokens: int, timeout: float, label: str = "problems", effort: str = "medium"):
    response = ai_call(label,
        model=PROB_MODEL, max_tokens=max_tokens, timeout=timeout,
        output_config={"effort": effort}, system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    if response.stop_reason == "refusal":
        raise HTTPException(status_code=502, detail="AI가 문제 만들기를 거절했습니다")
    raw = "".join(b.text for b in response.content if b.type == "text")
    return raw, response.stop_reason, response.usage


def _verify(qs: List[dict], model: str = "claude-haiku-5-5") -> List[int]:
    """다른 AI가 정답·해설 없이 풀어 본 번호. 실패하면 모두 -1"""
    probs = [{"passage": q["passage"], "sub": q["sub"], "q": q["q"], "opts": q["opts"]} for q in qs]
    try:
        response = ai_call("problems 검증",
            model=model, max_tokens=8000, timeout=60.0, output_config={"effort": "medium"},
            messages=[{"role": "user", "content": fill_template(VERIFY_USER, {"problems": json.dumps(probs, ensure_ascii=False)})}],
        )
        raw = "".join(b.text for b in response.content if b.type == "text")
        ans = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])["answers"]
        return [a if isinstance(a, int) else -1 for a in ans][:len(qs)] + [-1] * (len(qs) - len(ans))
    except Exception as e:
        print("problems 정답 검증 실패:", e)
        return [-1] * len(qs)


def _wrong_keys(qs: List[dict]) -> List[int]:
    """정답이 의심되는 문제 번호(0부터). haiku와 다르면 sonnet이 다시 풀고, 둘 다 다를 때만 의심한다(haiku가 틀린 때 멀쩡한 문제를 버리지 않게)"""
    picked = _verify(qs)
    diff = [i for i, q in enumerate(qs) if picked[i] != q["ans"]]
    if not diff:
        return []
    second = _verify([qs[i] for i in diff], "claude-sonnet-5-5")
    print("problems 검증 불일치:", [(i, f"haiku {picked[i]} / sonnet {b} / 정답 {qs[i]['ans']}") for i, b in zip(diff, second)])
    return [i for i, b in zip(diff, second) if b != qs[i]["ans"]]


@router.post("/problems")
def problems(data: ProblemsReq):
    import random
    from concurrent.futures import ThreadPoolExecutor
    if data.subject not in ("KOREAN", "ENGLISH", "MATH") or data.purpose not in PROB_PURPOSES:
        raise HTTPException(status_code=400, detail="과목 또는 목적 코드가 올바르지 않습니다")
    traps = [t.strip() for t in data.trapNames if t and t.strip()]
    if len(traps) != 3:
        raise HTTPException(status_code=400, detail="함정 이름은 3개여야 합니다")
    if not 1 <= data.count <= 5:
        raise HTTPException(status_code=400, detail="문제 수는 1~5개입니다")
    brief = {k: data.conceptBrief.get(k) for k in ("title", "lead", "steps", "example") if k in data.conceptBrief}
    base = {
        "subject": data.subject, "topic": data.topic, "area": data.area, "planType": data.planType,
        "grade": data.grade, "purpose": data.purpose, "trapNames": " / ".join(traps),
        "conceptBrief": json.dumps(brief, ensure_ascii=False),
        "sourceProblems": json.dumps(data.sourceProblems, ensure_ascii=False) if data.sourceProblems else "없음",
        "hasPassage": "true" if data.hasPassage else "false",
    }
    system = _prob_system(data.subject)
    usage = {"input": 0, "output": 0}

    def add_usage(u):
        usage["input"] += u.input_tokens + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0); usage["output"] += u.output_tokens

    pool = PROB_TOPICS.get(data.subject)
    topics = random.sample(pool, 5) if data.hasPassage and pool else None
    shapes = random.sample(PROB_SHAPES, 5) if topics else None

    def one(no: int, level: str, trap: str, ans: int, ask: str) -> dict:
        """지정한 한 문제. 형식·지정이 어긋나면 한 번 더"""
        extra = f" / 소재: {topics[no - 1]} / 글의 짜임: {shapes[no - 1]}" if topics else ""
        prompt = fill_template(PROB_USER, {**base, "count": "1",
            "assign": f"{no}번 문제 / 난이도 {level} / 함정 {trap} / 묻는 것: {ask}{extra}"})
        effort = _prob_effort(data.subject, data.topic, brief.get("title"), ask)
        last_err = "알 수 없음"
        for _ in range(2):
            raw, stop, u = _prob_call(system, prompt, 8000, 120.0, f"problems #{no}", effort)
            add_usage(u)
            if stop == "max_tokens":
                last_err = "max_tokens"; continue
            try:
                got = {**json.loads(raw[raw.index("{"):raw.rindex("}") + 1])["qs"][0], "level": level}   # 난이도는 지정한 값
                q = normalize_problem(place_options(got, ans), traps, data.hasPassage)
                if q["trap"] != trap:
                    raise ValueError("지정한 함정과 다릅니다")
                return {**q, "area": data.area}
            except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
                last_err = str(e); print("problems 검증 실패:", e)
        raise HTTPException(status_code=502, detail=f"문제 형식이 맞지 않습니다: {last_err}")

    if data.purpose in ("CHECK", "EXAMPLE", "SIMILAR") and data.count == 5:   # SIMILAR도 카드의 plan이 틀린 문제 유형으로 설계돼 있다
        plan = data.plan if data.plan and len(data.plan) == 5 else None
        if plan is None:                       # plan이 없는 예전 카드: 기본 배치(묻는 것은 AI에게 맡긴다)
            plan = [{"level": lv, "trap": traps[i % 3], "ask": "다른 문제와 겹치지 않게 이 주제의 다른 내용"} for i, lv in enumerate(PLAN_LEVELS)]
        answers = random.sample(range(5), 5)   # 정답 번호는 코드가 섞는다
        specs = [(i + 1, p["level"], p["trap"], answers[i], p["ask"]) for i, p in enumerate(plan)]
        _warm_prob_cache(data.subject, system)
        ctxs = [contextvars.copy_context() for _ in specs]   # 요청의 AI 사용량 합계를 스레드에서도 이어 쓴다
        with ThreadPoolExecutor(5) as ex:
            qs = list(ex.map(lambda c, sp: c.run(one, *sp), ctxs, specs))
        bad = _wrong_keys(qs)
        for i in bad:                            # 정답이 의심되는 문제만 한 번 다시 만들고, 새 문제도 검증한다
            print(f"problems 정답 의심 {i} → 다시 만듦")
            qs[i] = one(*specs[i])
        still = [bad[k] for k in _wrong_keys([qs[i] for i in bad])] if bad else []
        return {"qs": qs, "verifyMismatch": still, "usage": usage}

    # SIMILAR·REVIEW 또는 5개가 아닌 묶음: 한 번에 count개
    prompt = fill_template(PROB_USER, {**base, "count": str(data.count), "assign": "없음"})
    last_err = "알 수 없음"
    for _ in range(2):
        raw, stop, u = _prob_call(system, prompt, 12000, 180.0)
        add_usage(u)
        if stop == "max_tokens":
            last_err = "max_tokens"; continue
        try:
            got = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])["qs"]
            if not isinstance(got, list) or len(got) != data.count:
                raise ValueError("문제 수가 다릅니다")
            spots = random.sample(range(5), 5)
            qs = [{**normalize_problem(place_options(q, spots[i % 5]), traps, data.hasPassage), "area": data.area} for i, q in enumerate(got)]
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
            last_err = str(e); print("problems 검증 실패:", e); continue
        return {"qs": qs, "verifyMismatch": _wrong_keys(qs), "usage": usage}
    raise HTTPException(status_code=502, detail=f"문제 형식이 맞지 않습니다: {last_err}")
