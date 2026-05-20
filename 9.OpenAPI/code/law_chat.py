import json
import math
import os
import urllib.parse
from pathlib import Path

import openai
import pandas as pd
import requests
import streamlit as st
from dotenv import load_dotenv

# ──────────────────────────────────────────────
# 환경 변수 로드
# ──────────────────────────────────────────────
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=ENV_PATH)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
LAW_OC = os.getenv("LAW_OC", "")

INTENT_SYSTEM_PROMPT = """당신은 국가법령정보 검색 시스템의 AI 어시스턴트입니다.
사용자의 입력을 분석하여 반드시 아래 JSON 형식으로만 응답하세요.

분류 기준:
"law": 특정 법령(법률·시행령·시행규칙·규정 등)을 검색하거나 법령 내용을 묻는 경우
"precedent": 판례·판결·사건을 검색하거나 판례 내용을 묻는 경우
"general": 법률 개념 설명, 법령/판례와 무관한 질문, 또는 검색 범위가 불명확한 경우

keyword 작성 규칙 (매우 중요):
- keyword에는 순수 검색 대상만 포함하세요.
- "판례", "법령", "법률", "사건", "검색", "조회" 같은 분류 용어는 keyword에 절대 포함하지 마세요.
- 예시: "음주운전 판례" → intent: "precedent", keyword: "음주운전"
- 예시: "근로기준법" → intent: "law", keyword: "근로기준법"
- 예시: "임대차보증금 판례" → intent: "precedent", keyword: "임대차보증금"

응답 JSON:
{
  "intent": "law" | "precedent" | "general",
  "keyword": "순수 검색 키워드만 (판례·법령·사건 등 분류 용어 제외)",
  "response": "intent가 general일 때 사용자에게 보여줄 간결한 안내 텍스트"
}"""

KEYWORD_NOISE_WORDS = ["판례", "법령", "법률", "사건", "검색", "조회", "관련", "에 대한", "에 관한"]

LAW_SEARCH_API = "http://www.law.go.kr/DRF/lawSearch.do"
LAW_DETAIL_API = "http://www.law.go.kr/DRF/lawService.do"
DISPLAY_PER_PAGE = 10

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
}


# ──────────────────────────────────────────────
# 유틸리티
# ──────────────────────────────────────────────
def format_date(raw: str | None) -> str:
    """8자리 문자열(20240101)을 '2024.01.01' 형식으로 변환한다."""
    if not raw:
        return ""
    s = str(raw).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}.{s[4:6]}.{s[6:]}"
    return s


def law_url(name: str) -> str:
    """법제처 한글 URL을 생성한다."""
    return f"https://www.law.go.kr/법령/{urllib.parse.quote(name)}"


def clean_keyword(keyword: str) -> str:
    """키워드에서 '판례', '법령' 등 분류 용어를 제거한다."""
    cleaned = keyword
    for noise in KEYWORD_NOISE_WORDS:
        cleaned = cleaned.replace(noise, "")
    return cleaned.strip()


# ──────────────────────────────────────────────
# CSV 법령 데이터 로드
# ──────────────────────────────────────────────
@st.cache_data(show_spinner=False)
def load_law_csv() -> pd.DataFrame:
    """법령 CSV 파일을 로드하고 캐싱한다."""
    csv_path = Path(__file__).resolve().parents[1] / "data" / "법령검색목록_법령.csv"
    if not csv_path.exists():
        return pd.DataFrame()

    df = pd.read_csv(csv_path, encoding="utf-8-sig", skiprows=1, dtype=str)
    df.columns = df.columns.str.strip()
    return df


def search_laws(keyword: str, limit: int = 15) -> list[dict]:
    """법령명에 키워드가 포함된 항목을 검색한다."""
    df = load_law_csv()
    if df.empty or "법령명" not in df.columns:
        return []

    mask = df["법령명"].str.contains(keyword, case=False, na=False)
    results = df[mask].head(limit)

    items = []
    for _, row in results.iterrows():
        items.append(
            {
                "법령명": row.get("법령명", ""),
                "법령구분명": row.get("법령구분명", ""),
                "소관부처명": row.get("소관부처명", ""),
                "공포일자": format_date(row.get("공포일자")),
                "시행일자": format_date(row.get("시행일자")),
                "법령ID": row.get("법령ID", ""),
                "url": law_url(row.get("법령명", "")),
            }
        )
    return items


# ──────────────────────────────────────────────
# OpenAI 의도 분류
# ──────────────────────────────────────────────
def classify_intent(user_input: str) -> dict:
    """사용자 입력의 의도를 GPT-4o-mini로 분류한다."""
    client = openai.OpenAI(api_key=OPENAI_API_KEY)
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": INTENT_SYSTEM_PROMPT},
            {"role": "user", "content": user_input},
        ],
        response_format={"type": "json_object"},
        temperature=0,
        max_tokens=200,
    )
    return json.loads(resp.choices[0].message.content)


