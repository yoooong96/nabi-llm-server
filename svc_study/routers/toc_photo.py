import json
import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List
from ..common.ai import ai_call

router = APIRouter()


PHOTO_SYSTEM = """당신은 학생이 올린 사진에서 교재 목차나 인강 커리큘럼을 글자 그대로 옮겨 적는 도우미입니다.
읽은 것만 적고, 모르는 것은 null로 비워 둡니다. 계산하거나 짐작해서 채우지 않습니다."""

PHOTO_USER = """[입력]
- 사진 {{count}}장 (한 권의 목차를 나눠 찍은 것이고, 올린 순서가 책의 순서입니다)
- 교재: {{bookTitle}} (종류: {{bookType}})
- 과목: {{subject}} (KOREAN 국어, ENGLISH 영어, MATH 수학)

[규칙]
1. 사진이 목차(책의 목차, 인강 강의 목록, 프린트 회차 목록, 단어장 Day 목록)가 아니거나 알아볼 수 없으면 readable을 false로 하고 reason을 고릅니다. 이때 units는 빈 배열입니다. 사진이 여러 장일 때는 알아볼 수 있는 사진이 하나도 없을 때만 readable을 false로 합니다. 일부 사진만 알아볼 수 없으면 읽을 수 있는 사진만 적고, 어느 사진(몇 번째)인지 uncertainNotes에 적습니다. 학교 시험 범위 안내, 문제 풀이, 필기는 목차가 아닙니다.
2. unitKind는 목차가 쓰는 단위입니다. 단원, 과, 강, 회, 묶음(Day 1~10처럼 묶은 것) 중 하나이고, 맞는 것이 없으면 기타입니다.
3. units는 사진에 적힌 순서대로 적습니다. 사진이 여러 장이면 올린 순서대로 이어서 하나의 units로 적고, 사진이 겹쳐서 같은 줄이 두 번 보이면 한 번만 적습니다. name은 보이는 글자 그대로이고 번호도 포함합니다(예: "Ⅰ 지수함수와 로그함수", "Lesson 2 · Small Acts", "5강").
4. from은 그 단위가 시작하는 쪽, to는 끝나는 쪽입니다. 사진에 적힌 쪽수만 정수로 씁니다. 끝 쪽이 적혀 있지 않으면 to는 null입니다(다음 단위의 시작 쪽에서 계산하지 않습니다). 인강과 프린트처럼 쪽수가 없으면 from, to가 모두 null입니다.
5. 목차가 여러 층이면 하나씩 공부하는 번호 층(Ⅰ 같은 대단원, 1강, CHAPTER 1, Day 1, 1회, 첫날·2일째 등)을 level 1로 적습니다. 그 바로 아래에 번호가 붙은 층(예: Ⅰ 아래의 01 지수, CHAPTER 아래의 UNIT 01)이 있으면 그 줄들도 level 2로, 속한 level 1 줄 바로 뒤에 순서대로 적습니다. level 2보다 작은 하위 항목((1), 개념 등)은 적지 않습니다. 주차, 권, 파트처럼 level 1 층을 묶기만 하는 층과 번호 없는 묶음 제목(예: 문학, 독서, 운문)은 줄로 적지 않습니다. 그 층의 번호가 붙은 줄은 복습이나 시험처럼 보여도 공부하는 날·회이므로 빼지 않습니다(예: "7일째 주간 복습", "30일째 2026학년도 수능"). 번호 없이 사이에 끼어 있는 연습·테스트·복습 줄(DAILY TEST, 단원종합문제, 최종 마무리 복습 등)만 적지 않습니다. 본문 차례와 따로 번호를 다시 매긴 코너·부록 목록(예: 보충, 특강, 부록 모음처럼 쪽수가 앞뒤로 뛰는 목록)도 적지 않고, 뺐다는 것을 uncertainNotes에 적습니다. 층이 하나뿐인 목차는 모두 level 1입니다.
6. 글자가 흐리거나 잘려서 확신이 없는 줄도 번호가 보이면 빼지 않습니다(번호 순서가 어긋나지 않게). name에는 번호와 읽은 글자까지만 적고, uncertainNotes에 어느 줄인지 짧게 적습니다. 번호조차 안 보이는 줄만 적지 않습니다.
7. 인강 커리큘럼에 총 강 수가 적혀 있을 때만 lectureCount에 숫자를 적고, 아니면 null입니다. 강 번호를 순서대로 세어 붙이지 않습니다.
8. 사진 속 개인 정보(이름, 학번 등)는 적지 않습니다. uncertainNotes는 학생에게 그대로 보이는 말입니다. 학생이 사진과 비교해 확인할 것(흐린 글자, 잘린 부분, 뺀 부록 목록)만 짧게 쓰고, from·to·null·units·level 같은 칸 이름이나 "끝 쪽이 적혀 있지 않다", "표지라서 뺐다"처럼 학생이 할 일이 없는 말은 쓰지 않습니다.
9. 출력은 JSON 하나만, 코드블록과 설명 문장 없이 씁니다. 아래 [출력 형식]의 키와 값 규칙을 그대로 따릅니다.

[출력 형식]
{"readable":true 또는 false,"reason":"BLURRY, CUT_OFF, NOT_TOC, OTHER 중 하나 또는 null","unitKind":"단원, 과, 강, 회, 묶음, 기타 중 하나","lectureCount":정수 또는 null,"units":[{"name":"문자열","level":1 또는 2,"from":정수 또는 null,"to":정수 또는 null}],"uncertainNotes":["문자열"]}
- readable이 true이면 reason은 null이고, false이면 units는 빈 배열 []이다.
- 값이 없는 칸은 키를 빼지 말고 null이나 빈 배열로 쓴다. 정해진 키 외의 키는 쓰지 않는다."""

