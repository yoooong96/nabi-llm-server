"""여러 호출이 같이 쓰는 글 다루기 도구"""
import re


def fill_template(template: str, values: dict) -> str:
    """{{이름}}을 한 번에 바꾼다. 바꾼 글 안에 {{...}}가 있어도 다시 바뀌지 않는다."""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), template)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _str_or_none(v):
    if v is None:
        return None
    s = str(v).strip()
    return s if s and s.lower() != "null" else None


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


NUM_RE = re.compile(r"\d+")            # 6번 /suggest도 이 값을 쓴다


# 학생 화면에 나가면 안 되는 내부 코드 (계획 기준, 구간 종류, 과목 코드)
CODE_RE = re.compile(r"EXAM_RANGE|TEXTBOOK_PROGRESS|FINAL_CHECK|(?<![A-Za-z])(?:KOREAN|ENGLISH|KOR|ENG|MATH)(?![A-Za-z])")