# ──────────────────────────────────────────────
# 판례 검색 (법제처 Open API)
# ──────────────────────────────────────────────
def search_precedents(keyword: str, page: int = 1) -> dict:
    """법제처 API로 판례 목록을 검색한다."""
    url = (
        f"{LAW_SEARCH_API}"
        f"?OC={LAW_OC}"
        f"&target=prec"
        f"&type=JSON"
        f"&query={urllib.parse.quote(keyword)}"
        f"&page={page}"
        f"&display={DISPLAY_PER_PAGE}"
    )
    resp = requests.get(url, headers=REQUEST_HEADERS, timeout=15)
    resp.encoding = "utf-8"
    resp.raise_for_status()

    try:
        return resp.json()
    except requests.exceptions.JSONDecodeError:
        text = resp.text[:500]
        raise ValueError(f"API가 JSON이 아닌 응답을 반환했습니다: {text}")


def get_precedent_detail(prec_id: str) -> dict:
    """판례 상세 정보를 조회한다."""
    url = (
        f"{LAW_DETAIL_API}"
        f"?OC={LAW_OC}"
        f"&target=prec"
        f"&type=JSON"
        f"&ID={prec_id}"
    )
    resp = requests.get(url, headers=REQUEST_HEADERS, timeout=15)
    resp.encoding = "utf-8"
    resp.raise_for_status()

    try:
        return resp.json()
    except requests.exceptions.JSONDecodeError:
        text = resp.text[:500]
        raise ValueError(f"API가 JSON이 아닌 응답을 반환했습니다: {text}")


# ──────────────────────────────────────────────
# 메시지 렌더링
# ──────────────────────────────────────────────
def render_law_results(items: list[dict], keyword: str) -> None:
    """법령 검색 결과를 렌더링한다."""
    st.markdown(f"📚 **법령 {len(items)}건** (검색어: *{keyword}*)")

    if not items:
        st.info("검색 결과가 없습니다.")
        return

    for item in items:
        badge = f"` {item['법령구분명']} `" if item.get("법령구분명") else ""
        with st.expander(f"📖 {item['법령명']}  {badge}"):
            col1, col2 = st.columns(2)
            with col1:
                st.markdown(f"**소관부처:** {item.get('소관부처명', '-')}")
                st.markdown(f"**공포일자:** {item.get('공포일자', '-')}")
            with col2:
                st.markdown(f"**시행일자:** {item.get('시행일자', '-')}")
                st.markdown(f"**법령ID:** {item.get('법령ID', '-')}")

            st.markdown(f"[🔗 법제처에서 전문 보기]({item['url']})")


def render_precedent_results(data: dict, keyword: str) -> None:
    """판례 검색 결과를 렌더링한다."""
    prec_search = data.get("PrecSearch", data)

    total_cnt = int(prec_search.get("totalCnt", 0))
    page = int(prec_search.get("page", 1))
    total_pages = max(1, math.ceil(total_cnt / DISPLAY_PER_PAGE))

    st.markdown(
        f"⚖️ **판례 {total_cnt}건** · {page}/{total_pages} 페이지 "
        f"(검색어: *{keyword}*)"
    )

    if total_cnt == 0:
        st.info("검색 결과가 없습니다.")
        return

    prec_list = prec_search.get("prec", [])
    if isinstance(prec_list, dict):
        prec_list = [prec_list]

    for idx, item in enumerate(prec_list):
        case_name = item.get("사건명", "사건명 없음")
        case_no = item.get("사건번호", "")
        court = item.get("법원명", "")
        date = format_date(item.get("선고일자"))
        verdict_type = item.get("판결유형", "")
        case_type = item.get("사건종류명", "")
        source = item.get("데이터출처명", "")
        pronounce = item.get("선고", "")
        prec_id = item.get("판례일련번호", "")

        with st.expander(f"📋 {case_name}"):
            c1, c2 = st.columns(2)
            with c1:
                st.markdown(f"**사건번호:** {case_no}")
                st.markdown(f"**법원명:** {court}")
                st.markdown(f"**선고일자:** {date}")
            with c2:
                st.markdown(f"**선고:** {pronounce}")
                st.markdown(f"**판결유형:** {verdict_type}")
                st.markdown(f"**사건종류:** {case_type}")

            tags = [t for t in [case_type, verdict_type, source] if t]
            if tags:
                st.markdown(" · ".join([f"`{t}`" for t in tags]))

            if prec_id:
                btn_key = f"detail_{prec_id}_{page}_{idx}"
                if st.button("🔍 상세보기", key=btn_key):
                    handle_precedent_detail(prec_id, case_name)

    col_prev, col_center, col_next = st.columns([1, 2, 1])
    with col_prev:
        if page > 1:
            if st.button("◀ 이전 페이지", key=f"prev_{keyword}_{page}"):
                handle_search(keyword, "precedent", page - 1)
    with col_center:
        st.caption(f"{page} / {total_pages}")
    with col_next:
        if page < total_pages:
            if st.button("다음 페이지 ▶", key=f"next_{keyword}_{page}"):
                handle_search(keyword, "precedent", page + 1)


