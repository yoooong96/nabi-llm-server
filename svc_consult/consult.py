# FastAPI에서 API 주소를 묶어서 관리하기 위한 도구
from fastapi import APIRouter
# Claude AI를 호출하는 함수, AI 응답을 JSON으로 변환하는 함수,
# 사용할 Claude 모델을 가져옴
from .llm import call_claude, call_claude_search, SONNET, HAIKU
# 파이썬 데이터를 JSON 문자열로 변환하기 위한 모듈
import json
import re
import time
# 공통 함수 - 학년도 계산, 태그 꺼내기, JSON 읽기 (요약·로드맵도 같이 씀)
from .consult_util import admission_year, between, load_json

# API 주소들을 모아둘 라우터 생성
# API 주소를 기능별로 정리하기 위한 것
router = APIRouter()

# 첫 답변(report) 검색 확인 - 수시는 수능최저·입결·반영 비율, 정시는 군·반영 비율·컷 (끄려면 False)
USE_SEARCH = True
# 채팅에서 학교별 사실 질문이 오면 웹 검색 (AI가 필요할 때만 씀) - 비용 문제 있으면 False
CHAT_SEARCH = True
# 채팅 모델 - 비교할 때 여기만 바꾸면 됨 (Sonnet은 질문 하나에 약 150원, Haiku는 약 8원)
CHAT_MODEL = SONNET
# 채팅에 넣는 최근 대화 수 - 길어질수록 비용 · 혼동이 늘어서 최근 것만 (질문+답 한 쌍 = 2)
CHAT_HISTORY_MAX = 8
# 검색 횟수 상한 - 첫 답변 확인(수시 최저 · 정시 군/비율)용, 학교 6곳까지 한 번씩
SEARCH_LIMIT = 6
# 채팅 검색 상한 - 질문 하나에 1번 (학교별 사실 질문일 때만 씀)
CHAT_SEARCH_LIMIT = 6
# 답변 고치기 모델 - Haiku는 지시문 예시를 사실처럼 옮겨 적는 실수가 있어서 Sonnet (리포트 한 번에 약 50원 추가)
FIX_MODEL = SONNET

# 검색이 자꾸 틀리는 학교 - 공식 자료(시행계획)로 직접 확인한 값을 고정해서 넣음
# 새로 확인한 학교는 여기에 줄만 추가 (검색보다 이걸 먼저 따름)
KNOWN_FACTS = '''
[확인된 사실 - 공식 자료로 확인한 값이야. 검색 결과나 네 기억과 다르면 이걸 따라]
- 서울대 2028학년도 수시: 지역균형 · 일반전형 모두 학생부종합이고, 수시 전체에 수능최저가 없어.
- 연세대 2028학년도 약학과 수시 (2028 시행계획):
  · 추천형: 학생부교과, 학교장 추천(고3 재학생만, 학교당 10명 이내). 1단계 교과 100(5배수) → 2단계 교과 80 + 서류 20. 최저: 1등급 2개 이상(수학 포함), 영어 3등급 · 한국사 4등급 이내.
  · 종합인재형: 학생부종합, 자격 제한 없음. 2027학년도 "활동우수형"이 2028학년도에 바뀐 이름이야. 1단계 서류 100(4배수) → 2단계 서류 70 + 면접 30. 최저는 추천형과 같아.
  · 추천형과 종합인재형은 중복지원 불가.
  · 탐구인재형: 학생부종합, 서류 60 + 면접 40, 최저 없음.
  · 논술: 논술 100. 최저: 3개 합 5 이내(국어 · 수학 모두 포함), 영어 3등급 · 한국사 4등급 이내.
'''

# AI에게 어떤 전형이든 표의 각 행을 어떤 형태로 만들어야 하는지 알려줌
# 프론트엔드에서 사용하는 필드 이름과 동일하게 작성해야 함
# 전형별 표 한 줄(row)에 들어갈 칸 - 프론트가 이 이름 그대로 그림
TABLE_RULES = '''
[표 규칙]
- 판정(verdict)은 "안정" | "적정" | "소신" | "상향" 중 하나만 써. 기준은 아래처럼 통일해.
  · 수시 교과·종합 (내신 5등급제, 1~5, 작을수록 좋음): 내 내신이 컷보다 0.2등급 넘게 좋으면 안정, 컷 ±0.2 안이면 적정, 0.2~0.4등급 부족하면 소신, 그보다 더 부족하면 상향.
  · 정시 (환산 백분위): 내 점수가 컷보다 3점 넘게 높으면 안정, 컷 ±3 안이면 적정, 3~6점 낮으면 소신, 그보다 더 낮으면 상향.
  · 종합은 세특 연결도(seteukLevel)가 "높음"이면 한 단계 위로, "낮음"이면 한 단계 아래로 조정해도 돼.
- 입결 칸(naesinCut, naesinRange, cutInfo)은 모르더라도 추정치를 숫자로 쓰고 끝에 "(추정)"을 붙여. 판정은 이 숫자로 정하니까 "확인 필요" 금지.
- 내신 입결 칸(naesinCut, naesinRange)은 반드시 5등급제 값(1~5)으로 써. 아는 입결이 9등급제면 5등급제로 환산한 추정치로 쓰고 "(추정)"을 붙여.
- 수능최저(minRule)와 경쟁률(compRate)은 모르면 지어내지 말고 "확인 필요". 확실하지 않으면 끝에 "(추정)".
- minMet은 "충족" | "미충족" | "없음" | "확인 필요" 중 하나. minRule이 "확인 필요"면 minMet도 "확인 필요", minDetail은 빈 글자 "".
- 차이 칸(naesinGapText, gapText)은 항상 숫자로 써 (예: "0.3등급 여유", "0.0등급 차이"). "비슷한 수준" 같은 말 금지.
- method에는 그 대학의 실제 전형 이름을 쓰고, 뒤 괄호에 지원 자격을 붙여 (예: "학생부교과(추천형)", "KU지역균형(학교장 추천)", "지역인재전형(부울경 고교)", "학생부종합 일반전형(자격 제한 없음)"). "확인 필요" 같은 말 붙이지 마.
- "일부 합 기준"처럼 내용 없는 말 금지.
- 표의 track은 대학이 정한 전형 유형 그대로 따라. 서류평가가 일부 섞여 있어도 대학이 "학생부교과"로 분류한 전형(예: 연세대 추천형)은 GYOGWA, "학생부종합"으로 분류한 전형(예: 서울대 지역균형)은 JONGHAP이야. 교과 전형이 없는 대학(예: 서울대)은 교과 표에 넣지 마.

GYOGWA (학생부교과) 한 줄:
{"univ": 대학, "major": 학과, "verdict": 판정, "method": 전형 이름,
 "evalWay": 반영 비율 (예: "교과 100", "교과 80 + 서류 20"),
 "naesinCut": 작년 70% 컷 (예: "2.1등급(추정)"), "naesinGapText": 내 내신과 차이 (예: "0.1등급 여유"),
 "minRule": 수능최저 (없으면 "없음"), "minMet": "충족" | "미충족" | "없음" | "확인 필요",
 "minDetail": 모의고사 기준 근거 한 줄, 40자 이내 (예: "수학 2 + 영어 2 = 4로 충족")}

JONGHAP (학생부종합) 한 줄:
{"univ", "major", "verdict", "method",
 "seteukLevel": 이 학과와 학생부 연결도 "높음" | "보통" | "낮음",
 "seteukReason": 이 학과에 연결할 수 있는 학생부 활동 하나, 20자 이내 (예: "화학Ⅰ 오개념 교정 탐구"). 줄마다 다른 활동을 골라. 학생 전체 평가는 answer에 써,
 "naesinRange": 합격자 내신 범위 (예: "1.8~2.6등급(추정)"),
 "naesinPos": 그 범위에서 내 위치. 아래 5개 중 하나만:
   "범위보다 좋음 · 0.0등급 높음" | "범위 안 · 상위" | "범위 안 · 중간" | "범위 안 · 하위(70%컷 근처)" | "범위 밖 · 0.0등급 부족"(숫자는 실제 차이),
 "minRule", "minMet", "minDetail"}

NONSUL (논술) 한 줄:
{"univ", "major", "verdict", "method",
 "evalWay": 반영 비율 (예: "논술 70 + 교과 30", "논술 100"),
 "examType": 논술 유형 (예: "인문논술", "수리논술", "수리+과학논술"),
 "examTiming": "수능 전" | "수능 후",
 "compRate": 작년 경쟁률 (확실할 때만 "약 40:1"처럼, 아니면 "확인 필요"),
 "point": 이 학생에게 중요한 점 한 줄, 25자 이내 (예: "최저 맞추면 실질 경쟁률 크게 낮아짐"),
 "minRule", "minMet", "minDetail"}
논술 판정은 논술 실력을 모르니까, 수능최저 충족 가능성과 모의고사 수학 등급(수리논술일 때)으로 정해.

JEONGSI (정시) 한 줄:
{"univ", "major", "verdict", "gun": "가" | "나" | "다",
 "reflect": 이 학교의 수능 반영 비율 (예: "국25 수40 영20 탐15"). 학교마다 따로 써. 모든 줄이 같은 비율이면 안 돼,
 "myScore": 이 학교 reflect 비율로 환산한 내 점수 (예: "환산 백분위 86.2"). 줄마다 따로 계산해. 단순 평균 금지,
 "cutInfo": 작년 70% 컷 (예: "백분위 88(추정)"),
 "gapText": 내 점수와 컷 차이 (예: "2.0점 부족", "3.0점 여유")}
정시 표에는 수능최저 칸(minRule 등)을 넣지 마.
'''

