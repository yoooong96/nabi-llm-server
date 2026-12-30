
import os
import json
import logging
import re
import unicodedata

from pathlib import Path
from collections import Counter
from typing import List

from anthropic import Anthropic
from dotenv import load_dotenv
from pydantic import ValidationError

from ..schemas.level_test_schema import (
    LevelTestGenerateRequest,
    LevelTestGeneratedQuestion,
    LevelTestGenerateResponse
)

from ..prompts.level_test_prompt import (
    QUESTION_COUNT,
    CHOICE_COUNT,
    DIFFICULTY_COUNTS,
    GOAL_GUIDES,
    SCOPE_GUIDES,
    LEVEL_TEST_SYSTEM_PROMPT,
    build_level_test_prompt
)


logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


# ========================================
# 1. Claude API 설정
# ========================================

client = Anthropic(
    timeout=120.0,
    max_retries=0
)

LEVEL_TEST_MODEL = os.getenv("CLAUDE_MODEL")

MAX_OUTPUT_TOKENS = 8192

# 과목별 최대 출력 토큰
SUBJECT_OUTPUT_TOKEN_LIMITS = {
    "KOR": 16384,
    "ENG": 8192,
    "MATH": 8192
}

# 최초 생성 1회 + 검증 실패 시 재생성 1회
MAX_GENERATION_ATTEMPTS = 2

# 과목별 1회 최대 생성 문항 수
SUBJECT_BATCH_LIMITS = {
    "KOR": 3,
    "ENG": 3,
    "MATH": 6
}


# ========================================
# 2. 레벨테스트 공통 설정
# ========================================

SUPPORTED_SUBJECTS = {
    "KOR": "국어",
    "MATH": "수학",
    "ENG": "영어"
}

SUPPORTED_GRADES = {
    7: "중1",
    8: "중2",
    9: "중3",
    10: "고1",
    11: "고2",
    12: "고3"
}

VALID_CHOICE_VALUES = {
    "1", "2", "3", "4", "5"
}


# ========================================
# 3. 문제 생성 오류
# ========================================

class LevelTestGenerationError(Exception):
    pass

# AI 출력 토큰 초과 오류
class LevelTestTokenLimitError(ValueError):
    pass

# ========================================
# 4. 문제 생성 요청 검증
# ========================================

def validate_level_test_request(
    request: LevelTestGenerateRequest
):

    # 4-1. 학년 검증
    if request.gradeLevel not in SUPPORTED_GRADES:

        raise ValueError(
            "지원하지 않는 학년입니다."
        )

    if (
        SUPPORTED_GRADES[request.gradeLevel]
        != request.gradeName
    ):

        raise ValueError(
            "학년 코드와 학년명이 일치하지 않습니다."
        )

    # 4-2. 과목 검증
    if request.subjectCode not in SUPPORTED_SUBJECTS:

        raise ValueError(
            "지원하지 않는 과목입니다."
        )

    if (
        SUPPORTED_SUBJECTS[request.subjectCode]
        != request.subjectName
    ):

        raise ValueError(
            "과목 코드와 과목명이 일치하지 않습니다."
        )

    # 4-3. 학습 목표 검증
    if request.goal not in GOAL_GUIDES:

        raise ValueError(
            "지원하지 않는 학습 목표입니다."
        )

    # 4-4. 학습 범위 검증
    if request.scope not in SCOPE_GUIDES:

        raise ValueError(
            "지원하지 않는 학습 범위입니다."
        )

    # 4-5. 문항 수 검증
    if request.questionCount != QUESTION_COUNT:

        raise ValueError(
            "과목당 문항 수는 15개입니다."
        )

    # 4-6. 문제 유형 검증
    if request.questionType != "MULTIPLE_CHOICE":

        raise ValueError(
            "레벨테스트는 객관식만 지원합니다."
        )

    # 4-7. 선택지 개수 검증
    if request.choiceCount != CHOICE_COUNT:

        raise ValueError(
            "객관식 선택지는 5개여야 합니다."
        )


