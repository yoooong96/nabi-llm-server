import os
import time
import base64

from dotenv import load_dotenv
from anthropic import Anthropic

from ..prompts.recognition_prompt import (
    build_recognition_system_prompt,
    build_recognition_user_prompt
)

from ..prompts.recognition_retry_prompt import (
    build_retry_system_prompt,
    build_retry_user_prompt
)

from ..schemas.recognition_schema import (
    AiRecognitionResultSchema,
    AiUsageSchema,
    RecognitionResponseSchema
)


# ========================================
# 1. 환경변수 설정
# ========================================

load_dotenv()

API_KEY = os.getenv("ANTHROPIC_API_KEY")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL")


# ========================================
# 2. 파일 관련 설정
# ========================================

MAX_FILE_SIZE = 10 * 1024 * 1024

ALLOWED_MEDIA_TYPES = {
    "image/jpeg",
    "image/png",
    "application/pdf"
}

ALLOWED_SUBJECT_CODES = {
    "KOR",
    "ENG",
    "MATH"
}


# ========================================
# 3. Claude 클라이언트 생성
# ========================================

def get_claude_client():

    if not API_KEY:
        raise ValueError(
            "Claude API Key가 설정되지 않았습니다."
        )

    if not CLAUDE_MODEL:
        raise ValueError(
            "Claude 모델이 설정되지 않았습니다."
        )

    return Anthropic(
        api_key=API_KEY,
        timeout=180.0,
        max_retries=0
    )


# ========================================
# 4. 인식 요청 데이터 검증
# ========================================

def validate_recognition_request(
    file_data: bytes,
    media_type: str,
    subject_code: str,
    max_questions: int
):

    # 파일 존재 여부
    if not file_data:
        raise ValueError(
            "인식할 파일이 없습니다."
        )

    # 파일 용량 검증
    if len(file_data) > MAX_FILE_SIZE:
        raise ValueError(
            "파일 용량은 10MB를 초과할 수 없습니다."
        )

    # 파일 유형 검증
    if media_type not in ALLOWED_MEDIA_TYPES:
        raise ValueError(
            "지원하지 않는 파일 유형입니다."
        )

    # 과목 코드 검증
    if subject_code not in ALLOWED_SUBJECT_CODES:
        raise ValueError(
            "지원하지 않는 과목 코드입니다."
        )

    # 최대 문항 수 검증
    if not 1 <= max_questions <= 150:
        raise ValueError(
            "인식 가능 문항 수가 올바르지 않습니다."
        )


# ========================================
# 5. Claude 파일 요청 데이터 생성
# ========================================

def build_file_content(
    file_data: bytes,
    media_type: str
):

    encoded_data = base64.b64encode(
        file_data
    ).decode("utf-8")

    # PDF 파일
    if media_type == "application/pdf":

        return {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": encoded_data
            }
        }

    # 이미지 파일
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": encoded_data
        }
    }


# ========================================
# 6. Claude 텍스트 응답 추출
# ========================================

def extract_response_text(response):

    result = "".join(
        block.text
        for block in response.content
        if block.type == "text"
    ).strip()

    if not result:
        raise ValueError(
            "Claude 인식 응답이 비어 있습니다."
        )

    return result


# ========================================
# 7. JSON 응답 파싱 및 Schema 검증
# ========================================

def parse_recognition_result(
    response_text: str
):

    result = response_text.strip()

    # Markdown 코드 블록 제거
    if result.startswith("```json"):
        result = result[len("```json"):]

    elif result.startswith("```"):
        result = result[len("```"):]

    if result.endswith("```"):
        result = result[:-3]

    result = result.strip()

    # JSON 파싱 및 Pydantic 검증
    return AiRecognitionResultSchema.model_validate_json(
        result
    )


# ========================================
# 8. 최대 문항 수 제한 적용
# ========================================

