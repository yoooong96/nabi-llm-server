import json
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from ..common.ai import ai_call
from ..common.text import CODE_RE, NUM_RE, _str_or_none, fill_template

router = APIRouter()

# ───────────────────────── 11. 월요일 점검 (WEEK CHECK) ─────────────────────────
# 주간 점검 화면(CHK-01)을 처음 열 때 스프링이 부른다. 결과는 스프링이 plan_week_check에 저장한다
# 못 끝낸 할 일 옮기기, 넣을 날짜·시간, 화면 라벨은 코드가 정한다. 이 프롬프트는 변화 줄, 비율, 넣기·빼기 재료만 고른다
WEEK_CHECK_SYSTEM = """너는 학생의 지난주 학습 결과를 보고 이번 주 플랜의 조정 제안을 쓰는 도우미다.
조정 제안은 학생이 하나씩 켜고 끌 수 있다. 근거는 입력의 사실만 쓴다. 학생이 직접 고친 항목은 바꾸지 않는다."""

WEEK_CHECK_USER = """[입력]
- 플랜 종류: {{planType}}, 이번 주: {{weekNo}}주차, 지난주: {{lastWeek}}
- 과목별 지난주 결과: {{subjects}}
- 약점 변화(정시): {{weakness}}
- 새로 시작한 시험 범위(내신): {{examRange}}
- 지금 비율: {{ratioNow}}, 비율 한계: {{minPct}} 이상 {{maxPct}} 이하
- 뺄 수 있는 할 일: {{droppable}}
- 새로 넣을 수 있는 재료: {{addCandidates}}
- 보여 줄 재료: {{offerCandidates}}

[규칙]
1. changes는 지난주에 달라진 점을 과목별로 한 줄씩 쓴다. 각 줄은 subject, text, state다. 과목별 지난주 결과에 items가 없는 과목은 쓰지 않는다.
   - 내신 text는 "항목 이름 · 진도 A% → B%" 꼴이고 A, B는 입력의 progressFrom, progressTo 값이다. progressFrom이 null이면 지난주에 처음 시작한 항목이므로 "항목 이름 · 지난주에 시작 · 진도 B%"라고 쓰고 B는 progressTo 값이다.
   - 정시 text는 "약점 이름 · 1위 → 3위" 꼴이고 순위는 입력의 rankBefore, rankNow 값이다. rankBefore가 null이면 "약점 이름 · 새로 나타났어요"라고 쓴다. 약점 변화가 비어 있으면 정시도 내신 꼴(진도)로 쓴다.
   - state는 done(진도가 100이 됐거나 약점 순위가 내려감), mid(진도가 올랐거나 약점 순위가 그대로이거나 올라감), new(새 범위나 새 약점) 중 하나다.
2. pct.to는 과목별 새 비율이다. 정수이고 5의 배수이며 합이 정확히 100이다. 각 과목은 minPct 이상 maxPct 이하다. 바꿀 이유가 없으면 ratioNow 그대로 두고 pct.why를 null로 한다. 한 번에 바꾸는 폭은 과목당 10 이하다.
3. pct.why는 한 문장 40자 이내이고 남은 범위나 약점 순위처럼 입력의 사실을 근거로 쓴다.
4. add는 addCandidates 중 하나의 seedId와 why(한 문장 40자 이내)다. 넣을 이유가 없으면 null이다. 같은 과목, 같은 주제를 이미 넣었다는 표시가 있는 재료는 고르지 않는다.
5. drop은 droppable 중 하나의 taskId와 why(한 문장 40자 이내)다. 뺄 이유가 없으면 null이다. 입력에 없는 taskId를 만들지 않는다.
6. offerSeedIds는 offerCandidates 중 학생에게 보여 줄 만한 seedId 배열이다. 최대 2개이고 add에 쓴 seedId는 넣지 않는다.
7. 말투는 해요체다. 성적이 오른다는 약속, 학생 평가, 걱정을 부추기는 말은 쓰지 않는다.
8. 제안은 아직 적용되지 않았다. why에 "올렸어요", "높였어요", "넣었어요", "뺐어요"처럼 이미 바꾼 것으로 쓰지 않고 "올리면 좋아요", "넣어 보세요", "빼도 괜찮아요"처럼 권하는 말로 쓴다.
9. 학생은 비율, 넣기, 빼기를 따로 켜고 끈다. 각 why는 다른 제안을 언급하지 않고 그것만 읽어도 맞는 말이어야 한다. add.why와 drop.why에는 비율이나 비중 이야기를 쓰지 않는다.
10. drop을 적용하면 그 제안의 남은 할 일이 모두 빠진다. drop.why에 "하나만", "일부만"처럼 조금만 빠지는 것으로 쓰지 않는다.
11. 제안끼리 방향이 엇갈리지 않게 한다. add와 drop은 같은 과목에서 함께 고르지 않는다. 비율을 낮추는 과목은 add로 고르지 않고, 비율을 올리는 과목은 drop으로 고르지 않는다.
12. 모든 why는 가장 중요한 이유 하나만 담은 짧은 한 문장이다. 공백을 포함해 30자 안팎으로 쓰고 40자를 절대 넘지 않는다. 두 과목을 함께 설명하지 않는다.
13. 설명, 인사말, 코드블록 없이 JSON 하나만 출력한다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따른다.

[출력 형식]
{"changes":[{"subject":"문자열","text":"문자열","state":"done, mid, new 중 하나"}],"pct":{"to":{"과목 이름":5의 배수 정수},"why":"문자열 또는 null"},"add":{"seedId":"입력의 seedId","why":"문자열, 40자 이내"} 또는 null,"drop":{"taskId":"입력의 taskId","why":"문자열, 40자 이내"} 또는 null,"offerSeedIds":["입력의 seedId"]}
- pct.to의 과목은 입력 과목과 같고 합이 100이다. 바꿀 이유가 없으면 ratioNow 그대로 쓰고 why는 null이다.
- offerSeedIds는 최대 2개이고 없으면 빈 배열 []이다. 정해진 키 외의 키는 쓰지 않는다."""

