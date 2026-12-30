
import os
import json
import logging

from anthropic import Anthropic
from dotenv import load_dotenv

from ..schemas.retry_grading_schema import (
    RetryGradingRequestSchema,
    RetryGradingResultSchema,
    RetryGradingUsageSchema,
    RetryGradingResponseSchema
)

from ..prompts.retry_grading_prompt import (
    build_retry_system_prompt,
    build_retry_user_prompt
)


# ========================================
# 1. 환경설정 및 Claude Client 초기화
# ========================================
load_dotenv()

logger = logging.getLogger(__name__)

CLAUDE_MODEL = os.getenv("CLAUDE_MODEL")

client = Anthropic(
    timeout=120.0,
    max_retries=0
)

# 최대 출력 토큰
MAX_OUTPUT_TOKENS = 1024


# ========================================
# 2. 재풀이 AI 채점
# ========================================
def grade_retry(
    request: RetryGradingRequestSchema
) -> RetryGradingResponseSchema:

    # 2-1. 토큰 사용량 초기화
    usage = RetryGradingUsageSchema(
        inputTokens=0,
        outputTokens=0
    )

    try:

        # 2-2. Claude 모델 설정 확인
        if not CLAUDE_MODEL:

            raise ValueError(
                "CLAUDE_MODEL 환경변수가 설정되지 않았습니다."
            )

        # 2-3. 재풀이 채점 요청 로그
        logger.info(
            "AI 재풀이 채점 요청: "
            "wrongNoteId=%s, questionId=%s, "
            "subjectCode=%s, questionType=%s",

            request.wrongNoteId,
            request.questionId,
            request.subjectCode,
            request.questionType
        )

        # 2-4. 시스템 프롬프트 생성
        system_prompt = build_retry_system_prompt(
            request
        )

        # 2-5. 사용자 프롬프트 생성
        user_prompt = build_retry_user_prompt(
            request
        )

        # 2-6. Claude API 호출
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

        # 2-7. 토큰 사용량 조회
        usage = RetryGradingUsageSchema(

            inputTokens=response.usage.input_tokens,

            outputTokens=response.usage.output_tokens
        )

        # 2-8. 응답 종료 상태 확인
        if response.stop_reason != "end_turn":

            raise ValueError(
                "AI 응답이 정상적으로 완료되지 않았습니다."
            )

        # 2-9. AI 응답 텍스트 추출
        response_text = extract_response_text(
            response
        )

        # 2-10. JSON 변환 및 Schema 검증
        result = parse_retry_result(
            response_text
        )

        # 2-11. 정상 채점 여부 확인
        success = result.status == "SUCCESS"

        # 2-12. 응답 메시지 구성
        if success:

            message = "재풀이 채점이 완료되었습니다."

        else:

            message = "재풀이 답안을 채점할 수 없습니다."

        # 2-13. 채점 결과 로그
        logger.info(
            "AI 재풀이 채점 응답: "
            "wrongNoteId=%s, questionId=%s, "
            "status=%s, isCorrect=%s, "
            "inputTokens=%s, outputTokens=%s",

            request.wrongNoteId,
            request.questionId,
            result.status,
            result.isCorrect,
            usage.inputTokens,
            usage.outputTokens
        )

        # 2-14. 최종 응답 반환
        return RetryGradingResponseSchema(

            success=success,

            wrongNoteId=request.wrongNoteId,

            questionId=request.questionId,

            result=result,

            usage=usage,

            message=message
        )

    except Exception as e:

        # 2-15. 오류 로그 기록
        logger.error(
            "AI 재풀이 채점 실패: "
            "wrongNoteId=%s, questionId=%s, "
            "errorType=%s",

            request.wrongNoteId,
            request.questionId,
            type(e).__name__
        )

        # 2-16. 채점 실패 응답 반환
        return build_failed_response(
            request=request,
            usage=usage,
            failure_reason=(
                "AI 재풀이 채점 처리 중 오류가 발생했습니다."
            )
        )


# ========================================
# 3. Claude 응답 텍스트 추출
# ========================================
def extract_response_text(response) -> str:

    text_parts = []

    # 3-1. 텍스트 블록만 추출
    for block in response.content:

        if getattr(block, "type", None) == "text":

            text = getattr(block, "text", None)

            if isinstance(text, str) and text.strip():

                text_parts.append(text)

    # 3-2. 텍스트 응답 존재 여부 확인
    if not text_parts:

        raise ValueError(
            "AI 응답에 텍스트 데이터가 없습니다."
        )

    # 3-3. 최종 텍스트 반환
    return "\n".join(text_parts).strip()


# ========================================
# 4. AI 응답 JSON 변환 및 검증
# ========================================
def parse_retry_result(
    response_text: str
) -> RetryGradingResultSchema:

    # 4-1. 응답 존재 여부 확인
    if not response_text or not response_text.strip():

        raise ValueError(
            "AI 재풀이 채점 응답이 비어 있습니다."
        )

    text = response_text.strip()

    # 4-2. 마크다운 코드 블록 제거
    if text.startswith("```") and text.endswith("```"):

        lines = text.splitlines()

        if len(lines) >= 3:

            text = "\n".join(
                lines[1:-1]
            ).strip()

    # 4-3. JSON 변환
    data = json.loads(text)

    # 4-4. JSON 객체 확인
    if not isinstance(data, dict):

        raise ValueError(
            "AI 응답이 JSON 객체 형식이 아닙니다."
        )

    # 4-5. 응답 필드 검증
    required_fields = {
        "status",
        "isCorrect",
        "feedback",
        "failureReason"
    }

    if set(data.keys()) != required_fields:

        raise ValueError(
            "AI 응답 필드가 올바르지 않습니다."
        )

    # 4-6. AI가 반환 가능한 상태 확인
    if data.get("status") not in (
        "SUCCESS",
        "UNGRADABLE"
    ):

        raise ValueError(
            "AI 채점 결과 상태가 올바르지 않습니다."
        )

    # 4-7. Pydantic Schema 검증
    result = RetryGradingResultSchema.model_validate(
        data
    )

    # 4-8. 검증된 채점 결과 반환
    return result


# ========================================
# 5. AI 채점 실패 응답 생성
# ========================================
def build_failed_response(

    request: RetryGradingRequestSchema,

    usage: RetryGradingUsageSchema,

    failure_reason: str

) -> RetryGradingResponseSchema:

    # 5-1. 실패 결과 생성
    result = RetryGradingResultSchema(

        status="FAILED",

        isCorrect=None,

        feedback=None,

        failureReason=failure_reason
    )

    # 5-2. 최종 실패 응답 반환
    return RetryGradingResponseSchema(

        success=False,

        wrongNoteId=request.wrongNoteId,

        questionId=request.questionId,

        result=result,

        usage=usage,

        message="재풀이 채점에 실패했습니다."
    )