def apply_question_limit(
    questions,
    max_questions: int
):

    sorted_questions = sorted(
        questions,
        key=lambda question: question.sortNo
    )

    selected_questions = []

    question_count = 0

    # 실제 채점 대상 문항 선택
    for question in sorted_questions:

        if question.questionType == "GROUP":
            continue

        if question_count >= max_questions:
            break

        selected_questions.append(question)
        question_count += 1

    # 선택된 문항에 필요한 상위 항목 번호
    required_parents = {
        question.parentQuestionNo
        for question in selected_questions
        if question.parentQuestionNo is not None
    }

    # 필요한 GROUP 항목만 포함
    selected_groups = [
        question
        for question in sorted_questions
        if question.questionType == "GROUP"
        and question.questionNo in required_parents
    ]

    result = selected_questions + selected_groups

    result.sort(
        key=lambda question: question.sortNo
    )

    return result


# ========================================
# 9. 과목별 인식 결과 후처리
# ========================================

def normalize_questions(
    questions,
    subject_code: str
):

    for index, question in enumerate(
        questions,
        start=1
    ):

        # 1. 문항 순서 재설정
        question.sortNo = index

        # 2. GROUP 항목 처리
        if question.questionType == "GROUP":

            question.studentAnswer = None
            question.answerStatus = None
            question.answerFailureType = None

            question.studentSolution = None
            question.solutionStatus = None
            question.solutionFailureType = None

        else:

            # 3. 답안 상태 검증
            if question.answerStatus is None:

                raise ValueError(
                    "학생 답안 인식 상태가 누락되었습니다."
                )

            # 4. 확인이 필요한 답안 처리
            if question.answerStatus in {
                "BLANK",
                "AMBIGUOUS",
                "UNSUPPORTED_MARK",
                "UNREADABLE"
            }:

                question.studentAnswer = None
                question.needsReview = True

                if not question.reviewReason:

                    question.reviewReason = (
                        "학생 답안 확인이 필요합니다."
                    )

            # 5. 정상 인식 답안 검증
            if (
                question.answerStatus == "RECOGNIZED"
                and not question.studentAnswer
            ):

                raise ValueError(
                    "정상 인식된 학생 답안이 누락되었습니다."
                )

            # 6. 답안 인식 실패 원인 처리
            if question.answerStatus == "UNREADABLE":

                if not question.answerFailureType:

                    question.answerFailureType = "UNKNOWN"

            else:

                question.answerFailureType = None

            # 7. 수학 풀이 상태 검증
            if subject_code == "MATH":

                if question.solutionStatus is None:

                    raise ValueError(
                        "수학 풀이 인식 상태가 누락되었습니다."
                    )

                # 정상 인식된 풀이 검증
                if (
                    question.solutionStatus == "RECOGNIZED"
                    and not question.studentSolution
                ):

                    raise ValueError(
                        "정상 인식된 학생 풀이가 누락되었습니다."
                    )

                # 풀이 미작성 및 인식 불가 처리
                if question.solutionStatus in {
                    "BLANK",
                    "UNREADABLE"
                }:

                    question.studentSolution = None

                # 풀이 일부 인식 결과 검증
                if (
                    question.solutionStatus == "PARTIAL"
                    and not question.studentSolution
                ):

                    raise ValueError(
                        "일부 인식된 학생 풀이가 누락되었습니다."
                    )

                # 8. 풀이 인식 실패 원인 처리
                if question.solutionStatus in {
                    "PARTIAL",
                    "UNREADABLE"
                }:

                    question.needsReview = True

                    if not question.solutionFailureType:

                        question.solutionFailureType = "UNKNOWN"

                    if not question.reviewReason:

                        question.reviewReason = (
                            "학생 풀이 확인이 필요합니다."
                        )

                else:

                    question.solutionFailureType = None

        # 9. 국어 및 영어 풀이 과정 제외
        if subject_code != "MATH":

            question.studentSolution = None
            question.solutionStatus = None
            question.solutionFailureType = None

        # 10. 확인 필요 사유 정리
        if not question.needsReview:

            question.reviewReason = None

    return questions


