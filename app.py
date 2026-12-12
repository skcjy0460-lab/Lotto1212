# -*- coding: utf-8 -*-
"""
블로그용 로또 번호 추천 (Streamlit)
- 모드 1: 날짜 + 날씨 기반 번호
- 모드 2: 생년월일 + 성별 + 지역 기반 번호
- Gemini 3.6 Flash -> (무료 한도 소진/오류 시) Gemini 3.5 Flash Lite 자동 전환 -> 로컬 백업
- 블로그 업로드용 디자인 카드 이미지(JPG) 저장
"""
import io
import json
import os
import random
import re
import time
from datetime import date, datetime, timedelta
from functools import lru_cache

import streamlit as st
from PIL import Image, ImageDraw, ImageFont

# ─────────────────────────────────────────────────────────────
# 설정
# ─────────────────────────────────────────────────────────────
st.set_page_config(page_title="럭키 로또 번호 추천", page_icon="🍀", layout="wide")

# 위에서부터 순서대로 시도합니다. 필요하면 뒤에 모델을 더 추가하세요.
MODEL_CHAIN = ["gemini-3.6-flash", "gemini-3.5-flash-lite"]
COOLDOWN_SEC = 600  # 한도 소진으로 판단된 모델은 10분간 건너뜀

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
WEATHERS = ["맑음", "구름 조금", "흐림", "비", "소나기", "눈", "안개", "바람 강함", "천둥번개", "무더위", "한파"]
WEATHER_ICON = {"맑음": "☀️", "구름 조금": "🌤️", "흐림": "☁️", "비": "🌧️", "소나기": "🌦️", "눈": "❄️",
                "안개": "🌫️", "바람 강함": "💨", "천둥번개": "⛈️", "무더위": "🥵", "한파": "🥶"}
REGIONS = ["서울특별시", "부산광역시", "대구광역시", "인천광역시", "광주광역시", "대전광역시", "울산광역시",
           "세종특별자치시", "경기도", "강원특별자치도", "충청북도", "충청남도", "전북특별자치도",
           "전라남도", "경상북도", "경상남도", "제주특별자치도"]
ZODIAC_ANIMALS = ["쥐", "소", "호랑이", "토끼", "용", "뱀", "말", "양", "원숭이", "닭", "개", "돼지"]

DISCLAIMER = ("※ 본 번호는 AI가 재미로 추천한 참고용이며 당첨을 보장하지 않습니다. "
              "복권은 만 19세 이상만 구매할 수 있으며, 과도한 구매는 삼가 주세요.")

W = 1080  # 이미지 가로(px)
S = 2     # 슈퍼샘플링 배율 (부드러운 원/글자를 위해 2배로 그린 뒤 축소)

THEMES = {
    "골드 럭키": dict(bg=((255, 243, 205), (255, 212, 118)), ink=(70, 44, 8), sub=(140, 98, 32),
                  accent=(201, 146, 26), card=(255, 255, 255, 200), box=(255, 238, 200), pill_fg=(255, 255, 255)),
    "미드나잇 네이비": dict(bg=((14, 28, 56), (40, 62, 116)), ink=(255, 255, 255), sub=(190, 205, 235),
                     accent=(255, 215, 120), card=(255, 255, 255, 26), box=(48, 70, 124), pill_fg=(20, 30, 60)),
    "벚꽃 핑크": dict(bg=((255, 238, 243), (255, 204, 222)), ink=(92, 36, 60), sub=(160, 90, 115),
                  accent=(226, 95, 140), card=(255, 255, 255, 205), box=(255, 232, 240), pill_fg=(255, 255, 255)),
    "민트 프레시": dict(bg=((226, 248, 243), (158, 225, 213)), ink=(11, 35, 52), sub=(60, 110, 120),
                   accent=(15, 154, 140), card=(255, 255, 255, 205), box=(218, 244, 237), pill_fg=(255, 255, 255)),
}

# ─────────────────────────────────────────────────────────────
# 날짜 / 띠 / 별자리 유틸
# ─────────────────────────────────────────────────────────────
def season_of(m: int) -> str:
    return "겨울" if m in (12, 1, 2) else "봄" if m in (3, 4, 5) else "여름" if m in (6, 7, 8) else "가을"


