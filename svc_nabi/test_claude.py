import os
import time
from dotenv import load_dotenv
from anthropic import Anthropic

# 1. 환경변수 불러오기
load_dotenv()

api_key = os.getenv("ANTHROPIC_API_KEY")
model = os.getenv("CLAUDE_MODEL")

# 2. 환경변수 확인
if not api_key:
    raise ValueError("Claude API Key가 설정되지 않았습니다.")

if not model:
    raise ValueError("Claude 모델이 설정되지 않았습니다.")

# 3. Claude API 클라이언트 생성
client = Anthropic(api_key=api_key)

# 4. 요청 시작 시간
start_time = time.perf_counter()

# 5. Claude API 요청
response = client.messages.create(
    model=model,
    max_tokens=1024,
    system="당신은 중고등학생의 학습을 돕는 AI 선생님입니다.",
    messages=[
        {
            "role": "user",
            "content": "2x + 4 = 10의 해를 구하고 간단히 설명해 줘."
        }
    ]
)

# 6. 응답 종료 시간
end_time = time.perf_counter()

# 7. 텍스트 응답 추출
answer = "".join(
    block.text
    for block in response.content
    if block.type == "text"
)

# 8. 사용 토큰 확인
input_tokens = response.usage.input_tokens
output_tokens = response.usage.output_tokens

# 9. 결과 출력
print("========== Claude API 테스트 ==========")
print("사용 모델:", response.model)
print()
print("AI 응답:")
print(answer)
print()
print("========== API 사용량 ==========")
print("입력 토큰:", input_tokens)
print("출력 토큰:", output_tokens)
print("입출력 토큰 합계:", input_tokens + output_tokens)
print("응답 시간:", round(end_time - start_time, 2), "초")
print("종료 상태:", response.stop_reason)