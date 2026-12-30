import os
import json
import logging
import re

from pathlib import Path
from decimal import Decimal
from typing import List

from anthropic import Anthropic
from dotenv import load_dotenv

from ..schemas.grading_schema import (
    GradingRequestSchema,
    GradingQuestionSchema,
    GradingResultSchema,
    AiGradingResponseSchema,
    GradingResponseSchema,
    GradingUsageSchema
)

from ..prompts.grading_prompt import (
    get_grading_system_prompt,
    build_grading_user_prompt
)

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

# ========================================
# 1. Claude API 설정
# ========================================

client = Anthropic(
    timeout=120.0,
    max_retries=0
)

# 채점에 사용할 Claude 모델
GRADING_MODEL = os.getenv("CLAUDE_MODEL")

# 최대 출력 토큰
MAX_OUTPUT_TOKENS = 8192

# 한 번에 채점할 문항 수
GRADING_BATCH_SIZE = 5

# ========================================
# 2. 학생 답안 존재 여부
# ========================================

def has_student_answer(
    question: GradingQuestionSchema
) -> bool:

    return (
        question.studentAnswer is not None
        and question.studentAnswer.strip() != ""
    )

# ========================================
# 3. 채점 요청 데이터 검증
# ========================================

def validate_grading_request(
    request: GradingRequestSchema
):

    # 3-1. 과목 코드 확인
    subject_code = request.subjectCode.strip().upper()

    if subject_code not in ["KOR", "ENG", "MATH"]:

        raise ValueError(
            "지원하지 않는 과목입니다."
        )

    # 3-2. 문항 존재 여부 확인
    if not request.questions:

        raise ValueError(
            "채점할 문항이 존재하지 않습니다."
        )

    # 3-3. 문항 ID 중복 검증
    question_ids = [
        question.questionId
        for question in request.questions
    ]

    if len(question_ids) != len(set(question_ids)):

        raise ValueError(
            "중복된 채점 문항 ID가 존재합니다."
        )

    # 3-4. 개별 문항 검증
    for question in request.questions:

        # 최종 확인 여부
        if not question.reviewed:

            raise ValueError(
                f"{question.questionNo}번 문항의 "
                "최종 확인이 완료되지 않았습니다."
            )

        # 문제 내용 확인
        if not question.questionText.strip():

            raise ValueError(
                f"{question.questionNo}번 문항의 "
                "문제 내용이 존재하지 않습니다."
            )

        # 객관식 문항 검증
        if question.questionType == "MULTIPLE_CHOICE":

            if len(question.choices) < 2:

                raise ValueError(
                    f"{question.questionNo}번 문항의 "
                    "객관식 보기가 부족합니다."
                )

            choice_numbers = [
                choice.no
                for choice in question.choices
            ]

            if len(choice_numbers) != len(set(choice_numbers)):

                raise ValueError(
                    f"{question.questionNo}번 문항에 "
                    "중복된 보기 번호가 존재합니다."
                )

            if any(
                not choice.text.strip()
                for choice in question.choices
            ):

                raise ValueError(
                    f"{question.questionNo}번 문항에 "
                    "내용이 없는 보기가 존재합니다."
                )

# ========================================
# 4. Claude 응답 JSON 처리
# ========================================

