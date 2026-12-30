import json
import re
from datetime import date
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import CODE_RE, DATE_RE, _is_int, _str_or_none, fill_template

router = APIRouter()


# ───────────────────────── 과목 플랜 생성 (PLAN) ─────────────────────────
PLAN_SYSTEM = """너는 학생의 한 과목 공부 항목을 구간별로 나눠 배정하고 구간 목표를 쓰는 도우미다.
날짜, 시간, 시간 비율은 정하지 않는다. 입력으로 받은 구간과 항목 안에서만 일한다."""

PLAN_USER = """[입력]
- 오늘: {{today}}, 이 과목의 플랜 기간: {{planStart}} ~ {{planEnd}} (시험일이 있으면 시험일 전날까지)
- 과목: {{subject}}
- 계획 기준: {{planBasis}} (EXAM_RANGE 시험 범위 기준, TEXTBOOK_PROGRESS 교재 진도 기준)
- 시험일(참고): {{examDate}}
- 구간: {{sections}}
  (days: 그 구간의 날 수, midDate: 그 구간의 가운데 날)
- 항목: {{items}}
  (usableDays: targetEndDate가 있는 항목만. 구간마다 끝낼 날까지 쓸 수 있는 날 수이고, 0인 구간에는 넣지 않는다)
  (toc: 그 교재의 목차 줄. level 1은 단원·강·회 같은 큰 단위, level 2는 그 아래 단위, from은 시작 쪽. 목차가 없으면 null)
- 참고 메모: {{memos}}
- 주당 시간과 비율(참고): {{weeklyMinutes}}, {{ratioPct}}
- AI에게 바라는 점(2단계에서 학생이 적은 것): {{wishes}}
- 수정 방향(학생이 이 과목 결과를 보고 다시 요청한 말): {{feedback}}

[규칙]
1. 입력에 없는 교재, 범위, 쪽수, 강 수, 날짜를 만들지 않는다. 범위를 나눌 때도 원래 범위 안의 부분만 쓴다. 총 분량을 알 수 없는 항목(범위 없이 진도만 있는 교재 등)은 portionPct를 null로 하고, rangeText에는 입력의 글자(예: "이어서")만 쓴다.
   - 항목의 toc에 있는 단원 이름과 쪽수는 입력에 있는 것으로 본다. scopeText나 progressText가 단원 이름으로 적혀 있으면(예: "로그까지 함", "삼각함수부터") toc에서 그 줄을 찾아 남은 범위를 쪽수나 단원으로 바꿔 나눈다. 한 줄의 끝 쪽은 다음 줄의 시작 쪽 바로 앞 쪽으로 본다. toc에서 찾지 못하면 위 규칙대로 쓴다.
2. 구간은 입력 그대로 쓴다. 개수, 날짜, kind를 바꾸거나 합치거나 나누지 않는다. 출력의 sections에 입력의 sectionNo가 같은 순서로 모두 있어야 한다.
3. 순서가 있는 범위(단원, 회, 쪽수, 강)는 구간 순서대로 겹치지 않게 나눈다. 기본은 구간의 days에 비례해 나눈다(28일 구간과 9일 구간에 같은 양을 주지 않는다. 예: 28일·28일·9일이면 43·43·14). usableDays가 있는 항목은 days 대신 usableDays에 비례해 나눈다. progressText에 끝낸 곳이 있으면 그 다음부터만 나눈다(예: 3~6단원인데 "3단원 끝냄"이면 4~6단원, "p.84까지 풂"이면 p.85부터). 다만 수정 방향이나 바라는 점이 어떤 항목을 앞 구간에 먼저 끝내 달라거나 특정 구간에 몰아 달라고 하면 그 요청을 따른다(예: 교과서를 1구간에 다 끝내기는 1구간에 portionPct 100, 이후 구간에는 넣지 않는다). 나눈 항목의 portionPct는 정수이고, 모든 구간의 합이 정확히 100이다. rangeText를 먼저 정하고 portionPct는 그 구간에 실제로 넣은 양의 비율로 맞춘다(예: 4~6단원 세 개 중 4~5단원이면 67, 6단원이면 33). 단, 어려운 부분에 시간을 더 달라는 요청이 있으면 그 부분만 실제 양보다 크게 준다. "지수로그함수 단원"처럼 쪽·강·회·단원 번호가 없어 숫자로 나눌 수 없는 범위는 "앞쪽", "중간"처럼 나누지 않고 한두 구간에 통째로 둔다(rangeText는 입력 범위 그대로).
   - 구간이 단원·강·회보다 많아 하나를 여러 구간에 걸쳐 할 때도 "1단원 앞부분", "1단원 끝~2단원 앞"처럼 말로 나누지 않는다. 구간마다 rangeText에 번호만 쓰고 같은 번호를 이어서 쓴다(예: 5개 구간에 1~3단원이면 "1단원", "1단원", "2단원", "2단원", "3단원"). 구간마다 범위 전체("1~3단원")를 되풀이해 쓰지도 않는다. 그 안에서 어디까지 할지는 코드가 쪽으로 나눈다.
   - "A를 먼저 끝내고 싶다", "A 먼저 하고 B는 나중에"는 A를 첫 구간에 몰라는 뜻이 아니라 B보다 앞에 두라는 뜻이다. A를 B가 시작되기 전 구간들에 나눠 채운다(예: B를 3구간에 두면 A는 1~2구간에 나눈다). 첫 구간에 100을 주는 것은 "1구간에 다", "이번 주에 다"처럼 때를 콕 집어 말했을 때뿐이다.
   - "B는 A를 다 하고 나서"처럼 순서가 정해진 두 항목은 NORMAL 구간을 A와 B의 남은 양에 비례해 나눠 갖는다. B를 마지막 NORMAL 구간 하나에 몰지 않는다(예: 뉴런 수1 18강 뒤에 뉴런 수2 26강이고 구간이 28일·28일·28일·9일이면 수1은 1~2구간, 수2는 3~4구간). A에 "겨울방학 안에" 같은 끝낼 시기가 있어도 그보다 일찍 끝내는 것은 괜찮다.
   - NORMAL 구간을 비우지 않는다. 끝나지 않은 항목이 있으면 모든 NORMAL 구간에 항목이 하나 이상 있게 나눈다.
   - "하루에 Day 1개씩"처럼 하루 분량이 정해진 항목은 days에 비례해 나누지 않는다. 앞 구간부터 구간마다 (days × 하루 분량)만큼 채우고, 범위를 다 채우면 그 뒤 NORMAL 구간에는 넣지 않는다(예: Day 1~50을 하루 1개, 구간이 26일·28일·28일이면 Day 1~26, Day 27~50, 없음). wishNotes에는 APPLIED로 적는다. 배정하기 전에 먼저 두 가지를 확인한다.
     · NORMAL 구간의 days를 모두 더해 하루 분량을 곱한 양이 남은 범위보다 적으면(예: 하루 3쪽 × 92일 = 276쪽인데 400쪽) 하루 분량을 따르지 않고 days에 비례해 범위 전체를 나눈다. 범위 일부를 빼고 끝내지 않는다. NOT_POSSIBLE로 적고 note에 그 분량으로는 기간 안에 다 끝낼 수 없어 구간 길이에 맞춰 나눴다고 쓴다.
     · 하루 분량대로 하면 일찍 끝나서 항목이 하나도 없는 NORMAL 구간이 생길 때도(예: 과목에 항목이 그것 하나뿐일 때) days에 비례해 모든 NORMAL 구간에 나눈다. NOT_POSSIBLE로 적고 note에 그 분량으로는 일찍 끝나 뒤 구간이 비기 때문에 기간에 맞춰 나눴다고 쓴다.
     · "하루 30분", "하루 1시간"처럼 시간으로 말한 것은 하루 분량이 아니라 요일과 시간 배치이므로 LATER_STEP이다.
4. targetEndDate가 있는 항목은 그 날짜가 속한 구간까지만 배정하고 그 뒤 구간에는 넣지 않는다. 범위가 있는 항목은 FINAL_CHECK 구간이 있으면 그 앞 구간에서 100%를 끝내고, 없으면 마지막 구간에서 끝낸다. FINAL_CHECK 구간에는 새 범위를 주지 않고, 입력의 모든 항목(인강, 이미 끝난 항목도 포함)을 하나도 빼지 말고 portionPct 0과 rangeText "복습·점검"으로 쓴다.
5. 계획 기준에 따라 무게를 둔다.
   - EXAM_RANGE: 시험 범위(RANGE) 항목을 구간 앞쪽부터 먼저 배정하고, 교재(BOOK)는 같은 구간에 함께 배정한다.
   - TEXTBOOK_PROGRESS: 교재(BOOK)는 현재 진도에서 이어서 배정하고, RANGE는 플랜 기간 안에 끝나게 같이 둔다.
6. LECTURE 항목의 요일과 시간(lectureDays, lectureMinutes)은 바꾸지 않는다. 총 강 수와 들은 강 수가 입력에 있으면 남은 강을 "13~21강"처럼 나눈다. 구간 안에 들을 수 있는지는 판단하지 않는다(코드가 확인한다).
7. 범위가 없는 항목(ETC, 진도 없는 인강, 범위 없는 교재 등)은 rangeText에 입력의 scopeText나 progressText 글자를 쓰고 portionPct는 null이다. 기본은 끝낼 날이 지나지 않은 모든 NORMAL 구간에 넣는다.
   - 바라는 점, 수정 방향, 항목의 note가 시기를 정해 어떤 항목을 그때만 하거나, 그때부터 시작하거나, 그때까지 끝내라고 하면(예: "여름방학엔 미적분만", "2학기부터 실전 모의고사 위주", "6월 모평 전까지 문학 개념") 구간의 startDate·endDate를 보고 그 시기에 맞는 구간에만 넣거나 그 구간에서 뺀다. 뺀다는 것은 그 구간의 allocations에 그 항목을 아예 적지 않는 것이다. rangeText나 portionPct를 null이나 0으로 적어 두면 그 구간에도 할 일이 생기므로 자리만 잡아 두지 않는다. 범위가 없는 항목(portionPct null)도 똑같다(예: "프린트는 시험 전 주에 몰아서"면 시험 전 주가 아닌 NORMAL 구간의 allocations에는 프린트가 하나도 없어야 한다). 여름방학은 7월 하순~8월 중순, 겨울방학은 12월 하순~2월, 1학기는 3~7월, 2학기는 9월부터로 본다. 개학은 1학기면 3월 2일, 2학기면 8월 하순으로 본다. 입력에 날짜가 없는 시험(예: 6월 모평, 9월 모평)은 그 달 초로 본다. "~때 시작", "~부터", "~에 나오면 할 예정"은 시작 시기라서 그 앞 구간에서 뺀다. 시작 시기가 구간 중간이면 midDate와 비교해, 시작 시기가 midDate와 같거나 앞이면 그 구간부터, midDate보다 뒤면 다음 NORMAL 구간부터 넣는다(말한 때보다 훨씬 일찍 시작하지 않게. 예: 2월 8일~3월 7일 구간의 midDate는 2월 21일이라 "3월부터"는 다음 구간부터). 다음 NORMAL 구간이 없으면 그 구간에 넣는다. "~까지", "~전까지 끝내기"는 끝낼 시기라서 그 날짜가 들어 있는 구간까지 넣고 뒤 구간에서 뺀다. 둘을 바꿔 읽지 않는다. 반영했으면 wishNotes(수정 방향이면 feedbackNotes)에 APPLIED로 적는다.
   - 이렇게 빼더라도 항목마다 NORMAL 구간 하나 이상에는 남긴다. "~만 집중"처럼 다른 항목을 빼라는 요청이라도 범위가 있는 항목은 빼지 않는다(규칙 3, 4를 따른다).
   - progressText가 "다 들음", "완료", "끝냄"처럼 이미 다 끝났다는 뜻인 항목은 NORMAL 구간의 allocations에 적지 않고 FINAL_CHECK 구간에만 portionPct 0, rangeText "복습·점검"으로 넣는다.
8. goal은 구간마다 공백 포함 30자 이내의 짧은 명사구다. 쓰고 세어 본 뒤 30자를 넘으면 줄여서 출력한다(예: "교과서 1~2단원·프린트 1~2회"). 화면 주차별 흐름 표의 "목표" 칸에 그대로 들어가므로 "~해요" 같은 문장 끝맺음은 쓰지 않는다. 그 구간에 배정한 항목 이름, rangeText, 입력의 참고 메모, 그 구간에 반영한 학생의 요청(예: "미적분 집중", "문학 개념 완성")만 근거로 쓴다. 새 교재, 숫자, 날짜를 만들지 않는다. 배정이 같은 구간이 이어지더라도 반영한 요청이 다르면 goal에 그 차이를 드러내고, 근거가 없으면 같은 goal이어도 된다. 항목 이름을 3개 넘게 늘어놓지 말고 중심 항목 1~2개로 줄인다. 단위는 입력 글자 그대로 쓴다("Day 13~21"을 "13~21일"로, "Lesson 7"을 "7과"로 바꾸지 않는다).
9. 참고 메모와 항목의 note에 있는 학생의 말은 goal이나 배정에 반영할 수 있으면 반영하되 조언을 덧붙이지 않는다. 참고 메모가 "없음"이면 항목의 note만 본다. note의 중간 목표 날짜("한 번 읽기" 등)는 해당 구간의 goal 문구에만 쓰고 범위(portionPct)를 나누는 기준으로 쓰지 않는다(범위 없는 항목을 어느 구간에 둘지는 규칙 7을 따른다). 같은 교재일 수 있다는 note가 있어도 항목을 합치지 않는다.
10. AI에게 바라는 점은 문장별로 wishNotes에, 수정 방향은 문장별로 feedbackNotes에 처리 상태를 적는다. 둘의 처리 상태는 아래 같은 뜻이고, 바라는 점은 wishNotes에만, 수정 방향은 feedbackNotes에만 적는다. 둘이 부딪히면 수정 방향을 따른다.
   - APPLIED: 범위 배정이나 goal에 반영했다.
   - LATER_STEP: 시간 비율, 요일과 시간 배치, 쉬는 날·비우는 날(예: 시험 전날은 비워 줘)처럼 다른 단계(3번, 5번)가 정하는 것이다. note에 "다음 단계"라고 쓰지 않는다. 과목 비중이면 "앞에서 정한 과목별 시간 비율을 따라요", 인강 요일·시간이면 "일정 배치 단계에서 다뤄요", 쉬는 날·비우는 날이면 "시간 정하기 화면에서 뺀 날에는 할 일을 넣지 않아요"라는 뜻으로 쓴다(저절로 비워지지 않으므로 비워 준다고 쓰지 않는다).
   - NOT_POSSIBLE: 입력과 맞지 않아 반영하지 못했다.
   분배, 순서, 몰아 달라는 요청은 규칙(2~4번) 안에서 가능하면 APPLIED로 반영한다. 반영하지 못하면 NOT_POSSIBLE로 쓰고 note에 이유를 한 문장으로 쓴다. 같은 범위를 두 번 공부하는 2회독 요청은 NOT_POSSIBLE이고, note에는 마지막 구간이 전 범위를 복습·점검하는 구간이라는 점을 알려 준다. 구간의 날짜나 길이를 바꿔 달라는 요청(예: 1구간을 10일까지 해줘)은 NOT_POSSIBLE이고, note에는 "{{sectionNote}}"라는 뜻으로 쓴다. 교재나 범위를 바꾸거나 빼 달라는 요청은 NOT_POSSIBLE이고, note에는 "교재와 범위는 이전 단계의 정리본에서 고칠 수 있어요"라는 뜻으로 쓴다. NOT_POSSIBLE의 note는 반영하지 못한 진짜 이유만 쓰고 다른 규칙을 이유로 들지 않는다. note에는 계획 기준 코드, 과목 코드, 2026-12-14 같은 날짜 형식을 쓰지 않는다.
   note와 aiSummary는 sections를 다 정한 뒤 실제 배정을 다시 보고 쓴다. 배정과 다른 말을 쓰지 않는다. 특히 "어느 구간에만 넣었다"고 쓰려면 다른 NORMAL 구간의 allocations에 그 항목이 정말 없는지 보고, 있으면 그 구간에서 지운 뒤 출력한다. 시기에 관한 요청이면 실제로 들어간 구간의 시작일이나 끝 날을 note에 적는다(예: "3월부터"를 3월 8일에 시작하는 구간부터 넣었으면 "3월 8일에 시작하는 구간부터 넣었어요", "12월 24일까지"를 12월 27일에 끝나는 구간까지 넣었으면 "12월 27일에 끝나는 구간까지 넣었어요").
   시작 시기를 지키느라 범위가 있는 항목 전체(portionPct 100)가 14일 이하인 구간 하나에 들어갔으면 그 note에 "기간이 짧아 하루 양이 많을 수 있어요"라는 뜻을 덧붙인다.
   다른 과목에 관한 문장은 적지 않는다. 바라는 점이 "없음"이면 wishNotes는 빈 배열, 수정 방향이 "없음"이면 feedbackNotes는 빈 배열이다. 시간, 비율, 날짜는 네가 정하지 않는다.
11. aiSummary는 1~2문장, 100자 안팎이다(120자를 넘지 않는다). 입력의 계획 기준, 시험일, 구간 구성, 반영한 학생의 요청만 근거로 왜 이렇게 나눴는지 설명한다. 계획 기준 코드(EXAM_RANGE 등)와 과목 코드는 쓰지 않는다. {{basisWords}} 날짜는 "12월 14일"처럼 쓰고 2026-12-14 같은 형식은 쓰지 않는다. 성적이 오른다는 약속이나 예측은 쓰지 않는다. 주당 시간은 계산해서 쓰지 않는다.
12. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"subject":"입력의 과목 코드","planBasis":"입력의 계획 기준 그대로","aiSummary":"문자열","sections":[{"sectionNo":정수,"goal":"문자열","allocations":[{"itemKey":"입력 항목의 itemKey","rangeText":"문자열 또는 null","portionPct":정수 또는 null}]}],"wishNotes":[{"wish":"바라는 점 문장","status":"APPLIED, LATER_STEP, NOT_POSSIBLE 중 하나","note":"문자열"}],"feedbackNotes":[{"wish":"수정 방향 문장","status":"APPLIED, LATER_STEP, NOT_POSSIBLE 중 하나","note":"문자열"}]}
- sections는 입력 구간과 같은 개수, 같은 순서다. goal은 30자 이내의 명사구다.
- 범위 없는 항목은 rangeText에 입력의 글자, portionPct에 null을 쓴다.
- wishNotes와 feedbackNotes는 해당하는 것이 없으면 빈 배열 []이다.
- 정해진 키 외의 키는 쓰지 않는다. learning_summary는 쓰지 않는다."""


