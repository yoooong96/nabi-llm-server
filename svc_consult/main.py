from fastapi import FastAPI;
from llm import USAGE

from grade import router as grade_router # grade.py의 router 가져오기
from record import router as record_router # record.py의 router 가져오기
from consult import router as consult_router
from consult_summary import router as consult_summary_router # 상담 끝내기 요약
from jokbo_recog import router as jokbo_router
from jokbo_analyze import router as jokbo_analyze_router
from consult_roadmap import router as consult_roadmap_router
from jokbo_pdf import router as jokbo_pdf_router

app = FastAPI()

# 요청마다 사용량 상자를 만들고, 끝나면 합계를 헤더로 붙여 보냄 → Spring이 ai_call_log에 저장
# LLM을 안 부른 요청(PDF 만들기 등)은 헤더 없이 그대로
@app.middleware("http")
async def ai_usage_header(request, call_next):
    box = []                 # 이 요청 전용 상자 (안에서 append하면 여기서 보임)
    token = USAGE.set(box)
    try:
        response = await call_next(request)
    finally:
        USAGE.reset(token)
    if box:
        response.headers["X-AI-Model"] = box[-1]["model"]                      # 마지막에 쓴 모델
        response.headers["X-AI-Input"] = str(sum(b["in"] for b in box))         # 입력 토큰 합
        response.headers["X-AI-Output"] = str(sum(b["out"] for b in box))       # 출력 토큰 합
        response.headers["X-AI-Cost"] = f'{sum(b["cost"] for b in box):.8f}'   # 비용 합 (USD)
        response.headers["X-AI-Ms"] = str(sum(b["ms"] for b in box))            # LLM에 걸린 시간 합
        response.headers["X-AI-Calls"] = str(len(box))                          # LLM 부른 횟수
    return response

app.include_router(grade_router) # 성적표 기능 붙이기
app.include_router(record_router) # 학생부 파일 기능
app.include_router(consult_router)
app.include_router(consult_summary_router) # 상담 요약
app.include_router(jokbo_router)
app.include_router(jokbo_analyze_router)
app.include_router(consult_roadmap_router)
app.include_router(jokbo_pdf_router)