def zodiac_sign(m: int, d: int) -> str:
    starts = [(1, 20, "물병자리"), (2, 19, "물고기자리"), (3, 21, "양자리"), (4, 20, "황소자리"),
              (5, 21, "쌍둥이자리"), (6, 22, "게자리"), (7, 23, "사자자리"), (8, 23, "처녀자리"),
              (9, 23, "천칭자리"), (10, 24, "전갈자리"), (11, 23, "사수자리"), (12, 22, "염소자리")]
    sign = "염소자리"
    for sm, sd, name in starts:
        if (m, d) >= (sm, sd):
            sign = name
    return sign


def animal_of(year: int) -> str:
    return ZODIAC_ANIMALS[(year - 1900) % 12]


def korean_age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def next_draw(d: date):
    """선택한 날짜 이후 가장 가까운 토요일(추첨일)과 회차. 1회차 = 2002-12-07"""
    draw_day = d + timedelta(days=(5 - d.weekday()) % 7)
    round_no = (draw_day - date(2002, 12, 7)).days // 7 + 1
    return draw_day, round_no


def draw_info_text(d: date) -> str:
    dd, rn = next_draw(d)
    return f"제 {rn:,}회 추첨 · {dd.month}월 {dd.day}일({WEEKDAYS[dd.weekday()]}) 오후 8시 35분"


def adult_limit(today: date) -> date:
    try:
        return today.replace(year=today.year - 19)
    except ValueError:  # 2/29
        return today.replace(year=today.year - 19, day=28)


# ─────────────────────────────────────────────────────────────
# 번호 검증 / 로컬 백업
# ─────────────────────────────────────────────────────────────
def local_numbers(seed: str):
    return sorted(random.Random(seed).sample(range(1, 46), 6))


def clean_numbers(nums, seed: str):
    """AI가 준 번호를 검증. 부족/중복/범위 오류면 로컬 번호로 보정. (번호, 보정여부)"""
    good = []
    try:
        for n in nums or []:
            n = int(n)
            if 1 <= n <= 45 and n not in good:
                good.append(n)
    except (TypeError, ValueError):
        good = []
    repaired = False
    if len(good) != 6:
        repaired = True
        rnd = random.Random(seed)
        pool = [n for n in range(1, 46) if n not in good]
        rnd.shuffle(pool)
        good = (good + pool)[:6] if len(good) < 6 else good[:6]
    return sorted(good), repaired


def parse_json(text: str):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    return json.loads(m.group(0) if m else text)


def normalize(raw, n_games: int, ctx: dict, model: str):
    raw = raw if isinstance(raw, dict) else {}
    nonce = ctx["nonce"]
    games, used, repaired_any = [], set(), False
    rg = raw.get("games") if isinstance(raw.get("games"), list) else []
    for i in range(n_games):
        nums, kw = None, ""
        if i < len(rg) and isinstance(rg[i], dict):
            nums, kw = rg[i].get("numbers"), str(rg[i].get("keyword", "")).strip()
        nums, rep = clean_numbers(nums, f"{nonce}-{i}")
        tries = 0
        while tuple(nums) in used and tries < 10:  # 게임끼리 같은 조합 방지
            tries += 1
            nums, rep = clean_numbers(None, f"{nonce}-{i}-{tries}")
        used.add(tuple(nums))
        repaired_any = repaired_any or rep
        games.append({"numbers": nums, "keyword": (kw or "행운의 조합")[:14]})

    lucky = raw.get("lucky") if isinstance(raw.get("lucky"), dict) else {}
    lucky = {
        "color": str(lucky.get("color") or "골드")[:14],
        "time": str(lucky.get("time") or "오후 3시")[:14],
        "item": str(lucky.get("item") or "작은 지갑")[:14],
    }
    tags = raw.get("hashtags") if isinstance(raw.get("hashtags"), list) else []
    tags = ["#" + re.sub(r"[#\s]", "", str(t)) for t in tags if str(t).strip()][:8]
    for base in ["#로또번호추천", "#오늘의로또", "#행운의번호"]:
        if base not in tags:
            tags.append(base)

    title = str(raw.get("title") or ctx["default_title"]).strip()[:26]
    message = str(raw.get("message") or ctx["default_message"]).strip()[:160]
    blog_text = str(raw.get("blog_text") or message).strip()

    return {
        "mode": ctx["mode"], "badge": "오늘의 행운 번호", "title": title, "subtitle": ctx["subtitle"],
        "draw_info": ctx["draw_info"], "games": games, "message": message, "lucky": lucky,
        "blog_text": blog_text, "hashtags": tags[:10], "model": model, "nonce": nonce,
        "repaired": repaired_any,
    }