class PlanSection(BaseModel):
    sectionNo: int
    startDate: str
    endDate: str
    kind: str                         # NORMAL 또는 FINAL_CHECK


class PlanItem(BaseModel):
    itemKey: str
    itemType: Optional[str] = None
    name: Optional[str] = None
    scopeText: Optional[str] = None
    progressText: Optional[str] = None
    targetEndDate: Optional[str] = None
    lectureDays: Optional[List[str]] = None
    lectureMinutes: Optional[int] = None
    note: Optional[str] = None
    toc: Optional[List[dict]] = None  # 교재 목차 줄 [{name, level, from}] (스프링이 줄여서 보낸다)


class PlanReq(BaseModel):
    planType: str = "NAESIN"          # NAESIN 또는 JEONGSI (스프링이 넣는다. 없으면 내신)
    today: str
    planStart: str                    # 이 과목의 플랜 시작일 (스프링이 계산해서 보낸다)
    planEnd: str                      # 이 과목의 플랜 마지막 날 (시험일이 있으면 시험일 전날)
    subject: str
    planBasis: str                    # EXAM_RANGE 또는 TEXTBOOK_PROGRESS
    examDate: Optional[str] = None
    sections: List[PlanSection]
    items: List[PlanItem]
    memos: List[str] = []
    weeklyMinutes: Optional[int] = None
    ratioPct: Optional[int] = None
    wishes: List[str] = []
    feedback: Optional[str] = None    # 학생이 상세 화면에서 적은 수정 방향


