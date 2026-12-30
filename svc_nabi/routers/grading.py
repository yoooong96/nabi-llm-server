
import logging

from fastapi import APIRouter, HTTPException

from anthropic import APITimeoutError, APIError

from pydantic import ValidationError

from ..schemas.grading_schema import (
    GradingRequestSchema,
    GradingResponseSchema
)

from ..services.grading_service import (
    grade_questions,
    validate_grading_request
)


logger = logging.getLogger(__name__)


# ========================================
# 1. AI 채점 Router 설정
# ========================================

router = APIRouter(

    prefix="/api/grading",

    tags=["AI 채점"]

)


# ========================================
# 2. AI 채점 요청 API
# ========================================

@router.post(

    "/grade",

    response_model=GradingResponseSchema

)

def grade(
    request: GradingRequestSchema
):

    # ========================================
    # 3. 요청 데이터 검증
    # ========================================

    try:

        validate_grading_request(request)

    except ValueError as exc:

        raise HTTPException(

            status_code=422,

            detail=str(exc)

        ) from exc


    # ========================================
    # 4. AI 채점 처리
    # ========================================

    try:

        logger.info(

            "AI 채점 시작: submissionId=%s, "
            "attemptId=%s, questionCount=%s",

            request.submissionId,

            request.attemptId,

            len(request.questions)

        )


        # AI 채점 Service 호출
        result = grade_questions(request)


        # 채점 결과 로그
        logger.info(

            "AI 채점 종료: submissionId=%s, "
            "attemptId=%s, correctCount=%s, "
            "incorrectCount=%s, ungradableCount=%s, "
            "failedCount=%s",

            result.submissionId,

            result.attemptId,

            result.correctCount,

            result.incorrectCount,

            result.ungradableCount,

            result.failedCount

        )


        # 토큰 사용량 로그
        logger.info(

            "AI 채점 토큰 사용량: input=%s, output=%s",

            result.usage.inputTokens,

            result.usage.outputTokens

        )


        return result


    # ========================================
    # 5. Claude API 타임아웃
    # ========================================

    except APITimeoutError as exc:

        logger.exception("AI 채점 요청 시간 초과")

        raise HTTPException(

            status_code=504,

            detail="AI 채점 응답 시간이 초과되었습니다."

        ) from exc


    # ========================================
    # 6. Claude API 오류
    # ========================================

    except APIError as exc:

        logger.exception("Claude API 채점 오류")

        raise HTTPException(

            status_code=502,

            detail="AI 채점 서버와 통신하지 못했습니다."

        ) from exc


    # ========================================
    # 7. AI 응답 Schema 검증 오류
    # ========================================

    except ValidationError as exc:

        logger.exception("AI 채점 응답 Schema 오류")

        raise HTTPException(

            status_code=502,

            detail="AI 채점 결과 형식이 올바르지 않습니다."

        ) from exc


    # ========================================
    # 8. AI 채점 결과 데이터 검증 오류
    # ========================================

    except ValueError as exc:

        logger.exception("AI 채점 결과 검증 실패")

        raise HTTPException(

            status_code=502,

            detail="AI 채점 결과를 검증하지 못했습니다."

        ) from exc


    # ========================================
    # 9. 기타 서버 오류
    # ========================================

    except Exception as exc:

        logger.exception("AI 채점 처리 중 서버 오류")

        raise HTTPException(

            status_code=500,

            detail="AI 채점 처리 중 오류가 발생했습니다."

        ) from exc
