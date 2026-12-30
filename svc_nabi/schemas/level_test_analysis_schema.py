
from typing import List, Literal
from pydantic import BaseModel, Field


# ========================================
# 1. 문항별 채점 정보
# ========================================

class LevelTestAnalysisQuestion(BaseModel):

    questionOrder: int

    subjectCode: str

    subjectName: str

    unitName: str

    difficulty: int = Field(ge=1, le=3)

    answerStatus: Literal[
        "CORRECT",
        "WRONG",
        "UNKNOWN",
        "UNANSWERED"
    ]


# ========================================
# 2. AI 종합 분석 요청
# ========================================

class LevelTestAnalysisRequest(BaseModel):

    sessionId: int

    gradeLevel: int

    gradeName: str

    goal: str

    subjects: List[str]

    totalQuestionCount: int

    correctCount: int

    wrongCount: int

    answeredCount: int

    unknownCount: int

    unansweredCount: int

    scoreRate: float = Field(ge=0, le=100)

    questions: List[LevelTestAnalysisQuestion]


# ========================================
# 3. 과목별 학습 분석
# ========================================

class LevelTestSubjectAnalysis(BaseModel):

    subjectCode: str

    subjectName: str

    level: Literal[
        "기초 보완",
        "기본",
        "중급",
        "심화",
        "판단 보류"
    ]

    summary: str

    strengths: List[str]

    weaknesses: List[str]

    difficultyAnalysis: str

    recommendedDirection: str


# ========================================
# 4. 우선 학습 추천
# ========================================

class LevelTestRecommendation(BaseModel):

    priority: int

    subjectCode: str

    subjectName: str

    unitName: str

    reason: str

    studyMethod: str


# ========================================
# 5. AI 분석 결과
# ========================================

class LevelTestAnalysisResult(BaseModel):

    overallLevel: Literal[
        "기초 보완",
        "기본",
        "중급",
        "심화",
        "판단 보류"
    ]

    summary: str

    strengths: List[str]

    weaknesses: List[str]

    subjectAnalyses: List[LevelTestSubjectAnalysis]

    recommendations: List[LevelTestRecommendation]

    studyDirection: str

    caution: str


# ========================================
# 6. AI 종합 분석 응답
# ========================================

class LevelTestAnalysisResponse(BaseModel):

    success: bool

    sessionId: int

    analysis: LevelTestAnalysisResult

    message: str