TOC_NOTE_JARGON = re.compile(r"null|\bfrom\b|\bto\b|units|level|unitKind|lectureCount|readable", re.I)


class PhotoItem(BaseModel):
    photoBase64: str      # 데이터 URL의 앞부분(data:image/...;base64,) 없이 순수 base64
    mediaType: str        # "image/jpeg" 또는 "image/png"


class TocPhotoReq(BaseModel):
    bookTitle: str
    bookType: str
    subject: str
    photos: List[PhotoItem]   # 한 권의 목차를 나눠 찍은 사진들. 올린 순서가 책의 순서


@router.post("/TocPhoto")
def tocPhoto(data: TocPhotoReq):
    if not data.photos:
        raise HTTPException(status_code=400, detail="사진이 없습니다")

    prompt = (
        PHOTO_USER
        .replace("{{count}}", str(len(data.photos)))
        .replace("{{subject}}", data.subject)
        .replace("{{bookType}}", data.bookType)
        .replace("{{bookTitle}}", data.bookTitle)  # 사용자가 쓴 글은 맨 마지막에 바꾼다
    )
    # 사진마다 이미지 블록 하나씩, 글은 맨 뒤에 한 번
    content = [
        {"type": "image", "source": {"type": "base64",
            "media_type": p.mediaType, "data": p.photoBase64}}
        for p in data.photos
    ]
    content.append({"type": "text", "text": prompt})

    try:
        response = ai_call("TocPhoto",
            model="claude-haiku-5-5",
            max_tokens=16000,            # 생각하는 토큰 포함 (4000이면 35강·50 Day 목차가 잘림)
            system=PHOTO_SYSTEM,
            messages=[{"role": "user", "content": content}],
        )
        raw = "".join(b.text for b in response.content if b.type == "text")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if response.stop_reason == "max_tokens":
        raise HTTPException(status_code=502, detail="목차가 너무 길어 중간에 잘렸습니다")

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="AI 응답이 JSON이 아닙니다")
    # 학생에게 보이는 메모에 칸 이름(null, from 등)이 섞이면 그 메모는 버린다
    if isinstance(parsed, dict) and isinstance(parsed.get("uncertainNotes"), list):
        parsed["uncertainNotes"] = [n for n in parsed["uncertainNotes"]
                                    if isinstance(n, str) and not TOC_NOTE_JARGON.search(n)]
    # level은 1(단원·강·회 같은 큰 단위) 또는 2(그 아래 단위)만 둔다. 첫 줄은 항상 1
    units = parsed.get("units") if isinstance(parsed, dict) else None
    if isinstance(units, list):
        for i, u in enumerate(units):
            if isinstance(u, dict):
                u["level"] = 2 if u.get("level") == 2 and i > 0 else 1
    return parsed