def parse_grading_response(response_text: str) -> AiGradingResponseSchema:
    """단일 JSON 또는 연속된 완전한 JSON 객체를 손실 없이 처리한다."""
    cleaned_text = response_text.strip()
    if not cleaned_text:
        raise ValueError("AI 채점 응답이 비어 있습니다.")

    decoder = json.JSONDecoder()
    position = 0
    documents = []

    try:
        while position < len(cleaned_text):
            # 공백 및 선택적인 Markdown 코드 블록 시작 처리
            while position < len(cleaned_text) and cleaned_text[position].isspace():
                position += 1
            if position == len(cleaned_text):
                break

            fenced = cleaned_text.startswith("```", position)
            if fenced:
                opening = re.match(r"```(?:json)?[ \t]*\r?\n", cleaned_text[position:], re.IGNORECASE)
                if opening is None:
                    raise ValueError("AI 응답 코드 블록 형식이 올바르지 않습니다.")
                position += opening.end()

            # 정확히 현재 위치에서 JSON 해석 (임의의 설명문은 건너뛰지 않음)
            while position < len(cleaned_text) and cleaned_text[position].isspace():
                position += 1
            document, position = decoder.raw_decode(cleaned_text, position)

            if not isinstance(document, dict) or set(document) != {"results"}:
                raise ValueError("AI 채점 응답은 results 객체여야 합니다.")
            if not isinstance(document["results"], list) or not document["results"]:
                raise ValueError("AI 채점 결과 목록이 비어 있거나 올바르지 않습니다.")

            documents.append(document)

            while position < len(cleaned_text) and cleaned_text[position].isspace():
                position += 1

            if fenced:
                if not cleaned_text.startswith("```", position):
                    raise ValueError("AI 응답 코드 블록이 정상적으로 닫히지 않았습니다.")
                position += 3

    except json.JSONDecodeError as exc:
        logger.warning(
            "AI 채점 JSON 해석 실패: position=%s, line=%s, column=%s, "
            "response_length=%s, decoded_objects=%s",
            exc.pos, exc.lineno, exc.colno, len(cleaned_text), len(documents)
        )
        raise ValueError("AI 채점 결과가 올바른 JSON 형식이 아닙니다.") from exc

    # 모든 객체의 결과를 합친 뒤 기존 Schema 및 문항 ID 검증을 적용한다.
    # 중복 문항을 임의로 삭제하거나 누락된 문항을 생성하지 않는다.
    results = [result for document in documents for result in document["results"]]

    if len(documents) > 1:
        logger.warning(
            "AI 채점 JSON 객체 분리 응답: object_count=%s, result_count=%s",
            len(documents), len(results)
        )

    return AiGradingResponseSchema.model_validate({"results": results})

# ========================================
# 5. 객관식 답안 번호 정규화
# ========================================

def normalize_choice_answer(answer):

    if answer is None:

        return None

    normalized = str(answer).strip()

    circle_numbers = {
        "①": "1",
        "②": "2",
        "③": "3",
        "④": "4",
        "⑤": "5",
        "⑥": "6",
        "⑦": "7",
        "⑧": "8",
        "⑨": "9",
        "⑩": "10"
    }

    for circle, number in circle_numbers.items():

        normalized = normalized.replace(
            circle,
            number
        )

    normalized = normalized.replace(
        "번",
        ""
    ).strip()

    if not normalized.isdecimal():

        return None

    return int(normalized)

# ========================================
# 6. 개별 문항 채점 결과 검증
# ========================================

# ========================================
# 채점 불가 결과 변환
# ========================================

def mark_as_ungradable(
    result: GradingResultSchema,
    reason: str
) -> None:

    result.status = "UNGRADABLE"
    result.correctAnswer = None
    result.isCorrect = None
    result.score = None
    result.explanation = None
    result.feedback = None
    result.reasonType = None
    result.errorAnalysis = None
    result.failureReason = reason