# ─────────────────────────────────────────────────────────────
# Gemini 호출 (모델 자동 전환)
# ─────────────────────────────────────────────────────────────
@st.cache_resource
def _cooldowns() -> dict:
    return {}


def _is_quota_error(msg: str) -> bool:
    m = msg.lower()
    return any(k in m for k in ("429", "resource_exhausted", "quota", "rate limit", "exhausted"))


def get_api_key() -> str:
    try:
        key = st.secrets.get("GEMINI_API_KEY", "")
    except Exception:
        key = ""
    return key or os.environ.get("GEMINI_API_KEY", "") or st.session_state.get("manual_key", "")


def call_gemini(prompt: str):
    """(json, 사용모델, 시도기록) — 모두 실패하면 (None, None, 기록)"""
    log = []
    key = get_api_key()
    if not key:
        return None, None, [("-", "API 키 없음")]
    try:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=key)
    except Exception as e:  # SDK 미설치 등
        return None, None, [("-", f"SDK 오류: {e}")]

    cd = _cooldowns()
    for model in MODEL_CHAIN:
        if cd.get(model, 0) > time.time():
            log.append((model, "무료 한도 소진 → 건너뜀"))
            continue
        try:
            resp = client.models.generate_content(
                model=model, contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=1.0),
            )
            return parse_json(resp.text), model, log
        except Exception as e:
            msg = str(e)
            log.append((model, msg[:140]))
            if _is_quota_error(msg):
                cd[model] = time.time() + COOLDOWN_SEC
    return None, None, log


JSON_SPEC = """{
  "title": "이미지 상단 제목 (20자 이내, 예: 눈 오는 토요일의 행운 번호)",
  "games": [ {"numbers": [1~45 서로 다른 정수 6개, 오름차순], "keyword": "이 조합의 한 줄 키워드 (10자 이내)"} ],
  "message": "이미지 안에 넣을 오늘의 한마디 (2문장, 90자 이내, 따뜻하고 재치 있게)",
  "lucky": {"color": "행운의 색 (6자 이내)", "time": "행운의 시간 (예: 오후 3시)", "item": "행운의 아이템 (8자 이내)"},
  "blog_text": "블로그 본문 도입부 (4~5문장, 친근한 말투, 번호 선정 분위기를 설명)",
  "hashtags": ["#로또번호추천", "...(상황에 맞는 해시태그 6개)"]
}"""


def build_prompt(context_lines: str, n_games: int, nonce: str) -> str:
    return f"""당신은 네이버 블로그 '재미로 보는 오늘의 로또 번호' 콘텐츠를 쓰는 작가입니다.
아래 조건을 분위기와 영감의 재료로 삼아 로또 6/45 번호 {n_games}게임과 블로그용 문구를 만들어 주세요.

[조건]
{context_lines}

[규칙]
- 각 게임은 1~45 사이 서로 다른 정수 6개이며 오름차순입니다.
- 게임이 여러 개면 조합이 서로 달라야 하고, 겹치는 숫자는 최소화하세요.
- '당첨 보장', '확실', '무조건' 같은 단정 표현은 쓰지 마세요. 재미로 보는 참고용 톤을 유지하세요.
- 매번 다른 결과가 나오도록 아래 무작위 값을 참고하세요: {nonce}
- 설명 없이 아래 JSON 형식만 출력하세요.

[JSON 형식]
{JSON_SPEC}"""


