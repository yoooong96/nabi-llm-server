# 입시 상담 기능들(첫 답변·채팅·요약·로드맵)이 같이 쓰는 공통 함수
import json
import time
import re
import json_repair


# 지원 학년도 계산 - 학생부·내신에서 가장 높은 학년 기준
# 예) 2026년 12월에 고3 → 2027학년도, 고2 → 2028학년도
def admission_year(body):
    grade = 1
    texts = [r.get("gradePeriod") or "" for r in body.get("record", [])] \
          + [n.get("term") or "" for n in body.get("naesin", [])]
    for s in texts:
        m = re.search(r"고(\d)", s)
        if m:
            grade = max(grade, int(m.group(1)))
    # 모의고사 학년도 같이 봄 (정시는 내신·학생부가 없을 수 있어서)
    for mk in body.get("mocks", []):
        if mk.get("schoolGrade"):
            grade = max(grade, int(mk["schoolGrade"]))
    now = time.localtime()
    base = now.tm_year + 1 if now.tm_mon >= 3 else now.tm_year  # 3월부터 새 학년
    return base + (3 - grade)

# <태그> ~ </태그> 사이 글자 꺼내기 - 태그가 없으면 None
def between(text, tag):
    if f"<{tag}>" not in text:
        return None
    return text.split(f"<{tag}>")[1].split(f"</{tag}>")[0].strip()

# JSON 읽기 - AI가 괄호·쉼표를 빼먹어도 자동으로 고쳐서 읽음
def load_json(s):
    try:
        return json.loads(s)  # 여기는 json.loads 그대로 - 바꾸면 안 됨
    except json.JSONDecodeError:
        print("[JSON 자동 복구] 괄호·쉼표가 깨져서 고쳐서 읽음")
        return json_repair.loads(s)