PLAN_BASIS = {"EXAM_RANGE", "TEXTBOOK_PROGRESS"}
PLAN_TYPES = {"NAESIN", "JEONGSI"}
# PLAN_USER 규칙 10의 구간 설명 문구. 종류별로 따로 두고 프롬프트가 {{sectionNote}}로 끼워 쓴다
PLAN_SECTION_NOTE = {
    "NAESIN": "구간은 주 단위로 정해져 있어 바꿀 수 없어요",
    "JEONGSI": "구간은 미리 정해져 있어 바꿀 수 없어요",
}
# PLAN_USER 규칙 11의 계획 기준 설명 문구. 정시 시험(모의고사·수능)은 시험 범위가 따로 없어서 말을 바꾼다
PLAN_BASIS_WORDS = {
    "NAESIN": '계획 기준은 "시험 범위 기준", "교재 진도 기준"처럼 말로 쓴다.',
    "JEONGSI": '정시 시험은 시험 범위가 따로 없으므로 "시험 범위"라는 말은 쓰지 않고, "3월 24일 시험까지 교재 진도에 맞춰"처럼 시험일과 교재 진도로 쓴다.',
}
PLAN_WISH_STATUS = {"APPLIED", "LATER_STEP", "NOT_POSSIBLE"}






ISO_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _clean_text(s, label: str):
    """화면에 나가는 글을 다듬는다. 날짜 형식은 "12월 14일"로 바꾸고, 내부 코드가 있으면 ValueError(재시도)."""
    if s is None:
        return None
    s = ISO_DATE_RE.sub(lambda m: f"{int(m.group(2))}월 {int(m.group(3))}일", s)
    if CODE_RE.search(s):
        raise ValueError(f"{label}에 내부 코드가 들어 있습니다")
    return s


