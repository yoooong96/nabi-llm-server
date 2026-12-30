"""AI 호출 공통: Anthropic 클라이언트, 비용 계산, 사용량 로그(ai_usage.jsonl), 응답 헤더(X-AI-*)"""
import contextvars
import json
import os
import threading
import time
import urllib.parse
from anthropic import Anthropic
from datetime import datetime
from dotenv import load_dotenv
from fastapi import Request

load_dotenv()

client = Anthropic()


# ── AI 호출 로그 ─────────────────────────────────────────────
# 모든 Claude 호출은 ai_call(이름, ...)을 거친다. 모델·걸린 시간·토큰·비용을 콘솔에 찍는다.
# 100만 토큰당 달러 (입력, 출력, 캐시 읽기). 캐시 쓰기는 입력 가격의 1.25배로 셈
AI_PRICE = {
    "claude-opus-5-5":   (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5":  (0.10, 0.50, 0.01),
}
AI_PRICE_HAIKU_LONG = (0.50, 2.50, 0.05)   # haiku는 입력이 10만 토큰을 넘으면 이 가격
USD_KRW = 1400
_ai_total = {"calls": 0, "usd": 0.0}
_ai_lock = threading.Lock()
AI_USAGE_LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ai_usage.jsonl")

# 요청 하나 동안의 AI 사용량 합계. 미들웨어가 요청마다 새 dict를 넣고, ai_call이 더한다.
# 스프링이 이 값을 응답 헤더(X-AI-*)로 받아 ai_call_log에 한 줄로 저장한다
_req_usage = contextvars.ContextVar("req_usage", default=None)


def _add_usage(model: str, tokens_in: int, tokens_out: int, usd, error: str = None):
    acc = _req_usage.get()
    if acc is None:                        # 요청 밖(직접 실행 등)에서 부른 경우
        return
    with _ai_lock:
        if error:
            acc["error"] = error
            return
        acc["calls"] += 1
        acc["input"] += tokens_in
        acc["output"] += tokens_out
        acc["usd"] += usd or 0
        acc["models"].add(model)


def _main_model(models):
    """여러 모델을 썼으면 가장 비싼 모델 이름을 적는다 (출력 가격 기준)"""
    return max(models, key=lambda m: (AI_PRICE.get(m) or (0, 0, 0))[1])


async def ai_usage_headers(request: Request, call_next):
    acc = {"calls": 0, "input": 0, "output": 0, "usd": 0.0, "models": set(), "error": None}
    token = _req_usage.set(acc)
    try:
        response = await call_next(request)
    finally:
        _req_usage.reset(token)
    if acc["calls"]:
        response.headers["X-AI-Model"] = _main_model(acc["models"])
        response.headers["X-AI-Input"] = str(acc["input"])          # 캐시 읽기·쓰기 포함
        response.headers["X-AI-Output"] = str(acc["output"])
        response.headers["X-AI-Cost"] = f"{acc['usd']:.8f}"           # 달러
        response.headers["X-AI-Calls"] = str(acc["calls"])
    if acc["error"]:                                                  # 중간에 실패한 호출 (다시 시도해서 성공했을 수도 있음)
        response.headers["X-AI-Error"] = urllib.parse.quote(acc["error"][:300])   # 헤더는 한글 불가 → 스프링이 URL 디코딩
    return response


def _ai_cost(model: str, inp: int, out: int, cache_read: int, cache_write: int):
    p = AI_PRICE.get(model)
    if p is None:
        return None
    if model == "claude-haiku-5-5" and inp + cache_read + cache_write > 100_000:
        p = AI_PRICE_HAIKU_LONG
    return (inp * p[0] + cache_write * p[0] * 1.25 + cache_read * p[2] + out * p[1]) / 1_000_000


def ai_call(label: str, **kwargs):
    """client.messages.create를 부르고 결과를 콘솔에 찍는다. 응답은 그대로 돌려준다"""
    model = kwargs.get("model", "?")
    effort = (kwargs.get("output_config") or {}).get("effort", "-")
    now = datetime.now().strftime("%H:%M:%S")
    start = time.perf_counter()
    try:
        response = client.messages.create(**kwargs)
    except Exception as e:
        sec = time.perf_counter() - start
        print(f"[AI] {now} {label} | {model} effort={effort} | 실패 {sec:.1f}초 | {type(e).__name__}: {e}", flush=True)
        _add_usage(model, 0, 0, 0, error=f"{label}: {type(e).__name__}: {e}")
        raise
    sec = time.perf_counter() - start

    u = response.usage
    inp = u.input_tokens or 0
    out = u.output_tokens or 0
    cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
    cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
    usd = _ai_cost(model, inp, out, cache_read, cache_write)
    with _ai_lock:
        _ai_total["calls"] += 1
        _ai_total["usd"] += usd or 0
        calls, total = _ai_total["calls"], _ai_total["usd"]
    _add_usage(model, inp + cache_read + cache_write, out, usd)

    try:                                   # 통계용 기록: 한 줄에 호출 하나 (ai_usage.jsonl, .gitignore에 있음)
        with _ai_lock, open(AI_USAGE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "label": label, "model": model,
                                "effort": effort, "sec": round(sec, 2), "input": inp, "output": out,
                                "cacheRead": cache_read, "cacheWrite": cache_write, "usd": usd}, ensure_ascii=False) + "\n")
    except OSError as e:
        print("ai_usage 기록 실패:", e)
    cost = "가격표에 없는 모델" if usd is None else f"${usd:.4f} (약 {usd * USD_KRW:,.1f}원)"
    cache = f" · 캐시 읽기 {cache_read:,} / 쓰기 {cache_write:,}" if cache_read or cache_write else ""
    print(
        f"[AI] {now} {label} | {model} effort={effort} | {sec:.1f}초 | stop={response.stop_reason}\n"
        f"     토큰 입력 {inp:,} / 출력 {out:,}{cache} | 비용 {cost}"
        f" | 서버 시작 후 {calls}번 ${total:.4f} (약 {total * USD_KRW:,.0f}원)",
        flush=True,
    )
    return response