# ========================================
# 5. Claude 응답 JSON 처리
# ========================================

def parse_level_test_response(
    response_text: str,
    expected_count: int
) -> List[LevelTestGeneratedQuestion]:

    cleaned_text = response_text.strip()

    if not cleaned_text:

        raise ValueError(
            "AI 문제 생성 응답이 비어 있습니다."
        )

    # Markdown JSON 코드 블록 제거
    if cleaned_text.startswith("```"):

        matched = re.fullmatch(
            r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```",
            cleaned_text,
            flags=re.IGNORECASE | re.DOTALL
        )

        if matched is None:

            raise ValueError(
                "AI 응답 코드 블록 형식이 올바르지 않습니다."
            )

        cleaned_text = matched.group(1).strip()

    # JSON 변환
    try:

        data = json.loads(cleaned_text)

    except json.JSONDecodeError as exc:

        logger.warning(
            "레벨테스트 JSON 해석 실패: "
            "position=%s, line=%s, column=%s",
            exc.pos,
            exc.lineno,
            exc.colno
        )

        raise ValueError(
            "AI 응답이 올바른 JSON 형식이 아닙니다."
        ) from exc

    # 최상위 객체 검증
    if (
        not isinstance(data, dict)
        or set(data.keys()) != {"questions"}
    ):

        raise ValueError(
            "AI 응답은 questions 객체여야 합니다."
        )

    raw_questions = data["questions"]

    if not isinstance(raw_questions, list):

        raise ValueError(
            "questions는 배열이어야 합니다."
        )

    # 문항 수 확인
    if len(raw_questions) != expected_count:

        raise ValueError(
            f"AI가 {len(raw_questions)}문항을 생성했습니다. "
            f"{expected_count}문항이 필요합니다."
        )

    # Pydantic Schema 검증
    try:

        questions = [
            LevelTestGeneratedQuestion.model_validate(question)
            for question in raw_questions
        ]

    except ValidationError as exc:

        raise ValueError(
            "생성 문항의 데이터 형식이 올바르지 않습니다."
        ) from exc

    return questions


# ========================================
# 6. 문자열 중복 검사용 정규화
# ========================================

def normalize_text(text: str) -> str:

    normalized = unicodedata.normalize(
        "NFKC",
        text
    )

    normalized = re.sub(
        r"\s+",
        "",
        normalized
    )

    return normalized.casefold()


# ========================================
# 7. 개별 생성 문항 검증
# ========================================

def validate_single_question(
    question: LevelTestGeneratedQuestion,
    question_no: int
):

    # 7-1. 필수 데이터 검증
    required_fields = {
        "단원명": question.unitName,
        "문제 내용": question.questionText,
        "정답": question.correctAnswer,
        "해설": question.explanation
    }

    for field_name, value in required_fields.items():

        if not value or not value.strip():

            raise ValueError(
                f"{question_no}번 문항의 "
                f"{field_name}이 비어 있습니다."
            )

    # 7-2. 문제 유형 검증
    if question.questionType != "MULTIPLE_CHOICE":

        raise ValueError(
            f"{question_no}번 문항이 객관식이 아닙니다."
        )

    # 7-3. 난이도 검증
    if question.difficulty not in DIFFICULTY_COUNTS:

        raise ValueError(
            f"{question_no}번 문항의 난이도가 "
            "올바르지 않습니다."
        )

    # 7-4. 선택지 개수 검증
    if len(question.choices) != CHOICE_COUNT:

        raise ValueError(
            f"{question_no}번 문항의 선택지가 "
            "5개가 아닙니다."
        )

    # 7-5. 선택지 번호 검증
    choice_values = [
        choice.value
        for choice in question.choices
    ]

    if set(choice_values) != VALID_CHOICE_VALUES:

        raise ValueError(
            f"{question_no}번 문항의 선택지 번호가 "
            "올바르지 않습니다."
        )

    # 7-6. 선택지 내용 검증
    choice_texts = [
        normalize_text(choice.text)
        for choice in question.choices
    ]

    if any(not text for text in choice_texts):

        raise ValueError(
            f"{question_no}번 문항에 "
            "내용이 없는 선택지가 존재합니다."
        )

    # 7-7. 선택지 중복 검증
    if len(choice_texts) != len(set(choice_texts)):

        raise ValueError(
            f"{question_no}번 문항에 "
            "중복 선택지가 존재합니다."
        )

    # 7-8. 정답 번호 검증
    if question.correctAnswer not in VALID_CHOICE_VALUES:

        raise ValueError(
            f"{question_no}번 문항의 정답 번호가 "
            "올바르지 않습니다."
        )

    # 7-9. 선택지 번호순 정렬
    question.choices.sort(
        key=lambda choice: int(choice.value)
    )

    # 7-10. 레벨테스트 힌트 미제공
    question.hint1 = None
    question.hint2 = None
    question.hint3 = None


# ========================================
# 8. 전체 생성 문항 검증
# ========================================

def validate_generated_questions(
    questions: List[LevelTestGeneratedQuestion]
) -> List[LevelTestGeneratedQuestion]:

    # 8-1. 전체 문항 수 검증
    if len(questions) != QUESTION_COUNT:

        raise ValueError(
            "전체 문항 수가 15개가 아닙니다."
        )

    # 8-2. 개별 문항 검증
    for index, question in enumerate(
        questions,
        start=1
    ):

        validate_single_question(
            question,
            index
        )

    # 8-3. 난이도별 문항 수 검증
    actual_counts = Counter(
        question.difficulty
        for question in questions
    )

    if dict(actual_counts) != DIFFICULTY_COUNTS:

        raise ValueError(
            "난이도별 문항 수가 일치하지 않습니다. "
            f"실제 구성: {dict(actual_counts)}"
        )

    # 8-4. 중복 문항 검증
    question_texts = [
        (
            normalize_text(question.passage or ""),
            normalize_text(question.questionText)
        )
        for question in questions
    ]

    if len(question_texts) != len(set(question_texts)):

        raise ValueError(
            "중복된 문제가 존재합니다."
        )

    # 8-5. 난이도순 정렬
    questions.sort(
        key=lambda question: question.difficulty
    )

    return questions

# ========================================
# 난이도별 생성 문항 검증
# ========================================

def validate_difficulty_batch(
    questions: List[LevelTestGeneratedQuestion],
    difficulty: int,
    expected_count: int,
    previous_questions: List[LevelTestGeneratedQuestion]
):

    if len(questions) != expected_count:

        raise ValueError(
            f"난이도 {difficulty}의 문항 수가 "
            "일치하지 않습니다."
        )

    seen = {
        (
            normalize_text(q.passage or ""),
            normalize_text(q.questionText)
        )
        for q in previous_questions
    }

    for index, question in enumerate(
        questions,
        start=1
    ):

        validate_single_question(
            question,
            index
        )

        if question.difficulty != difficulty:

            raise ValueError(
                f"{index}번 문항의 난이도가 "
                "요청 난이도와 일치하지 않습니다."
            )

        question_key = (
            normalize_text(question.passage or ""),
            normalize_text(question.questionText)
        )

        if question_key in seen:

            raise ValueError(
                "중복된 문제 문항이 존재합니다."
            )

        seen.add(question_key)

    return questions


# ========================================
# 9. Claude API 난이도별 문제 생성 요청
# ========================================

def generate_question_batch(
    request: LevelTestGenerateRequest,
    difficulty: int,
    question_count: int,
    previous_questions: List[LevelTestGeneratedQuestion],
    retry_reason=None
):

    previous_question_data = [
        {
            "passage": question.passage,
            "questionText": question.questionText,
            "unitName": question.unitName
        }
        for question in previous_questions
    ]

    # 9-1. 난이도별 프롬프트 생성
    user_prompt = build_level_test_prompt(
        request=request,
        difficulty=difficulty,
        question_count=question_count,
        previous_questions=previous_question_data
    )

    # 9-2. 이전 실패 원인 전달
    if retry_reason:

        user_prompt += f"""

[이전 생성 실패 원인]

{retry_reason}

위 오류를 수정하여
난이도 {difficulty}에 해당하는
{question_count}문항을 다시 생성하세요.
"""

    # 9-3. Claude API 호출
    response = client.messages.create(
    model=LEVEL_TEST_MODEL,

    max_tokens=SUBJECT_OUTPUT_TOKEN_LIMITS.get(
        request.subjectCode,
        MAX_OUTPUT_TOKENS
    ),

    system=LEVEL_TEST_SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": user_prompt
            }
        ]
    )

    # 9-4. 토큰 사용량 기록
    logger.info(
        "레벨테스트 AI 응답 수신: "
        "grade=%s, subject=%s, difficulty=%s, "
        "input_tokens=%s, output_tokens=%s, "
        "stop_reason=%s",
        request.gradeLevel,
        request.subjectCode,
        difficulty,
        response.usage.input_tokens,
        response.usage.output_tokens,
        response.stop_reason
    )

    # 9-5. 최대 출력 토큰 초과 확인
    if response.stop_reason == "max_tokens":

        raise LevelTestTokenLimitError(
            "AI 문제 생성 응답이 최대 출력 토큰을 초과했습니다. "
            f"difficulty={difficulty}, "
            f"question_count={question_count}"
        )

    # 기타 비정상 종료 확인
    if response.stop_reason != "end_turn":

        raise ValueError(
            "AI 문제 생성 응답이 정상적으로 "
            "종료되지 않았습니다. "
            f"stop_reason={response.stop_reason}"
        )

    # 9-6. 텍스트 응답 추출
    response_text = "".join(
        block.text
        for block in response.content
        if block.type == "text"
    )

    # 9-7. JSON 파싱
    questions = parse_level_test_response(
        response_text=response_text,
        expected_count=question_count
    )

    # 9-8. 난이도별 생성 결과 검증
    questions = validate_difficulty_batch(
        questions=questions,
        difficulty=difficulty,
        expected_count=question_count,
        previous_questions=previous_questions
    )

    return (
        questions,
        response.usage.input_tokens,
        response.usage.output_tokens
    )

# ========================================
# 9-9. 문제 분할 생성 및 재시도
# ========================================
def generate_batch_with_retry(
    request: LevelTestGenerateRequest,
    difficulty: int,
    question_count: int,
    previous_questions: List[LevelTestGeneratedQuestion]
):

    last_error = None

    for attempt in range(
        1,
        MAX_GENERATION_ATTEMPTS + 1
    ):

        logger.info(
            "레벨테스트 분할 생성 시작: "
            "subject=%s, difficulty=%s, "
            "question_count=%s, attempt=%s",
            request.subjectCode,
            difficulty,
            question_count,
            attempt
        )

        try:

            return generate_question_batch(
                request=request,
                difficulty=difficulty,
                question_count=question_count,
                previous_questions=previous_questions,
                retry_reason=last_error
            )

        # 최대 출력 토큰 초과
        except LevelTestTokenLimitError as exc:

            last_error = str(exc)

            logger.warning(
                "레벨테스트 출력 토큰 초과: "
                "subject=%s, difficulty=%s, count=%s",
                request.subjectCode,
                difficulty,
                question_count
            )

            # 문항 1개인 경우 추가 분할 불가
            if question_count <= 1:
                continue

            # 문항 수를 절반으로 분할
            first_count = question_count // 2
            second_count = question_count - first_count

            # 첫 번째 문항 그룹 생성
            first_questions, first_input, first_output = (
                generate_batch_with_retry(
                    request=request,
                    difficulty=difficulty,
                    question_count=first_count,
                    previous_questions=previous_questions
                )
            )

            # 첫 번째 그룹을 중복 검사 대상에 포함
            second_questions, second_input, second_output = (
                generate_batch_with_retry(
                    request=request,
                    difficulty=difficulty,
                    question_count=second_count,
                    previous_questions=(
                        previous_questions + first_questions
                    )
                )
            )

            return (
                first_questions + second_questions,
                first_input + second_input,
                first_output + second_output
            )

        # 일반적인 응답 검증 실패
        except ValueError as exc:

            last_error = str(exc)

            logger.warning(
                "레벨테스트 생성 검증 실패: "
                "subject=%s, difficulty=%s, "
                "attempt=%s, reason=%s",
                request.subjectCode,
                difficulty,
                attempt,
                last_error
            )

    raise LevelTestGenerationError(
        f"난이도 {difficulty}의 "
        f"{question_count}문항 생성에 실패했습니다. "
        f"원인: {last_error}"
    )


# ========================================
# 10. 레벨테스트 전체 문제 생성
# ========================================

def generate_level_test_questions(
    request: LevelTestGenerateRequest
) -> LevelTestGenerateResponse:

    # 10-1. 요청 데이터 검증
    validate_level_test_request(request)

    if not LEVEL_TEST_MODEL:

        raise LevelTestGenerationError(
            "CLAUDE_MODEL 환경설정이 필요합니다."
        )

    all_questions = []

    total_input_tokens = 0
    total_output_tokens = 0

    # ========================================
    # 10-2. 난이도별 분할 문제 생성
    # ========================================

    # 과목별 최대 생성 문항 수
    batch_limit = SUBJECT_BATCH_LIMITS.get(
        request.subjectCode,
        3
    )

    for difficulty, question_count in DIFFICULTY_COUNTS.items():

        remaining_count = question_count

        while remaining_count > 0:

            # 이번 요청에서 생성할 문항 수
            current_count = min(
                batch_limit,
                remaining_count
            )

            # 분할 생성 및 검증
            batch_questions, input_tokens, output_tokens = (
                generate_batch_with_retry(
                    request=request,
                    difficulty=difficulty,
                    question_count=current_count,
                    previous_questions=all_questions
                )
            )

            # 생성 문항 누적
            all_questions.extend(batch_questions)

            # 성공한 AI 호출의 토큰 사용량 누적
            total_input_tokens += input_tokens
            total_output_tokens += output_tokens

            # 남은 생성 문항 수 갱신
            remaining_count -= len(batch_questions)

            logger.info(
                "레벨테스트 분할 생성 완료: "
                "subject=%s, difficulty=%s, "
                "generated=%s, remaining=%s, total=%s",
                request.subjectCode,
                difficulty,
                len(batch_questions),
                remaining_count,
                len(all_questions)
            )

    # 10-3. 전체 15문항 최종 검증
    try:

        all_questions = validate_generated_questions(
            all_questions
        )

    except ValueError as exc:

        raise LevelTestGenerationError(
            "전체 문항 검증에 실패했습니다."
        ) from exc

    # 10-4. 최종 생성 결과 및 사용량 기록
    logger.info(
        "레벨테스트 전체 문제 생성 완료: "
        "subject=%s, total_count=%s, "
        "successful_input_tokens=%s, "
        "successful_output_tokens=%s",
        request.subjectCode,
        len(all_questions),
        total_input_tokens,
        total_output_tokens
    )

    # 10-5. 기존 응답 구조 유지
    return LevelTestGenerateResponse(
        success=True,
        subjectCode=request.subjectCode,
        gradeLevel=request.gradeLevel,
        questionCount=len(all_questions),
        questions=all_questions,
        message="레벨테스트 문제 생성이 완료되었습니다."
    )
