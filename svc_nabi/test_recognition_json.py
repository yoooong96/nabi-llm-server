from pathlib import Path

from services.recognition_service import (
    recognize_problems
)


# ========================================
# 1. 테스트 설정
# ========================================

FILE_NAME = "math_test.png"
MEDIA_TYPE = "image/png"
SUBJECT_CODE = "MATH"
MAX_QUESTIONS = 3


# ========================================
# 2. 테스트 파일 경로
# ========================================

file_path = (
    Path(__file__).resolve().parent
    / "test_files"
    / FILE_NAME
)

if not file_path.is_file():
    raise FileNotFoundError(
        "테스트 파일이 존재하지 않습니다."
    )


# ========================================
# 3. 파일 데이터 읽기
# ========================================

file_data = file_path.read_bytes()


# ========================================
# 4. 실제 문제 인식 요청
# ========================================

print("========== JSON 문제 인식 테스트 ==========")
print("파일명:", FILE_NAME)
print("과목 코드:", SUBJECT_CODE)
print("최대 인식 문항 수:", MAX_QUESTIONS)
print("파일 크기:", len(file_data), "bytes")
print()
print("Claude 문제 인식 요청 중...")


result = recognize_problems(
    file_data=file_data,
    media_type=MEDIA_TYPE,
    subject_code=SUBJECT_CODE,
    max_questions=MAX_QUESTIONS
)


# ========================================
# 5. 전체 JSON 결과 출력
# ========================================

print()
print("========== JSON 인식 결과 ==========")

print(result.model_dump_json(indent=4))


# ========================================
# 6. 문항별 인식 결과 출력
# ========================================

print()
print("========== 문항별 인식 결과 ==========")

for question in result.questions:

    print("----------------------------")
    print("문제 번호:", question.questionNo)
    print("문제 유형:", question.questionType)
    print("학생 답안:", question.studentAnswer)
    print("답안 상태:", question.answerStatus)
    print("풀이 상태:", question.solutionStatus)
    print("확인 필요:", question.needsReview)
    print("확인 사유:", question.reviewReason)


# ========================================
# 7. 인식 결과 요약
# ========================================

print()
print("========== 인식 결과 요약 ==========")

print("인식 성공:", result.success)
print("전체 문항 수:", result.questionCount)
print("확인 필요 문항 수:", result.reviewCount)
print("최대 허용 문항 수:", MAX_QUESTIONS)


# ========================================
# 8. API 사용량 출력
# ========================================

print()
print("========== API 사용량 ==========")

print("사용 모델:", result.usage.model)
print("입력 토큰:", result.usage.inputTokens)
print("출력 토큰:", result.usage.outputTokens)
print("전체 토큰:", result.usage.totalTokens)
print("응답 시간:", result.usage.elapsedSeconds, "초")


# ========================================
# 9. JSON 결과 파일 저장
# ========================================

output_path = (
    Path(__file__).resolve().parent
    / "test_files"
    / "recognition_result.json"
)

output_path.write_text(
    result.model_dump_json(indent=4),
    encoding="utf-8"
)

print()
print("JSON 결과 저장 완료:", output_path.name)