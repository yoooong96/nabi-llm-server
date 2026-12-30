"""
족보 PDF - 올린 시험지 원본 그대로 + 맨 뒤 정답표
- Spring이 시험지 사진(쪽 순서대로) + 문항(번호 · 유형 · 실제 정답)을 보내면 PDF 바이트를 돌려줌
- 정답표에는 학생 답이 아니라 실제 정답만
"""
import base64
import io
import os
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel

from .jokbo_recog import JokboPage

router = APIRouter()

# ========================================
# 1. 페이지 · 글꼴 설정
# ========================================
DPI = 200
PAGE_W, PAGE_H = 1654, 2339          # A4 (200dpi)
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 120, 120, 140
CONTENT_W = PAGE_W - MARGIN_X * 2
CONTENT_BOTTOM = PAGE_H - MARGIN_BOTTOM

INK = (40, 40, 40)
MUTED = (130, 130, 130)
LINE = (215, 215, 215)

# 한글 글꼴 - 윈도우(맑은 고딕) → 리눅스(나눔 · Noto) 순서로 찾음
FONT_PATHS = [
    "C:/Windows/Fonts/malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]
BOLD_PATHS = [
    "C:/Windows/Fonts/malgunbd.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]


def font(size, bold=False):
    for path in (BOLD_PATHS if bold else FONT_PATHS):
        if os.path.exists(path):
            # .ttc는 여러 글꼴 묶음 - 1번이 한국어(KR)
            return ImageFont.truetype(path, size, index=1 if path.endswith(".ttc") else 0)
    print("[족보 PDF] 한글 글꼴을 못 찾음 - 글자가 깨질 수 있어요")
    return ImageFont.load_default()


# ========================================
# 2. 요청 모양
# ========================================
class PdfItem(BaseModel):
    no: str
    type: str                          # CHOICE / ESSAY
    answer: Optional[str] = None       # 실제 정답 (학생 답 아님)


class AnswerImageReq(BaseModel):
    title: str
    items: List[PdfItem]


class JokboPdfReq(BaseModel):
    title: str                         # 예: 테스트 고등학교 · 2026년 1학년 1학기 중간고사 · 수학
    pages: List[JokboPage]
    items: List[PdfItem]


# ========================================
# 3. 시험지 쪽
# ========================================
def open_page(p: JokboPage):
    """폰 사진은 회전 정보(EXIF)만 붙어 있는 경우가 많아서 바로 세움"""
    try:
        img = Image.open(io.BytesIO(base64.b64decode(p.data)))
        return ImageOps.exif_transpose(img).convert("RGB")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"{p.page}쪽 사진을 읽지 못했어요") from e


def page_of(img):
    """쪽 사진 한 장을 A4 한 장에 꽉 차게 (비율 유지, 가운데)"""
    paper = Image.new("RGB", (PAGE_W, PAGE_H), "white")
    box_w, box_h = PAGE_W - 80, PAGE_H - MARGIN_BOTTOM - 40
    scale = min(box_w / img.width, box_h / img.height)
    img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
    paper.paste(img, ((PAGE_W - img.width) // 2, 40))
    return paper


# ========================================
# 4. 정답표
# ========================================
CIRCLED = {str(i): chr(0x2460 + i - 1) for i in range(1, 10)}


def sort_key(indexed):
    """숫자 번호는 숫자 순서, "서술형 1" 같은 글자 번호는 그 뒤에 올린 순서대로
    (직접 추가한 문항이 맨 끝에 붙어 있어도 번호 자리로 들어가게)"""
    i, it = indexed
    no = str(it.no).strip()
    return (0, int(no), i) if no.isdigit() else (1, 0, i)


def answer_text(it: PdfItem):
    a = (it.answer or "").strip()
    if not a:
        return "-"
    if it.type == "CHOICE":
        # "3" → ③, "2,4" → ②, ④
        return ", ".join(CIRCLED.get(x.strip(), x.strip()) for x in a.split(","))
    return a


def answer_pages(title, items):
    """정답표 - 왼쪽 · 오른쪽 두 줄로 [번호 | 정답], 넘치면 다음 장
    돌려주는 값: (장 목록, 마지막 장에서 표가 끝난 y) - 화면용 이미지는 그 아래 빈 곳을 잘라냄"""
    pages = []
    row_h, gap = 66, 40
    col_w = (CONTENT_W - gap) // 2
    no_w = 190
    f_title, f_sub = font(44, bold=True), font(26)
    f_no, f_ans = font(30, bold=True), font(30)

    def new_page():
        paper = Image.new("RGB", (PAGE_W, PAGE_H), "white")
        d = ImageDraw.Draw(paper)
        d.text((MARGIN_X, MARGIN_TOP), "정답", font=f_title, fill=INK)
        d.text((MARGIN_X + 130, MARGIN_TOP + 14), title, font=f_sub, fill=MUTED)
        y = MARGIN_TOP + 78
        d.line((MARGIN_X, y, PAGE_W - MARGIN_X, y), fill=INK, width=3)
        pages.append(paper)
        return d, y + 30

    half = (len(items) + 1) // 2
    rows = list(zip(items[:half], items[half:] + [None] * (2 * half - len(items))))
    d, y = new_page()
    for left, right in rows:
        if y + row_h > CONTENT_BOTTOM:
            d, y = new_page()
        for col, it in enumerate((left, right)):
            if it is None:
                continue
            x = MARGIN_X + col * (col_w + gap)
            no = str(it.no)
            d.rectangle((x, y, x + no_w, y + row_h), fill=(245, 245, 245), outline=LINE, width=2)
            d.rectangle((x + no_w, y, x + col_w, y + row_h), outline=LINE, width=2)
            d.text((x + 22, y + 14), f"{no}번" if no.isdigit() else no, font=f_no, fill=INK)
            text = answer_text(it)
            # 긴 서술형 답은 칸 안에서 자름
            while text and d.textlength(text, font=f_ans) > col_w - no_w - 40:
                text = text[:-2] + "…" if len(text) > 2 else text[:-1]
            d.text((x + no_w + 22, y + 14), text, font=f_ans, fill=INK)
        y += row_h
    return pages, y


def number_pages(pages):
    """쪽 번호 - 가운데 아래"""
    f = font(26)
    for n, paper in enumerate(pages, 1):
        d = ImageDraw.Draw(paper)
        text = f"{n} / {len(pages)}"
        d.text(((PAGE_W - d.textlength(text, font=f)) / 2, PAGE_H - MARGIN_BOTTOM + 50), text, font=f, fill=MUTED)


# ========================================
# 5. PDF API
# ========================================
@router.post("/jokbo/pdf")
def make_pdf(req: JokboPdfReq):
    if not req.pages:
        raise HTTPException(status_code=400, detail="시험지 사진이 없어요")

    # 시험지 - 쪽 순서대로 한 장씩
    pages = [page_of(open_page(p)) for p in sorted(req.pages, key=lambda p: p.page)]

    # 정답이 하나라도 있으면 맨 뒤에 정답표
    items = [it for _, it in sorted(enumerate(req.items), key=sort_key)]
    if any((it.answer or "").strip() for it in items):
        pages += answer_pages(req.title, items)[0]

    number_pages(pages)
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:], resolution=DPI)
    print(f"[족보 PDF] 시험지 {len(req.pages)}쪽 + 정답표 {len(pages) - len(req.pages)}쪽")
    return Response(content=buf.getvalue(), media_type="application/pdf")


# ========================================
# 6. 답지 이미지 API - 보기 모달에서 시험지처럼 이미지로 보여줌 (PDF 정답 페이지와 같은 모양)
# ========================================
@router.post("/jokbo/answer-image")
def answer_image(req: AnswerImageReq):
    items = [it for _, it in sorted(enumerate(req.items), key=sort_key)]
    if not any((it.answer or "").strip() for it in items):
        raise HTTPException(status_code=404, detail="답지가 없는 족보예요")

    pages, last_y = answer_pages(req.title, items)
    # 마지막 장은 표 아래 빈 곳을 잘라냄 (정답이 몇 개 안 되면 종이 대부분이 비어서)
    pages[-1] = pages[-1].crop((0, 0, PAGE_W, min(PAGE_H, last_y + MARGIN_X)))
    # 여러 장이면 위아래로 이어 붙여 한 장으로
    sheet = Image.new("RGB", (PAGE_W, sum(p.height for p in pages)), "white")
    y = 0
    for p in pages:
        sheet.paste(p, (0, y))
        y += p.height

    buf = io.BytesIO()
    sheet.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")