import json
import logging

from fastapi import (
    APIRouter,
    UploadFile,
    File,
    Form,
    HTTPException
)

from starlette.concurrency import run_in_threadpool

from anthropic import (
    APIError,
    APITimeoutError
)

from pydantic import ValidationError

from ..schemas.recognition_schema import (
    RecognitionResponseSchema
)

from ..services.recognition_service import (
    retry_recognition,
    recognize_problems,
    MAX_FILE_SIZE,
    ALLOWED_MEDIA_TYPES,
    ALLOWED_SUBJECT_CODES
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
    tags=["문제 인식"]
)


# ========================================
# 3. AI 문제 인식 API
# ========================================

@router.post(
    "",
    response_model=RecognitionResponseSchema
)
async def recognize(
    file: UploadFile = File(...),
    subjectCode: str = Form(...),
    maxQuestions: int = Form(...)
):

    try:

        # 3-1. 과목 코드 검증
        if subjectCode not in ALLOWED_SUBJECT_CODES:

            raise HTTPException(
                status_code=400,
                detail="지원하지 않는 과목 코드입니다."
            )

        # 3-2. 최대 인식 문항 수 검증
        if not 1 <= maxQuestions <= 150:

            raise HTTPException(
                status_code=400,
                detail="인식 가능 문항 수가 올바르지 않습니다."
            )

        # 3-3. 파일 유형 검증
        media_type = file.content_type

        if media_type not in ALLOWED_MEDIA_TYPES:

            raise HTTPException(
                status_code=400,
                detail="지원하지 않는 파일 유형입니다."
            )

        # 3-4. 파일 데이터 읽기
        file_data = await file.read(
            MAX_FILE_SIZE + 1
        )

        # 3-5. 빈 파일 검증
        if not file_data:

            raise HTTPException(
                status_code=400,
                detail="인식할 파일이 없습니다."
            )

        # 3-6. 파일 용량 검증
        if len(file_data) > MAX_FILE_SIZE:

            raise HTTPException(
                status_code=413,
                detail="파일 용량은 10MB를 초과할 수 없습니다."
            )

        # 3-7. AI 문제 인식 서비스 실행
        result = await run_in_threadpool(
            recognize_problems,
            file_data=file_data,
            media_type=media_type,
            subject_code=subjectCode,
            max_questions=maxQuestions
        )

        # 3-8. 인식 결과 반환
        return result

    # 기존 HTTP 예외 유지
    except HTTPException:

        raise

    # Claude API 응답 시간 초과
    except APITimeoutError:

        logger.warning("Claude 재검사 응답 시간 초과")

        raise HTTPException(
            status_code=504,
            detail="AI 재검사 응답 시간이 초과되었습니다."
        )

    # Claude API 호출 오류
    except APIError:

        logger.error("Claude 재검사 API 호출 실패")

        raise HTTPException(
            status_code=502,
            detail="AI 재검사 서비스 호출 중 오류가 발생했습니다."
        )

    # JSON 및 Schema 검증 오류
    except ValidationError:

        logger.error("AI 재검사 응답 Schema 검증 실패")

        raise HTTPException(
            status_code=502,
            detail="AI 재검사 결과 형식이 올바르지 않습니다."
        )

    # 문제 인식 요청 및 결과 검증 오류
    except ValueError as e:

        logger.warning(
            "문항 인식 검증 실패: %s",
            str(e),
            exc_info=True
        )

        raise HTTPException(
            status_code=422,
            detail="문항 인식 요청 또는 인식 결과가 올바르지 않습니다."
        )

    # 기타 서버 오류
    except Exception as e:

        logger.error(
            "문항 재검사 처리 실패: %s",
            type(e).__name__
        )

        raise HTTPException(
            status_code=500,
            detail="문항 재검사 처리 중 오류가 발생했습니다."
        )

    finally:

        await file.close()

# ========================================
# 개별 문항 재검사 API
# ========================================

@router.post(
    "/retry",
    response_model=RecognitionResponseSchema
)
async def retry_question(

    file: UploadFile = File(...),

    subject_code: str = Form(...),

    question_no: str = Form(...),

    previous_question: str = Form(...)

):

    try:

        # 1. 과목 코드 및 문항 번호 정리
        subject_code = subject_code.strip().upper()

        question_no = question_no.strip()


        # 2. 기존 문항 정보 JSON 변환
        try:

            previous_data = json.loads(
                previous_question
            )

        except json.JSONDecodeError:

            raise HTTPException(
                status_code=400,
                detail="기존 문항 정보의 JSON 형식이 올바르지 않습니다."
            )


        # 3. 기존 문항 데이터 검증
        if not isinstance(previous_data, dict):

            raise HTTPException(
                status_code=400,
                detail="기존 문항 정보는 JSON 객체여야 합니다."
            )


        # 4. 원본 파일 데이터 읽기
        file_data = await file.read(
            MAX_FILE_SIZE + 1
        )


        # 5. 파일 크기 검증
        if len(file_data) > MAX_FILE_SIZE:

            raise HTTPException(
                status_code=413,
                detail="파일 용량은 10MB를 초과할 수 없습니다."
            )


        # 6. 파일 MIME 타입 확인
        media_type = file.content_type or ""


        # 7. 재검사 Service 실행
        result = await run_in_threadpool(

            retry_recognition,

            file_data=file_data,

            media_type=media_type,

            subject_code=subject_code,

            question_no=question_no,

            previous_question=previous_data

        )


        # 8. 재검사 결과 반환
        return result


    except HTTPException:

        raise


    finally:

        # 업로드 파일 자원 해제
        await file.close()