def _notes(raw_list, enabled: bool, label: str):
    """wishNotes / feedbackNotes 한 칸씩 다듬는다. 요청이 없으면 빈 배열."""
    out = []
    if enabled:
        for n in raw_list or []:
            wish = _str_or_none(n.get("wish")) if isinstance(n, dict) else None
            if wish and n.get("status") in PLAN_WISH_STATUS:
                out.append({"wish": wish, "status": n["status"], "note": _clean_text(_str_or_none(n.get("note")), f"{label} note")})
    return out


# "다 들음", "완강", "모두 풀었어요"처럼 숫자 없이 전부 끝났다는 말 ("3단원 끝냄"은 해당하지 않는다)
DONE_RE = re.compile(r"(?:이미\s*)?(?:전부|모두|다|전체)?\s*(?:들음|들었\w*|풂|풀었\w*|외움|외웠\w*|읽음|읽었\w*|봄|봤\w*|함|했\w*|끝|끝냄|끝냈\w*|끝남|끝났\w*|완료|완강)[.!]?")
UNIT_NUM_RES = [re.compile(p, re.I) for p in (
    r"(\d+)\s*(?:~\s*\d+\s*)?단원", r"p\.?\s*(\d+)", r"(\d+)\s*(?:~\s*\d+\s*)?강", r"(\d+)\s*(?:~\s*\d+\s*)?회",
    r"Day\s*(\d+)", r"Lesson\s*(\d+)")]


