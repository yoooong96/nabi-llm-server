
import logging

from fastapi import (
    APIRouter,
    HTTPException
)

from anthropic import (
    APIError,
    APITimeoutError
)

from pydantic import ValidationError

from ..schemas.text_recognition_schema import (
    TextRecognitionRequestSchema
)

from ..schemas.recognition_schema import (
    RecognitionResponseSchema
)

from ..services.text_recognition_service import (
    recognize_text_problems
)


# ========================================
# 1. 로깅 설정
# ========================================

logger = logging.getLogger(__name__)


# ========================================
# 2. Router 설정
# ========================================

router = APIRouter(

    prefix="/api/recognition",

    tags=["직접 입력 문제 인식"]

)


# ========================================
# 3. 직접 입력 AI 문제 인식 API
# ========================================

@router.post(

    "/text",

    response_model=RecognitionResponseSchema

)
def recognize_text(

    request: TextRecognitionRequestSchema

):

    try:

        # 3-1. 직접 입력 AI 인식 요청
        result = recognize_text_problems(
            request
        )

        # 3-2. 인식 결과 반환
        return result


    # ========================================
    # 4. 예외 처리
    # ========================================

    # 4-1. 기존 HTTP 예외 유지
    except HTTPException:

        raise


    # 4-2. Claude API 응답 시간 초과
    except APITimeoutError:

        logger.warning(
            "직접 입력 AI 인식 응답 시간 초과"
        )

        raise HTTPException(

            status_code=504,

            detail=(
                "AI 문제 인식 응답 시간이 "
                "초과되었습니다."
            )

        )


    # 4-3. Claude API 호출 실패
    except APIError as e:

        logger.error(

            "직접 입력 AI 인식 API 호출 실패: %s",

            type(e).__name__

        )

        raise HTTPException(

            status_code=502,

            detail=(
                "AI 문제 인식 서비스 호출 중 "
                "오류가 발생했습니다."
            )

        )


    # 4-4. AI 응답 Schema 검증 실패
    except ValidationError:

        logger.error(
            "직접 입력 AI 인식 결과 Schema 검증 실패"
        )

        raise HTTPException(

            status_code=502,

            detail=(
                "AI 문제 인식 결과의 형식이 "
                "올바르지 않습니다."
            )

        )


    # 4-5. AI 인식 결과 검증 실패
    except ValueError as e:

        logger.warning(

            "직접 입력 AI 인식 결과 검증 실패: %s",

            type(e).__name__

        )

        raise HTTPException(

            status_code=422,

            detail=(
                "입력한 문제를 정상적으로 인식하지 못했습니다. "
                "문제 내용을 확인해 주세요."
            )

        )


    # 4-6. 기타 서버 오류
    except Exception as e:

        logger.error(

            "직접 입력 AI 인식 처리 실패: %s",

            type(e).__name__

        )

        raise HTTPException(

            status_code=500,

            detail=(
                "직접 입력 문제 인식 처리 중 "
                "오류가 발생했습니다."
            )

        )
