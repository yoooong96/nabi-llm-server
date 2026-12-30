from fastapi import APIRouter

from ..schemas.retry_grading_schema import (
    RetryGradingRequestSchema,
    RetryGradingResponseSchema
)

from ..services.retry_grading_service import (
    grade_retry
)


# ========================================
# 1. 재풀이 채점 Router 설정
# ========================================
router = APIRouter(
    prefix="/api/grading",
    tags=["Retry Grading"]
)


# ========================================
# 2. 단답형 및 서술형 재풀이 채점 API
# ========================================
@router.post(
    "/retry",
    response_model=RetryGradingResponseSchema
)
def retry_grading(
    request: RetryGradingRequestSchema
) -> RetryGradingResponseSchema:

    # 2-1. AI 재풀이 채점 요청
    result = grade_retry(request)

    # 2-2. AI 재풀이 채점 결과 반환
    return result