
import time
import logging

from ..schemas.text_recognition_schema import (
    TextRecognitionRequestSchema
)

from ..schemas.recognition_schema import (
    AiUsageSchema,
    RecognitionResponseSchema
)

from ..prompts.text_recognition_prompt import (
    build_text_recognition_system_prompt,
    build_text_recognition_user_prompt
)

from .recognition_service import (
    CLAUDE_MODEL,
    get_claude_client,
    extract_response_text,
    parse_recognition_result,
    apply_question_limit,
    normalize_questions
)


# ========================================
# 1. 기본 설정
# ========================================

logger = logging.getLogger(__name__)

MAX_OUTPUT_TOKENS = 32768


# ========================================
# 2. 지원 문제 유형
# ========================================

ALLOWED_QUESTION_TYPES = {
    "MULTIPLE_CHOICE",
    "SHORT_ANSWER",
    "ESSAY",
    "GROUP",
    "UNKNOWN"
}


# ========================================
# 3. 사용자 확인 필요 상태 설정
# ========================================

def mark_needs_review(
    question,
    reason: str
):

    question.needsReview = True

    # 기존 확인 필요 사유 유지
    if not question.reviewReason:

        question.reviewReason = reason

    elif reason not in question.reviewReason:

        question.reviewReason += " / " + reason


# ========================================
# 4. 직접 입력 인식 결과 추가 검증
# ========================================

def validate_text_questions(
    questions,
    max_questions: int
):

    # 4-1. 인식 문항 존재 여부 확인
    if not questions:

        raise ValueError(
            "인식 가능한 문제가 없습니다."
        )


    # 4-2. 실제 인식 문항 수 계산
    actual_count = sum(
        1
        for question in questions
        if question.questionType != "GROUP"
    )

    if not 1 <= actual_count <= max_questions:

        raise ValueError(
            "인식 문항 수가 허용 범위를 벗어났습니다."
        )


    # 4-3. 문항 번호 및 상위 문항 관리
    seen_question_nos = set()

    group_question_nos = set()


    # 4-4. 개별 문항 검증
    for question in questions:

        # 문제 번호 및 본문 검증
        if not question.questionNo.strip():

            raise ValueError(
                "인식 문항 번호가 누락되었습니다."
            )

        if not question.questionText.strip():

            raise ValueError(
                "인식 문항 본문이 누락되었습니다."
            )


        # 중복 문항 번호 검증
        if question.questionNo in seen_question_nos:

            raise ValueError(
                "중복된 문항 번호가 존재합니다."
            )


        # 문제 유형 검증
        if question.questionType not in ALLOWED_QUESTION_TYPES:

            question.questionType = "UNKNOWN"

            mark_needs_review(
                question,
                "문제 유형 확인이 필요합니다."
            )


        # TEXT는 원본 이미지 위치 사용 안 함
        question.imageRegion = None


        # 상위 문항 연결 검증
        if question.parentQuestionNo is not None:

            if (
                question.parentQuestionNo
                not in group_question_nos
            ):

                raise ValueError(
                    "연결할 상위 문항 정보가 올바르지 않습니다."
                )


        # 현재 문항 번호 등록
        seen_question_nos.add(
            question.questionNo
        )


        # GROUP 유형 처리
        if question.questionType == "GROUP":

            group_question_nos.add(
                question.questionNo
            )

            question.choices = None

            continue


        # UNKNOWN 유형 확인 필요 처리
        if question.questionType == "UNKNOWN":

            mark_needs_review(
                question,
                "문제 유형을 정확하게 분류하지 못했습니다."
            )


        # ========================================
        # 4-5. 객관식 보기 검증
        # ========================================

        if question.questionType == "MULTIPLE_CHOICE":

            choices = question.choices or []

            # 객관식 보기 개수 검증
            if len(choices) < 2:

                mark_needs_review(
                    question,
                    "객관식 보기 구성이 불완전합니다."
                )


            # 보기 번호 중복 확인
            choice_nos = [
                choice.no
                for choice in choices
            ]

            if len(choice_nos) != len(set(choice_nos)):

                mark_needs_review(
                    question,
                    "객관식 보기 번호가 중복되었습니다."
                )


            # 보기 내용 검증
            if any(
                not choice.text.strip()
                for choice in choices
            ):

                mark_needs_review(
                    question,
                    "객관식 보기 내용 확인이 필요합니다."
                )


            # 학생 답안과 실제 보기 비교
            if question.answerStatus == "RECOGNIZED":

                valid_answers = {
                    str(choice.no)
                    for choice in choices
                }

                student_answer = (
                    question.studentAnswer or ""
                ).strip()

                if student_answer not in valid_answers:

                    mark_needs_review(
                        question,
                        "학생 답안이 실제 보기 번호와 일치하지 않습니다."
                    )

        else:

            # 객관식이 아닌 문항은 보기 미사용
            question.choices = None


        # ========================================
        # 4-6. 학생 답안 추가 검증
        # ========================================

        if question.answerStatus == "RECOGNIZED":

            if (
                question.studentAnswer is None
                or not question.studentAnswer.strip()
            ):

                raise ValueError(
                    "정상 인식된 학생 답안이 누락되었습니다."
                )


        # ========================================
        # 4-7. 학생 풀이 과정 추가 검증
        # ========================================

        if question.solutionStatus in {
            "RECOGNIZED",
            "PARTIAL"
        }:

            if (
                question.studentSolution is None
                or not question.studentSolution.strip()
            ):

                raise ValueError(
                    "인식된 학생 풀이 과정이 누락되었습니다."
                )


        # ========================================
        # 4-8. 확인 필요 사유 정리
        # ========================================

        if question.needsReview:

            if (
                not question.reviewReason
                or not question.reviewReason.strip()
            ):

                question.reviewReason = (
                    "문항 인식 결과를 확인해 주세요."
                )

        else:

            question.reviewReason = None


    return questions