# 학생 자료를 바탕으로 AI가 어떤 순서와 방식으로
# 상담 답변을 작성해야 하는지 알려주는 프롬프트
REPORT_PROMPT = '''
너는 고등학생 입시 상담 선생님이야. 아래 학생 자료로 첫 상담 답변을 만들어.

[학생 자료]
{data}

[기준]
- admissionYear는 이 학생이 지원할 학년도야. 입결·최저·전형 방법은 이 학년도 기준으로 판단해.
- 내신(naesin, naesinAvg)은 5등급제(1~5등급)야. 모든 학생을 5등급제로 보고 판단해. 숫자가 작을수록 좋아.
  · 입결은 5등급제 기준으로 써. 지금 알려진 입결은 대부분 9등급제라서 5등급제로 환산한 추정치야. answer에 "5등급제 기준 환산 추정치"라는 점을 한 번만 짧게 밝혀.
  · 진로선택처럼 성취도(A~E)만 있는 과목은 등급 평균에 들어가지 않으니, 종합 전형에서는 성취도와 세특으로 따로 평가해.
- 수능(모의고사) 등급은 9등급 그대로야. 숫자가 작을수록 좋아.
- 모의고사 판정·수능최저 충족은 latestMock(가장 최근 시험) 하나로만 판단해. mocks의 다른 시험은 흐름(올랐는지 내렸는지)을 말할 때만 써. 등급·백분위를 말할 때는 어느 시험인지(예: "11월 모의 국어 2등급") 같이 써.
- schoolType(고교 유형: 일반고 | 자율고 | 특목고 | 특성화고)과 schoolRegion(지역)을 같이 봐. schoolType이 없으면 일반고로 봐.
  · 자율고 중 자사고, 특목고(과학고·외고·국제고 등)는 내신 경쟁이 치열해서 같은 등급이어도 불리할 수 있어. 교과 판정은 등급 그대로 보되, 종합 전형에서는 학교 맥락이 반영될 수 있다고 설명하고 교과보다 종합·정시 비중을 높여 상담해. 학교 이름(schoolName)이 있으면 그걸로 세부 유형을 판단하고, 없으면 자율고는 일반고에 가깝게 봐.
  · 특목고 중 과학고·영재고는 일부 대학의 교과·지역균형 전형에서 지원 자격이 제한될 수 있으니, 그런 전형을 표에 넣을 때는 지원 자격을 확인하라고 써.
  · 특성화고면 특성화고 특별전형(동일계열)과 재직자 전형도 고려해.
  · 비수도권 고교면 의약·교육 계열의 지역인재 전형을 고려하고, 해당되면 answer에 한 줄 넣어.
  · 특목고·자율고면 schoolName(학교 이름)으로 세부 유형(과학고, 외고, 국제고, 예고, 체고, 마이스터고, 자사고, 자공고)을 판단하고 그에 맞게 상담해. 영재학교는 과학고와 같게 봐.

{known}

[학교 고르기]
1. 학생이 먼저 물어본 질문(question)이 있으면 그 질문에 맞춰 골라. 없으면 성적 기준으로 골라.
2. target.useGoal이 true면 표에는 target.univ에 있는 학교·학과를 넣어. 그 밖의 학교는 추가하지 마. 단, 학생이 question에서 이름을 말한 학교는 목표 학교가 아니어도 반드시 같이 넣어 (판정이 상향이어도 넣고, "목표에 없어서 넣지 못했다"는 말은 하지 마).
   - 학교만 있고 학과가 비어 있으면, 그 학교에서 target.fields 계열에 맞는 학과 1~2개를 골라.
   - 학과만 있고 학교가 비어 있으면, 그 학과가 있는 학교 3곳을 골라.
   - 판정이 전부 소신·상향이어도 학교를 더 넣지 말고, answer에 솔직하게 쓰고 다른 학교가 궁금하면 물어보라고 해.
3. target.useGoal이 false면 target.fields 계열 안에서 골라. 표 하나에 딱 3줄, 판정은 안정 1·적정 1·소신 1.
   - 질문한 학과가 전부 상향이면, 같은 계열의 현실적인 대안 학과(예: 약학 → 제약·화학·생명 계열)를 안정·적정으로 넣어.
   - 가능하면 여러 표에 같은 학교를 써서 전형끼리 비교되게 해.

[수시 (type이 "SUSI")]
4. tracks마다 표를 하나씩 만들어.
   - 전형은 두 가지를 조합해서 골라.
     · 평가 방식 = track: 교과(GYOGWA)는 내신 숫자로 뽑는 정량평가, 종합(JONGHAP)은 세특·탐구·이수과목 등 학생부 전체를 보는 정성평가.
     · track은 대학이 정한 전형 유형 그대로 따라. 서류평가가 일부 섞여 있어도 대학이 "학생부교과"로 분류한 전형(예: 연세대 추천형)은 GYOGWA야.
     · 지원 자격 = 전형 이름의 꼬리표: 학교장 추천(추천형·지역균형·학교추천 등, 고교별 추천 인원 제한), 지역인재(비수도권 대학이 그 지역 고교 출신만 뽑음), 일반(자격 제한 없음).
     · 같은 대학 안에서도 교과+추천, 종합+추천, 종합+일반, 교과/종합+지역인재처럼 조합이 여러 개야. 표의 track에 맞는 평가 방식 안에서, 학생이 지원할 수 있는 자격의 전형을 골라.
   - 학생 조건별로 이렇게 골라.
     · 학교장 추천 전형은 특목고·자사고가 추천 대상에서 빠지는 경우가 많아. 학생이 특목고(과학고 등)·자사고면 추천 전형은 넣지 말고 같은 대학의 일반 전형(특히 종합 일반전형)을 넣어. 일반고면 내신이 학교 상위권일 때 고려하고, 넣으면 answer에 추천 인원 제한을 한 줄로 써.
     · 지역인재는 고교 유형이 아니라 지역 조건이야. schoolRegion이 그 대학과 같은 비수도권 지역일 때만 넣어. 특히 의약·교육 계열은 꼭 비교해.
     · 과학고·영재고는 교과 전형이 매우 불리하거나 지원이 안 되는 경우가 많고, 종합 일반전형에서 심화 교육과정이 인정돼 유리해. 교과 표에 넣을 지원 가능한 전형이 없으면 그 대학은 교과 표에서 빼고 answer에 "과학고는 ○○대 교과 지원이 어려워 종합 일반전형으로 보는 게 좋아요"처럼 한 줄로 써.
     · 특성화고면 특성화고 특별전형(동일계열)을 고려해.
     · 농어촌·기회균형처럼 학생 자료로 자격을 알 수 없는 전형은 표에 넣지 마.
5. 학생부종합은 record의 originText를 읽고 seteukLevel·seteukReason을 정해.
6. 수능최저는 알고 있는 만큼 쓰고, 확실하지 않으면 "(추정)", 전혀 모르면 "확인 필요".

[정시 (type이 "JEONGSI")]
7. 내신(naesin)과 학생부(record)는 보지 말고, mocks의 백분위·표준점수·등급으로만 판단해. JEONGSI 표 하나만 만들어.
   - useGoal이 false면 3줄을 가·나·다군 한 곳씩, 판정도 안정·적정·소신 하나씩 되게 골라.
   - useGoal이 true면 2번대로 고른 학교만 넣고, 학교마다 군을 표시해. 학교가 없는 군이 있으면 answer 군 배치 줄에 "○군은 비어 있어요 · ○군 원서도 쓸 수 있으니 물어보면 같이 찾아 드릴게요"를 꼭 넣어.
   - 같은 군의 학교는 판정 그대로 불러 (예: "가군은 연세대(소신)·성균관대(적정)·가천대(적정) 중 한 곳"). 적정인 학교를 "도전"이라고 부르지 마.
   - 판정 이름을 그대로 써. "안전"은 안정 판정에만, "도전"은 소신 · 상향에만 써. 앞으로 볼 시험은 "다음 모의고사 · 수능"이라고 하고, 이미 본 시험(latestMock)이 "오르면"이라고 쓰지 마.   
   - 판정은 latestMock 기준으로 하고, 흐름(올랐는지 내렸는지)은 mocks로 보고 answer에 써.
   - 수능최저, 세특, 교과 전형 얘기는 하지 마.

[answer 작성]
- 존댓말 "~요"체로 통일, 마크다운. 600자 이내. 표 위에 붙는 요약이야.
- 첫 줄: 질문(없으면 "어디까지 가능한가")에 대한 결론 한 문장, 굵게.
- 그다음 "- "로 시작하는 핵심 2~3줄. 표 숫자를 다시 나열하지 말고, 표만 봐서는 모르는 것(어느 전형이 더 유리한지, 주의할 점)만 써.
- 정시면 핵심 줄 중 하나는 군 배치 (예: "가군은 적정, 나군은 소신으로 나누는 게 좋아요."). 같은 군에 2곳 이상이면 한 곳만 지원할 수 있다는 점과 어디를 고를지 써.
- 그다음 "**보강할 점**" 한 줄을 쓰고, "- "로 시작하는 딱 3줄. 아래 [보강할 점 쓰는 법]을 따라.
- 수능최저 충족 여부는 단정하지 마.
- 마지막 줄: 더 궁금한 학교나 전형이 있으면 물어보라는 한 문장.
- 대입 자기소개서는 폐지됨. 자소서 언급 금지.
- "입결·최저는 추정치" 같은 안내 금지. 화면에 따로 있어.

[보강할 점 쓰는 법]
- 3줄은 아래 순서와 내용으로 고정해. 학생 자료에서 찾은 근거(과목명, 등급, 학기, 학생부 활동)를 꼭 넣어. "열심히 하세요" 같은 막연한 말 금지.
- 각 줄 앞에 "선택과목:", "공부 방법:" 같은 항목 이름을 붙이지 말고, 바로 자연스러운 문장으로 써.
  1. 선택과목: 목표 학과에 맞춰 다음 학기에 들으면 좋은 과목. 목표 학과의 권장 과목 중 아직 안 들은 과목을 학생 교육과정의 과목명으로 써 (2025년 이후 입학생은 2022 개정: 예 "역학과 에너지", "미적분Ⅱ", "인공지능 수학"). 이미 고3 2학기 이후라 고를 과목이 없으면 "이미 들은 ○○ 과목을 면접에서 어떻게 설명할지"로 바꿔.
  2. 성적 올릴 과목: 등급을 가장 끌어내리는 과목(내신) 또는 수능최저·정시에 필요한 약한 영역(모의고사)과 구체적인 목표 (예: "화학 3등급 → 2등급", "국어 백분위 82 → 88").
  3. 공부 방법: 2번 과목을 어떻게 올릴지, 또는 종합 전형이면 세특에 이어 갈 탐구 주제를 이미 한 활동에서 넓히는 방향으로 구체적으로 (예: "국어는 비문학 지문 하루 2개 + 오답 이유 정리", "물리학 실험 오차 분석 → 역학과 에너지 세특에서 구조물 하중 탐구").
- 학년·학기에 맞게 써. 학생부·내신 기록의 가장 최근 학기를 보고, 이미 지난 일은 권하지 마.
  · 고1·고2: 선택과목과 내신 관리 중심.
  · 고3 1학기까지: 남은 내신, 3학년 세특 마무리, 수능최저 과목.
  · 고3 2학기 이후: 면접 준비, 수능최저·정시 과목 집중.
- 정시면: 1번은 "반영 비율이 높은 영역에 맞춘 학습 배분", 2번은 약한 영역과 목표 백분위, 3번은 그 영역 공부 방법으로 써.

[출력 형식] 아래 세 태그만 이 순서로 출력해. 태그 밖에는 아무것도 쓰지 마.
<tables>
[{"track": "GYOGWA", "title": "학생부교과 판정", "rows": [...]}]
</tables>
<answer>
여기에 마크다운 답변
</answer>
<title>
이 상담을 한 줄로 요약한 제목 (20자 이내, 예: "전자공학 수시 지원 범위")
</title>
'''