class WeekCheckItem(BaseModel):
    name: str
    progressFrom: Optional[int] = None      # null이면 지난주에 새로 시작한 항목
    progressTo: int


class WeekCheckSubject(BaseModel):
    name: str                               # 과목 이름(국어, 영어, 수학). 프롬프트와 pct.to가 이 이름을 쓴다
    checkRate: int
    items: List[WeekCheckItem] = []


class WeekCheckWeak(BaseModel):
    subject: Optional[str] = None
    name: str
    rankBefore: Optional[int] = None
    rankNow: int


class WeekCheckDrop(BaseModel):
    taskId: str
    subject: str
    title: str
    reasonHint: Optional[str] = None


class WeekCheckSeed(BaseModel):
    seedId: str
    subject: str
    topic: str
    facts: List[str] = []


class WeekCheckReq(BaseModel):
    planType: str
    weekNo: int
    lastWeek: str
    subjects: List[WeekCheckSubject]
    weakness: List[WeekCheckWeak] = []
    examRange: List[str] = []
    ratioNow: dict                          # {"국어": 30, ...}
    minPct: int
    maxPct: int
    droppable: List[WeekCheckDrop] = []
    addCandidates: List[WeekCheckSeed] = []
    offerCandidates: List[WeekCheckSeed] = []