def render_precedent_detail(data: dict) -> None:
    """판례 상세 정보를 렌더링한다."""
    prec = data.get("PrecService", None)
    if not prec:
        st.warning("상세 정보를 불러올 수 없습니다. 국가법령정보센터에서 확인해주세요.")
        return

    case_name = prec.get("사건명", "")
    st.markdown(f"### ⚖️ {case_name}")

    info_cols = st.columns(3)
    info_fields = [
        ("사건번호", prec.get("사건번호", "-")),
        ("법원명", prec.get("법원명", "-")),
        ("선고일자", format_date(prec.get("선고일자"))),
        ("선고", prec.get("선고", "-")),
        ("사건종류명", prec.get("사건종류명", "-")),
        ("판결유형", prec.get("판결유형", "-")),
    ]
    for i, (label, val) in enumerate(info_fields):
        with info_cols[i % 3]:
            st.metric(label=label, value=val or "-")

    sections = [
        ("📌 판시사항", prec.get("판시사항", "")),
        ("📝 판결요지", prec.get("판결요지", "")),
        ("📖 참조조문", prec.get("참조조문", "")),
        ("📚 참조판례", prec.get("참조판례", "")),
    ]
    for title, content in sections:
        if content and str(content).strip():
            st.markdown(f"**{title}**")
            st.markdown(
                f'<div style="border-left:3px solid #2563eb; padding-left:12px; '
                f'margin-bottom:12px;">{content}</div>',
                unsafe_allow_html=True,
            )

    full_text = prec.get("판례내용", "")
    if full_text and str(full_text).strip():
        with st.expander("📄 판례 전문 보기"):
            st.markdown(full_text, unsafe_allow_html=True)


# ──────────────────────────────────────────────
# 검색 처리 핸들러
# ──────────────────────────────────────────────
def handle_search(keyword: str, intent: str, page: int = 1) -> None:
    """의도에 따라 검색을 실행하고 결과를 메시지에 추가한다."""
    if intent == "law":
        items = search_laws(keyword)
        st.session_state.messages.append(
            {
                "role": "assistant",
                "type": "law",
                "keyword": keyword,
                "data": items,
            }
        )
    elif intent == "precedent":
        try:
            data = search_precedents(keyword, page)
            st.session_state.messages.append(
                {
                    "role": "assistant",
                    "type": "precedent",
                    "keyword": keyword,
                    "page": page,
                    "data": data,
                }
            )
        except Exception as e:
            st.session_state.messages.append(
                {
                    "role": "assistant",
                    "type": "text",
                    "content": f"판례 검색 중 오류가 발생했습니다: {e}",
                }
            )
    st.rerun()


def handle_precedent_detail(prec_id: str, case_name: str) -> None:
    """판례 상세 정보를 조회하여 메시지에 추가한다."""
    try:
        data = get_precedent_detail(prec_id)
        if "PrecService" in data:
            st.session_state.messages.append(
                {
                    "role": "assistant",
                    "type": "detail",
                    "data": data,
                }
            )
        else:
            link = f"https://www.law.go.kr/판례/{urllib.parse.quote(case_name)}"
            st.session_state.messages.append(
                {
                    "role": "assistant",
                    "type": "link",
                    "case_name": case_name,
                    "url": link,
                }
            )
    except Exception as e:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "type": "text",
                "content": f"판례 상세 조회 중 오류가 발생했습니다: {e}",
            }
        )
    st.rerun()


def execute_query(user_input: str) -> None:
    """의도 분류 후 검색을 실행하여 결과를 세션에 추가한다 (사용자 메시지 제외)."""
    try:
        result = classify_intent(user_input)
    except Exception as e:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "type": "text",
                "content": f"AI 의도 분류 중 오류가 발생했습니다: {e}",
            }
        )
        return

    intent = result.get("intent", "general")
    raw_keyword = result.get("keyword", user_input)
    keyword = clean_keyword(raw_keyword) if intent == "precedent" else raw_keyword

    if not keyword:
        keyword = raw_keyword

    if intent == "law":
        items = search_laws(keyword)
        st.session_state.messages.append(
            {
                "role": "assistant",
                "type": "law",
                "keyword": keyword,
                "data": items,
            }
        )
    elif intent == "precedent":
        try:
            data = search_precedents(keyword, page=1)
            st.session_state.messages.append(
                {
                    "role": "assistant",
                    "type": "precedent",
                    "keyword": keyword,
                    "page": 1,
                    "data": data,
                }
            )
        except Exception as e:
            st.session_state.messages.append(
                {
                    "role": "assistant",
                    "type": "text",
                    "content": f"판례 검색 중 오류가 발생했습니다: {e}",
                }
            )
    else:
        response_text = result.get("response", "")
        if not response_text:
            response_text = "법령명이나 판례 키워드를 입력해 주시면 검색해 드리겠습니다."
        st.session_state.messages.append(
            {
                "role": "assistant",
                "type": "text",
                "content": response_text,
            }
        )


