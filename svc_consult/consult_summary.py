# 입시 상담 끝내기 - 전체 대화를 읽고 최종 요약 만들기
# Spring endConsult가 상담 끝낼 때 딱 한 번 부름 → 결과를 consult_summary 테이블에 저장
from fastapi import APIRouter
from .llm import call_claude, SONNET, HAIKU
from .consult_util import admission_year, between, load_json
# 공식 자료로 확인한 학교 사실 (최저 · 전형명 · 중복지원) - 상담 · 채팅과 같은 값을 씀
from .consult import KNOWN_FACTS
import json
import time

router = APIRouter()

# 요약 모델 - Haiku는 대화 중 바로잡힌 사실 · 학교 빠뜨림이 많아서 Sonnet (상담당 한 번만 부름)
SUMMARY_MODEL = SONNET

# JSON 중괄호랑 안 겹치게 .format 대신 .replace로 채움
SUMMARY_PROMPT = '''
너는 고등학생 입시 상담 선생님이야. 아래 상담 전체를 읽고, 학생이 나중에 다시 볼 최종 요약을 만들어.

[학생 자료] (상담 시작할 때 기준, 내신은 5등급제, 모의고사는 9등급)
{data}

[첫 상담 답변]
{report}

[전체 대화] (시간 순서)
{history}
{known}

[규칙]
- 대화에 나온 내용만 써. 대화에 없던 새 학교, 새 숫자, 새 조언을 만들지 마.
- 판정이 대화 중에 바뀌었으면 가장 마지막 판단을 써. 학생이 나중에 말한 조건(예: "서울만", "논술은 안 해")도 반영해.
- 대화 중에 바로잡힌 사실(최저 유무, 전형 이름, 모집 여부)은 바로잡힌 쪽을 써. 첫 상담 표 값보다 [확인된 사실]과 나중 대화가 먼저야.
- 존댓말 "~요"체, 학생에게 직접 말하듯. "이 학생은" 같은 제3자 말투 금지.

[score_analysis] 성적 분석 2~3문장, 200자 이내
- 내신·모의고사로 어느 계열·전형에서 어느 구간인지, 강점 과목과 약점 과목, 수능최저 충족 가능성.
- 정시 상담(type이 "JEONGSI")이면 내신 얘기 없이 모의고사 영역별 강점·약점과 군별 위치로.

[univ_verdict] 대학별 판정 표, 최대 10줄
- 넣을 학교: 목표 학교 + 학생이 대화에서 이름을 말한 학교 + 대화 중 표나 판정이 나온 학교 전부. 목표에 없거나 판정이 상향이어도 빼지 마.
- 순서: 목표 학교 → 학생이 직접 물어본 학교 → 추천받은 학교.
- 같은 학교·학과가 교과와 종합처럼 전형만 다르면 따로 한 줄씩. 10줄을 넘으면 추천받은 학교부터 학교당 한 줄(더 유리한 전형)로 줄여. 학생이 물어본 학교는 줄이지 마.
- 대화에서 "모집 없음"이나 "다른 전형으로 바뀜"으로 나온 전형은 넣지 마 (바뀐 전형으로 넣어).
- verdict는 "안정" | "적정" | "소신" | "상향" 중 하나.
- minRule은 수능최저를 짧게 (예: "3합 7", "없음", "확인 필요"). 정시면 빈 글자 "".
- method는 그 대학의 실제 전형 이름 (예: "학생부교과 추천형", "학생부종합 종합인재형"). 정시면 "가군"처럼 군을 써.

[seteuk_direction] 세특 방향 2~3줄
- 수시면: 학생부 기록에서 이어 갈 탐구 주제, 다음 학기 들으면 좋은 선택과목 (이미 들은 과목·지난 학기는 제외).
- 정시면: 반영 비율이 높은 영역 중심의 영역별 학습 전략.

[effort_direction] 노력 방향 2~3줄
- 끌어올릴 과목과 목표, 유지해야 할 내신, 면접·최저 준비처럼 지금부터 할 일.
- 목표 숫자(예: "국어 백분위 67 → 75")는 대화에서 실제로 나온 숫자만 써. 대화에 목표 숫자가 없었으면 "국어 백분위 67 · 주 2회 80분 세트"처럼 지금 숫자와 할 일만 써.

[줄 쓰는 법] seteuk_direction, effort_direction의 각 줄은 30자 안팎의 짧은 할 일 형태로 (예: "2학년 1학기 내신 1.8 이내 유지", "수학·정보 세특에 데이터 분석 탐구 1건 더").

[출력 형식] 아래 네 태그만 이 순서로 출력해. 태그 밖에는 아무것도 쓰지 마.
<score_analysis>
문장
</score_analysis>
<univ_verdict>
[{"univ": "", "major": "", "method": "", "verdict": "", "minRule": ""}]
</univ_verdict>
<seteuk_direction>
["할 일1", "할 일2"]
</seteuk_direction>
<effort_direction>
["할 일1", "할 일2"]
</effort_direction>
'''