# ─────────────────────────────────────────────────────────────
# 결과 생성 (AI → 실패 시 로컬 백업)
# ─────────────────────────────────────────────────────────────
def generate(mode: str, ctx: dict, context_lines: str, n_games: int):
    ctx["nonce"] = f"{int(time.time() * 1000) % 10**8:08d}"
    prompt = build_prompt(context_lines, n_games, ctx["nonce"])
    raw, model, log = call_gemini(prompt)
    used = model or "로컬 백업(AI 미사용)"
    return normalize(raw, n_games, ctx, used), log


# ─────────────────────────────────────────────────────────────
# 이미지 렌더링 (Pillow)
# ─────────────────────────────────────────────────────────────
FONT_BOLD = [
    "fonts/NanumGothicBold.ttf", "fonts/NanumSquareRoundEB.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
]
FONT_REG = [
    "fonts/NanumGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
]


@lru_cache(maxsize=None)
def _font_path(bold: bool):
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (FONT_BOLD if bold else FONT_REG) + (FONT_REG if bold else FONT_BOLD):
        full = p if os.path.isabs(p) else os.path.join(here, p)
        if os.path.exists(full):
            return full
    return None


@lru_cache(maxsize=None)
def font(size: int, bold: bool = True):
    path = _font_path(bold)
    if path:
        return ImageFont.truetype(path, int(size * S))
    try:
        return ImageFont.load_default(int(size * S))
    except TypeError:
        return ImageFont.load_default()


def P(v: float) -> int:
    return int(round(v * S))


def tw(d, text, f) -> float:
    return d.textlength(text, font=f)


def wrap(d, text, f, maxw_px):
    lines = []
    for para in str(text).split("\n"):
        cur = ""
        for word in para.split(" "):
            trial = word if not cur else cur + " " + word
            if tw(d, trial, f) <= maxw_px:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            while tw(d, word, f) > maxw_px and len(word) > 1:
                k = len(word)
                while k > 1 and tw(d, word[:k], f) > maxw_px:
                    k -= 1
                lines.append(word[:k])
                word = word[k:]
            cur = word
        lines.append(cur)
    return lines


def fit_font(d, text, size, maxw_design, bold=True, min_size=18):
    while size > min_size and tw(d, text, font(size, bold)) > P(maxw_design):
        size -= 2
    return font(size, bold)


def gradient(w, h, top, bottom):
    img = Image.new("RGB", (w, h), top)
    dr = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(h - 1, 1)
        dr.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return img


def ball_color(n: int):
    if n <= 10:
        return (251, 196, 0)
    if n <= 20:
        return (84, 176, 232)
    if n <= 30:
        return (240, 98, 98)
    if n <= 40:
        return (160, 160, 168)
    return (120, 196, 64)


def mix(c, to, t):
    return tuple(int(c[i] + (to[i] - c[i]) * t) for i in range(3))


def draw_ball(d, cx, cy, r, n):
    col = ball_color(n)
    dark, light = mix(col, (0, 0, 0), 0.22), mix(col, (255, 255, 255), 0.45)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=dark)
    d.ellipse((cx - r + P(4), cy - r + P(4), cx + r - P(4), cy + r - P(4)), fill=col)
    hr = int(r * 0.5)
    d.ellipse((cx - int(r * 0.62), cy - int(r * 0.7), cx - int(r * 0.62) + hr, cy - int(r * 0.7) + int(hr * 0.7)), fill=light)
    d.text((cx, cy + P(2)), str(n), font=font(54, True), fill=(255, 255, 255), anchor="mm",
           stroke_width=P(1.5), stroke_fill=dark)