def validate_single_result(
    question: GradingQuestionSchema,
    result: GradingResultSchema
):

    # 6-1. 채점 불가 및 실패 결과 검증
    if result.status in ["UNGRADABLE", "FAILED"]:

        invalid_fields = [
            result.correctAnswer,
            result.isCorrect,
            result.score,
            result.explanation,
            result.feedback,
            result.reasonType,
            result.errorAnalysis
        ]

        if any(
            value is not None
            for value in invalid_fields
        ):

            raise ValueError(
                f"{question.questionNo}번 문항의 "
                "채점 불가 결과 데이터가 올바르지 않습니다."
            )

        if not result.failureReason or not result.failureReason.strip():

            raise ValueError(
                f"{question.questionNo}번 문항의 "
                "채점 실패 또는 불가 사유가 누락되었습니다."
            )

        return

    # 6-2. 정상 채점 필수 데이터 확인
    if result.status != "SUCCESS":

        raise ValueError(
            "올바르지 않은 채점 상태입니다."
        )

    if (
        result.correctAnswer is None
        or not result.correctAnswer.strip()
        or result.isCorrect is None
        or result.score is None
        or not result.explanation
        or not result.explanation.strip()
        or result.failureReason is not None
    ):

        raise ValueError(
            f"{question.questionNo}번 문항의 "
            "필수 채점 결과가 올바르지 않습니다."
        )

    # 6-3. 점수와 정오답 일치 여부
    expected_score = (
        Decimal("100")
        if result.isCorrect
        else Decimal("0")
    )

    if result.score != expected_score:

        raise ValueError(
            f"{question.questionNo}번 문항의 "
            "정오답 여부와 점수가 일치하지 않습니다."
        )

    # 6-4. 답안 미작성 및 인식 실패 구분
    if not has_student_answer(question):

        # 실제 미작성으로 확인된 경우
        if question.answerStatus == "BLANK":

            if result.isCorrect:

                raise ValueError(
                    f"{question.questionNo}번 문항의 "
                    "미작성 답안이 정답으로 처리되었습니다."
                )

            if result.reasonType != "BLANK":

                raise ValueError(
                    f"{question.questionNo}번 문항의 "
                    "미작성 답안 분류가 올바르지 않습니다."
                )

        # 인식 실패 또는 미작성 여부가 불명확한 경우
        else:

            raise ValueError(
                f"{question.questionNo}번 문항의 "
                "확인되지 않은 답안이 정상 채점되었습니다."
            )

    # 6-5. 객관식 정답 번호 검증
    if question.questionType == "MULTIPLE_CHOICE":

        valid_choices = {
            choice.no
            for choice in question.choices
        }

        correct_no = normalize_choice_answer(
            result.correctAnswer
        )

        if correct_no not in valid_choices:

            raise ValueError(
                f"{question.questionNo}번 문항의 "
                "AI 정답이 객관식 보기에 존재하지 않습니다."
            )

        # 정답 번호 표준화
        result.correctAnswer = str(correct_no)

        # 학생 답안이 존재하는 경우
        if has_student_answer(question):

            student_no = normalize_choice_answer(
                question.studentAnswer
            )

            if student_no not in valid_choices:

                raise ValueError(
                    f"{question.questionNo}번 문항의 "
                    "학생 답안이 유효한 보기 번호가 아닙니다."
                )

            # Python에서 객관식 정오답 직접 비교
            expected_correct = student_no == correct_no

            # AI 정오답 판정과 Python 판정이 불일치하는 경우
            if result.isCorrect != expected_correct:

                mark_as_ungradable(
                    result,
                    "AI가 도출한 정답 보기 번호와 "
                    "정오답 판정이 일치하지 않아 "
                    "채점 결과를 확정할 수 없습니다."
                )

                return

    # 6-6. 오답 원인 검증
    if result.isCorrect:

        # 정답 문항에는 오답 원인 없음
        result.reasonType = None

        result.errorAnalysis = None

    else:

        # 오답 원인 판단 근거 부족
        if result.reasonType is None:

            result.reasonType = (
                "INSUFFICIENT_EVIDENCE"
            )

        if (
            result.reasonType == "BLANK"
            and has_student_answer(question)
        ):

            raise ValueError(
                f"{question.questionNo}번 문항의 "
                "작성된 답안이 미작성으로 분류되었습니다."
            )

        if (
            not result.errorAnalysis
            or not result.errorAnalysis.strip()
        ):

            result.errorAnalysis = (
                "제공된 답안만으로 구체적인 "
                "오답 원인을 판단하기 어렵습니다."
            )

# ========================================
# 7. 전체 채점 결과 검증
# ========================================

def validate_grading_results(
    questions: List[GradingQuestionSchema],
    results: List[GradingResultSchema]
) -> List[GradingResultSchema]:

    requested_ids = {
        question.questionId
        for question in questions
    }

    result_ids = [
        result.questionId
        for result in results
    ]

    # 7-1. 응답 문항 ID 중복 확인
    if len(result_ids) != len(set(result_ids)):

        raise ValueError(
            "AI 채점 결과에 중복된 문항이 존재합니다."
        )

    # 7-2. 요청 문항과 응답 문항 비교
    if requested_ids != set(result_ids):

        raise ValueError(
            "요청 문항과 AI 채점 결과가 일치하지 않습니다."
        )

    # 7-3. 문항 ID별 결과 매핑
    result_map = {
        result.questionId: result
        for result in results
    }

    validated_results = []

    # 7-4. 요청 순서대로 결과 검증
    for question in questions:

        result = result_map[
            question.questionId
        ]

        validate_single_result(
            question,
            result
        )

        validated_results.append(
            result
        )

    return validated_results

# ========================================
# 8. Claude API 채점 요청
# ========================================