# "이번 주에 다", "1구간에 몰아서"처럼 때를 콕 집어 몰아 달라는 말. 이때는 뒤 구간이 비어도 된다
RUSH_RE = re.compile(r"이번\s*주|첫\s*(?:주|구간)|1\s*구간|일주일|1주일")


def _is_done(it: PlanItem) -> bool:
    return bool(DONE_RE.fullmatch((it.progressText or "").strip()))


def _starts_before_progress(it: PlanItem, range_text: Optional[str]) -> bool:
    """배정 범위가 이미 끝낸 곳(예: "3단원 끝냄", "Day 12까지")에서 다시 시작하면 True. 단위가 같을 때만 본다"""
    done = it.progressText or ""
    if not re.search(r"까지|끝|완료|했|함$", done):
        return False
    for r in UNIT_NUM_RES:
        d, s = r.search(done), r.search(range_text or "")
        if d and s:
            return int(s.group(1)) <= int(re.findall(r"\d+", done)[-1])
    return False


# 같은 범위를 여러 번 하려는 말. 이때는 AI가 나눈 반복을 그대로 둔다
REPEAT_RE = re.compile(r"회독|반복|복습|다시|(?:두|세|네|여러|\d)\s*번")
RANGE_RE = re.compile(r"^(\D*?)(\d+)(?:\s*[~\-]\s*(\d+))?(\D*)$")


# "1단원 앞부분", "2단원 (1/3)"처럼 단원 안의 자리를 말로 적은 부분
PART_RE = re.compile(r"\(?\d+\s*/\s*\d+\)?|\(?(?:맨\s*)?(?:앞|뒷|뒤|끝|중간|가운데|마지막|초반|중반|후반|전반|나머지|남은|절반|이어서|계속)\s*(?:쪽|부분|부)?\)?")


def _span(text: Optional[str]) -> Optional[tuple]:
    """"1~2단원"은 ("", 1, 2, "단원"). "1단원 끝부분·2단원 앞부분"도 1~2단원으로 본다. 이어진 숫자 범위 하나로 볼 수 없으면 None"""
    spans = []
    clean = re.sub(r"(\d+)\s*([^\d\s~\-]+)\s*[~\-]\s*(\d+)\s*\2", r"\1~\3\2", PART_RE.sub("", text or "").strip())   # "1단원~2단원" → "1~2단원"
    for part in filter(None, re.split(r"\s*(?:[·,+&]|및|(?<!\d)(?<!\d\s)[~\-])\s*", clean)):
        m = RANGE_RE.match(part.strip())
        if not m:
            return None
        a, b = int(m.group(2)), int(m.group(3) or m.group(2))
        head, tail = m.group(1), m.group(4).rstrip()
        if a > b or (spans and ((head, tail) != (spans[0][0], spans[0][3]) or not spans[-1][1] <= a <= spans[-1][2] + 1)):
            return None
        spans.append((head, a, b, tail))
    if not spans:
        return None
    return spans[0][0], spans[0][1], max(x[2] for x in spans), spans[0][3]


