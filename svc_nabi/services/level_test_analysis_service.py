
import json
import os
import logging

from anthropic import Anthropic
from dotenv import load_dotenv

from ..schemas.level_test_analysis_schema import (
    LevelTestAnalysisRequest,
    LevelTestAnalysisResponse,
    LevelTestAnalysisResult
)

from ..prompts.level_test_analysis_prompt import (
    LEVEL_TEST_ANALYSIS_SYSTEM_PROMPT,
    build_level_test_analysis_prompt
)


load_dotenv()

logger = logging.getLogger(__name__)

client = Anthropic(
    timeout=120.0,
    max_retries=0
)


# ========================================
# 1. 분석 요청 데이터 검증
# ========================================

def validate_analysis_request(
    request: LevelTestAnalysisRequest
):

    if not request.questions:

        raise ValueError(
            "분석할 문항 정보가 존재하지 않습니다."
        )

    if len(request.questions) != request.totalQuestionCount:

        raise ValueError(
            "전체 문항 수가 일치하지 않습니다."
        )

    orders = [
        question.questionOrder
        for question in request.questions
    ]

    if len(set(orders)) != len(orders):

        raise ValueError(
            "중복된 문항 번호가 존재합니다."
        )

    correct_count = 0
    wrong_count = 0
    unknown_count = 0
    unanswered_count = 0

    for question in request.questions:

        if question.answerStatus == "CORRECT":

            correct_count += 1

        elif question.answerStatus == "WRONG":

            wrong_count += 1

        elif question.answerStatus == "UNKNOWN":

            unknown_count += 1

        elif question.answerStatus == "UNANSWERED":

            unanswered_count += 1

    if correct_count != request.correctCount:

        raise ValueError("정답 수가 일치하지 않습니다.")

    if correct_count + wrong_count != request.answeredCount:

        raise ValueError("답안 선택 수가 일치하지 않습니다.")

    if unknown_count != request.unknownCount:

        raise ValueError("모르겠어요 수가 일치하지 않습니다.")

    if unanswered_count != request.unansweredCount:

        raise ValueError("미응답 수가 일치하지 않습니다.")

    if (
        wrong_count + unknown_count + unanswered_count
        != request.wrongCount
    ):

        raise ValueError("전체 오답 수가 일치하지 않습니다.")

    expected_score = (
        correct_count / request.totalQuestionCount * 100
    )

    if abs(expected_score - request.scoreRate) > 0.01:

        raise ValueError("환산 점수가 일치하지 않습니다.")

    question_subjects = {
        question.subjectCode
        for question in request.questions
    }

    if question_subjects != set(request.subjects):

        raise ValueError("응시 과목 정보가 일치하지 않습니다.")


# ========================================
# 2. JSON 문자열 정리
# ========================================

def parse_analysis_json(raw_text: str):

    text = raw_text.strip()

    if text.startswith("```"):

        lines = text.splitlines()

        if lines[-1].strip() == "```":

            text = "\n".join(lines[1:-1]).strip()

    return json.loads(text)


# ========================================
# 3. AI 분석 결과 검증
# ========================================

def validate_analysis_result(
    request: LevelTestAnalysisRequest,
    result: LevelTestAnalysisResult
):

    expected_subjects = set(request.subjects)

    actual_subjects = [
        item.subjectCode
        for item in result.subjectAnalyses
    ]

    if (
        set(actual_subjects) != expected_subjects
        or len(actual_subjects) != len(expected_subjects)
    ):

        raise ValueError(
            "AI 분석 과목 정보가 일치하지 않습니다."
        )

    valid_units = {
        (question.subjectCode, question.unitName)
        for question in request.questions
    }

    if len(result.recommendations) > 5:

        raise ValueError(
            "학습 추천 개수가 초과되었습니다."
        )

    for index, item in enumerate(
        result.recommendations,
        start=1
    ):

        if item.priority != index:

            raise ValueError(
                "학습 추천 우선순위가 올바르지 않습니다."
            )

        if (
            item.subjectCode,
            item.unitName
        ) not in valid_units:

            raise ValueError(
                "출제되지 않은 단원이 추천되었습니다."
            )


# ========================================
# 4. AI 종합 학습 분석
# ========================================

def analyze_level_test(
    request: LevelTestAnalysisRequest
) -> LevelTestAnalysisResponse:

    validate_analysis_request(request)

    model = os.getenv("CLAUDE_MODEL")

    if not model:

        raise RuntimeError(
            "CLAUDE_MODEL 환경변수가 설정되지 않았습니다."
        )

    prompt = build_level_test_analysis_prompt(
        request.model_dump()
    )

    message = client.messages.create(
        model=model,
        max_tokens=8192,
        system=LEVEL_TEST_ANALYSIS_SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": prompt
            }
        ]
    )

    logger.info(
        "레벨테스트 AI 분석 사용량: "
        "sessionId=%s, input=%s, output=%s",
        request.sessionId,
        message.usage.input_tokens,
        message.usage.output_tokens
    )

    if message.stop_reason == "max_tokens":

        raise RuntimeError(
            "AI 분석 응답이 최대 토큰을 초과했습니다."
        )

    raw_text = "\n".join(
        block.text
        for block in message.content
        if block.type == "text"
    )

    if not raw_text.strip():

        raise RuntimeError(
            "AI 분석 결과가 비어 있습니다."
        )

    analysis_data = parse_analysis_json(raw_text)

    analysis = LevelTestAnalysisResult.model_validate(
        analysis_data
    )

    validate_analysis_result(
        request,
        analysis
    )

    return LevelTestAnalysisResponse(

        success=True,

        sessionId=request.sessionId,

        analysis=analysis,

        message="AI 종합 학습 분석이 완료되었습니다."
    )
