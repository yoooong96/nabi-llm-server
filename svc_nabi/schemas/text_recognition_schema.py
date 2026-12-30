
from typing import Literal

from pydantic import (
    BaseModel,
    Field,
    field_validator,
    ConfigDict
)


# ========================================
# 1. 직접 입력 인식 제한 설정
# ========================================

MAX_TEXT_LENGTH = 20000

MAX_QUESTION_COUNT = 150


# ========================================
# 2. 직접 입력 AI 인식 요청 Schema
# ========================================

class TextRecognitionRequestSchema(BaseModel):

    # 정의되지 않은 요청 필드 차단
    model_config = ConfigDict(
        extra="forbid"
    )

    # 2-1. 직접 입력 원본 문제
    problemText: str = Field(
        min_length=1,
        max_length=MAX_TEXT_LENGTH,
        description="직접 입력한 문제 및 학생 답안 원본"
    )

    # 2-2. 선택 과목 코드
    subjectCode: Literal[
        "KOR",
        "ENG",
        "MATH"
    ] = Field(
        description="선택 과목 코드"
    )

    # 2-3. 최대 인식 가능 문항 수
    maxQuestions: int = Field(
        ge=1,
        le=MAX_QUESTION_COUNT,
        strict=True,
        description="최대 인식 가능 문항 수"
    )


    # ========================================
    # 3. 직접 입력 내용 추가 검증
    # ========================================

    @field_validator("problemText")
    @classmethod
    def validate_problem_text(
        cls,
        value: str
    ) -> str:

        # 공백만 입력한 요청 차단
        if not value.strip():

            raise ValueError(
                "문제 내용을 직접 입력해 주세요."
            )

        # 원본 텍스트 유지
        return value