# ========================================
# 5. 직접 입력 AI 문제 인식
# ========================================

def recognize_text_problems(
    request: TextRecognitionRequestSchema
) -> RecognitionResponseSchema:


    # 5-1. Claude Client 생성
    client = get_claude_client()


    # 5-2. 시스템 프롬프트 생성
    system_prompt = (
        build_text_recognition_system_prompt(
            request
        )
    )


    # 5-3. 사용자 프롬프트 생성
    user_prompt = (
        build_text_recognition_user_prompt(
            request
        )
    )


    # 5-4. 인식 요청 로그
    logger.info(
        "직접 입력 AI 인식 요청 - "
        "subjectCode=%s, textLength=%s, maxQuestions=%s",

        request.subjectCode,

        len(request.problemText),

        request.maxQuestions
    )


    # 5-5. 요청 시작 시간
    start_time = time.perf_counter()


    # ========================================
    # 5-6. Claude API 호출
    # ========================================

    response = client.messages.create(

        model=CLAUDE_MODEL,

        max_tokens=MAX_OUTPUT_TOKENS,

        system=system_prompt,

        messages=[
            {
                "role": "user",
                "content": user_prompt
            }
        ]
    )


    # 5-7. 요청 종료 시간
    end_time = time.perf_counter()


    # ========================================
    # 5-8. AI 응답 종료 상태 검증
    # ========================================

    if response.stop_reason != "end_turn":

        raise ValueError(
            "AI 응답이 정상적으로 종료되지 않았습니다: "
            f"{response.stop_reason}"
        )


    # 5-9. Claude 텍스트 응답 추출
    response_text = extract_response_text(
        response
    )


    # 5-10. JSON 파싱 및 Schema 검증
    ai_result = parse_recognition_result(
        response_text
    )


    # 5-11. 최대 문항 수 제한 적용
    questions = apply_question_limit(

        ai_result.questions,

        request.maxQuestions
    )


    # 5-12. 기존 과목별 후처리
    questions = normalize_questions(

        questions,

        request.subjectCode
    )


    # 5-13. 직접 입력 전용 추가 검증
    questions = validate_text_questions(

        questions,

        request.maxQuestions
    )


    # ========================================
    # 5-14. 실제 문항 수 계산
    # ========================================

    question_count = sum(

        1

        for question in questions

        if question.questionType != "GROUP"
    )


    # ========================================
    # 5-15. 확인 필요 문항 수 계산
    # ========================================

    review_count = sum(

        1

        for question in questions

        if question.questionType != "GROUP"
        and question.needsReview
    )


    # ========================================
    # 5-16. AI 사용량 생성
    # ========================================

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


    # 5-17. AI 인식 완료 로그
    logger.info(

        "직접 입력 AI 인식 완료 - "
        "questionCount=%s, reviewCount=%s, "
        "inputTokens=%s, outputTokens=%s, "
        "elapsedSeconds=%s",

        question_count,

        review_count,

        usage.inputTokens,

        usage.outputTokens,

        usage.elapsedSeconds
    )


    # ========================================
    # 5-18. 최종 인식 결과 반환
    # ========================================

    return RecognitionResponseSchema(

        success=True,

        questionCount=question_count,

        reviewCount=review_count,

        questions=questions,

        usage=usage
    )