def build(data: dict, theme_name: str, blog_name: str, H: int):
    th = THEMES[theme_name]
    w, h = P(W), P(H)
    base = gradient(w, h, *th["bg"]).convert("RGBA")

    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    rnd = random.Random(data.get("nonce", "x"))
    for _ in range(46):  # 배경 컨페티
        x, y, r = rnd.randint(0, w), rnd.randint(0, h), rnd.randint(P(4), P(13))
        od.ellipse((x - r, y - r, x + r, y + r), fill=(*th["accent"], rnd.randint(40, 120)))
    od.rounded_rectangle((P(36), P(36), w - P(36), h - P(36)), radius=P(44), fill=th["card"],
                         outline=(*th["accent"], 150), width=P(2))
    img = Image.alpha_composite(base, ov)
    d = ImageDraw.Draw(img)
    cx = w // 2
    maxw = P(W - 170)

    y = 88
    # 배지
    f = font(28, True)
    pw = tw(d, data["badge"], f) / S + 60
    d.rounded_rectangle((P(W / 2 - pw / 2), P(y), P(W / 2 + pw / 2), P(y + 56)), radius=P(28), fill=th["accent"])
    d.text((cx, P(y + 28)), data["badge"], font=f, fill=th["pill_fg"], anchor="mm")
    y += 56 + 34

    # 제목
    f = font(62, True)
    for ln in wrap(d, data["title"], f, maxw):
        d.text((cx, P(y)), ln, font=f, fill=th["ink"], anchor="mt")
        y += 82
    y += 4

    # 부제(조건)
    f = font(30, False)
    for ln in wrap(d, data["subtitle"], f, maxw):
        d.text((cx, P(y)), ln, font=f, fill=th["sub"], anchor="mt")
        y += 42
    y += 6

    # 추첨 정보
    f = font(25, False)
    d.text((cx, P(y)), data["draw_info"], font=f, fill=th["sub"], anchor="mt")
    y += 46
    d.line((P(120), P(y), P(W - 120), P(y)), fill=(*th["accent"],), width=P(2))
    y += 38

    # 번호 줄
    r, gap = 60, 16
    row_w = 6 * 2 * r + 5 * gap
    x0 = (W - row_w) / 2
    multi = len(data["games"]) > 1
    for i, g in enumerate(data["games"]):
        label = f"{chr(65 + i)}  ·  {g['keyword']}" if multi else g["keyword"]
        f = fit_font(d, label, 30, W - 200, True)
        d.text((cx, P(y)), label, font=f, fill=th["accent"], anchor="mt")
        y += 48
        for j, n in enumerate(g["numbers"]):
            draw_ball(d, P(x0 + r + j * (2 * r + gap)), P(y + r), P(r), n)
        y += 2 * r + 36
    y += 4

    # 오늘의 한마디
    f = font(32, False)
    lines = wrap(d, data["message"], f, P(W - 230))
    box_h = 36 + len(lines) * 48 + 30
    d.rounded_rectangle((P(70), P(y), P(W - 70), P(y + box_h)), radius=P(30), fill=th["box"])
    d.text((cx, P(y + 18)), "TODAY'S MESSAGE", font=font(20, True), fill=th["accent"], anchor="mt")
    ty = y + 52
    for ln in lines:
        d.text((cx, P(ty)), ln, font=f, fill=th["ink"], anchor="mt")
        ty += 48
    y += box_h + 28

    # 행운 정보 3칸
    cw, cg = (W - 140 - 2 * 16) / 3, 16
    for i, (lab, key) in enumerate([("행운의 색", "color"), ("행운의 시간", "time"), ("행운의 아이템", "item")]):
        x1 = 70 + i * (cw + cg)
        d.rounded_rectangle((P(x1), P(y), P(x1 + cw), P(y + 118)), radius=P(24), fill=th["box"])
        d.text((P(x1 + cw / 2), P(y + 18)), lab, font=font(23, False), fill=th["sub"], anchor="mt")
        fv = fit_font(d, data["lucky"][key], 34, cw - 28, True)
        d.text((P(x1 + cw / 2), P(y + 72)), data["lucky"][key], font=fv, fill=th["ink"], anchor="mm")
    y += 118 + 36

    # 하단 안내 + 블로그명
    f = font(21, False)
    for ln in wrap(d, DISCLAIMER, f, P(W - 200)):
        d.text((cx, P(y)), ln, font=f, fill=th["sub"], anchor="mt")
        y += 31
    if blog_name.strip():
        y += 12
        d.text((cx, P(y)), blog_name.strip()[:30], font=font(28, True), fill=th["accent"], anchor="mt")
        y += 40
    return img, y


