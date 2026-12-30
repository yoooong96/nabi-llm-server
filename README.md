# 🦋 NABI AI Unified API Server

AI 기반 자기주도 학습 및 입시 관리 플랫폼 NABI의
생성형 AI 통합 API 서버입니다.

Python과 FastAPI를 기반으로 Anthropic Claude API를 연동하여
문제 인식, AI 채점, 레벨테스트, 학습 관리 및 입시 컨설팅
기능을 제공합니다.

## 🏆 Awards

- 프로젝트 우수상 (2026.12.30)
- 한국소프트웨어기술진흥협회(KOSTA)
- 생성형 AI 활용 Full-Stack 개발자 양성 과정
- 4인 팀 프로젝트

## 🛠️ Tech Stack

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Claude](https://img.shields.io/badge/Anthropic%20Claude-D97757?style=flat-square)
![Pydantic](https://img.shields.io/badge/Pydantic-E92063?style=flat-square&logo=pydantic&logoColor=white)
![Uvicorn](https://img.shields.io/badge/Uvicorn-499848?style=flat-square)
![Git](https://img.shields.io/badge/Git-F05032?style=flat-square&logo=git&logoColor=white)

## 🏗️ System Architecture

```mermaid
flowchart TD
    A[React Frontend] --> B[Spring Boot Backend]
    B --> C[MariaDB]
    B --> D[FastAPI Unified Server]
    D --> E[svc_nabi]
    D --> F[svc_study]
    D --> G[svc_consult]
    E --> H[Anthropic Claude API]
    F --> H
    G --> H
```

## 📌 Service Modules

| Module | Prefix | 주요 기능 | 담당 |
| :--- | :--- | :--- | :--- |
| svc_nabi | /nabi | 문제 인식, AI 채점, 재채점, 레벨테스트 | 임용택 |
| svc_study | /study | 학습 플랜, 학습 진단, 개념 학습 | 팀원 |
| svc_consult | /consult | 입시 상담, 학생부 분석, 족보 분석 | 팀원 |

3개 서비스 모듈과 30개 라우터 모듈을
하나의 FastAPI 서버로 통합했습니다.

## 👨‍💻 My Contribution

**담당 개발자: 임용택 (YongTaek Lim)**

**담당 영역: svc_nabi**

### 1. AI 문제 인식

- 이미지 및 PDF 기반 문제 인식
- 직접 입력한 문제의 텍스트 인식
- 국어, 영어, 수학 과목별 인식 프롬프트 구성
- 문제, 선택지, 학생 답안 및 풀이 과정 구조화
- 문제 인식 재시도 기능

### 2. AI 채점 및 재채점

- 학생 답안 기반 AI 채점
- 정오답 판별 및 정답·해설 생성
- 학생 풀이 과정 분석 및 피드백
- 오답 원인 분석
- 틀린 문제 재풀이 채점

### 3. 레벨테스트

- 레벨테스트 관련 AI API 개발
- 학습 결과 기반 AI 분석
- 학습자의 취약 영역 분석
- 맞춤형 학습 방향 제공

### 4. API 서버 설계

- FastAPI 기반 REST API 구현
- Pydantic 기반 요청 및 응답 스키마 설계
- Routers, Services, Schemas, Prompts 계층 분리
- Anthropic Claude API 연동
- Spring Boot 백엔드와 AI API 연동
- AI 응답 데이터 구조화 및 기능별 테스트

## 📂 Project Structure

```text
nabi-llm-server/
├── main.py
├── usage.py
├── requirements.txt
├── .env.example
├── .gitignore
│
├── svc_nabi/             # 본인 담당
│   ├── routers/          # API 엔드포인트
│   ├── schemas/          # 요청 및 응답 스키마
│   ├── prompts/          # 기능별 AI 프롬프트
│   └── services/         # AI 기능 처리 로직
│
├── svc_study/            # 팀원 담당
│   ├── routers/
│   ├── common/
│   └── main.py
│
└── svc_consult/          # 팀원 담당
    ├── llm.py
    └── main.py
```

## 🔗 API Router Modules

본인이 담당한 svc_nabi의 주요 라우터 구성입니다.

| Router | Description |
| :--- | :--- |
| recognition.py | 이미지 및 PDF 문제 인식 |
| text_recognition_router.py | 직접 입력 문제 인식 |
| grading.py | AI 문제 채점 |
| retry_grading_router.py | 재풀이 문제 채점 |
| level_test_router.py | 레벨테스트 관련 AI 처리 |

## ⚙️ Getting Started

### 1. Python Environment

확인된 개발 환경: Python 3.14.6

### 2. Create Virtual Environment

```bash
python -m venv .venv
```

macOS / Linux

```bash
source .venv/bin/activate
```

Windows

```bash
.venv\Scripts\activate
```

### 3. Install Dependencies

```bash
python -m pip install -r requirements.txt
```

### 4. Environment Variables

.env.example 파일을 참고하여 .env 파일을 생성합니다.

```env
ANTHROPIC_API_KEY=your_anthropic_api_key
CLAUDE_MODEL=your_claude_model
```

유효한 Anthropic API 키와 사용 가능한 모델명을
설정해야 AI 기능을 이용할 수 있습니다.

### 5. Run Server

```bash
python -m uvicorn main:app --reload
```

### 6. API Documentation

- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc
- Health Check: http://localhost:8000/health

## 🧪 Validation

- Python 소스 문법 검사 통과
- 설치된 라이브러리 의존성 충돌 검사 통과

공개용 복사본의 실제 AI 호출 및 서버 실행은
별도 환경변수 설정 후 검증이 필요합니다.

## 🔒 Security

- API 키는 환경변수를 통해 관리
- 실제 .env 파일은 Git 업로드 대상에서 제외
- AI 사용량 로그 및 Python 캐시 제외
- 비공개 테스트 데이터 제외

## 🤝 Team Collaboration

본 프로젝트는 4인 팀으로 개발한 NABI 프로젝트의
통합 AI API 서버입니다.

svc_nabi는 임용택이 담당했으며,
svc_study 및 svc_consult는 팀원이 담당한 영역입니다.