# ──────────────────────────────────────────────
# 사이드바
# ──────────────────────────────────────────────
def render_sidebar() -> str | None:
    """사이드바를 렌더링하고 빠른 검색 키워드를 반환한다."""
    quick_query = None

    with st.sidebar:
        st.markdown("## ⚖️ 법령 · 판례 검색")
        st.caption("국가법령정보 공동활용 Open API")
        st.divider()

        st.markdown("#### 🔎 빠른 검색")
        quick_buttons = ["근로기준법", "형사소송법", "임대차보증금 판례", "음주운전 판례"]
        for label in quick_buttons:
            if st.button(label, key=f"quick_{label}", use_container_width=True):
                quick_query = label

        st.divider()

        if st.button("🗑️ 대화 초기화", use_container_width=True):
            st.session_state.messages = []
            st.rerun()

        st.divider()
        st.markdown("#### 💡 사용 팁")
        st.markdown(
            "- **법령 검색:** 법령명을 입력하세요\n"
            "- **판례 검색:** 사건 키워드를 입력하세요\n"
            "- **일반 질문:** 법률 개념을 물어보세요"
        )

    return quick_query


# ──────────────────────────────────────────────
# 메시지 렌더링 루프
# ──────────────────────────────────────────────
def render_message(msg: dict) -> None:
    """단일 메시지를 렌더링한다."""
    msg_type = msg.get("type", "text")

    if msg_type == "text":
        st.markdown(msg.get("content", ""))
    elif msg_type == "law":
        render_law_results(msg["data"], msg["keyword"])
    elif msg_type == "precedent":
        render_precedent_results(msg["data"], msg["keyword"])
    elif msg_type == "detail":
        render_precedent_detail(msg["data"])
    elif msg_type == "link":
        case_name = msg.get("case_name", "")
        url = msg.get("url", "")
        st.markdown(f"**{case_name}**")
        st.markdown(f"[🔗 국가법령정보센터에서 보기]({url})")


# ──────────────────────────────────────────────
# 메인
# ──────────────────────────────────────────────
def main() -> None:
    st.set_page_config(
        page_title="법령 · 판례 검색",
        page_icon="⚖️",
        layout="wide",
    )

    if "messages" not in st.session_state:
        st.session_state.messages = []

    quick_query = render_sidebar()

    if not OPENAI_API_KEY:
        st.error(
            "⚠️ OPENAI_API_KEY가 설정되지 않았습니다. "
            f".env 파일({ENV_PATH})에 키를 추가해주세요."
        )
    if not LAW_OC:
        st.error(
            "⚠️ LAW_OC(법제처 API 인증키)가 설정되지 않았습니다. "
            f".env 파일({ENV_PATH})에 키를 추가해주세요."
        )

    # 웰컴 화면
    if not st.session_state.messages:
        st.markdown(
            """
            <div style="text-align:center; padding:60px 20px;">
                <h1 style="font-size:2.5rem;">⚖️ 법령 · 판례 검색</h1>
                <p style="color:#64748b; font-size:1.1rem;">
                    AI가 질문을 분석해 법령 또는 판례를 자동으로 검색합니다.
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # 기존 대화 기록 렌더링
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            render_message(msg)

    # 빠른 검색 처리
    if quick_query:
        st.session_state.messages.append(
            {"role": "user", "type": "text", "content": quick_query}
        )
        with st.chat_message("user"):
            st.markdown(quick_query)
        with st.chat_message("assistant"):
            with st.spinner("검색 중..."):
                execute_query(quick_query)
        st.rerun()

    # 채팅 입력
    user_input = st.chat_input("법령명이나 판례 키워드를 자유롭게 입력하세요")
    if user_input:
        st.session_state.messages.append(
            {"role": "user", "type": "text", "content": user_input}
        )
        with st.chat_message("user"):
            st.markdown(user_input)
        with st.chat_message("assistant"):
            with st.spinner("검색 중..."):
                execute_query(user_input)
        st.rerun()


if __name__ == "__main__":
    main()