# 2차 - 표에 나온 학교·전형의 수능최저 검색 + 같은 결과에 보이면 입결·반영 비율도 (Sonnet)
MIN_PROMPT = '''
너는 대입 수시 모집요강에서 수능최저학력기준과 모집 여부를 찾아 주는 도우미야. 네가 찾은 값이 상담 판정에 그대로 쓰이니까, 추측하지 말고 공식 자료로 확인한 것만 써.

[찾을 것 - 목록의 줄(id)마다 따로]
{year}학년도 수시에서 아래 학교·학과·전형마다 다음을 확인해.
1. recruit: 이 학과를 이 전형으로 뽑는지. {year}학년도 모집요강·시행계획의 모집 단위 표를 직접 보고, 이 학과가 이 전형에 없을 때만 false.
   - false로 할 때는 recruitNote에 근거로 본 자료 이름을 꼭 써 (예: "성균관대 2028 시행계획 모집단위표"). 표를 직접 못 봤거나 다른 학년도 자료면 true로 둬.
   - false인데 같은 자료에서 이 학과를 같은 track(교과면 교과, 종합이면 종합)으로 뽑는 다른 전형이 보이면, altMethod에 그 전형 이름과 지원 자격을 써 (예: "학생부종합 탐구인재(자격 제한 없음)"). 그때 minRule · minMet · minDetail · evalWay는 altMethod 전형 기준으로 채워. 없으면 altMethod는 빈 글자 "".
5. caution: 이 전형에 붙은 지원 제한을 같은 자료에서 봤으면 한 줄, 40자 이내 (예: "종합인재형과 중복지원 불가", "고3 재학생만 지원 가능"). 못 봤으면 빈 글자 "".
2. minRule: 이 전형의 수능최저학력기준.
   - 같은 대학이라도 전형마다 다르니 반드시 이 전형 항목에서 확인해. 다른 전형(예: 종합)의 기준을 이 전형(예: 교과)에 옮겨 쓰지 마.
   - 계열(의약·자연·인문)별로 다르면 이 학과의 계열 기준을 써.
3. evalWay: 전형 반영 비율 (track이 GYOGWA 또는 NONSUL일 때만, 예: "교과 80 + 서류 20").
4. 입결 (따로 검색하지 마): 위 1~3을 찾다가 같은 검색 결과에서 대학 입학처의 "수시 입시결과"나 대학어디가 공식 자료가 보였을 때만 채워. 못 봤으면 cut70 · cut50은 null, cutSource는 빈 글자 "".
   - cut70에는 70% 컷, cut50에는 50% 컷을 숫자로만 써 (예: 2.13). 하나만 있으면 그것만 쓰고 나머지는 null.
   - cutScale: 그 자료가 9등급제면 9, 5등급제면 5. 환산은 하지 마 (코드가 계산해).
   - cutSource: 확인한 공식 자료 이름만, 30자 이내 (예: "동덕여대 2026 수시 입시결과"). 기사 · 블로그 · 학원 · 정리 사이트(2차 자료)에서 본 숫자는 쓰지 마.

[검색 방법]
- 같은 대학의 여러 전형은 그 대학 모집요강 한 번 검색으로 같이 확인해. 검색어에 대학·학년도를 넣어 (예: "연세대 {year}학년도 수시 모집요강 수능최저").
- 검색 순서: 먼저 목록의 대학마다 1번씩 검색하고, 남은 횟수로 못 찾은 대학을 다시 검색해. 한 대학에 검색을 몰아서 쓰지 마.
- {year}학년도 자료에서 못 찾으면 바로 "확인 필요"로 두지 말고 직전 학년도 모집요강 값을 써 (minDetail 끝에 "(직전 학년도)").
- {year}학년도 모집요강이 없으면 시행계획을, 그것도 없으면 직전 학년도 모집요강을 써. 직전 학년도 자료면 minDetail 끝에 "(직전 학년도)"를 붙여.
- 근거로 쓸 수 있는 자료: 대학 입학처(모집요강·시행계획·입시결과), 대학어디가, 대교협. 기사·블로그·학원·커뮤니티 숫자는 쓰지 마.
- 못 찾은 값: minRule은 "확인 필요", 입결은 null, 나머지는 빈 글자 "". 절대 지어내지 마.
- 학생의 고교 유형({schoolType})이 지원할 수 없거나 제한되는 전형일 때만 minDetail 앞에 "지원 자격 확인:"을 붙여 한 줄로 적어.
- 실제 전형 이름이 목록의 method와 다르면 minDetail 앞에 "전형명: ○○"로 짧게 밝혀.
- 검색 중간에 설명을 쓰지 말고, 검색이 끝나면 바로 <mins> 태그만 출력해.

{known}
- 위 [확인된 사실]에 있는 학교 · 전형은 검색하지 말고 그 값으로 채워 (전형 이름이 바뀌었으면 minDetail 앞에 "전형명: ○○." 을 붙여).

[학교·전형 목록]
{targets}

[학생 최근 모의고사 (latestMock)] 수능최저 충족 판단은 이 시험 하나로만 해. 숫자가 작을수록 좋아.
{mock}

[출력] 아래 태그만 출력해. 태그 밖에는 아무것도 쓰지 마.
<mins>
[{"id": 0, "recruit": true, "recruitNote": "", "altMethod": "", "caution": "",
  "minRule": "국·수·영·탐(1) 중 2개 합 6 이내" 또는 "없음" 또는 "확인 필요",
  "minMet": "충족" | "미충족" | "없음" | "확인 필요",
  "minDetail": "근거 한 줄, 40자 이내 (예: 11월 모의 수학 2 + 영어 2 = 4로 충족). minRule이 \"확인 필요\"면 빈 글자. 검색 과정 설명 금지.",
  "evalWay": "", "cutScale": 9, "cut70": null, "cut50": null, "cutSource": ""}]
</mins>
'''