# ========================================
# 10. 실제 문제 인식
# ========================================

def recognize_problems(
    file_data: bytes,
    media_type: str,
    subject_code: str,
    max_questions: int
) -> RecognitionResponseSchema:

    # 10-1. 요청 데이터 검증
    validate_recognition_request(
        file_data=file_data,
        media_type=media_type,
        subject_code=subject_code,
        max_questions=max_questions
    )

    # 10-2. Claude 클라이언트 생성
    client = get_claude_client()

    # 10-3. 파일 요청 데이터 생성
    file_content = build_file_content(
        file_data=file_data,
        media_type=media_type
    )

    # 10-4. 시스템 프롬프트 생성
    system_prompt = (
        build_recognition_system_prompt(
            subject_code
        )
    )

    # 10-5. 사용자 프롬프트 생성
    user_prompt = (
        build_recognition_user_prompt(
            subject_code,
            max_questions
        )
    )

    # 10-6. 요청 시작 시간
    start_time = time.perf_counter()

    # 10-7. Claude API 요청
    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=32768,
        system=system_prompt,
        messages=[
            {
                "role": "user",
                "content": [
                    file_content,
                    {
                        "type": "text",
                        "text": user_prompt
                    }
                ]
            }
        ]
    )

    # 10-8. 응답 종료 시간
    end_time = time.perf_counter()

    # 10-9. 응답 종료 상태 확인
    if response.stop_reason != "end_turn":

        raise ValueError(
            f"AI 응답이 정상적으로 종료되지 않았습니다: "
            f"{response.stop_reason}"
        )

    # 10-10. 텍스트 응답 추출
    response_text = extract_response_text(
        response
    )

    # 10-11. JSON 파싱 및 Schema 검증
    ai_result = parse_recognition_result(
        response_text
    )

    # 10-12. 최대 문항 수 제한 적용
    questions = apply_question_limit(
        ai_result.questions,
        max_questions
    )

    # 10-13. 과목별 인식 결과 후처리
    questions = normalize_questions(
        questions,
        subject_code
    )

    # 10-14. 실제 문항 수 계산
    question_count = sum(
        1
        for question in questions
        if question.questionType != "GROUP"
    )

    # 10-15. 확인 필요 문항 수 계산
    review_count = sum(
        1
        for question in questions
        if question.questionType != "GROUP"
        and question.needsReview
    )

    # 10-16. 인식 문항 존재 여부 확인
    if question_count == 0:

        raise ValueError(
            "인식 가능한 문제가 없습니다."
        )

    # 10-17. API 사용량 생성
    usage = AiUsageSchema(
        model=response.model,
        inputTokens=response.usage.input_tokens,
        outputTokens=response.usage.output_tokens,
        totalTokens=(
            response.usage.input_tokens
            + response.usage.output_tokens
        ),
        elapsedSeconds=round(
            end_time - start_time,
            2
        )
    )

    # 10-18. 최종 결과 반환
    return RecognitionResponseSchema(
        success=True,
        questionCount=question_count,
        reviewCount=review_count,
        questions=questions,
        usage=usage
    )

# ========================================
# 11. 개별 문항 재검사
# ========================================

