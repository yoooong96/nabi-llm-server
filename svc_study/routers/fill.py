import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List
from ..common.ai import ai_call

router = APIRouter()


FILL_SYSTEM = "너는 학생이 한 번에 적은 공부 글을 과목별 교재 칸으로 나눠 옮겨 적는 도우미다.\n칸에 옮겨 적기만 한다. 계획을 짜거나 조언하지 않는다."

FILL_USER = """[입력]
- 플랜 종류: {{planType}}
- 대상 과목: {{subjects}} (KOREAN 국어, ENGLISH 영어, MATH 수학)
- 기본 과목: {{fallbackSubject}} (과목을 알 수 없는 줄에 쓴다)
- 적은 글: {{text}}

[규칙]
1. 글에서 교재·자료·인강을 한 개씩 줄로 나눈다. "수특 문학이랑 독서", "수1 수2 기출"처럼 한 시리즈의 여러 권·여러 과목을 함께 적었으면 권마다 줄을 나누고 앞의 시리즈 이름을 붙인다(예: "수특 문학", "수특 독서"). 글에 없는 교재, 범위, 시간을 만들지 않는다.
2. subject는 KOREAN, ENGLISH, MATH 중 하나다. 글에 과목 이름이 적혀 있으면 그 과목으로 하고, 적혀 있지 않아도 교재·자료 이름으로 과목이 분명하면 그 과목으로 한다(예: 문학·비문학·화법과 작문은 KOREAN, 영어 본문·단어장은 ENGLISH, 쎈·수학 인강은 MATH). 과목을 판단할 근거가 전혀 없을 때만 기본 과목으로 한다. 대상 과목이 아닌 과목의 줄도 빼지 않고 그대로 적는다(걸러 내는 일은 시스템이 한다).
3. title은 글에 적힌 교재·자료·인강의 이름이다. "비문학 인강", "수학 인강"처럼 분야와 종류만 적혀 있어도 그 표현을 이름으로 쓴다. 오탈자와 띄어쓰기만 고친다. 글에 이름으로 쓸 표현이 전혀 없을 때만 null이다.
4. bookKind는 교과서·개념서, 문제집, 프린트, 인강 중 글에서 판단한 것이다. 모르면 교과서·개념서로 한다.
5. range는 글에 적힌 단원·쪽수·강·Day 범위를 "1~3단원", "p.20~80"처럼 적는다. 글에 없으면 null이다. 계산하거나 보태지 않는다. "1~30강 하고", "p.1~120 풀 거임", "풀고 있음"처럼 앞으로 하거나 하는 중인 범위는 range이다. progress는 항상 null로 둔다(학생 화면에 진도 칸이 없다). "2단원까지 함", "12강까지 들음"처럼 이미 끝낸 곳을 말한 부분은 leftovers에 교재 이름을 붙여 적는다(예: "강민철 기출분석 인강 12강까지 들음"). "뉴런 수1 다 들었고"처럼 다 끝낸 교재는 줄로 만들지 않고 leftovers에만 적는다.
6. 주당 시간은 글의 표현만 숫자로 옮긴다. "주 3회 1시간"은 timesPerWeek 3, minutesPerTime 60이고, "매일 30분"은 7과 30이다. 글에 없으면 둘 다 null이다. 두 수를 곱하지 않는다.
7. 끝낼 날, 인강 요일, 하루 분량, 플랜에 바라는 점처럼 교재 칸에 들어가지 않는 말은 줄로 만들지 않고 leftovers의 text에 적는다. 알아볼 수 없는 부분도 같다. text는 혼자 읽어도 뜻이 통하게 그 말이 가리키는 교재·과목 이름까지 한 덩어리로 적는다(예: "1월에 나오면" 대신 "수특은 1월에 나오면 할 예정", "하루에 Day 1개씩" 대신 "워드마스터 하루에 Day 1개씩"). 글에 있는 말만 쓰고 새 내용을 보태지 않는다. 그 말이 어느 과목에 관한 것인지 글에서 분명하면 subject에 KOREAN, ENGLISH, MATH 중 하나를 적고, 분명하지 않거나 모든 과목에 해당하면 null이다.
8. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"rows":[{"subject":"KOREAN, ENGLISH, MATH 중 하나","bookKind":"교과서·개념서, 문제집, 프린트, 인강 중 하나","title":"문자열 또는 null","range":"문자열 또는 null","progress":"문자열 또는 null","timesPerWeek":정수 또는 null,"minutesPerTime":정수 또는 null}],"leftovers":[{"text":"문자열","subject":"KOREAN, ENGLISH, MATH 중 하나 또는 null"}]}
- 줄이 없으면 rows는 빈 배열 []이고 leftovers도 없으면 빈 배열 []이다.
- 값이 없는 칸은 키를 빼지 말고 null로 쓴다. 정해진 키 외의 키는 쓰지 않는다."""


class Fill(BaseModel):
    planType: str
    subjects: List[str]
    fallbackSubject: str
    text: str


@router.post("/fill")
def fill(data: Fill):
    prompt = (
        FILL_USER
        .replace("{{planType}}", data.planType)
        .replace("{{subjects}}", ", ".join(data.subjects))
        .replace("{{fallbackSubject}}", data.fallbackSubject)
        .replace("{{text}}", data.text)  # 학생 글은 맨 마지막에 바꾼다
    )
    try:
        response = ai_call("fill",
            model="claude-haiku-5-5",
            max_tokens=8000,                 # 답 전에 생각하는 토큰까지 들어간다 (긴 글은 4000 안팎)
            system=FILL_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = "".join(b.text for b in response.content if b.type == "text")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="AI 응답이 JSON이 아닙니다")
    # 진도는 화면에 칸이 없어 숨은 값이 된다. 바라는 점(leftovers)으로만 받는다
    for r in (parsed.get("rows") or []) if isinstance(parsed, dict) else []:
        if isinstance(r, dict):
            r["progress"] = None
    return parsed
