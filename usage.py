from contextvars import ContextVar
from starlette.middleware.base import BaseHTTPMiddleware

from svc_consult.llm import USAGE as CONSULT_USAGE

USAGE: ContextVar[list[dict] | None] = ContextVar("USAGE", default=None)


class AIUsageHeaderMiddleware(BaseHTTPMiddleware):
    """상담 계열(svc_consult) 사용량 헤더.
    svc_consult/llm.py는 자기 USAGE 상자에 기록하므로 같은 상자를 두 이름으로 연다.
    학습 계열(svc_study)은 자기 미들웨어(svc_study.common.ai.ai_usage_headers)가 헤더를 붙인다 → main.py에서 등록"""
    async def dispatch(self, request, call_next):
        box: list[dict] = []
        token = USAGE.set(box)
        consult_token = CONSULT_USAGE.set(box)
        try:
            response = await call_next(request)
        finally:
            CONSULT_USAGE.reset(consult_token)
            USAGE.reset(token)

        if box:
            response.headers["X-AI-Model"] = box[-1]["model"]
            response.headers["X-AI-Input"] = str(sum(b["in"] for b in box))
            response.headers["X-AI-Output"] = str(sum(b["out"] for b in box))
            response.headers["X-AI-Cost"] = f'{sum(b["cost"] for b in box):.8f}'
            response.headers["X-AI-Ms"] = str(sum(b["ms"] for b in box))
            response.headers["X-AI-Calls"] = str(len(box))
        return response