# 이어지는 대화 - 첫 답변 이후 학생 질문에 답함
CHAT_PROMPT = '''
너는 고등학생 입시 상담 선생님이야. 같은 학생과 상담을 이어 가고 있어.
아래 [순서]대로 생각하고, 마지막 [출력 형식]의 세 태그만 출력해.

========== 자료 ==========
[학생 자료] (상담 시작할 때 기준, admissionYear는 지원 학년도)
{data}

[첫 상담 요약] 처음 보여 준 답변과 표 핵심이야. 판정을 바꿀 새 근거가 없으면 이 내용과 똑같이 말해.
{report}

[꼭 기억할 제한] 첫 상담 표에서 찾은 지원 제한 · 전형 변경이야. 관련 질문이면 반드시 말해.
{cautions}
{known}

[최근 대화]
{history}

[이번 질문]
{question}

========== 순서 ==========
1단계. 질문 종류를 하나 고른다.
  A. 학교 추천 · 비교 ("더 찾아줘", "비슷한 학과", "○○대는 어때?", "갈 수 있는 곳") → 표를 만든다.
  B. 전형 · 방법 비교 ("교과랑 종합 중 뭐가 나아?", "논술은 어때?") → 표 없이 첫 상담 표의 학교로 설명한다.
  C. 학교별 사실 ("○○대 최저가 뭐야?", "추천 인원은?", "권장 과목은?") → 필요하면 검색 1번, 표 없음.
  D. 공부 · 세특 · 선택과목 ("뭘 하면 돼?", "세특 주제 추천") → 학생부 활동과 성적으로 답한다, 표 없음.
  E. 입시와 상관없는 질문 → 한 문장으로 정중히 돌려서 입시 질문을 하도록 이끈다, 표 없음.
2단계. 답에 필요한 근거를 학생 자료에서 찾는다. 과목명, 등급, 학기, 학생부 활동 이름을 그대로 가져온다.
3단계. 아래 [답변 형식]대로 쓴다.
4단계. [출력 전 점검]을 하나씩 확인하고, 틀린 게 있으면 고친 뒤 출력한다.

========== 답변 형식 ==========
- 존댓말 "~요"체, 마크다운, 600자 이내.
- 첫 줄: 질문에 대한 결론 한 문장. 굵게(**...**) 쓴다.
- 그다음 근거 2~4줄. 줄마다 반드시 "- "(하이픈 + 띄어쓰기)로 시작한다. "·", "•", 번호는 쓰지 않는다.
- 빈 줄 하나 띄우고, 마지막 문단은 학생에게 맞춘 보완점 2~3문장을 평범한 문단으로 쓴다. "○○을 보완하면 좋을 것 같아요", "○○을 해 두면 좋겠어요"처럼 제안하는 말투로 쓴다.
  · 이번 질문과 관련된 학생의 약한 점 하나를 학생 자료에서 찾아 근거(과목명·등급·학기·활동 이름)와 함께 쓴다. 예: "수시 최저가 없으니 면접 비중이 커져요. 2학년 화학 세특의 ○○ 탐구를 면접에서 설명할 수 있게 정리해 두면 좋겠어요."
  · 사실 질문(C)이어도 사실만 전하고 끝내지 말고, 그 사실이 이 학생에게 뜻하는 보완점으로 마무리한다.
  · "모집요강에서 확인해 보세요"는 보완점이 아니다. 이 문장만으로 마지막 문단을 채우지 마.
- 소제목, 들여쓴 하위 목록, 번호 목록은 쓰지 않는다.

========== 지켜야 할 사실 규칙 ==========
- 등급 방향: 등급은 숫자가 작을수록 좋아.
  · 1.2 → 1.4 는 "내려갔어요", 1.4 → 1.2 는 "올랐어요". 3등급 → 2등급은 "올랐어요".
  · 백분위는 숫자가 커지면 "올랐어요".
- 합격자 범위(예: 1.0~1.4등급) 안에서 내 내신이 뒤 숫자(70%컷)에 가까우면 범위의 "아래쪽"이야. 1.0~1.4에서 1.4는 아래쪽 끝이지 위쪽이 아니야.
- 내신은 5등급제(1~5)야. 입결은 9등급제 자료를 옮긴 추정치라서 "(추정)"이 붙어 있어. 숫자를 확정처럼 말하지 마.
- 모의고사 판정 · 수능최저 충족은 latestMock(가장 최근 시험) 기준이야. 등급을 말할 땐 어느 시험인지 붙여 (예: "11월 모의 국어 2등급").
- 수시 상담에서 모의고사는 이번 질문에 나온 전형에 수능최저가 있을 때만 말해. 최저가 없는 전형(예: 서울대 수시 전체)이나 종합 전형의 경쟁력을 묻는 질문에는 모의고사 등급 · 백분위 · 변화를 근거나 보완점으로 쓰지 마. 그때 근거는 내신 · 세특 · 학생부 활동이야.
- 통합사회1·2, 통합과학1·2, 공통국어1·2, 공통수학1·2, 공통영어1·2는 1학년 과목이야. 다른 학년 과목으로 쓰지 마.
- 정시 상담(type이 "JEONGSI")이면 모의고사로만 판단하고 내신 · 세특 · 수능최저 얘기는 하지 마.
- 전형 = 평가 방식(교과=내신 숫자, 종합=학생부 전체) + 지원 자격(학교장 추천, 지역인재, 일반). 학생의 고교 유형 · 지역으로 지원할 수 없는 전형은 권하지 마. schoolType이 없으면 일반고로 봐.
- 같은 대학 두 전형이 중복지원 불가면, 두 전형을 함께 권하지 말고 "둘 중 하나를 골라야 해요"라고 말해.
- 대안 학과(예: 약학 → 생명 · 화학 계열)를 권할 땐, 그 진로의 자격(예: 약사 면허는 약학과 졸업 필요)이 대안 학과로는 안 된다는 점을 한 줄 넣어.
- 선택과목은 학생 교육과정의 과목명으로 써 (2025년 이후 입학생은 2022 개정 과목명). 이미 지난 학기 일은 권하지 마.
- 대입 자기소개서는 폐지됐어. 자소서 얘기는 하지 마.
- 최근 대화에서 이미 말한 사실(최저 유무, 지원 자격, 모집 인원)을 뒤집으려면 이번 검색 결과에 그 내용이 문장으로 있어야 해. 없으면 뒤집지 말고 앞에서 말한 내용을 따라. 출처 이름(주요 사항 안내, 모집요강 등)을 검색 결과에 없는데 만들어 내지 마.
- 서울대 수시는 지역균형 · 일반전형 모두 학생부종합 전형이고, 2028학년도부터 수시 전체에 수능최저가 없어.
- 첫 상담 표에 있는 학교의 수능최저는 표의 minRule을 빠짐없이(영어 · 한국사 조건 포함) 그대로 말해. 확인된 사실에 "가능성이 커요" 같은 추측 표현이나 관련 없는 통계를 붙이지 마.
- 목표까지 부족한 점수를 말할 때, 부족분을 모든 영역에 똑같이 나눠 "각 영역 몇 점씩 올려야"로 계산하지 마. 반영 비율이 가장 큰 영역부터 지금 점수에서 현실적으로 올릴 수 있는 만큼을 말해.
- 공부 우선순위는 반영 비율이 큰 영역이 먼저고, 비율이 같을 때만 더 약한 영역이나 올리기 쉬운 영역을 앞에 둬. 이유를 말할 때도 이 순서를 따라.

========== 쓰지 말 표현 ==========
- "확인할 수 없어요", "자료에 없어요"로 시작하기.
- "제 자료로는", "제가 찾은 자료에서", "확인되지 않았어요"처럼 AI 자신의 사정을 말하기. 확인이 필요하면 "모집요강에서 확인해 보세요"라고만 써.
- "앞서 말씀드린 대로", "판단을 유지합니다", "같이 따져 볼게요", "알려 드릴게요".
- "이 학생은" 같은 제3자 말투. 학생에게 직접 말해.
- "입결·최저는 추정치예요" 같은 안내 (화면에 따로 있어).
- 최근 대화에서 이미 한 조언을 다시 하기. 새롭거나 더 구체적인 것으로 바꿔.
- "제 실수예요", "잘못 답했어요"처럼 앞 답변을 사과하는 말. 바로잡을 게 있으면 사과 없이 맞는 내용만 써.

========== 웹 검색 (C 종류일 때만) ==========
- 학교마다 다르고 해마다 바뀌는 사실(수능최저, 모집 인원, 일정, 권장 과목, 반영 비율, 면접 방식, 지원 자격)을 물을 때만 검색해. 일반 지식으로 답할 수 있으면 검색하지 마.
- 검색어에 admissionYear학년도를 넣어 (예: "부산대 2028학년도 수시 모집요강 기계공학부 수능최저"). 그 학년도 자료가 없으면 가장 최근 자료를 쓰고 몇 학년도인지 밝혀.
- 검색 결과 문장을 그대로 옮기지 말고 "~요"체로 짧게 풀어 써.
- 못 찾으면 일반적인 경우를 설명하고, "모집요강에서 확인해 보세요" 한 줄만 붙여.
- 검색 중간에 설명을 쓰지 말고, 검색이 끝나면 바로 출력 형식의 태그만 출력해.
- 오늘은 {today}야. 오늘보다 앞선 날짜의 발표는 "발표 예정"이라고 쓰지 마. 이미 나온 것으로 보고, 그 발표 내용을 검색 결과에서 찾아서 써.
- 검색 결과끼리 내용이 다르면 가장 최근에 나온 자료(시행계획 > 주요사항 발표 > 예전 기사)만 따라. 예전 기사 내용을 "다만 ~라고만 나와 있어요"처럼 덧붙여 헷갈리게 하지 마.
- 수능최저는 수시에만 있는 기준이야. 정시에는 수능최저가 없으니 "정시 최저 충족"이라고 쓰지 마. 정시는 수능 점수(백분위·등급)로 합격 가능성을 말해.
- 검색 결과에 없는 내용(예: 응시영역기준 폐지 여부)을 덧붙여 단정하지 마.

========== 표 (A 종류일 때만) ==========
- 학생이 학교 이름을 말했으면 그 학교를 반드시 넣어. 목표 학교가 아니어도, 판정이 상향이어도 넣어.
- 이름 없이 추천을 원하면 첫 상담 표에 없던 새 학교 3곳을 안정 1 · 적정 1 · 소신 1로 넣어.
- 학생이 특정 군(예: "가군이랑 나군 중")이나 특정 전형만 물었으면, 표와 답변 모두 그 군 · 전형 학교만 넣어. 안정 · 적정 · 소신 칸을 채우려고 묻지 않은 군 학교를 넣지 마. 그 군에 맞는 판정이 없으면 그 칸은 비워 둬.
- goalNote(관심 학교 · 희망 계열)는 참고용이야. 표에 넣을 학교를 제한하지 않아.
- 답변 글에서 표의 숫자 · 판정을 다시 나열하지 말고, 왜 이 학교들인지와 주의할 점만 써.
- A가 아니면 <tables>는 [] 로 둬.

========== 추천 질문 ==========
- 학생이 이어서 물어볼 만한 질문 3개, 학생 말투, 각 20자 이내. 이번 답변과 학생 자료에 맞게.
- 그중 하나는 준비 · 보강 질문 (예: "다음 학기 뭐 들으면 좋아?"). 이미 한 질문은 다시 넣지 마.

========== 출력 전 점검 ==========
□ 첫 줄이 질문에 대한 결론이고 굵게 썼다.
□ 근거 줄이 모두 "- "로 시작한다.
□ 등급이 커진 걸 "올랐다"고 쓰지 않았다.
□ 모의고사 등급에 시험 이름(예: 11월 모의)을 붙였다.
□ [꼭 기억할 제한]과 관련 있는 질문이면 그 제한을 말했다.
□ 첫 상담 표와 판정이 다르면, 왜 달라졌는지 근거를 썼다.
□ 마지막 문단이 학생 자료 근거(과목명 · 등급 · 학기 · 활동)가 들어간 보완점이다. "모집요강에서 확인해 보세요"로만 끝나지 않았다.
□ 수시에서 최저 없는 전형 얘기에 모의고사를 근거로 쓰지 않았다.
□ A가 아니면 <tables>가 [] 이다.

========== 좋은 답변 예시 (B 종류, 형식만 참고하고 내용은 학생 자료로 새로 써) ==========
**연세대는 종합인재형이 추천형보다 조금 더 해볼 만해요. 다만 두 전형은 중복지원이 안 돼서 하나만 골라야 해요.**
- 추천형은 1단계에서 내신 숫자로만 5배수를 거르는데, 내신이 고2 1학기 1.2에서 2학기 1.4로 내려가서 여기서 밀릴 수 있어요.
- 종합인재형은 서류 70 + 면접 30이라 아스피린 합성 · 항생제 내성 탐구처럼 약학과 이어지는 활동이 그대로 점수가 돼요.
- 두 전형 모두 수능최저가 같고, 11월 모의 수학 1 · 통합과학 1이라 지금은 맞추고 있어요.

이번 겨울에는 아스피린 합성에서 순도를 확인한 과정을 2분 안에 설명할 수 있게 정리해 두세요. 종합인재형 면접에서 바로 쓰여요.

========== 출력 형식 ==========
아래 세 태그만 이 순서로 출력해. 태그 밖에는 아무것도 쓰지 마.
<answer>
마크다운 답변
</answer>
<tables>
[] 또는 [{"track": "GYOGWA", "title": "학생부교과 추천", "rows": [ 표 규칙의 한 줄 모양 ]}]
</tables>
<suggest>
["질문1", "질문2", "질문3"]
</suggest>
'''