WEEK_STATES = {"done", "mid", "new"}
WEEK_WHY_MAX = 40
WEEK_PCT_STEP = 10
WEEK_ADD_MIN_RATE = 50          # 지난주에 절반도 못 한 과목에는 새 제안을 넣지 않는다 (밀린 할 일 옮기기와 겹쳐 부담이 커진다)
# why 문구 검사: 이미 적용한 것처럼 쓴 말 / 다른 제안(비율)에 기댄 말 / 일부만 빠진다는 말
WEEK_DONE_RE = re.compile(r"(올렸|높였|늘렸|내렸|낮췄|줄였|바꿨|옮겼|넣었|추가했|뺐)(어요|습니다)")
WEEK_RATIO_WORD_RE = re.compile(r"비율|비중")
WEEK_PART_RE = re.compile(r"하나(?!도)|한 개|일부")
WEEK_PROGRESS_RE = re.compile(r"^(.+?)\s*·\s*진도\s*(\d+)\s*%\s*→\s*(\d+)\s*%$")
WEEK_NEW_RE = re.compile(r"^(.+?)\s*·\s*지난주에 시작\s*·\s*진도\s*(\d+)\s*%$")
WEEK_RANK_RE = re.compile(r"^(.+?)\s*·\s*(\d+)\s*위\s*→\s*(\d+)\s*위$")
WEEK_NEW_WEAK_RE = re.compile(r"^(.+?)\s*·\s*새로 나타났어요$")


def _progress_state(p_from, p_to) -> str:
    if p_from is None:
        return "new"
    return "done" if p_to >= 100 else "mid"


def _week_change_of(it: WeekCheckItem) -> str:
    if it.progressFrom is None:
        return f"{it.name} · 지난주에 시작 · 진도 {it.progressTo}%"
    return f"{it.name} · 진도 {it.progressFrom}% → {it.progressTo}%"


def fallback_week_check(data: WeekCheckReq) -> dict:
    """AI가 실패했을 때 코드가 대신한다. 과목마다 진도 변화가 가장 큰 항목 한 줄, 비율 그대로, 넣기·빼기 없음."""
    changes = []
    for s in data.subjects:
        if not s.items:
            continue
        it = max(s.items, key=lambda x: (x.progressTo - (x.progressFrom or 0)))
        changes.append({"subject": s.name, "text": _week_change_of(it), "state": _progress_state(it.progressFrom, it.progressTo)})
    return {"changes": changes, "pct": {"to": dict(data.ratioNow), "why": None},
            "add": None, "drop": None, "offerSeedIds": []}


def _week_why(v, allowed_nums: set, where: str) -> str:
    why = _str_or_none(v)
    if not why:
        raise ValueError(f"{where} why가 비었습니다")
    if len(why) > WEEK_WHY_MAX:
        raise ValueError(f"{where} why가 {WEEK_WHY_MAX}자를 넘습니다")
    if CODE_RE.search(why):
        raise ValueError(f"{where} why에 내부 코드가 들어 있습니다")
    if not set(NUM_RE.findall(why)) <= allowed_nums:
        raise ValueError(f"{where} why에 입력에 없던 숫자가 들어 있습니다")
    if WEEK_DONE_RE.search(why):
        raise ValueError(f"{where} why가 이미 적용한 것처럼 쓰였습니다: {why}")
    if where != "pct" and WEEK_RATIO_WORD_RE.search(why):
        raise ValueError(f"{where} why가 비율 제안에 기댑니다: {why}")
    if where == "drop" and WEEK_PART_RE.search(why):
        raise ValueError(f"drop why가 일부만 빼는 것처럼 쓰였습니다: {why}")
    return why


