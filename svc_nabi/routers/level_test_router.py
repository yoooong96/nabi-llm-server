import logging

from fastapi import APIRouter, HTTPException
from anthropic import APIError, APITimeoutError

from ..schemas.level_test_schema import (
    LevelTestGenerateRequest,
    LevelTestGenerateResponse
)

from ..schemas.level_test_analysis_schema import (
    LevelTestAnalysisRequest,
    LevelTestAnalysisResponse
)

from ..services.level_test_analysis_service import (
    analyze_level_test
)

from ..services.level_test_service import (
    LevelTestGenerationError,
    generate_level_test_questions
)


logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/level-test",
    tags=["레벨테스트"]
)


# ========================================
# 1. 레벨테스트 AI 문제 생성
# ========================================

@router.post(
    "/generate",
    response_model=LevelTestGenerateResponse
)
def generate_level_test(
    request: LevelTestGenerateRequest
):

    try:

        return generate_level_test_questions(
            request
        )

    # 1-1. 잘못된 요청
    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    # 1-2. 문제 생성 및 검증 실패
    except LevelTestGenerationError:

        logger.exception(
            "레벨테스트 문제 생성 실패"
        )

        raise HTTPException(
            status_code=502,
            detail="레벨테스트 문제 생성에 실패했습니다."
        )

    # 1-3. Claude API 응답 시간 초과
    except APITimeoutError:

        logger.exception(
            "레벨테스트 Claude API 타임아웃"
        )

        raise HTTPException(
            status_code=504,
            detail="AI 문제 생성 시간이 초과되었습니다."
        )

    # 1-4. Claude API 오류
    except APIError:

        logger.exception(
            "레벨테스트 Claude API 호출 실패"
        )

        raise HTTPException(
            status_code=502,
            detail="AI 서버 호출에 실패했습니다."
        )

    # 1-5. 기타 서버 오류
    except Exception:

        logger.exception(
            "레벨테스트 서버 오류"
        )

        raise HTTPException(
            status_code=500,
            detail="레벨테스트 처리 중 오류가 발생했습니다."
        )


# ========================================
# 레벨테스트 AI 종합 학습 분석
# ========================================

@router.post(
    "/analyze",
    response_model=LevelTestAnalysisResponse
)
def analyze(request: LevelTestAnalysisRequest):

    try:

        return analyze_level_test(request)

    except Exception as e:

        logging.getLogger(__name__).exception(
            "레벨테스트 AI 분석 실패: sessionId=%s",
            request.sessionId
        )

        raise HTTPException(
            status_code=500,
            detail="AI 종합 학습 분석에 실패했습니다."
        ) from e
