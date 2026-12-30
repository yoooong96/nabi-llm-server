from typing import Literal, Optional, List

from pydantic import BaseModel, Field


# ========================================
# 1. 객관식 보기 Schema
# ========================================
class ChoiceSchema(BaseModel):

    # 보기 번호
    no: int = Field(ge=1)

    # 보기 내용
    text: str = Field(min_length=1)


# ========================================
# 2. 원본 문항 위치 Schema
# ========================================
class ImageRegionSchema(BaseModel):

    # 페이지 번호
    page: int = Field(ge=1)

    # 원본 파일 기준 상대 좌표
    x: Optional[float] = Field(
        default=None, ge=0, le=1
    )

    y: Optional[float] = Field(
        default=None, ge=0, le=1
    )

    width: Optional[float] = Field(
        default=None, gt=0, le=1
    )

    height: Optional[float] = Field(
        default=None, gt=0, le=1
    )


# ========================================
# 3. 개별 인식 문항 Schema
# ========================================
class RecognizedQuestionSchema(BaseModel):

    # 문제 번호
    questionNo: str = Field(
        min_length=1,
        max_length=30
    )

    # 문항 표시 순서
    sortNo: int = Field(ge=1)

    # 상위 문항 번호
    parentQuestionNo: Optional[str] = Field(
        default=None,
        max_length=30
    )

    # 문제 유형
    questionType: Optional[
        Literal[
            "MULTIPLE_CHOICE",
            "SHORT_ANSWER",
            "ESSAY",
            "GROUP",
            "UNKNOWN"
        ]
    ] = None

    # 공통 지문
    passage: Optional[str] = None

    # 문제 내용
    questionText: str = Field(min_length=1)

    # 객관식 보기
    choices: Optional[List[ChoiceSchema]] = None

    # 학생 최종 답안
    studentAnswer: Optional[str] = None

    # 학생 답안 인식 상태
    answerStatus: Optional[
        Literal[
            "RECOGNIZED",
            "BLANK",
            "AMBIGUOUS",
            "UNSUPPORTED_MARK",
            "UNREADABLE"
        ]
    ] = None

    # 학생 답안 인식 실패 원인
    answerFailureType: Optional[
        Literal[
            "ILLEGIBLE_HANDWRITING",
            "LOW_RESOLUTION",
            "BLURRED",
            "CROPPED",
            "OBSCURED",
            "UNKNOWN"
        ]
    ] = None

    # 학생 풀이 과정
    studentSolution: Optional[str] = None

    # 학생 풀이 과정 인식 상태
    solutionStatus: Optional[
        Literal[
            "RECOGNIZED",
            "BLANK",
            "PARTIAL",
            "UNREADABLE"
        ]
    ] = None

    # 학생 풀이 인식 실패 원인
    solutionFailureType: Optional[
        Literal[
            "ILLEGIBLE_HANDWRITING",
            "LOW_RESOLUTION",
            "BLURRED",
            "CROPPED",
            "OBSCURED",
            "UNKNOWN"
        ]
    ] = None

    # 학습 단원
    unitName: Optional[str] = Field(
        default=None,
        max_length=200
    )

    # 원본 문항 위치
    imageRegion: Optional[ImageRegionSchema] = None

    # AI 인식 신뢰도 추정값
    recognitionConfidence: Optional[float] = Field(
        default=None,
        ge=0,
        le=1
    )

    # 사용자 확인 필요 여부
    needsReview: bool

    # 확인 필요 사유
    reviewReason: Optional[str] = None


# ========================================
# 4. AI 인식 결과 Schema
# ========================================
class AiRecognitionResultSchema(BaseModel):

    # 인식된 문항 목록
    questions: List[RecognizedQuestionSchema]


# ========================================
# 5. AI 사용량 Schema
# ========================================
class AiUsageSchema(BaseModel):

    # 사용 모델
    model: str

    # 입력 토큰
    inputTokens: int = Field(ge=0)

    # 출력 토큰
    outputTokens: int = Field(ge=0)

    # 전체 입출력 토큰
    totalTokens: int = Field(ge=0)

    # AI 응답 시간
    elapsedSeconds: float = Field(ge=0)


# ========================================
# 6. 최종 인식 API 응답 Schema
# ========================================
class RecognitionResponseSchema(BaseModel):

    # 인식 성공 여부
    success: bool

    # 인식 문항 수
    questionCount: int = Field(ge=0)

    # 확인 필요 문항 수
    reviewCount: int = Field(ge=0)

    # 인식 결과 목록
    questions: List[RecognizedQuestionSchema]

    # AI 사용량
    usage: AiUsageSchema