def grade_question_batch(
    subject_code: str,
    questions: List[GradingQuestionSchema]
):

    if not GRADING_MODEL:

        raise ValueError(
            "CLAUDE_MODEL 환경설정이 필요합니다."
        )

    # 8-1. 과목별 시스템 프롬프트 생성
    system_prompt = get_grading_system_prompt(
        subject_code
    )

    # 8-2. 문항 데이터 JSON 변환
    question_data = [
        question.model_dump(mode="json")
        for question in questions
    ]

    # 8-3. 사용자 프롬프트 생성
    user_prompt = build_grading_user_prompt(
        subject_code,
        question_data
    )

    # 8-4. Claude API 호출
    response = client.messages.create(
        model=GRADING_MODEL,
        max_tokens=MAX_OUTPUT_TOKENS,
        system=system_prompt,
        messages=[
            {
                "role": "user",
                "content": user_prompt
            }
        ]
    )

    # 8-5. 응답 종료 상태 확인
    if response.stop_reason != "end_turn":

        raise ValueError(
            "AI 채점 응답이 정상적으로 종료되지 않았습니다. "
            f"stop_reason={response.stop_reason}"
        )

    # 8-6. 텍스트 응답만 추출
    response_text = "".join(
        block.text
        for block in response.content
        if block.type == "text"
    )

    if not response_text.strip():

        raise ValueError(
            "AI 채점 응답이 비어 있습니다."
        )

    logger.info(
        "AI 채점 응답 수신: question_count=%s, response_length=%s, "
        "input_tokens=%s, output_tokens=%s",
        len(questions), len(response_text),
        response.usage.input_tokens, response.usage.output_tokens
    )

    # 8-7. JSON 응답 파싱
    ai_result = parse_grading_response(
        response_text
    )

    # 8-8. 채점 결과 검증
    validated_results = validate_grading_results(
        questions,
        ai_result.results
    )

    # 8-9. 토큰 사용량 확인
    usage = GradingUsageSchema(
        model=response.model,
        inputTokens=response.usage.input_tokens,
        outputTokens=response.usage.output_tokens
    )

    return validated_results, usage

# ========================================
# 9. 전체 채점 응답 생성
# ========================================

def build_grading_response(
    request: GradingRequestSchema,
    results: List[GradingResultSchema],
    input_tokens: int,
    output_tokens: int,
    model: str
) -> GradingResponseSchema:

    # 정답 문항 수
    correct_count = sum(
        1
        for result in results
        if (
            result.status == "SUCCESS"
            and result.isCorrect is True
        )
    )

    # 오답 문항 수
    incorrect_count = sum(
        1
        for result in results
        if (
            result.status == "SUCCESS"
            and result.isCorrect is False
        )
    )

    # 채점 불가 문항 수
    ungradable_count = sum(
        1
        for result in results
        if result.status == "UNGRADABLE"
    )

    # 채점 실패 문항 수
    failed_count = sum(
        1
        for result in results
        if result.status == "FAILED"
    )

    return GradingResponseSchema(
        success=failed_count == 0,
        submissionId=request.submissionId,
        attemptId=request.attemptId,
        questionCount=len(request.questions),
        correctCount=correct_count,
        incorrectCount=incorrect_count,
        ungradableCount=ungradable_count,
        failedCount=failed_count,
        results=results,
        usage=GradingUsageSchema(
            model=model,
            inputTokens=input_tokens,
            outputTokens=output_tokens
        )
    )

# ========================================
# 10. AI 전체 문항 채점
# ========================================

def grade_questions(
    request: GradingRequestSchema
) -> GradingResponseSchema:

    # 10-1. 채점 요청 검증
    validate_grading_request(
        request
    )

    subject_code = (
        request.subjectCode.strip().upper()
    )

    all_results = []

    total_input_tokens = 0

    total_output_tokens = 0

    # 실제 채점에 사용한 AI 모델
    actual_model = None

    # 10-2. 전체 문항을 일정 개수씩 분리
    for start in range(
        0,
        len(request.questions),
        GRADING_BATCH_SIZE
    ):

        batch = request.questions[
            start:start + GRADING_BATCH_SIZE
        ]

        # 10-3. 문항 묶음 단위 Claude 채점
        batch_results, batch_usage = grade_question_batch(
            subject_code,
            batch
        )

        # 10-3-1. AI 호출별 실제 모델 확인
        if actual_model is None:

            actual_model = batch_usage.model

        elif actual_model != batch_usage.model:

            raise ValueError(
                "채점 과정에서 서로 다른 AI 모델이 사용되었습니다."
            )

        # 10-4. 채점 결과 누적
        all_results.extend(
            batch_results
        )

        # 10-5. 토큰 사용량 누적
        total_input_tokens += (
            batch_usage.inputTokens
        )

        total_output_tokens += (
            batch_usage.outputTokens
        )

    # 10-6. 전체 채점 결과 최종 검증
    all_results = validate_grading_results(
        request.questions,
        all_results
    )

    # 10-7. 실제 사용 모델 검증
    if actual_model is None:

        raise ValueError(
            "채점에 사용한 AI 모델 정보가 없습니다."
        )

    # 10-8. 전체 채점 결과 반환
    return build_grading_response(
        request=request,
        results=all_results,
        input_tokens=total_input_tokens,
        output_tokens=total_output_tokens,
        model=actual_model
    )