# 성적표를 읽는 모든 기능
# 합칠때 이 파일만 보내기
from fastapi import APIRouter, UploadFile, File, Form
from .llm import call_claude, to_json, SONNET
import base64

router = APIRouter()

# 내신 성적표 → JSON
NAESIN_PROMPT = '''
이 파일은 고등학교 학기 성적표(학생부 교과 성적)입니다.
과목별로 아래 JSON 형식으로만 출력하세요. 다른 말은 쓰지 마세요.
값이 없거나 해당하지 않는 칸은 null로 두세요. 숫자는 숫자로 쓰세요.
subjectType은 "보통교과" 또는 "체육·예술·과탐실험" 둘 중 하나만 쓰세요(지필 등 다른 값 금지).
학점은 과목명 옆 괄호 숫자(예: 국어(4) → 4)도 확인하세요.
"석차/수강자수"처럼 묶인 칸은 마지막 숫자가 studentCnt, "평균(표준편차)"는 평균만 subjectAvg에 쓰세요.
한 과목이 여러 줄이면 합계 줄만 쓰세요.
{"schoolGrade": 학년 숫자(1~3), 없으면 null, "semester": 학기 숫자(1~2), 없으면 null,
    "subjects": [{"subject": "공통국어1", "subjectType": "보통교과", "credit": 4, "rawScore": 86,
    "subjectAvg": 71.2, "achievement": "B", "rankGrade": 2, "studentCnt": 236}]}
'''

# 모의고사·수능 성적표 → JSON
MOCK_PROMPT = '''
이 파일은 모의고사 또는 수능 성적표입니다.
영역별로 아래 JSON 형식으로만 출력하세요. 다른 말은 쓰지 마세요.
값이 없는 칸(영어·한국사의 표준점수, 백분위 등)은 null로 두세요.
제2외국어·한문은 name을 "제2외국어"로, elective에 과목명(예: 일본어Ⅰ)을 쓰고 raw와 grade만 넣으세요. 없으면 줄을 만들지 마세요.
수능 성적표면 examKind를 "SUNEUNG", 모의고사면 "MOCK"으로 쓰세요.
{"schoolGrade": 학년 숫자(1~3), 없으면 null, "examName": 시험 이름(예: "2025학년도 6월 모의평가"), 없으면 null,
    "examDate": 시행일 "YYYY-MM-DD", 일(日)까지 없으면 null, "org": "평가원" | "교육청" | "사설" 중 하나, 판단 안 되면 null,"examKind": "MOCK", "subjects": [{"name": "국어", "raw": 78, "std": 118, "percentile": 82, "grade": 3}]}
'''

# 성적표 사진/PDF → 과목별 JSON
# 스프링이 파이썬을 부를 때 쓰는 주소
@router.post("/grade/parse")
def parse_grade(file: UploadFile = File(...), type: str = Form("NAESIN")):
    try:
        data = base64.b64encode(file.file.read()).decode() # 파일 → base64 글자
        mime = file.content_type # image/jpeg, image/png, application/pdf

        # 이미지는 image 블록, PDF는 document 블록
        # Claude가 못 읽는 형식(아이폰 HEIC 등)은 미리 막기
        if mime not in ("image/jpeg", "image/png", "image/gif", "image/webp", "application/pdf"):
            return {"error": f"지원하지 않는 파일 형식: {mime}"}
                
        block_type = "document" if mime == "application/pdf" else "image"
        file_block = {"type": block_type,
                      "source": {"type": "base64", "media_type":mime, "data":data}}

        prompt = NAESIN_PROMPT if type == "NAESIN" else MOCK_PROMPT
        text = call_claude([file_block, {"type": "text", "text": prompt}], model=SONNET)
        # print(text)
        return to_json(text)
    except Exception as e:
        print(e)
        return {"error":str(e)}