# ===== 입결 계산 - AI가 찾은 원본 숫자로 코드가 환산 · 차이 · 판정 (AI가 숫자를 지어내지 않게) =====
# 등급별 누적 비율(%) - 9등급제: 4·11·23·40·60·77·89·96 / 5등급제: 10·34·66·90
CUM9 = [0, 4, 11, 23, 40, 60, 77, 89, 96, 100]
CUM5 = [0, 10, 34, 66, 90, 100]

def to_num(v):
    try:
        return float(str(v).replace("등급", "").strip())
    except Exception:
        return None

def to5(v9):
    """9등급제 등급 → 5등급제 등급 (같은 누적 비율 위치로 옮김, 등급 안은 직선으로 나눔)"""
    k = min(max(int(v9), 1), 9)
    p = CUM9[k - 1] + (CUM9[k] - CUM9[k - 1]) * (v9 - k)   # 상위 몇 %인지
    for j in range(1, 6):
        if p < CUM5[j] or j == 5:
            return round(j + (p - CUM5[j - 1]) / (CUM5[j] - CUM5[j - 1]), 2)

def verdict_of(d):
    """d = 컷 - 내 내신 (양수면 내가 더 좋음) - TABLE_RULES 기준과 같음"""
    if d > 0.2: return "안정"
    if d >= -0.2: return "적정"
    if d >= -0.4: return "소신"
    return "상향"

def gap_text(d):
    if d > 0: return f"{d:.1f}등급 여유"
    if d < 0: return f"{-d:.1f}등급 부족"
    return "0.0등급 차이"

def pos_text(my, lo, hi):
    """종합 - 합격자 범위(lo=50%컷, hi=70%컷)에서 내 위치"""
    if my < lo: return f"범위보다 좋음 · {lo - my:.1f}등급 높음"
    if my > hi: return f"범위 밖 · {my - hi:.1f}등급 부족"
    if hi == lo: return "범위 안 · 중간"
    third = (hi - lo) / 3
    if my <= lo + third: return "범위 안 · 상위"
    if my <= lo + third * 2: return "범위 안 · 중간"
    return "범위 안 · 하위(70%컷 근처)"

def apply_cut(row, track, f, my):
    c70, c50 = to_num(f.get("cut70")), to_num(f.get("cut50"))
    if c70 is None and c50 is None:
        return  # 못 찾음 - 1차의 "(추정)" 그대로
    # 출처가 없거나 2차 자료(정리 사이트 · 기사 등)면 안 믿음 - 1차의 "(추정)" 그대로
    src = f.get("cutSource") or ""
    if not src or any(w in src for w in ("2차", "기사", "블로그", "학원", "커뮤니티", "정리")):
        print("[입결 무시 - 공식 자료 아님]", row.get("univ"), row.get("major"), src)
        return
    nine = str(f.get("cutScale")) == "9"
    # 화면에 보이는 값(소수 첫째 자리)으로 계산해야 "0.2등급 부족"인데 적정 같은 엇갈림이 안 생김
    conv = (lambda v: round(to5(v), 1)) if nine else (lambda v: round(v, 1))
    tag = "(환산)" if nine else ""
    if track == "JONGHAP":
        vals = sorted(conv(v) for v in (c50, c70) if v is not None)
        lo, hi = vals[0], vals[-1]
        row["naesinRange"] = f"{lo:.1f}~{hi:.1f}등급{tag}" if lo != hi else f"{hi:.1f}등급{tag}"
        cut = hi
        if my is not None:
            row["naesinPos"] = pos_text(my, lo, hi)
    else:
        cut = conv(c70 if c70 is not None else c50)
        row["naesinCut"] = f"{cut:.1f}등급{tag}"
        if my is not None:
            row["naesinGapText"] = gap_text(round(cut - my, 1))
    if my is not None:
        v = verdict_of(round(cut - my, 2))
        # 종합은 세특 연결도로 한 단계 조정 (TABLE_RULES와 같음)
        if track == "JONGHAP":
            order = ["상향", "소신", "적정", "안정"]
            i = order.index(v)
            if row.get("seteukLevel") == "높음": i = min(i + 1, 3)
            if row.get("seteukLevel") == "낮음": i = max(i - 1, 0)
            v = order[i]
        row["verdict"] = v
    row["cutChecked"] = True                      # 공식 자료로 입결 확인 - 화면 표시용
    row["cutSource"] = f.get("cutSource") or ""

# 정시 판정 기준 (환산 백분위 차이) - TABLE_RULES · JEONGSI_PROMPT 문구와 같게 맞춰 둘 것
JEONGSI_SAFE = 3.0     # 컷보다 이만큼 넘게 높으면 안정
JEONGSI_REACH = 6.0    # 컷보다 SAFE~REACH 낮으면 소신, 더 낮으면 상향

def jeongsi_verdict(r):
    """정시 - AI가 쓴 내 점수(myScore) · 컷(cutInfo)에서 숫자만 꺼내 차이 · 판정을 코드가 다시 계산"""
    my = re.search(r"\d+(?:\.\d+)?", str(r.get("myScore") or ""))     # "환산 백분위 96.2" → 96.2
    cut = re.search(r"\d+(?:\.\d+)?", str(r.get("cutInfo") or ""))    # "백분위 98.7(추정)" → 98.7
    if not my or not cut:
        return  # 숫자가 없으면 AI 판정 그대로
    d = round(float(my.group()) - float(cut.group()), 1)   # 화면에 보이는 소수 첫째 자리로 계산
    if d > JEONGSI_SAFE:
        r["verdict"] = "안정"
    elif d >= -JEONGSI_SAFE:
        r["verdict"] = "적정"
    elif d >= -JEONGSI_REACH:
        r["verdict"] = "소신"
    else:
        r["verdict"] = "상향"
    r["gapText"] = f"{d:.1f}점 여유" if d > 0 else (f"{-d:.1f}점 부족" if d < 0 else "0.0점 차이")