def _split_units(n: int, days: List[int]) -> List[tuple]:
    """0 ~ n-1번을 구간의 날 수에 맞춰 앞에서부터 나눈 (첫 번호, 끝 번호). 구간이 더 많으면 같은 번호가 이어진다"""
    m, total, cum, prev, out = len(days), sum(days), 0, 0, []
    for i, d in enumerate(days):
        left = m - 1 - i
        if m > n:
            u = max(int(n * (cum + d / 2) / total), prev, n - 1 - left)
            u = min(u, n - 1, prev + 1 if i else 0)
            out.append((u, u))
            prev = u
        else:
            end = min(max(round(n * (cum + d) / total), prev + 1), n - left)
            out.append((prev, end - 1))
            prev = end
        cum += d
    return out


def _unrepeat(sections: List[dict], it: PlanItem, usable: Optional[List[dict]]) -> None:
    """같은 범위가 여러 구간에 되풀이된 항목을 앞에서부터 차례로 나눈다.
    한 단원을 여러 구간에 걸쳐 하면 구간마다 맡는 몫을 share(합 1)에 적는다. 스프링이 이 값으로 분량과 쪽을 이어서 나눈다."""
    rows = [(s, a) for s in sections if s["kind"] != "FINAL_CHECK" for a in s["allocations"] if a["itemKey"] == it.itemKey]
    marks = [_span(a["rangeText"]) for _, a in rows]
    if not all(marks) and any(not m and PART_RE.search(a["rangeText"] or "") for m, (_, a) in zip(marks, rows)) and not (it.progressText or "").strip():
        marks = [_span(it.scopeText)] * len(rows)    # 말로 나눈 범위를 읽지 못하면 원래 범위를 코드가 처음부터 나눈다
    if len(rows) < 2 or not all(marks) or len({(m[0], m[3]) for m in marks}) != 1:
        return
    head, tail = marks[0][0], marks[0][3]
    spans = [(m[1], m[2]) for m in marks]
    pairs = list(zip(spans, spans[1:]))
    if all(y[0] > x[1] for x, y in pairs):
        return                                       # 되풀이된 곳이 없다

    limit = {u["sectionNo"]: u["days"] for u in usable or []}
    days = [max(1, limit.get(s["sectionNo"], (date.fromisoformat(s["endDate"]) - date.fromisoformat(s["startDate"])).days + 1)) for s, _ in rows]
    if not all(y[0] > x[1] or (x == y and x[0] == x[1]) for x, y in pairs):      # 단원 하나가 이어진 것만이면 AI가 나눈 대로 둔다
        lo, hi = min(a for a, _ in spans), max(b for _, b in spans)
        if it.lectureDays and hi - lo + 1 < len(rows):
            return                                   # 요일 고정 인강은 강의 수가 구간보다 적으면 건드리지 않는다
        spans = [(lo + a, lo + b) for a, b in _split_units(hi - lo + 1, days)]
        cum, before, total = 0, 0, sum(days)
        for (_, a), d in zip(rows, days):
            cum += d
            if a["portionPct"] is not None:
                a["portionPct"] = round(100 * cum / total) - before
                before += a["portionPct"]
    for (s, a), (x, y) in zip(rows, spans):          # "1단원 앞부분"처럼 말로 나눈 것도 "1단원"으로 적는다. 어디까지인지는 코드가 쪽으로 보여 준다
        old, new = a["rangeText"].strip(), f"{head}{x}{'' if x == y else f'~{y}'}{tail}"
        goal = s["goal"].replace(old, new)
        if len(goal) <= 30:
            s["goal"] = goal
        a["rangeText"] = new
    if it.lectureDays:
        return
    for span in set(spans):
        run = [i for i, x in enumerate(spans) if x == span]
        if len(run) > 1:
            for i in run:
                rows[i][1]["share"] = round(days[i] / sum(days[j] for j in run), 4)


