from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from ..common.ai import ai_call

router = APIRouter()


class Ask(BaseModel):
    message: str


@router.post("/ask")
def ask(data: Ask):
    try:
        response = ai_call("ask",
            model="claude-haiku-5-5",
            max_tokens=1024,
            system="당신은 친절한 도우미입니다.\n\n[출력 형식]\n두 문장 이내로 답하세요.",
            messages=[{"role": "user", "content": data.message}],
        )
        text = "".join(b.text for b in response.content if b.type == "text")
        return {"ai_analysis": text}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