def normalize_week_check(raw: dict, data: WeekCheckReq, allowed_nums: set) -> dict:
    """규칙을 어기면 ValueError(재시도 대상). state는 숫자에서 다시 계산해 맞춘다.
    같은 과목의 둘째 줄과 입력에 없는 offerSeedIds는 다시 부르지 않고 버린다(벤치마크 밖 실제 입력에서 자주 나옴)."""
    names = [s.name for s in data.subjects]
    use_weak = data.planType == "JEONGSI" and bool(data.weakness)

    # 1) changes: 과목마다 한 줄, 숫자는 입력과 같아야 한다
    changes, seen = [], set()
    for c in raw.get("changes") or []:
        if not isinstance(c, dict):
            raise ValueError("changes 원소가 객체가 아닙니다")
        subj, text = c.get("subject"), _str_or_none(c.get("text"))
        if subj in seen:                   # 과목마다 한 줄: 둘째 줄부터는 버린다
            continue
        if subj not in names or not text:
            raise ValueError(f"changes 과목이 입력과 다릅니다: {subj}")
        seen.add(subj)
        if use_weak:
            weaks = [w for w in data.weakness if w.subject in (None, subj)]
            m, m_new = WEEK_RANK_RE.match(text), WEEK_NEW_WEAK_RE.match(text)
            if m:
                w = next((w for w in weaks if w.name == m.group(1).strip()), None)
                if not w or w.rankBefore != int(m.group(2)) or w.rankNow != int(m.group(3)):
                    raise ValueError(f"{subj} 약점 순위가 입력과 다릅니다")
                state = "done" if w.rankNow > w.rankBefore else "mid"
            elif m_new:
                w = next((w for w in weaks if w.name == m_new.group(1).strip()), None)
                if not w or w.rankBefore is not None:
                    raise ValueError(f"{subj} 새 약점이 입력과 다릅니다")
                state = "new"
            else:
                raise ValueError(f"{subj} 약점 줄 꼴이 다릅니다")
        else:
            items = next(s.items for s in data.subjects if s.name == subj)
            m, m_new = WEEK_PROGRESS_RE.match(text), WEEK_NEW_RE.match(text)
            if m:
                it = next((it for it in items if it.name == m.group(1).strip()), None)
                if not it or it.progressFrom != int(m.group(2)) or it.progressTo != int(m.group(3)):
                    raise ValueError(f"{subj} 진도 숫자가 입력과 다릅니다: {text}")
            elif m_new:
                it = next((it for it in items if it.name == m_new.group(1).strip()), None)
                if not it or it.progressFrom is not None or it.progressTo != int(m_new.group(2)):
                    raise ValueError(f"{subj} 새로 시작한 항목이 입력과 다릅니다: {text} / 입력 {[i.name for i in items]}")
            else:
                raise ValueError(f"{subj} 진도 줄 꼴이 다릅니다")
            state = _progress_state(it.progressFrom, it.progressTo)
        changes.append({"subject": subj, "text": text, "state": state})
    need = [s.name for s in data.subjects if s.items] if not use_weak else []
    if not set(need) <= seen:
        raise ValueError("changes에 빠진 과목이 있습니다")

    # 2) pct: 합 100, 5의 배수, 한계 안, 과목당 10 이하
    pct = raw.get("pct") if isinstance(raw.get("pct"), dict) else {}
    to = pct.get("to") if isinstance(pct.get("to"), dict) else {}
    if set(to) != set(names):
        raise ValueError("pct.to 과목이 입력과 다릅니다")
    total = 0
    for n in names:
        v, now = to[n], data.ratioNow.get(n)
        if isinstance(v, bool) or not isinstance(v, int) or v % 5 != 0:
            raise ValueError(f"{n} 비율이 5의 배수 정수가 아닙니다")
        if v != now and not (data.minPct <= v <= data.maxPct):
            raise ValueError(f"{n} 비율이 한계를 벗어났습니다")
        if now is not None and abs(v - now) > WEEK_PCT_STEP:
            raise ValueError(f"{n} 비율 변화가 {WEEK_PCT_STEP}을 넘습니다")
        total += v
    if total != 100:
        raise ValueError(f"비율 합이 {total}입니다")
    changed = any(to[n] != data.ratioNow.get(n) for n in names)
    why = _week_why(pct.get("why"), allowed_nums, "pct") if changed else None

    # 3) add / drop / offer: 입력에 있는 id만
    add = raw.get("add")
    if add is not None:
        if not isinstance(add, dict) or add.get("seedId") not in {c.seedId for c in data.addCandidates}:
            raise ValueError("add.seedId가 입력에 없습니다")
        add = {"seedId": add["seedId"], "why": _week_why(add.get("why"), allowed_nums, "add")}
    drop = raw.get("drop")
    if drop is not None:
        if not isinstance(drop, dict) or drop.get("taskId") not in {d.taskId for d in data.droppable}:
            raise ValueError("drop.taskId가 입력에 없습니다")
        drop = {"taskId": drop["taskId"], "why": _week_why(drop.get("why"), allowed_nums, "drop")}
    # 방향이 엇갈리는 제안은 다시 부르지 않고 버린다: 비율을 낮추는 과목에 넣기, 올리는 과목에서 빼기, 같은 과목에서 넣기와 빼기
    diff = {n: to[n] - data.ratioNow.get(n, to[n]) for n in names}
    add_subj = next((c.subject for c in data.addCandidates if add and c.seedId == add["seedId"]), None)
    drop_subj = next((d.subject for d in data.droppable if drop and d.taskId == drop["taskId"]), None)
    if drop and diff.get(drop_subj, 0) > 0:
        drop = drop_subj = None
    if add and (diff.get(add_subj, 0) < 0 or add_subj == drop_subj):
        add = None
    offer_ids = {c.seedId for c in data.offerCandidates}
    offers = raw.get("offerSeedIds") or []
    if not isinstance(offers, list):
        offers = []
    # 입력에 없는 id, add에 쓴 id는 버리고 최대 2개만
    offers = [o for o in offers if o in offer_ids and not (add and o == add["seedId"])][:2]

    return {"changes": changes, "pct": {"to": {n: to[n] for n in names}, "why": why},
            "add": add, "drop": drop, "offerSeedIds": list(dict.fromkeys(offers))}


