
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


# ========================================
# 1. 재풀이 AI 채점 요청
# ========================================
class RetryGradingRequestSchema(BaseModel):

    # 대상 식별 정보
    wrongNoteId: int = Field(gt=0)

    questionId: int = Field(gt=0)

    # 과목 및 문제 유형
    subjectCode: Literal["KOR", "ENG", "MATH"]

    questionType: Literal["SHORT_ANSWER", "ESSAY"]

    # 문제 정보
    questionText: str = Field(min_length=1)

    passage: Optional[str] = None

    commonPassage: Optional[str] = None

    # 기존 채점 기준
    correctAnswer: str = Field(min_length=1)

    explanation: str = Field(min_length=1)

    # 학생 재풀이 답안
    studentAnswer: str = Field(
        min_length=1,
        max_length=5000
    )

    # 학생 재풀이 과정
    studentSolution: Optional[str] = Field(
        default=None,
        max_length=10000
    )

    # ========================================
    # 1-1. 필수 입력값 검증
    # ========================================
    @model_validator(mode="after")
    def validate_required_text(self):

        required_fields = {
            "questionText": self.questionText,
            "correctAnswer": self.correctAnswer,
            "explanation": self.explanation,
            "studentAnswer": self.studentAnswer
        }

        for field_name, value in required_fields.items():

            if not value.strip():

                raise ValueError(
                    f"{field_name} 값이 비어 있습니다."
                )

        return self


# ========================================
# 2. AI 재채점 결과
# ========================================
class RetryGradingResultSchema(BaseModel):

    # 채점 처리 상태
    status: Literal[
        "SUCCESS",
        "UNGRADABLE",
        "FAILED"
    ]

    # 정오답 여부
    isCorrect: Optional[bool] = Field(
        default=None,
        strict=True
    )

    # 재풀이 피드백
    feedback: Optional[str] = None

    # 채점 불가 및 실패 사유
    failureReason: Optional[str] = None

    # ========================================
    # 2-1. 채점 결과 일관성 검증
    # ========================================
    @model_validator(mode="after")
    def validate_result(self):

        if self.status == "SUCCESS":

            if self.isCorrect is None:

                raise ValueError(
                    "정오답 여부가 존재하지 않습니다."
                )

            if not self.feedback or not self.feedback.strip():

                raise ValueError(
                    "채점 피드백이 존재하지 않습니다."
                )

            if self.failureReason is not None:

                raise ValueError(
                    "정상 채점 결과에는 실패 사유가 "
                    "존재할 수 없습니다."
                )

        else:

            if self.isCorrect is not None:

                raise ValueError(
                    "채점 실패 또는 불가 상태에서는 "
                    "정오답을 판단할 수 없습니다."
                )

            if self.feedback is not None:

                raise ValueError(
                    "정상적으로 채점되지 않은 경우 "
                    "피드백을 반환할 수 없습니다."
                )

            if not self.failureReason \
                    or not self.failureReason.strip():

                raise ValueError(
                    "채점 실패 또는 불가 사유가 없습니다."
                )

        return self


# ========================================
# 3. AI 토큰 사용량
# ========================================
class RetryGradingUsageSchema(BaseModel):

    inputTokens: int = Field(
        default=0,
        ge=0
    )

    outputTokens: int = Field(
        default=0,
        ge=0
    )


# ========================================
# 4. 최종 재풀이 AI 채점 응답
# ========================================
class RetryGradingResponseSchema(BaseModel):

    # 채점 성공 여부
    success: bool

    # 대상 식별 정보
    wrongNoteId: int = Field(gt=0)

    questionId: int = Field(gt=0)

    # 채점 결과
    result: RetryGradingResultSchema

    # AI 토큰 사용량
    usage: RetryGradingUsageSchema

    # 처리 메시지
    message: str

    # ========================================
    # 4-1. 응답 일관성 검증
    # ========================================
    @model_validator(mode="after")
    def validate_response(self):

        expected_success = (
            self.result.status == "SUCCESS"
        )

        if self.success != expected_success:

            raise ValueError(
                "채점 성공 여부와 결과 상태가 "
                "일치하지 않습니다."
            )

        return self