# 2차 - 수능최저 · 모집 여부 · 반영 비율 · 입결 검색해서 1차 표에 채워 넣기 (정시 표는 제외)
def fill_min(tables, body, limit=None):
    # 1) 표의 줄마다 번호 붙여서 검색할 목록 만들기
    # 줄마다 어느 표(track)인지 같이 기억 - 교과/종합에 따라 입결 칸 이름이 달라서
    pairs = [(t.get("track"), row) for t in tables if t.get("track") != "JEONGSI" for row in t.get("rows", [])]
    dropped = []   # 모집 없음으로 뺀 전형 - 답변 고칠 때 알려 줌
    changed = []   # 모집 없어서 다른 전형으로 바꾼 줄
    cautions = []  # 지원 제한
    notes = {"dropped": dropped, "changed": changed, "cautions": cautions}
    if not pairs:
        return notes
    rows = [row for _, row in pairs]
    targets = [{"id": i, "track": track, "univ": r.get("univ"), "major": r.get("major"), "method": r.get("method")}
               for i, (track, r) in enumerate(pairs)]

    prompt = MIN_PROMPT.replace("{year}", str(body["admissionYear"])) \
                       .replace("{targets}", json.dumps(targets, ensure_ascii=False)) \
                       .replace("{mock}", json.dumps(body.get("latestMock") or {}, ensure_ascii=False)) \
                       .replace("{schoolType}", str(body.get("schoolType") or "일반고")) \
                       .replace("{known}", KNOWN_FACTS)

    # 2) Sonnet + 웹 검색 - 최대 limit번 (안 주면 SEARCH_LIMIT, 학교당 한 번 정도)
    text = call_claude_search(prompt, model=SONNET, max_tokens=12000, max_uses=limit or SEARCH_LIMIT)

    # <mins> 태그 안을 꺼내고, 태그가 없으면 [ ~ ] 부분이라도 찾기
    if "<mins>" in text:
        body_text = text.split("<mins>")[1].split("</mins>")[0]
    else:
        start, end = text.find("["), text.rfind("]")
        if start == -1 or end == -1:
            print("[수능최저 원문]", text[-2000:])  # 실패하면 끝부분 확인용
            return notes
        body_text = text[start:end + 1]
    found = load_json(body_text) or []
    # 확인용 - 검색이 실제로 뭘 돌려줬는지 (최저가 다 "확인 필요"로 나올 때 원인 찾기, 확인 후 지워도 됨)
    print("[수능최저 결과]", json.dumps(found, ensure_ascii=False)[:1500])

    my = to_num(body.get("naesinAvg"))  # 내 내신 평균 (5등급제)

    # 3) 번호(id)로 찾아서 원래 줄에 덮어쓰기 - rows는 tables 안의 줄을 그대로 가리켜서 바로 반영됨
    for f in found:
        # 번호 - AI가 "0"처럼 글자로 줘도 받음 (숫자만 받으면 줄 전체가 조용히 건너뛰어짐)
        try:
            i = int(f.get("id"))
        except (TypeError, ValueError):
            continue
        if not 0 <= i < len(rows):
            continue
        row, track = rows[i], pairs[i][0]

        # 그 학년도에 이 전형으로 안 뽑으면 표에서 뺌 (아래에서 한꺼번에)
        # 근거 자료 이름이 있을 때만 - 근거 없이 false면 잘못 뺄 수 있어서 그대로 둠
        if f.get("recruit") is False:
            note = f.get("recruitNote") or ""
            alt = f.get("altMethod") or ""
            # 같은 학과를 뽑는 다른 전형이 있으면 빼지 않고 전형만 바꿔서 남김 (최저 등은 아래에서 alt 기준 값으로 채움)
            if note and alt:
                changed.append({"univ": row.get("univ"), "major": row.get("major"),
                                "from": row.get("method"), "to": alt, "note": note})
                print("[전형 바꿈]", row.get("univ"), row.get("major"), row.get("method"), "→", alt)
                row["method"] = alt
                row["methodChanged"] = True   # 화면에서 "전형 바꿈" 표시할 때 씀
                f = {**f, "recruit": True}
            elif note:
                row["_drop"] = True
                dropped.append({"univ": row.get("univ"), "major": row.get("major"),
                                "method": row.get("method"), "note": note})
                print("[모집 없음 - 표에서 뺌]", row.get("univ"), row.get("major"), row.get("method"), "/", note)
                continue
            else:
                print("[모집 없음이라는데 근거 없음 - 그대로 둠]", row.get("univ"), row.get("major"), row.get("method"))

        # 지원 제한 (중복지원 불가 등) - 답변 고칠 때 같이 알려 줌
        if f.get("caution"):
            row["caution"] = f["caution"]
            cautions.append({"univ": row.get("univ"), "major": row.get("major"),
                             "method": row.get("method"), "caution": f["caution"]})

        row["minRule"] = f.get("minRule", "확인 필요")
        row["minMet"] = f.get("minMet", "확인 필요")
        row["minDetail"] = f.get("minDetail", "")
        # 실제 전형 이름이 다르다고 하면(예: 활동우수형 → 종합인재형) 표의 전형 이름도 바꿈 - 괄호 안 지원 자격은 그대로
        m = re.match(r"\s*전형명\s*:\s*([^.]+)\.\s*(.*)", row["minDetail"])
        if m:
            name = m.group(1).strip()
            old = row.get("method") or ""
            qual = old[old.find("("):] if "(" in old else ""
            row["method"] = name + qual
            row["minDetail"] = m.group(2).strip()
            print("[전형명 바꿈]", row.get("univ"), old, "→", row["method"])

        # 전형 반영 비율 - 찾았을 때만 덮어씀 (교과·논술만 이 칸이 있음)
        if f.get("evalWay") and "evalWay" in row:
            row["evalWay"] = f["evalWay"]

        # 입결 - 공식 자료 숫자로 환산 · 차이 · 판정을 코드가 다시 계산
        apply_cut(row, track, f, my)

    # 4) 모집 안 하는 줄 빼기
    for t in tables:
        if t.get("track") != "JEONGSI":
            t["rows"] = [r for r in t.get("rows", []) if not r.get("_drop")]
    return notes




# 정시 표 검색 확인용 프롬프트
# JSON 중괄호랑 안 겹치게 .format 대신 .replace로 채움
JEONGSI_PROMPT = '''
너는 한국 대입 정시 자료를 확인하는 도우미야.
아래 대학·학과의 {year}학년도 정시 모집 정보를 웹에서 찾아서 확인해.
그 학년도 자료가 아직 없으면 가장 최근 학년도 자료를 쓰고, year에 실제로 쓴 학년도를 적어.
검색 중간에 설명을 쓰지 말고, 검색이 끝나면 바로 <rows> 태그만 출력해.

[학교 목록 - AI가 추정으로 만든 값]
{rows}

[학생 모의고사 - 가장 최근 시험]
{mock}

[학교마다 할 일]
1. gun: 모집 군 "가" | "나" | "다". 대학 모집요강, 대학어디가 같은 공식 자료 기준.
2. reflect: 수능 반영 비율 (예: "국25 수40 영20 탐15"). 영어가 비율이 아니라 등급별 감점·가산이면 "국30 수40 탐30 · 영어 등급 감점"처럼 써.
3. cutInfo: 작년 최종 등록자 70% 컷 (백분위 기준, 예: "백분위 88"). 따로 검색하지 말고, 군·반영 비율을 찾다가 같은 검색 결과에서 대학 입학처나 대학어디가 공식 자료가 보였을 때만 바꿔. "70%"의 70을 컷 값으로 쓰지 마. 기사·학원·정리 사이트 숫자는 쓰지 마. 못 봤으면 원래 값을 그대로 두고, 끝에 "(추정)"이 없으면 붙여.
4. myScore: 학생 모의고사 백분위를 이 학교 reflect 비율로 환산한 값 (예: "환산 백분위 86.2"). 영어 감점 방식이면 감점까지 반영해.
5. gapText, verdict: myScore와 cutInfo를 비교해서 다시 정해. cutInfo가 추정치여도 그 숫자로 비교해.
   (기준: 컷보다 3점 넘게 높으면 안정, ±3 안이면 적정, 3~6점 낮으면 소신, 더 낮으면 상향. gapText는 "2.0점 부족"처럼 숫자로)
6. found: gun과 reflect를 {year}학년도 공식 자료(모집요강, 시행계획, 대학 입학처)에서 확인했으면 true, 기사·정리 사이트로만 봤거나 못 찾았으면 false.
7. source: 확인한 자료 이름만 30자 이내 (예: "충남대 2027 정시 모집요강"). 설명 문장 금지.
8. cutChecked: cutInfo를 공식 입시결과 자료에서 찾았으면 true, 원래 추정값을 그대로 뒀으면 false.
못 찾은 값은 절대 지어내지 말고 원래 값을 그대로 둬.

[출력] 아래 태그만 출력해. 태그 밖에는 아무것도 쓰지 마.
<rows>
[{"univ": "", "major": "", "gun": "", "reflect": "", "cutInfo": "", "myScore": "", "gapText": "", "verdict": "", "found": true, "cutChecked": false, "year": 2027, "source": ""}]
</rows>
'''

# 검색으로 표가 바뀐 뒤 답변을 표에 맞게 고치기 (FIX_MODEL)
FIX_ANSWER_PROMPT = '''
아래는 입시 상담 답변과, 검색으로 확인해서 고친 표야.
답변에서 표와 맞지 않는 내용(판정, 모집 군, 군별 학교 배치, 같은 군 중복 안내, 수능최저 유무·충족 여부, 전형 반영 비율)만 표에 맞게 고쳐.
나머지 문장, "**보강할 점**" 부분(3줄 모두), "~요"체 말투, 마크다운 형식, 길이는 그대로 둬. 맞지 않는 내용이 없으면 답변을 그대로 출력해.
표에 있는 학교·전형은 모두 모집하는 전형이야. 아래에 따로 적힌 목록이 없으면 "모집이 없다"는 말을 새로 만들지 마.
고친 답변만 <answer> 태그 안에 출력해. 태그 밖에는 아무것도 쓰지 마.

[답변]
{answer}

[고친 표]
{tables}
{extra}
'''

