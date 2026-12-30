# 입시 로드맵 만들기 - 고른 상담 요약으로 학기별 목표 한 줄 + 할 일 + 방학 할 일 만들기
# Spring makeRoadmap이 부름 → 결과를 roadmap.content의 semesters로 저장
# 숫자 목표(내신 몇 등급)는 화면이 기준 학교에 맞춰 계산하니까 여기서는 글만 만듦
# 할 일은 특정 학교가 아니라 희망 학과 · 전형 종류 기준 (Spring planFocus → focusTarget) - 어느 학교를 눌러도 같은 할 일
from fastapi import APIRouter
from .llm import call_claude, HAIKU
from .consult_util import between, load_json
import json
import time

router = APIRouter()

# 로드맵 모델 - 요약을 학기별로 나눠 배치하는 일이라 Haiku로 충분
ROADMAP_MODEL = HAIKU

# JSON 중괄호랑 안 겹치게 .format 대신 .replace로 채움
ROADMAP_PROMPT = '''
너는 고등학생 입시 상담 선생님이야. 아래 상담 요약을 바탕으로 남은 학기마다 할 일을 정리한 로드맵을 만들어.

[학생 자료]
{data}
- actual: 학기별 실제 내신 평균 (5등급제). nowSem: 지금 학기.
- nowSem 학기 성적이 actual에 이미 있으면 그 학기 시험은 끝난 거야.
- focus: 할 일 기준이야. majors(희망 학과), method(전형 종류), verdict(가장 도전적인 판정), minRule(확인된 수능 최저, 없으면 "없음").
- targets: 상담에서 판정한 학교들 (학교 이름은 뺐음). verdict는 판정, minRule은 수능 최저.

[상담 요약] (최신 상담이 앞)
{summaries}

[만들 학기] (이 순서 그대로, 하나도 빠짐없이)
{semesters}

[규칙]
- 할 일은 특정 학교가 아니라 focus(희망 학과 · 전형 종류) 기준으로 써. 화면에서 어느 목표 학교를 눌러도 같은 할 일이 보여.
- focus · todos · vacTodos에 대학 이름을 쓰지 마 (예: "연세대 면접 준비" 금지 → "종합 전형 면접 준비하기").
- 상담 요약의 세특 방향 · 노력 방향을 남은 학기에 알맞게 나눠 배치해. 요약에 없는 새 과목, 새 숫자를 만들지 마.
- 등급 · 백분위 숫자를 쓰지 마 (예: "국어 1등급 목표", "내신 1.2 유지" 금지). 목표 숫자는 화면이 성적에 맞춰 따로 계산해. "국어 비문학 보완하기"처럼 할 일만 써.
- 대입 자기소개서는 폐지됐어. 자소서 · 자기소개서 할 일은 쓰지 마.
- 지금 학기 시험이 이미 끝났으면 그 학기 todos는 학기 말에 할 일(세특 마무리, 생기부 점검 등)로 쓰고, 방학 할 일에 무게를 둬.
- 3학년 1학기: 마지막 내신, 세특 마무리, 면접 준비처럼 원서 전에 할 일. focus.minRule이 "없음"이 아닐 때만 "6월 모의평가로 수능 최저 점검"을 넣어.
- 3학년 2학기 (수시면): 수시 6장 정하기, 면접 준비. targets의 판정(상향 · 소신 · 적정 · 안정)으로 6장 구성을 제안해. focus.method에 논술이 없으면 논술 준비는 쓰지 마.
- focus.minRule이 "없음"이 아니면 그 최저 과목 준비를 알맞은 학기에 넣어. "없음"이면 수시 로드맵에 모의고사 · 수능 최저 할 일을 넣지 마.
- 정시(type이 "JEONGSI")면 내신 대신 모의고사 영역별 학습 계획 중심으로.
- focus: 그 학기 핵심 목표 한 줄, 20자 안팎.
- todos: 학기 중 할 일 3개. vacTodos: 방학 할 일 2개 (그 학기 vacation이 null이면 빈 배열).
- 할 일은 25자 안팎의 "~하기" 형태 (예: "수학과제 탐구 보고서 완성하기", "6월 모의평가로 최저 확인하기").

[출력 형식] 아래 태그만 출력해. 태그 밖에는 아무것도 쓰지 마.
<semesters>
[{"sem": "2-2", "focus": "", "todos": ["", "", ""], "vacTodos": ["", ""]}]
</semesters>
'''

# 프롬프트에 넣을 학교 칸 - 필요한 것만 (토큰 줄이기)
# 학교 이름(univ)은 뺌 - 할 일에 특정 학교 이름이 들어가지 않게
TARGET_KEYS = ("major", "method", "verdict", "minRule")


# 로드맵 만들기
# body: type, nowSem, semesters[{sem, label, vacation}], actual{"2-1": 2.2}, targets[...], summaries[...]
@router.post("/consult/roadmap")
def consult_roadmap(body: dict):
    sems = body.get("semesters") or []
    if not sems:
        return {"error": "남은 학기가 없어요"}

    data = {
        "type": body.get("type"),
        "today": time.strftime("%Y-%m-%d"),
        "nowSem": body.get("nowSem"),
        "actual": body.get("actual") or {},
        # 할 일 기준 - 학교 이름(univ)은 빼고 학과 · 전형 종류 · 판정 · 최저만
        "focus": {k: v for k, v in (body.get("focusTarget") or {}).items() if k != "univ"},
        "targets": [{k: t.get(k) for k in TARGET_KEYS if t.get(k) is not None}
                    for t in (body.get("targets") or [])],
    }

    prompt = ROADMAP_PROMPT.replace("{data}", json.dumps(data, ensure_ascii=False)) \
                           .replace("{summaries}", json.dumps(body.get("summaries") or [], ensure_ascii=False)) \
                           .replace("{semesters}", json.dumps(sems, ensure_ascii=False))

    try:
        text = call_claude(prompt, model=ROADMAP_MODEL, max_tokens=6000)

        # 마지막 태그까지 왔는지 - 잘렸으면 실패 (잘린 로드맵이 저장되지 않게)
        if "</semesters>" not in text:
            raise Exception("로드맵이 잘림 (max_tokens 확인)")

        raw = between(text, "semesters")
        rows = load_json(raw) if raw else None
        if not isinstance(rows, list):
            print("[로드맵] semesters JSON 읽기 실패 ↓")
            print(raw)
            return {"error": "학기별 할 일을 읽지 못했어요"}

        # 요청한 학기 순서대로 맞추기 - LLM이 빠뜨린 학기는 빈 칸으로
        by_sem = {str(r.get("sem")): r for r in rows if isinstance(r, dict)}
        result = []
        for s in sems:
            r = by_sem.get(s["sem"], {})
            result.append({
                "sem": s["sem"],
                "label": s.get("label"),
                "vacation": s.get("vacation"),
                "focus": r.get("focus") or "",
                "todos": [str(x) for x in (r.get("todos") or [])][:4],
                # 방학 없는 학기(3-2)는 방학 할 일 비움
                "vacTodos": [str(x) for x in (r.get("vacTodos") or [])][:3] if s.get("vacation") else [],
            })
        return {"semesters": result}
    except Exception as e:
        print("[로드맵 오류]", e)
        print(text[:3000] if 'text' in locals() else '응답 없음')
        return {"error": "로드맵을 만들지 못했어요"}