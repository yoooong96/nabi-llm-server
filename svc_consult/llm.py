from anthropic import Anthropic, APIConnectionError, RateLimitError, InternalServerError
from dotenv import load_dotenv
from tenacity import retry, stop_after_attempt, wait_fixed, retry_if_exception_type
import contextvars
import json
import time

load_dotenv()
client = Anthropic() # .env의 ANTHROPIC_API_KEY 자동으로 읽음

# 모델 이름 모아두기 (바꿀 때 여기서만 고치면 됨)
HAIKU = "claude-haiku-5-5"    # 빠르고 쌈 - 간단한 일
SONNET = "claude-sonnet-5-5"  # 기본 - 사진 읽기, 분석
OPUS = "claude-opus-5-5"      # 제일 정확 - 꼭 필요할 때만

# 100만 토큰당 단가 (USD) - (입력, 출력) 공식 단가
PRICE = {
    HAIKU: (0.10, 0.50),
    SONNET: (2.0, 10.0),
    OPUS: (4.0, 20.0),
}

# 이번 요청(Spring → 파이썬 한 번)에서 부른 LLM 사용량을 모아 두는 상자
# main.py 미들웨어가 요청마다 빈 리스트를 넣어 주고, 끝나면 합계를 응답 헤더로 Spring에 돌려줌
# (한 요청 안에서 LLM을 여러 번 불러도 다 더해짐)
USAGE = contextvars.ContextVar("llm_usage", default=None)


# 사용량 한 번 기록 - 상자가 없으면(미들웨어 밖에서 부른 경우) 그냥 넘어감
def record_usage(model, in_tok, out_tok, cost, sec):
    box = USAGE.get()
    if box is not None:
        box.append({"model": model, "in": in_tok, "out": out_tok, "cost": cost, "ms": int(sec * 1000)})


# claude 호출 - API 에러면 3초 쉬고 1번 더 시도
@retry(
    stop=stop_after_attempt(2),
    wait=wait_fixed(3),
    # 잠깐 문제(연결·요청 과다·서버 오류)일 때만 재시도. 400 같은 요청 오류는 바로 실패
    retry=retry_if_exception_type((APIConnectionError, RateLimitError, InternalServerError)),
    reraise=True,  # 실패하면 원래 에러 그대로 보여주기
    before_sleep=lambda s: print("[API 에러] 3초 후 재시도합니다...")

)
def call_claude(content, model=SONNET, max_tokens=2000):
    start = time.time()  # 시작 시각
    # 응답이 길면 일반 호출이 막혀서 스트리밍으로 받고, 다 받은 뒤 한 번에 꺼냄
    with client.messages.stream(
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": content}],
    ) as stream:
        response = stream.get_final_message()
        
    # 이번 호출 토큰 수 · 비용 로그
    u = response.usage
    p_in, p_out = PRICE.get(model, (0, 0))
    cost = (u.input_tokens * p_in + u.output_tokens * p_out) / 1_000_000
    print(f"[LLM] {model} | 입력 {u.input_tokens} · 출력 {u.output_tokens} 토큰 | ${cost:.5f} (약 {cost*1450:.1f}원) | {time.time() - start:.1f}초")
    # Spring에 보낼 사용량 기록 (ai_call_log)
    record_usage(model, u.input_tokens, u.output_tokens, cost, time.time() - start)
    # text 블록만 이어 붙여서 글자로 돌려줌
    return "".join(b.text for b in response.content if b.type == "text")

# 응답 글자 → JSON(```json ``` 으로 감싸서 올 때 대비)
def to_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(text)    

# 웹 검색 켜고 호출 - 답변 글 블록을 전부 이어 붙여서 돌려줌
# 검색이 길어져서 중간에 멈추면(pause_turn) 이어서 다시 보냄 (최대 3번)
def call_claude_search(content, model, max_tokens, max_uses=5):
    start = time.time()
    messages = [{"role": "user", "content": content}]
    tools = [{
        "type": "web_search_20250305",
        "name": "web_search",
        "max_uses": max_uses,
        "user_location": {"type": "approximate", "country": "KR", "timezone": "Asia/Seoul"},
    }]
    texts, in_tok, out_tok, searches = [], 0, 0, 0

    for _ in range(3):
        with client.messages.stream(model=model, max_tokens=max_tokens,
                                    messages=messages, tools=tools) as stream:
            response = stream.get_final_message()

        # 글(text) 블록만 모으기 + 토큰·검색 횟수 합치기
        texts += [b.text for b in response.content if b.type == "text"]
        in_tok += response.usage.input_tokens
        out_tok += response.usage.output_tokens
        if response.usage.server_tool_use:
            searches += response.usage.server_tool_use.web_search_requests

        if response.stop_reason != "pause_turn":
            break
        # 멈춘 데까지를 assistant 말로 붙여서 이어 달라고 다시 보냄
        messages = messages + [{"role": "assistant", "content": response.content}]

    text = "".join(texts)

    # 100만 토큰당 가격 (입력, 출력) + 검색 1번 $0.01
    price = {"claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.10, 0.50)}.get(model, (2, 10))
    cost = in_tok / 1_000_000 * price[0] + out_tok / 1_000_000 * price[1] + searches * 0.01
    print(f"[LLM 검색] {model} | 입력 {in_tok} · 출력 {out_tok} 토큰 · 검색 {searches}번 "
          f"| ${cost:.5f} (약 {cost * 1450:.1f}원) | {time.time() - start:.1f}초 | stop={response.stop_reason}")
    # Spring에 보낼 사용량 기록 (ai_call_log) - 검색 비용까지 포함
    record_usage(model, in_tok, out_tok, cost, time.time() - start)
    return text