# 표는 요약에 필요한 칸만 남겨서 토큰 줄이기 (Haiku는 10만 토큰 넘으면 단가 5배)
TABLE_KEYS = ("univ", "major", "method", "gun", "verdict", "minRule")

def slim_tables(tables):
    return [{"track": t.get("track"),
             "rows": [{k: r.get(k) for k in TABLE_KEYS if r.get(k)} for r in t.get("rows", [])]}
            for t in (tables or [])]


# 상담 끝내기 요약
# body: Spring studentBody + report{answer, tables} + history[{role, content, tables}] (전체 대화)
@router.post("/consult/summary/{consultId}")
def consult_summary(consultId: int, body: dict):
    body["today"] = time.strftime("%Y-%m-%d")
    body["admissionYear"] = admission_year(body)

    # 학생 자료 / 첫 답변 / 전체 대화 나눠서 프롬프트에 넣음
    student = {k: v for k, v in body.items() if k not in ("report", "history")}
    report = body.get("report", {})
    report = {"answer": report.get("answer", ""), "tables": slim_tables(report.get("tables"))}

    # 전체 대화 - 채팅처럼 대본 모양, 표는 필요한 칸만
    lines = []
    for h in body.get("history", []):
        who = "학생" if h.get("role") == "USER" else "선생님"
        line = f'{who}: {h.get("content", "")}'
        if h.get("tables"):
            line += "\n(이때 보여 준 표) " + json.dumps(slim_tables(h["tables"]), ensure_ascii=False)
        lines.append(line)
    history = "\n".join(lines)

    prompt = SUMMARY_PROMPT.replace("{data}", json.dumps(student, ensure_ascii=False)) \
                           .replace("{report}", json.dumps(report, ensure_ascii=False)) \
                           .replace("{history}", history or "(첫 답변 이후 대화 없음)") \
                           .replace("{known}", KNOWN_FACTS)

    try:
        text = call_claude(prompt, model=SUMMARY_MODEL, max_tokens=6000)

        # 마지막 태그까지 왔는지 - 잘렸으면 실패 (잘린 요약이 저장되지 않게)
        if "</effort_direction>" not in text:
            raise Exception("요약이 잘림 (max_tokens 확인)")

        # 판정 표 JSON - 읽기 실패하면 원문을 찍고 실패로 돌려줌 (빈 요약이 저장되지 않게)
        univ = load_json(between(text, "univ_verdict") or "[]")
        if univ is None:
            print("[상담 요약] univ_verdict JSON 읽기 실패 ↓")
            print(between(text, "univ_verdict"))
            return {"error": "판정 표를 읽지 못했어요"}

        return {
            "scoreAnalysis": between(text, "score_analysis") or "",
            "univVerdict": univ,
            "seteukDirection": load_json(between(text, "seteuk_direction") or "[]") or [],
            "effortDirection": load_json(between(text, "effort_direction") or "[]") or [],
        }
    except Exception as e:
        print("[상담 요약 오류]", e)
        print(text[:3000] if 'text' in locals() else '응답 없음')
        return {"error": "요약을 만들지 못했어요"}