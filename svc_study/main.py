"""나비 AI 서버. 호출마다 routers/ 아래 파일 하나이고, 여기서 모아 붙인다.
실행: uvicorn main:app --reload"""
from fastapi import FastAPI

from common.ai import ai_usage_headers
from routers import ask, fill, toc_photo, interpret, ratio, need_time, plan, label, suggest, study_note, concept, problems, jokbo, study_ask, diagnose, issues, week_check

app = FastAPI()
app.middleware("http")(ai_usage_headers)

app.include_router(ask.router)
app.include_router(fill.router)
app.include_router(toc_photo.router)
app.include_router(interpret.router)
app.include_router(ratio.router)
app.include_router(need_time.router)
app.include_router(plan.router)
app.include_router(label.router)
app.include_router(suggest.router)
app.include_router(study_note.router)
app.include_router(concept.router)
app.include_router(problems.router)
app.include_router(jokbo.router)
app.include_router(study_ask.router)
app.include_router(diagnose.router)
app.include_router(issues.router)
app.include_router(week_check.router)