@st.cache_data(show_spinner=False)
def render_jpg(data_json: str, theme_name: str, blog_name: str) -> bytes:
    data = json.loads(data_json)
    _, end_y = build(data, theme_name, blog_name, 3000)  # 1차: 높이 측정
    H = int(end_y + 64)
    img, _ = build(data, theme_name, blog_name, H)         # 2차: 실제 렌더링
    img = img.resize((W, H), Image.LANCZOS).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95, optimize=True, subsampling=0)
    return buf.getvalue()


# ─────────────────────────────────────────────────────────────
# 블로그 본문 텍스트
# ─────────────────────────────────────────────────────────────
def blog_post_text(data: dict) -> str:
    lines = []
    for i, g in enumerate(data["games"]):
        head = f"{chr(65 + i)}게임 ({g['keyword']})" if len(data["games"]) > 1 else f"행운 번호 ({g['keyword']})"
        lines.append(f"{head}: " + " - ".join(f"{n:02d}" for n in g["numbers"]))
    lucky = data["lucky"]
    return (f"{data['title']}\n\n{data['blog_text']}\n\n{data['draw_info']}\n"
            + "\n".join(lines)
            + f"\n\n오늘의 한마디: {data['message']}\n행운의 색 {lucky['color']} / 행운의 시간 {lucky['time']} / 행운의 아이템 {lucky['item']}"
            + f"\n\n{DISCLAIMER}\n\n" + " ".join(data["hashtags"]))


# ─────────────────────────────────────────────────────────────
# UI
# ─────────────────────────────────────────────────────────────
def show_result(key: str, theme_name: str, blog_name: str):
    res = st.session_state.get(key)
    if not res:
        st.info("왼쪽에서 조건을 고르고 **번호 생성** 버튼을 눌러 주세요.")
        return
    data, log = res["data"], res["log"]
    jpg = render_jpg(json.dumps(data, ensure_ascii=False), theme_name, blog_name)

    st.image(jpg, width="stretch")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    st.download_button("📥 JPG로 저장", data=jpg, file_name=f"lotto_{data['mode']}_{stamp}.jpg",
                       mime="image/jpeg", type="primary", width="stretch", key=f"dl_{key}")

    if data["model"].startswith("로컬"):
        st.warning("AI 응답을 받지 못해 로컬 백업 번호로 만들었어요. (API 키/한도를 확인해 주세요)")
    else:
        st.caption(f"사용 모델: {data['model']}")
    if data.get("repaired"):
        st.caption("※ AI가 준 번호 중 형식 오류가 있어 자동 보정했습니다.")
    if log:
        with st.expander("모델 시도 기록"):
            for m, msg in log:
                st.write(f"- `{m}` → {msg}")

    with st.expander("📝 블로그 본문용 텍스트 (복사해서 붙여넣기)"):
        st.code(blog_post_text(data), language=None)


def tab_weather(n_games, theme_name, blog_name):
    left, right = st.columns([1, 1.1], gap="large")
    with left:
        st.subheader("🌤️ 날짜 · 날씨로 뽑기")
        d = st.date_input("날짜", value=date.today(), key="w_date")
        weather = st.selectbox("날씨", WEATHERS, format_func=lambda x: f"{WEATHER_ICON[x]} {x}", key="w_weather")
        hint = st.text_input("오늘의 키워드 (선택)", placeholder="예: 크리스마스, 첫눈, 월급날", key="w_hint")
        if st.button("🍀 번호 생성", type="primary", width="stretch", key="w_go"):
            wd = WEEKDAYS[d.weekday()]
            ctx = {
                "mode": "weather",
                "default_title": f"{d.month}월 {d.day}일 {weather} 행운 번호",
                "default_message": f"{weather} 날씨처럼 기분 좋은 하루 되세요. 작은 행운이 슬쩍 다가올지도 몰라요!",
                "subtitle": f"{d.year}.{d.month:02d}.{d.day:02d} ({wd}) · {season_of(d.month)} · {weather}"
                            + (f" · {hint.strip()}" if hint.strip() else ""),
                "draw_info": draw_info_text(d),
            }
            lines = (f"- 날짜: {d.isoformat()} ({wd}요일), 계절: {season_of(d.month)}\n- 날씨: {weather}"
                     + (f"\n- 오늘의 키워드: {hint.strip()}" if hint.strip() else ""))
            with st.spinner("행운의 번호를 고르는 중..."):
                data, log = generate("weather", ctx, lines, n_games)
            st.session_state["res_weather"] = {"data": data, "log": log}
    with right:
        show_result("res_weather", theme_name, blog_name)


