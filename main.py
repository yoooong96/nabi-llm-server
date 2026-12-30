import importlib
from fastapi import FastAPI
from usage import AIUsageHeaderMiddleware
from svc_study.common.ai import ai_usage_headers as study_usage_headers

# 1) 상담/학생부/족보 계열 라우터[cite: 1]
from svc_consult.grade import router as grade_router
from svc_consult.record import router as record_router
from svc_consult.consult import router as consult_router
from svc_consult.consult_summary import router as consult_summary_router
from svc_consult.jokbo_recog import router as consult_jokbo_recog_router
from svc_consult.jokbo_analyze import router as consult_jokbo_analyze_router
from svc_consult.consult_roadmap import router as consult_roadmap_router
from svc_consult.jokbo_pdf import router as consult_jokbo_pdf_router

# 2) 학습/문제/진단 계열 라우터[cite: 2]
STUDY_ROUTER_NAMES = [
    "ask", "fill", "toc_photo", "interpret", "ratio", "need_time",
    "plan", "label", "suggest", "study_note", "concept", "problems",
    "jokbo", "study_ask", "diagnose", "issues", "week_check",
]
study_routers = [
    importlib.import_module(f"svc_study.routers.{name}").router
    for name in STUDY_ROUTER_NAMES
]

# 3) 인식/채점/레벨테스트 계열 라우터[cite: 3]
from svc_nabi.routers.recognition import router as recognition_router
from svc_nabi.routers.grading import router as grading_router
from svc_nabi.routers.retry_grading_router import router as retry_grading_router
from svc_nabi.routers.text_recognition_router import router as text_recognition_router
from svc_nabi.routers.level_test_router import router as level_test_router

app = FastAPI(
    title="NABI AI Unified API",
    description="나비 AI 통합 서버",
    version="1.0.0",
)

# 미들웨어 등록 (1번/2번의 사용량 헤더 로직 일원화)
app.add_middleware(AIUsageHeaderMiddleware)
# 학습 계열(플래너)은 자기 상자에 기록하므로 자기 미들웨어로 헤더를 붙인다 (X-AI-Error, ai_usage.jsonl 포함)
app.middleware("http")(study_usage_headers)

# 라우터 등록 (기존 경로와 겹치지 않도록 도메인 prefix 부여)
for r in [
    grade_router,
    record_router,
    consult_router,
    consult_summary_router,
    consult_jokbo_recog_router,
    consult_jokbo_analyze_router,
    consult_roadmap_router,
    consult_jokbo_pdf_router,
]:
    app.include_router(r, prefix="/consult")

for r in study_routers:
    app.include_router(r, prefix="/study")

for r in [
    recognition_router,
    grading_router,
    retry_grading_router,
    text_recognition_router,
    level_test_router,
]:
    app.include_router(r, prefix="/nabi")


@app.get("/")
def root():
    return {"message": "NABI AI Unified Server", "status": "success"}


@app.get("/health")
def health():
    return {"status": "UP"}