@router.post("/weekCheck")
def week_check(data: WeekCheckReq):
    names = [s.name for s in data.subjects]
    if not names or len(set(names)) != len(names) or set(data.ratioNow) != set(names):
        raise HTTPException(status_code=400, detail="과목과 지금 비율의 과목이 다릅니다")
    if sum(data.ratioNow.values()) != 100:
        raise HTTPException(status_code=400, detail="지금 비율의 합이 100이 아닙니다")
    # 지난주에 항목이 있었는데 절반도 못 한 과목의 재료는 AI에게 주지 않는다 (지난주에 할 일이 없던 과목은 그대로 둔다)
    low = {s.name for s in data.subjects if s.items and s.checkRate < WEEK_ADD_MIN_RATE}
    data = data.model_copy(update={"addCandidates": [c for c in data.addCandidates if c.subject not in low]})
    has_line = any(s.items for s in data.subjects) or bool(data.weakness)
    if not has_line and not data.addCandidates and not data.droppable:
        return {**fallback_week_check(data), "fallback": False}   # 지난주에 볼 것이 없으면 AI를 부르지 않는다

    dump = lambda v: json.dumps(v, ensure_ascii=False)
    values = {
        "planType": data.planType,
        "weekNo": str(data.weekNo),
        "lastWeek": data.lastWeek,
        "subjects": dump([s.model_dump() for s in data.subjects]),
        "weakness": dump([w.model_dump() for w in data.weakness]) if data.weakness else "없음",
        "examRange": dump(data.examRange) if data.examRange else "없음",
        "ratioNow": dump(data.ratioNow),
        "minPct": str(data.minPct),
        "maxPct": str(data.maxPct),
        "droppable": dump([d.model_dump() for d in data.droppable]) if data.droppable else "없음",
        "addCandidates": dump([c.model_dump() for c in data.addCandidates]) if data.addCandidates else "없음",
        "offerCandidates": dump([c.model_dump() for c in data.offerCandidates]) if data.offerCandidates else "없음",
    }
    prompt = fill_template(WEEK_CHECK_USER, values)
    allowed_nums = set(NUM_RE.findall(" ".join(values.values())))

    for _ in range(2):                         # 형식이 깨졌을 때만 한 번 더 (벤치마크 설정: 재시도 1회)
        try:
            response = ai_call("weekCheck",
                model="claude-haiku-5-5",
                max_tokens=3000,
                timeout=20.0,
                output_config={"effort": "medium"},
                system=WEEK_CHECK_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = "".join(b.text for b in response.content if b.type == "text")
        except Exception as e:                 # 호출 자체가 실패하면 다시 부르지 않고 대체한다
            print("weekCheck 호출 실패:", e)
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
            return {**normalize_week_check(parsed, data, allowed_nums), "fallback": False}
        except ValueError as e:
            print("weekCheck 검증 실패:", e)

    return {**fallback_week_check(data), "fallback": True}