def normalize_plan(raw: dict, req: PlanReq, has_wishes: bool, has_feedback: bool = False, strict: bool = True) -> dict:
    """규칙을 어기면 ValueError(재시도 대상). 구간 날짜와 kind는 AI 값이 아니라 입력 값을 쓴다.
    strict가 False(마지막 시도)면 내용 검사(빈 구간, 끝낸 곳부터 다시 시작)로는 막지 않는다."""
    # ── 구간: 입력과 같은 번호, 같은 순서
    got_sections = raw.get("sections")
    if not isinstance(got_sections, list) or len(got_sections) != len(req.sections):
        raise ValueError("구간 개수가 입력과 다릅니다")
    for want, got in zip(req.sections, got_sections):
        if not isinstance(got, dict) or got.get("sectionNo") != want.sectionNo:
            raise ValueError("구간 번호나 순서가 입력과 다릅니다")

    items = {it.itemKey: it for it in req.items}
    sec_index = {s.sectionNo: i for i, s in enumerate(req.sections)}

    # 끝낼 날이 속한 구간 번호 (구간 끝이 그 날짜 이상인 첫 구간, 없으면 제한 없음)
    target_idx = {}
    for key, it in items.items():
        d = (it.targetEndDate or "").strip()
        if d:
            target_idx[key] = next((i for i, s in enumerate(req.sections) if s.endDate >= d), None)

    sections, seen_keys = [], set()
    pct_sum, pct_has = {}, set()      # pct_has: portionPct가 0보다 큰 값이 하나라도 있는 항목(= 범위를 나눈 항목)
    for i, (want, got) in enumerate(zip(req.sections, got_sections)):
        goal = _clean_text(_str_or_none(got.get("goal")), f"{want.sectionNo}구간 goal")
        if not goal:
            raise ValueError(f"{want.sectionNo}구간 goal이 비었습니다")
        if len(goal) > 30:
            raise ValueError(f"{want.sectionNo}구간 goal이 30자를 넘습니다")

        allocs, in_section = [], set()
        for a in got.get("allocations") or []:
            if not isinstance(a, dict):
                raise ValueError("allocations 모양이 이상합니다")
            key = a.get("itemKey")
            if key not in items:
                raise ValueError(f"입력에 없는 itemKey입니다: {key}")
            if key in in_section:
                raise ValueError(f"{want.sectionNo}구간에 {key}가 두 번 나옵니다")
            in_section.add(key)
            seen_keys.add(key)

            pct = a.get("portionPct")
            if pct is not None and (not _is_int(pct) or not 0 <= pct <= 100):
                raise ValueError(f"{key} portionPct가 0~100 정수가 아닙니다")
            if want.kind == "FINAL_CHECK" and pct not in (0, None):
                raise ValueError("점검 구간에는 새 범위를 줄 수 없습니다")
            t = target_idx.get(key)
            if t is not None and i > t and want.kind != "FINAL_CHECK":
                raise ValueError(f"{key}는 끝낼 날 뒤 구간에 들어갈 수 없습니다")
            if pct is not None:
                pct_sum[key] = pct_sum.get(key, 0) + pct
                if pct > 0:
                    pct_has.add(key)          # 점검 구간의 0은 "나눈 항목" 표시가 아니다
            allocs.append({"itemKey": key, "rangeText": _str_or_none(a.get("rangeText")), "portionPct": pct})

        sections.append({
            "sectionNo": want.sectionNo, "startDate": want.startDate, "endDate": want.endDate,
            "kind": want.kind, "goal": goal, "allocations": allocs,
        })

    # ── 나눈 항목은 합이 정확히 100, 범위가 있는 항목은 빠지면 안 된다
    for key in pct_has:
        if pct_sum[key] != 100:
            raise ValueError(f"{key} portionPct 합이 {pct_sum[key]}입니다")
    for key, it in items.items():
        if _str_or_none(it.scopeText) and key not in seen_keys and not _is_done(it):   # 다 끝낸 항목은 아래에서 점검 구간에 채운다
            raise ValueError(f"범위가 있는 {key}가 배정에서 빠졌습니다")

    # ── 내용 정리: 빼야 할 구간에 자리만 잡아 둔 칸은 그대로 두면 날마다 할 일이 생겨서 버린다
    #    (다 끝낸 항목이라도 학생이 수정 방향을 적었으면 "다시 듣기"일 수 있어 AI 배정을 남긴다)
    for s in sections:
        if s["kind"] == "FINAL_CHECK":
            have = {a["itemKey"] for a in s["allocations"]}      # 점검 구간은 모든 항목을 복습한다. 빠진 것은 채운다
            s["allocations"] += [{"itemKey": k, "rangeText": "복습·점검", "portionPct": 0} for k in items if k not in have]
        else:
            s["allocations"] = [a for a in s["allocations"]
                                if (a["portionPct"] or (a["itemKey"] not in pct_has
                                                         and (has_feedback or not _is_done(items[a["itemKey"]]))))]
    if strict:
        for i, s in enumerate(sections):
            if s["kind"] == "FINAL_CHECK":
                continue
            can = [k for k, it in items.items() if not _is_done(it) and (target_idx.get(k) is None or target_idx[k] >= i)]
            if not s["allocations"] and can and not has_feedback and not RUSH_RE.search(" ".join(req.wishes)):
                raise ValueError(f"{s['sectionNo']}구간이 비었습니다")
            for a in s["allocations"]:
                if a["portionPct"] and _starts_before_progress(items[a["itemKey"]], a["rangeText"]):
                    raise ValueError(f"{a['itemKey']}가 이미 끝낸 곳부터 다시 시작합니다")

    # ── 되풀이된 범위를 차례로 나눈다. 학생이 여러 번 보겠다고 했으면 그대로 둔다
    asked = " ".join([*req.wishes, *req.memos, req.feedback or ""])
    for it in req.items:
        if not REPEAT_RE.search(" ".join([asked, it.note or "", it.scopeText or "", it.name or ""])):
            _unrepeat(sections, it, _usable_days(it, req.sections))

    # ── 설명 문장
    summary = _clean_text(_str_or_none(raw.get("aiSummary")), "aiSummary")
    if not summary or len(summary) > 150:
        raise ValueError("aiSummary가 비었거나 150자를 넘습니다")

    notes = _notes(raw.get("wishNotes"), has_wishes, "wishNotes")
    fb_notes = _notes(raw.get("feedbackNotes"), has_feedback, "feedbackNotes")

    # ── "내가 하는 학습" 칸은 AI가 아니라 코드가 이어 붙인다 (항목 이름 + 범위 문구)
    for s in sections:
        parts = []
        for a in s["allocations"]:
            name = _str_or_none(items[a["itemKey"]].name) or a["itemKey"]
            parts.append(f"{name} {a['rangeText']}" if a["rangeText"] else name)
        s["learningSummary"] = " · ".join(parts)

    return {"subject": req.subject, "planBasis": req.planBasis, "aiSummary": summary,
            "sections": sections, "wishNotes": notes, "feedbackNotes": fb_notes}