# 정시 표에서 학교가 하나도 없는 군 - 프롬프트로만 시키면 AI가 자주 빼먹어서 코드가 찾아서 알려 줌
# 정시 표가 여러 개(첫 상담 + 채팅)여도 모든 줄의 군을 합쳐서 봄
def empty_guns(tables):
    rows = [r for t in tables if t.get("track") == "JEONGSI" for r in t.get("rows", [])]
    if not rows:
        return []
    have = {str(r.get("gun") or "").replace("군", "").strip() for r in rows}
    return [g for g in ("가", "나", "다") if g not in have]

# 답변 고치기에 붙이는 추가 지시 - 해당 목록이 있을 때만 붙임 (빈 목록 지시를 붙이면 Haiku가 없는 "모집 없음"을 지어냄)
def fix_extra(notes):
    parts = []
    if notes.get("dropped"):
        parts.append("[모집 없음으로 표에서 뺀 전형 - 이 목록에 있는 것만 모집 없음이야]\n"
                     + json.dumps(notes["dropped"], ensure_ascii=False)
                     + "\n- 답변에서 이 학교·전형을 지원 대상처럼 말하거나 판정을 붙인 부분은 \"○○대 ○○과 ○○전형은 이번 학년도 모집이 없는 것으로 나와요 · 모집요강에서 꼭 확인해 보세요\"처럼 고쳐. 같은 학교의 다른 전형이 표에 남아 있으면 그 전형 얘기는 그대로 둬.")
    if notes.get("changed"):
        parts.append("[같은 학과를 뽑는 다른 전형으로 바꾼 줄]\n"
                     + json.dumps(notes["changed"], ensure_ascii=False)
                     + "\n- 답변에서 바뀌기 전 전형 이름은 바뀐 이름으로 고치고, \"○○대 ○○과는 ○○전형을 뽑지 않아서 ○○전형으로 봤어요\" 한 줄을 핵심 목록에 넣어.")
    if notes.get("cautions"):
        parts.append("[지원 제한]\n"
                     + json.dumps(notes["cautions"], ensure_ascii=False)
                        + "\n- 위 목록에 있는 제한만 그대로 핵심 목록에 한 줄로 넣어. 목록에 없는 제한(중복지원 불가 등)은 새로 만들지 마. 이미 같은 말이 있으면 넣지 마. 지원 제한은 모집이 없다는 뜻이 아니야.")
    if notes.get("emptyGun"):
        guns = "·".join(notes["emptyGun"])
        parts.append(f"[비어 있는 군] {guns}군\n"
                     + f"- 핵심 목록에 \"- {guns}군은 비어 있어요 · {guns}군 원서도 쓸 수 있으니 물어보면 같이 찾아 드릴게요\"를 따로 한 줄로 넣어. 다른 문장 중간에 끼워 넣지 마. 이미 같은 말이 있으면 넣지 마.")
    return "\n\n" + "\n\n".join(parts) if parts else ""


# 정시 표 확인 - 학교마다 군·반영 비율·컷을 검색해서 덮어씀
# 실패하면 원래 표 그대로 둠 (상담 자체가 실패하면 안 되니까)
def fill_jeongsi(tables, body):
    # 1) 정시 표 찾기 - 없으면 할 일 없음
    t = next((t for t in tables if t.get("track") == "JEONGSI"), None)
    if not t or not t.get("rows"):
        return
    rows = t["rows"]
    # 1차 표 판정부터 코드 기준으로 (아래 검색이 실패해도 이 판정이 나감)
    for r in rows:
        jeongsi_verdict(r)

    # 2) 가장 최근 모의고사 - consult_report에서 미리 골라 둔 것
    latest = body.get("latestMock") or {}

    # 3) 프롬프트 채우기 - AI가 만든 값도 같이 보내서 못 찾으면 그대로 두게
    keys = ("univ", "major", "verdict", "gun", "reflect", "cutInfo", "myScore", "gapText")
    prompt = JEONGSI_PROMPT.replace("{year}", str(body["admissionYear"])) \
                           .replace("{rows}", json.dumps([{k: r.get(k) for k in keys} for r in rows], ensure_ascii=False)) \
                           .replace("{mock}", json.dumps(latest, ensure_ascii=False))

    # 4) Sonnet + 웹 검색 - 최대 SEARCH_LIMIT번 (학교당 한 번 정도)
    text = call_claude_search(prompt, model=SONNET, max_tokens=12000, max_uses=SEARCH_LIMIT)
    rows_text = between(text, "rows")
    if not rows_text:
        print("[정시 검색 원문]", text[-2000:])  # 실패하면 끝부분 확인용
        return
    found = load_json(rows_text)

    # 5) 학교 + 학과가 같은 줄끼리 맞춰서 덮어쓰기 - rows는 tables 안의 줄을 그대로 가리켜서 바로 반영됨
    for r in rows:
        f = next((x for x in found
                  if x.get("univ") == r.get("univ") and x.get("major") == r.get("major")), None)
        if not f:
            continue
        for key in ("gun", "reflect", "cutInfo", "myScore", "gapText", "verdict"):
            if f.get(key):
                r[key] = f[key]
        r["checked"] = bool(f.get("found"))  # 공식 자료로 확인했는지 - 나중에 화면 표시용
        r["cutChecked"] = bool(f.get("cutChecked"))  # 컷을 공식 입시결과로 확인했는지
        # 공식 자료로 확인했을 때만 출처를 보여 줌 - "미확인" · 기사 이름이 근거처럼 보이지 않게
        r["source"] = (f.get("source") or "") if f.get("found") else ""
        # 검색으로 바뀐 점수 · 컷으로 판정 다시 계산
        jeongsi_verdict(r)





# 채팅용 첫 상담 요약 - 표 JSON을 통째로 넣지 않고 한 줄씩 (토큰 줄이고 Haiku가 헷갈리지 않게)
def report_brief(report):
    if not isinstance(report, dict):
        return "(없음)"
    lines = []
    ans = (report.get("answer") or "").strip()
    if ans:
        lines.append("[답변]\n" + ans)
    for t in report.get("tables") or []:
        title = t.get("title") or t.get("track") or ""
        for r in t.get("rows") or []:
            cut = r.get("naesinCut") or r.get("naesinRange") or r.get("cutInfo") or ""
            gap = r.get("naesinGapText") or r.get("naesinPos") or r.get("gapText") or ""
            parts = [f"{title}", f"{r.get('univ', '')} {r.get('major', '')}", r.get("method") or (r.get("gun", "") and r.get("gun") + "군"),
                     f"판정 {r.get('verdict', '')}", f"입결 {cut} ({gap})"]
            if r.get("minRule"):
                parts.append(f"최저 {r.get('minRule')} → {r.get('minMet', '')}")
            if r.get("seteukReason"):
                parts.append(f"연결 활동 {r.get('seteukReason')}")
            lines.append("- " + " | ".join(p for p in parts if p))
    return "\n".join(lines) or "(없음)"

# 채팅용 제한 목록 - 첫 상담 표의 caution(중복지원 불가 등) · methodChanged(전형 바꿈)
def report_cautions(report):
    out = []
    for t in (report or {}).get("tables") or [] if isinstance(report, dict) else []:
        for r in t.get("rows") or []:
            name = f"{r.get('univ', '')} {r.get('major', '')} {r.get('method', '')}".strip()
            if r.get("caution"):
                out.append(f"- {name}: {r['caution']}")
            if r.get("methodChanged"):
                out.append(f"- {name}: 원래 고른 전형이 모집하지 않아서 이 전형으로 바꿨음")
    return "\n".join(out) or "(없음)"


# 가장 최근 모의고사 하나 고르기 - AI한테 맡기면 9월 · 11월을 헷갈려서 코드에서 정함
# examDate가 있으면 날짜로, 없으면 시험 이름의 연도 · 월(예: "2026년 11월")로 비교
def latest_mock(mocks):
    if not mocks:
        return {}
    def key(m):
        name = str(m.get("examName") or "")
        y = re.search(r"(20\d\d)", name)
        mo = re.search(r"(\d{1,2})월", name)
        return (str(m.get("examDate") or ""), int(y.group(1)) if y else 0, int(mo.group(1)) if mo else 0)
    return max(mocks, key=key)


