
from typing import List, Optional, Literal
from decimal import Decimal

from pydantic import BaseModel, Field


# ========================================
# 1. 문항 유형 정의
# ========================================

QuestionType = Literal[
    "MULTIPLE_CHOICE",
    "SHORT_ANSWER",
    "ESSAY",
    "UNKNOWN"
]


# ========================================
# 2. 채점 결과 상태 정의
# ========================================

GradingStatus = Literal[
    "SUCCESS",
    "UNGRADABLE",
    "FAILED"
]


# ========================================
# 3. 오답 원인 유형 정의
# ========================================

ReasonType = Literal[
    "CONCEPT_ERROR",
    "CALCULATION_ERROR",
    "INTERPRETATION_ERROR",
    "LOGIC_ERROR",
    "CONDITION_MISSED",
    "ANSWER_MISMATCH",
    "BLANK",
    "INSUFFICIENT_EVIDENCE",
    "ETC"
]


# ========================================
# 4. 객관식 보기 Schema
# ========================================

class GradingChoiceSchema(BaseModel):

    # 보기 번호
    no: int = Field(gt=0)

    # 보기 내용
    text: str = Field(min_length=1)


# ========================================
# 5. 개별 채점 요청 문항 Schema
# ========================================

class GradingQuestionSchema(BaseModel):

    # 제출 문항 ID
    questionId: int = Field(gt=0)

    # 문제 번호
    questionNo: str = Field(min_length=1)

    # 문항 유형
    questionType: Optional[QuestionType] = None

    # 개별 지문
    passage: Optional[str] = None

    # 상위 공통 지문
    commonPassage: Optional[str] = None

    # 문제 내용
    questionText: str = Field(min_length=1)

    # 객관식 보기
    choices: List[GradingChoiceSchema] = Field(
        default_factory=list
    )

    # 학생 답안
    studentAnswer: Optional[str] = None

    # 학생 풀이 과정
    studentSolution: Optional[str] = None

    # 답안 인식 상태
    answerStatus: Optional[str] = None

    # 답안 인식 실패 원인
    answerFailureType: Optional[str] = None

    # 풀이 과정 인식 상태
    solutionStatus: Optional[str] = None

    # 학습 단원명
    unitName: Optional[str] = None

    # 사용자 최종 확인 여부
    reviewed: bool = False


# ========================================
# 6. 전체 채점 요청 Schema
# ========================================

class GradingRequestSchema(BaseModel):

    # 제출 ID
    submissionId: int = Field(gt=0)

    # 채점 시도 ID
    attemptId: int = Field(gt=0)

    # 과목 코드
    subjectCode: str = Field(min_length=1)

    # 전체 채점 요청 문항
    questions: List[GradingQuestionSchema] = Field(
        min_length=1
    )


# ========================================
# 7. 개별 문항 채점 결과 Schema
# ========================================

class GradingResultSchema(BaseModel):

    # 제출 문항 ID
    questionId: int = Field(gt=0)

    # 채점 상태
    status: GradingStatus

    # AI가 도출한 정답
    correctAnswer: Optional[str] = None

    # 정오답 여부
    isCorrect: Optional[bool] = None

    # 문항별 점수
    score: Optional[Decimal] = Field(
        default=None,
        ge=0,
        le=100,
        max_digits=7,
        decimal_places=2
    )

    # 정답 및 상세 풀이
    explanation: Optional[str] = None

    # 학생 답안 및 풀이 피드백
    feedback: Optional[str] = None

    # 학습 단원명
    unitName: Optional[str] = Field(
        default=None,
        max_length=200
    )

    # 오답 원인 유형
    reasonType: Optional[ReasonType] = None

    # 오답 원인 상세 분석
    errorAnalysis: Optional[str] = None

    # 채점 실패 또는 채점 불가 사유
    failureReason: Optional[str] = None


# ========================================
# 8. Claude 채점 결과 Schema
# ========================================

class AiGradingResponseSchema(BaseModel):

    results: List[GradingResultSchema] = Field(
        min_length=1
    )


# ========================================
# 9. AI 토큰 사용량 Schema
# ========================================

class GradingUsageSchema(BaseModel):

    # 실제 사용한 AI 모델
    model: str = Field(min_length=1)

    inputTokens: int = Field(default=0, ge=0)

    outputTokens: int = Field(default=0, ge=0)


# ========================================
# 10. 전체 채점 응답 Schema
# ========================================

class GradingResponseSchema(BaseModel):

    # API 처리 성공 여부
    success: bool

    # 제출 ID
    submissionId: int

    # 채점 시도 ID
    attemptId: int

    # 전체 문항 수
    questionCount: int = Field(ge=0)

    # 정답 문항 수
    correctCount: int = Field(ge=0)

    # 오답 문항 수
    incorrectCount: int = Field(ge=0)

    # 채점 불가 문항 수
    ungradableCount: int = Field(ge=0)

    # 채점 실패 문항 수
    failedCount: int = Field(ge=0)

    # 문항별 채점 결과
    results: List[GradingResultSchema]

    # AI 토큰 사용량
    usage: GradingUsageSchema = Field(
        default_factory=GradingUsageSchema
    )