def _plan_section(s: PlanSection) -> dict:
    """프롬프트에 넣을 구간. 날 수와 가운데 날은 AI가 세지 않게 코드가 계산한다"""
    a, b = date.fromisoformat(s.startDate), date.fromisoformat(s.endDate)
    return {**s.model_dump(), "days": (b - a).days + 1, "midDate": (a + (b - a) // 2).isoformat()}


def _usable_days(it: PlanItem, sections: List[PlanSection]) -> Optional[List[dict]]:
    """끝낼 날이 있는 항목이 구간마다 쓸 수 있는 날 수. 끝낼 날이 없거나 형식이 이상하면 None"""
    d = (it.targetEndDate or "").strip()
    if not DATE_RE.match(d):
        return None
    end = date.fromisoformat(d)
    return [{"sectionNo": s.sectionNo, "days": max(0, (min(end, date.fromisoformat(s.endDate)) - date.fromisoformat(s.startDate)).days + 1)}
            for s in sections if s.kind != "FINAL_CHECK"]


def _plan_item(it: PlanItem, sections: List[PlanSection]) -> dict:
    """프롬프트에 넣을 항목. 목차는 이름·level·시작 쪽만 남긴다(토큰 절약)"""
    d = it.model_dump()
    toc = [{k: u[k] for k in ("name", "level", "from") if u.get(k) is not None}
           for u in (it.toc or []) if isinstance(u, dict) and _str_or_none(u.get("name"))]
    d["toc"] = toc or None
    usable = _usable_days(it, sections)
    if usable:
        d["usableDays"] = usable
    return d


@router.post("/plan")
def plan(data: PlanReq):
    if data.subject not in ("KOREAN", "ENGLISH", "MATH"):
        raise HTTPException(status_code=400, detail="과목 코드가 올바르지 않습니다")
    if data.planBasis not in PLAN_BASIS:
        raise HTTPException(status_code=400, detail="계획 기준이 올바르지 않습니다")
    if data.planType not in PLAN_TYPES:
        raise HTTPException(status_code=400, detail="플랜 종류가 올바르지 않습니다")
    if not data.sections or not data.items:
        raise HTTPException(status_code=400, detail="구간이나 항목이 없습니다")
    if len({it.itemKey for it in data.items}) != len(data.items):
        raise HTTPException(status_code=400, detail="itemKey가 겹칩니다")

    wishes = [w.strip() for w in data.wishes if w and w.strip()]
    memos = [m.strip() for m in data.memos if m and m.strip()]
    feedback = (data.feedback or "").strip()
    values = {
        "today": data.today,
        "planStart": data.planStart,
        "planEnd": data.planEnd,
        "subject": data.subject,
        "planBasis": data.planBasis,
        "examDate": data.examDate or "없음",
        "sections": json.dumps([_plan_section(s) for s in data.sections], ensure_ascii=False),
        "items": json.dumps([_plan_item(i, data.sections) for i in data.items], ensure_ascii=False),
        "memos": "; ".join(memos) if memos else "없음",
        "weeklyMinutes": f"주 {data.weeklyMinutes}분" if data.weeklyMinutes is not None else "없음",
        "ratioPct": f"{data.ratioPct}%" if data.ratioPct is not None else "없음",
        "wishes": "; ".join(wishes) if wishes else "없음",
        "feedback": feedback or "없음",
        "sectionNote": PLAN_SECTION_NOTE[data.planType],
        "basisWords": PLAN_BASIS_WORDS[data.planType],
    }
    prompt = fill_template(PLAN_USER, values)

    last_error = "AI 응답이 올바르지 않습니다"
    for attempt in range(2):                         # 형식이 깨졌을 때만 한 번 더
        try:
            response = ai_call("plan",
                model="claude-haiku-5-5",
                max_tokens=16000,            # 생각하는 토큰 포함 (구간 13개 정시는 9000 안팎까지 씀)
                timeout=90.0,
                system=PLAN_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = "".join(b.text for b in response.content if b.type == "text")
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))
        if response.stop_reason == "max_tokens":
            last_error = "플랜 결과가 너무 길어 중간에 잘렸습니다"
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            last_error = "AI 응답이 JSON이 아닙니다"
            continue
        if not isinstance(parsed, dict):
            continue
        try:
            return normalize_plan(parsed, data, bool(wishes), bool(feedback), strict=attempt == 0)
        except ValueError as e:
            last_error = str(e)
            print("plan 검증 실패:", last_error, flush=True)
    raise HTTPException(status_code=502, detail=last_error)