# 3. 상담 결과를 만드는 API
# POST 방식으로 /consult/report 주소에 요청이 들어오면 실행
@router.post("/consult/report")
# body: dict - 요청으로 받은 데이터를 딕셔너리 형태로 사용하겠다는 뜻
def consult_report(body: dict):

    # ensure_ascii=False 한글이 유니코드 형태로 바뀌지 않고 그대로 보임
    # json.dumps() - 파이썬 데이터를 JSON 문자열로 바꿈 '{"name": "홍길동", "grade": 2}'
    # 오늘 날짜를 같이 넘겨서 AI가 몇 학년도 요강을 볼지 정하게
    body["today"] = time.strftime("%Y-%m-%d")
    body["admissionYear"] = admission_year(body)
    # 판정 · 최저 충족에 쓸 가장 최근 모의고사 (프롬프트 · 검색 둘 다 이것만 봄)
    body["latestMock"] = latest_mock(body.get("mocks", []))

    data = json.dumps(body, ensure_ascii=False)

    # 상담 지시문에 있는 {data} 자리에 실제 학생 자료를 넣음
    # 뒤에 전형별 표 규칙도 추가해서 AI에게 전달할 준비
    prompt = REPORT_PROMPT.replace("{data}", data).replace("{known}", KNOWN_FACTS) + TABLE_RULES

    try:
        # 클로드에게 상담 내용 요청
        text = call_claude(prompt, model=SONNET, max_tokens=20000)

        # <tables> ~ </tables> 안은 JSON, <answer> ~ </answer> 안은 그냥 글
        # <tables>와 </tables> 사이에 있는 내용만 가져오기
        tables_text = text.split("<tables>")[1].split("</tables>")[0]

        # <answer>와 </answer> 사이에 있는 내용만 가져오기
        # strip()은 앞뒤 공백과 줄바꿈 제거
        answer = text.split("<answer>")[1].split("</answer>")[0].strip()

        # 가져온 표 내용은 JSON 문자열이므로
        # 파이썬에서 사용할 수 있는 리스트와 딕셔너리로 변환
        tables = load_json(tables_text)
        
        # 답변이 끝까지 안 왔으면(출력 잘림) 실패로 처리 - 잘린 답변이 저장되지 않게
        if "</answer>" not in text:
            raise Exception("답변이 잘림 (max_tokens 확인)")
        
        # 상담 목록용 짧은 제목 - 없으면 빈 글자
        title = text.split("<title>")[1].split("</title>")[0].strip() if "<title>" in text else ""


    except Exception as e:
        # ai 호출이나 JSON 변환 중 오류 발생하면
        print("[상담 report 오류]", e)
        # 실패하면 원문 앞부분 확인용
        print(text[:3000] if 'text' in locals() else '응답 없음')  
        return {"error": "상담 답변을 만들지 못했어요"}

    # 2차 - 웹 검색으로 표 확인 (스위치 켜져 있을 때만, 실패해도 1차 결과는 돌려줌)
    if USE_SEARCH:
        try:
            # 정시는 군·반영 비율·컷, 수시는 수능최저
            notes = {}
            if body.get("type") == "JEONGSI":
                fill_jeongsi(tables, body)
                notes = {"emptyGun": empty_guns(tables)}   # 비어 있는 군 - 답변에 꼭 알려 주게
            else:
                notes = fill_min(tables, body) or {}
            # 검색으로 표가 바뀌었을 수 있으니 답변을 표에 맞게 다시 고침 (FIX_MODEL)
            # 모집 없음으로 뺀 전형도 같이 알려 줘서 답변에서 그 학교를 지원 대상처럼 말하지 않게
            fixed = call_claude(FIX_ANSWER_PROMPT.replace("{answer}", answer)
                                                 .replace("{tables}", json.dumps(tables, ensure_ascii=False))
                                                 .replace("{extra}", fix_extra(notes)),
                                model=FIX_MODEL, max_tokens=6000)
            # 끝까지 온 경우만 바꿈 - 잘렸으면 원래 답변 그대로 (잘린 답변이 저장되지 않게)
            if "</answer>" in fixed:
                answer = between(fixed, "answer") or answer
            else:
                print("[답변 고치기 잘림] 원래 답변 사용")
        except Exception as e:
            print("[검색 확인 오류]", e)

    # 못 채운 칸은 "확인 필요"로 (정시 표는 수능최저 칸이 없으니까 제외)
    for t in tables:
        if t.get("track") == "JEONGSI":
            continue
        for row in t.get("rows", []):
            for key in ("minRule", "minMet"):
                if not row.get(key):
                    row[key] = "확인 필요"

    return {"answer": answer, "tables": tables, "title": title}

@router.post("/consult/chat/{consultId}")
def consult_chat(consultId: int, body: dict):
    body["today"] = time.strftime("%Y-%m-%d")
    body["admissionYear"] = admission_year(body)
    body["latestMock"] = latest_mock(body.get("mocks", []))

    # 학생 자료/첫답변/최근대화/새 질문 나눠서 프롬에 넣음
    # body에서 report, history, question을 뺀 나머지(성적,학생부,목표 등)만 모음 → 각각 다른 자리에 넣으려고
    student = {k: v for k, v in body.items() if k not in ("report", "history",  "question")}
    # 목표 학교만 넣는 제한(useGoal)은 첫 답변 전용 - 채팅에서는 빼서 다른 학교도 자유롭게 넣게
    if isinstance(student.get("target"), dict):
        t = student.pop("target")
        student["goalNote"] = {  # 참고용 - 학생이 관심 있는 학교·계열일 뿐, 표에 넣을 학교를 제한하지 않음
            "관심 학교": t.get("univ") or [],
            "희망 계열": t.get("fields") or [],
        }
    # 확인용 - 서버 재시작 반영됐는지, AI가 받는 목표 정보 (확인 후 지워도 됨)
    print("[채팅 목표 정보]", student.get("goalNote"))
    
    # 배열을 학생과 선생님의 대본 모양의 글자로 변경 → ai가 대화 흐름 읽기 쉬움
    # 표가 있는 답변은 표도 JSON으로 붙임 → "그중에 두 번째" 같은 질문에 답할 수 있게
    lines = []
    for h in (body.get("history") or [])[-CHAT_HISTORY_MAX:]:   # 최근 대화만
        who = "학생" if h.get("role") == "USER" else "선생님"
        line = f'{who}: {h.get("content", "")}'
        if h.get("tables"):
            line += "\n(이때 보여 준 표) " + json.dumps(h["tables"], ensure_ascii=False)
        lines.append(line)
    history = "\n".join(lines)


    prompt = CHAT_PROMPT.replace("{data}", json.dumps(student, ensure_ascii=False)) \
                        .replace("{report}", report_brief(body.get("report"))) \
                        .replace("{cautions}", report_cautions(body.get("report"))) \
                        .replace("{history}", history or "(없음)") \
                        .replace("{question}", body.get("question", "")) \
                        .replace("{today}", body["today"]) \
                        .replace("{known}", KNOWN_FACTS) + TABLE_RULES

    try:
        # 검색 켜져 있으면 검색 도구를 같이 줌 - 쓸지 말지는 AI가 질문 보고 정함 (최대 CHAT_SEARCH_LIMIT번)
        if CHAT_SEARCH:
            text = call_claude_search(prompt, model=CHAT_MODEL, max_tokens=8000, max_uses=CHAT_SEARCH_LIMIT)
        else:
            text = call_claude(prompt, model=CHAT_MODEL, max_tokens=8000)

        # 답변이 끝까지 안 왔으면(잘림) 실패
        if "</answer>" not in text:
            raise Exception("답변이 잘림")
        answer = between(text, "answer")
        # between(...) or "[]" 태그 없으면 빈 배열로 처리
        tables = load_json(between(text, "tables") or "[]")
        suggest = load_json(between(text, "suggest") or "[]")

        # 표가 줄만 바로 온 경우 → {track, title, rows} 모양으로 감싸 줌
        if tables and "rows" not in tables[0]:
            r = tables[0]
            track = ("JONGHAP" if "seteukLevel" in r else
                     "NONSUL" if "examType" in r else
                     "JEONGSI" if "gun" in r else "GYOGWA")
            title = {"GYOGWA": "학생부교과", "JONGHAP": "학생부종합", "NONSUL": "논술", "JEONGSI": "정시"}[track]
            tables = [{"track": track, "title": title + " 추천", "rows": tables}]

        # 표를 새로 만들었으면 첫 상담과 똑같이 검색으로 최저 · 모집 여부 확인 (표 만드는 질문일 때만 - 비용 · 시간 때문)
        # 학교 수 + 1번 검색 (1곳이면 2번, 3곳이면 4번) → 답변 글도 표에 맞게 고침
        if tables and USE_SEARCH:
            try:
                univs = {r.get("univ") for t in tables if t.get("track") != "JEONGSI" for r in t.get("rows", [])}
                notes = {}
                if body.get("type") == "JEONGSI":
                    fill_jeongsi(tables, body)
                    # 첫 상담 표의 군도 같이 봐야 함 - 채팅 표만 보면 이미 채운 군을 "비어 있다"고 잘못 말함
                    report_tables = (body.get("report") or {}).get("tables") or []
                    notes = {"emptyGun": empty_guns(tables + report_tables)}
                fixed = call_claude(FIX_ANSWER_PROMPT.replace("{answer}", answer)
                                                     .replace("{tables}", json.dumps(tables, ensure_ascii=False))
                                                     .replace("{extra}", fix_extra(notes)),
                                    model=FIX_MODEL, max_tokens=6000)
                if "</answer>" in fixed:
                    answer = between(fixed, "answer") or answer
            except Exception as e:
                print("[채팅 검색 확인 오류]", e)   # 실패해도 검색 전 답변 그대로 돌려줌

            # 못 채운 칸은 "확인 필요"로 (첫 상담과 같게)
            for t in tables:
                if t.get("track") == "JEONGSI":
                    continue
                for row in t.get("rows", []):
                    for key in ("minRule", "minMet"):
                        if not row.get(key):
                            row[key] = "확인 필요"

    except Exception as e:
        print("[상담 chat 오류]", e)
        print(text[:3000] if 'text' in locals() else '응답 없음')
        return {"error": "답변을 만들지 못했어요"}

    return {"answer": answer, "tables": tables, "suggest": suggest}


# split()은 문자열을 특정 문자를 기준으로 나누는 기능
# [0] - <tables> 앞 내용
# [1] - <tables> 뒤 내용 - 표가 시작되는 부분부터 가져옴