def retry_recognition(
    file_data: bytes,
    media_type: str,
    subject_code: str,
    question_no: str,
    previous_question: dict
) -> RecognitionResponseSchema:

    # 11-1. 요청 데이터 검증
    validate_recognition_request(
        file_data=file_data,
        media_type=media_type,
        subject_code=subject_code,
        max_questions=1
    )


    # 11-2. 재검사 문항 번호 검증
    if (
        not isinstance(question_no, str)
        or not question_no.strip()
    ):

        raise ValueError(
            "재검사 대상 문항 번호가 필요합니다."
        )

    question_no = question_no.strip()


    # 11-3. 기존 문항 정보 검증
    if not isinstance(previous_question, dict):

        raise ValueError(
            "기존 문항 정보가 올바르지 않습니다."
        )

    if previous_question.get("questionNo") != question_no:

        raise ValueError(
            "기존 문항 번호와 재검사 대상 번호가 일치하지 않습니다."
        )

    if previous_question.get("questionType") == "GROUP":

        raise ValueError(
            "공통 지문은 개별 문항 재검사 대상이 아닙니다."
        )


    # 11-4. Claude 클라이언트 생성
    client = get_claude_client()


    # 11-5. 원본 파일 요청 데이터 생성
    file_content = build_file_content(
        file_data=file_data,
        media_type=media_type
    )


    # 11-6. 재검사 시스템 프롬프트 생성
    system_prompt = build_retry_system_prompt(
        subject_code
    )


    # 11-7. 재검사 사용자 프롬프트 생성
    user_prompt = build_retry_user_prompt(
        subject_code=subject_code,
        question_no=question_no,
        previous_question=previous_question
    )


    # 11-8. 요청 시작 시간
    start_time = time.perf_counter()


    # 11-9. Claude API 재검사 요청
    response = client.messages.create(

        model=CLAUDE_MODEL,

        max_tokens=8192,

        system=system_prompt,

        messages=[
            {
                "role": "user",
                "content": [
                    file_content,
                    {
                        "type": "text",
                        "text": user_prompt
                    }
                ]
            }
        ]
    )


    # 11-10. 응답 종료 시간
    end_time = time.perf_counter()


    # 11-11. 응답 종료 상태 확인
    if response.stop_reason != "end_turn":

        raise ValueError(
            "AI 재검사 응답이 정상적으로 종료되지 않았습니다: "
            f"{response.stop_reason}"
        )


    # 11-12. 텍스트 응답 추출
    response_text = extract_response_text(
        response
    )


    # 11-13. JSON 파싱 및 Schema 검증
    ai_result = parse_recognition_result(
        response_text
    )

    questions = ai_result.questions


    # 11-14. 재검사 대상 문항 존재 여부 확인
    if not questions:

        raise ValueError(
            "재검사 대상 문항을 찾을 수 없습니다."
        )


    # 11-15. 반환 문항 수 검증
    if len(questions) != 1:

        raise ValueError(
            "재검사 결과는 반드시 한 문항이어야 합니다."
        )


    # 11-16. 재검사 결과 문항 확인
    question = questions[0]


    # GROUP 유형 반환 방지
    if question.questionType == "GROUP":

        raise ValueError(
            "공통 지문은 재검사 결과로 반환할 수 없습니다."
        )


    # 문항 번호 일치 여부 검증
    if question.questionNo != question_no:

        raise ValueError(
            "재검사 결과의 문항 번호가 일치하지 않습니다."
        )


    # 11-17. 기존 페이지와 재검사 페이지 비교
    previous_region = previous_question.get(
        "imageRegion"
    )

    if isinstance(previous_region, dict):

        previous_page = previous_region.get(
            "page"
        )

        if previous_page is not None:

            if (
                question.imageRegion is None
                or question.imageRegion.page != previous_page
            ):

                raise ValueError(
                    "재검사 결과의 페이지 번호가 일치하지 않습니다."
                )


    # 11-18. 과목별 인식 결과 후처리
    questions = normalize_questions(
        questions,
        subject_code
    )


    # 11-19. 확인 필요 문항 수 계산
    review_count = (
        1 if questions[0].needsReview else 0
    )


    # 11-20. API 사용량 생성
    usage = AiUsageSchema(

        model=response.model,

        inputTokens=response.usage.input_tokens,

        outputTokens=response.usage.output_tokens,

        totalTokens=(
            response.usage.input_tokens
            + response.usage.output_tokens
        ),

        elapsedSeconds=round(
            end_time - start_time,
            2
        )
    )


    # 11-21. 최종 재검사 결과 반환
    return RecognitionResponseSchema(

        success=True,

        questionCount=1,

        reviewCount=review_count,

        questions=questions,

        usage=usage
    )