from typing import List, Optional
from pydantic import BaseModel, Field


# ========================================
# 1. 레벨테스트 문제 생성 요청
# ========================================
class LevelTestGenerateRequest(BaseModel):

    gradeLevel: int
    gradeName: str

    subjectCode: str
    subjectName: str

    goal: str
    scope: str

    questionCount: int = Field(default=15, ge=15, le=15)
    questionType: str = "MULTIPLE_CHOICE"
    choiceCount: int = Field(default=5, ge=5, le=5)


# ========================================
# 2. 객관식 선택지
# ========================================
class LevelTestChoice(BaseModel):

    value: str
    text: str


# ========================================
# 3. 생성 문항
# ========================================
class LevelTestGeneratedQuestion(BaseModel):

    unitName: str
    title: Optional[str] = None
    passage: Optional[str] = None

    questionText: str
    questionType: str = "MULTIPLE_CHOICE"

    difficulty: int

    choices: List[LevelTestChoice]

    correctAnswer: str
    explanation: str

    hint1: Optional[str] = None
    hint2: Optional[str] = None
    hint3: Optional[str] = None


# ========================================
# 4. 레벨테스트 문제 생성 응답
# ========================================
class LevelTestGenerateResponse(BaseModel):

    success: bool

    subjectCode: str
    gradeLevel: int

    questionCount: int

    questions: List[LevelTestGeneratedQuestion]

    message: Optional[str] = None