def tab_birth(n_games, theme_name, blog_name):
    today = date.today()
    left, right = st.columns([1, 1.1], gap="large")
    with left:
        st.subheader("🎂 생년월일 · 성별 · 지역으로 뽑기")
        b = st.date_input("생년월일", value=date(1985, 1, 1), min_value=date(1930, 1, 1),
                          max_value=adult_limit(today), key="b_date",
                          help="로또는 만 19세 이상만 구매할 수 있어 성인 생년월일만 선택할 수 있어요.")
        gender = st.radio("성별", ["남성", "여성"], horizontal=True, key="b_gender")
        region = st.selectbox("사는 지역", REGIONS, key="b_region")
        if st.button("🍀 번호 생성", type="primary", width="stretch", key="b_go"):
            animal, sign, age = animal_of(b.year), zodiac_sign(b.month, b.day), korean_age(b, today)
            ctx = {
                "mode": "birth",
                "default_title": f"{animal}띠 {sign}의 행운 번호",
                "default_message": f"{animal}띠 {sign}만의 기운을 담았어요. 오늘은 직감을 믿어 보세요!",
                "subtitle": f"{b.year}년생 {animal}띠 · {sign} · {gender} · {region}",
                "draw_info": draw_info_text(today),
            }
            lines = (f"- 생년월일: {b.isoformat()} (만 {age}세, {animal}띠, {sign})\n- 성별: {gender}\n"
                     f"- 거주 지역: {region}\n- 생성 기준일: {today.isoformat()} ({WEEKDAYS[today.weekday()]}요일)")
            with st.spinner("행운의 번호를 고르는 중..."):
                data, log = generate("birth", ctx, lines, n_games)
            st.session_state["res_birth"] = {"data": data, "log": log}
    with right:
        show_result("res_birth", theme_name, blog_name)


def main():
    with st.sidebar:
        st.header("⚙️ 공통 설정")
        n_games = st.slider("게임 수 (줄 개수)", 1, 5, 1, help="기본은 6개 번호 1줄이에요.")
        theme_name = st.selectbox("카드 디자인", list(THEMES.keys()))
        blog_name = st.text_input("블로그 이름 (이미지 하단 표시)", placeholder="예: 민즈의 행운 일기")
        st.divider()
        try:
            has_secret = bool(st.secrets.get("GEMINI_API_KEY", ""))
        except Exception:
            has_secret = False
        if has_secret or os.environ.get("GEMINI_API_KEY"):
            st.success("Gemini API 키 연결됨")
        else:
            st.text_input("Gemini API 키", type="password", key="manual_key")
        st.caption("모델 순서: " + " → ".join(MODEL_CHAIN) + " → 로컬 백업")
        if not _font_path(True):
            st.error("한글 폰트를 찾지 못했어요. packages.txt(fonts-nanum)를 확인하거나 fonts/ 폴더에 NanumGothic 폰트를 넣어 주세요.")

    st.title("🍀 오늘의 럭키 로또 번호")
    st.caption("블로그에 바로 올릴 수 있는 디자인 카드(JPG)로 만들어 드려요. 재미로 보는 참고용입니다.")
    t1, t2 = st.tabs(["🌤️ 날짜 · 날씨", "🎂 생년월일 · 성별 · 지역"])
    with t1:
        tab_weather(n_games, theme_name, blog_name)
    with t2:
        tab_birth(n_games, theme_name, blog_name)


main()
