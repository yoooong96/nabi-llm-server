from fastapi import APIRouter, UploadFile, File
from .llm import call_claude, to_json, SONNET, HAIKU
from pypdf import PdfReader
import io
import re

router = APIRouter()

# 원문은 파이썬이 PDF에서 직접 뽑고, AI는 "몇 번 줄부터 몇 번 줄까지가 어떤 항목인지"만 알려줌
PROMPT = '''
아래는 고등학교 학교생활기록부(학생부) PDF에서 뽑은 글자입니다. 각 줄 앞의 숫자는 줄 번호입니다.
아래 세 영역만 항목으로 나누세요.
- CREATIVE (창의적 체험활동상황): area는 "자율·자치활동" / "동아리활동" / "진로활동" 중 하나, title은 활동을 짧게(예: "코딩 동아리")
- SUBJECT (세부능력 및 특기사항): area는 과목명 그대로, title은 null
- BEHAVIOR (행동특성 및 종합의견): area와 title 모두 null

규칙
- gradePeriod: 학년만 있으면 "고1", 학기까지 있으면 "고1 1학기" 형식
- 같은 학년·같은 과목(또는 같은 활동 영역)은 하나의 항목으로 합치기
- lines: 그 항목의 "본문" 줄 번호 범위 목록. [시작, 끝] (끝 포함)
  - 제목 줄(예: "동아리활동", "국어 (1 학기)", "세부능력 및 특기사항"), 쪽 번호, 머리말·꼬리말 줄은 넣지 않기
  - 본문이 쪽이 넘어가며 끊기면 범위를 여러 개로: [[12, 15], [19, 20]]
- 이름·학번·반·담임 등 개인정보 줄은 넣지 않기
- 내용이 비어 있는 항목은 만들지 않기
- 원문 글자는 출력하지 말고, 설명 없이 JSON 한 줄만 출력
{"items": [{"tab": "CREATIVE", "area": "동아리활동", "title": "코딩 동아리", "gradePeriod": "고1", "lines": [[5, 6]]}]}
'''


# PDF에서 글자 뽑기 → 줄 목록 (빈 줄 제외)
def pdf_lines(data):
    reader = PdfReader(io.BytesIO(data))
    lines = []
    for page in reader.pages:
        text = page.extract_text() or ""
        lines.extend(l for l in text.split("\n") if l.strip())
    return lines


# 줄 번호 범위 → 원문. 줄 끝에 띄어쓰기가 남아 있으면 띄어 쓰고, 없으면 단어 중간에서 줄바꿈된 것이라 붙임
def join_lines(lines, ranges):
    parts = []
    for r in ranges or []:
        if not isinstance(r, list) or len(r) != 2:
            continue
        start, end = max(int(r[0]), 1), min(int(r[1]), len(lines))
        for i in range(start, end + 1):
            parts.append(lines[i - 1])
        parts.append(" ")  # 범위와 범위 사이
    return re.sub(r"\s+", " ", "".join(parts)).strip()


@router.post("/record/parse")
def parse_record(file: UploadFile = File(...)):
    try:
        if file.content_type != "application/pdf":
            return {"error": "PDF 파일만 올릴 수 있어요"}

        lines = pdf_lines(file.file.read())
        # 글자가 거의 없으면 사진·스캔 PDF
        if len("".join(lines).replace(" ", "")) < 50:
            return {"error": "글자를 읽을 수 없는 PDF예요 · 정부24에서 받은 학생부 PDF를 올려 주세요"}

        numbered = "\n".join(f"{i}|{l}" for i, l in enumerate(lines, 1))
        text = call_claude([{"type": "text", "text": PROMPT + "\n\n" + numbered}],
                           model=HAIKU, max_tokens=8000)

        items = []
        for it in to_json(text).get("items", []):
            origin = join_lines(lines, it.pop("lines", None))
            if origin:
                it["originText"] = origin
                items.append(it)
        return {"items": items}
    except Exception as e:
        print(e)
        return {"error": str(e)}