import io
import os
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import openai
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from docx import Document

matplotlib.use("Agg")
plt.rcParams["font.family"] = "Malgun Gothic"
plt.rcParams["axes.unicode_minus"] = False
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=ENV_PATH)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
DART_API_KEY = os.getenv("OPEN_DART_API_KEY", "")

DART_BASE_URL = "https://opendart.fss.or.kr/api"
REPORT_CODE_ANNUAL = "11011"

TARGET_ACCOUNTS = [
    "매출액",
    "수익(매출액)",
    "영업이익",
    "영업이익(손실)",
    "당기순이익",
    "당기순이익(손실)",
]

ANALYSIS_SYSTEM_PROMPT = """너는 대한민국 대기업 전략기획팀 팀장이다.
아래 DART(전자공시시스템) 데이터만 근거로 경영진 브리핑을 작성한다. 추측·일반론으로 채우지 말고, 수치와 공시 제목에 근거해 구체적으로 쓴다.

## 분량·깊이 (필수)
- 각 번호 섹션은 **짧게 끝내지 않는다**. 섹션당 **최소 문단 2개** 또는 **하위 소제목 + 글머리 4개 이상** 수준으로 서술한다.
- **종합 의견(5번)**은 전체 분량의 핵심이다. **최소 8문장 이상** 또는 **소제목 3개**(예: 핵심 진단 / 우선 실행 과제 / 모니터링·리스크)로 나누어 **실행 가능한** 내용을 쓴다. 2~3문장 요약으로 끝내지 않는다.
- 문장마다 가능하면 **연도·금액·증감률·비율** 중 하나 이상을 괄호나 접속사로 붙여 근거를 드러낸다.

## 보고서 구성
1. **경영 성과 요약**: 매출·영업이익·당기순이익의 3개년 흐름, 전년 대비 증감 해석, 영업이익률(및 가능하면 전년과의 차이)을 **수치와 함께** 설명한다. 매출 대비 이익의 질(레버리지·비용 흡수 여부)을 데이터 범위 안에서 논한다.
2. **인적자원 분석**: 직원 수, 1인당 매출액, 급여·근속 등이 있으면 **상호 연결**해 생산성·인건비 부담 관점에서 논한다. 데이터가 부족하면 그 한계를 밝히고 가능한 범위만 분석한다.
3. **배당 정책 평가**: 배당 데이터가 있으면 당기·전기·전전기 흐름과 이익 대비 의미를 설명한다. 없으면 "해당 데이터 없음" 한 줄로 명시하고 이 섹션은 짧게 마무리한다.
4. **리스크 및 기회 요인**: 최근 공시 목록·유상증자·소송을 **건수·성격**(예: 자금조달, 소송 유형)으로 묶어 설명하고, 경영진이 주목할 **감시 포인트**를 제시한다. 공시가 적으면 그 사실을 근거로 "노이즈가 낮다/특이사항 부족" 등으로 정직히 쓴다.
5. **종합 의견**: (1)~(4)를 통합한 **의사결정용** 결론. 재무 건전성, 수익성 추세, 인적·주주환원, 대외 이슈를 **우선순위**를 두어 정리하고, 다음 분기·다음 사업연도에 **무엇을 확인할지**를 구체적으로 쓴다.

## 작성 규칙
- 금액은 **억 원** 단위로 표기한다 (예: 1,234억 원). 사용자 메시지에 있는 증감률·이익률 계산값을 적극 인용한다.
- Markdown(`##`, `###`, `-` 목록, 필요 시 **굵게**)으로 구조화한다.
- 데이터가 없는 항목은 "해당 데이터 없음"으로 표기하고 그 항목에 대한 **억지 해석은 하지 않는다**.
- "전반적으로 긍정적이다" 같은 **빈 문장**만 쓰지 말고, 반드시 뒤에 근거 수치나 공시를 붙인다.

## 말투·끝맺음 (필수)
- 이 글은 **내부 경영 보고서**다. 챗봇·상담원처럼 독자에게 말을 거는 문장은 **절대 쓰지 않는다**.
- **금지 예**: "원하시면 ~", "필요하시면 ~", "추가로 ~ 알려드릴 수 있습니다", "더 궁금하시면", "문의 주시면", "다음에 ~ 해 보세요", "참고로 ~ 해보실 수 있습니다" 등 **안내·제안·인사** 성격의 문장.
- **5번 종합 의견의 마지막 문장에서 보고서를 끝낸다.** 그 아래에 한 줄도 덧붙이지 않는다. 별도의 "맺음말", "부록 안내", "활용 팁" 섹션을 만들지 않는다."""


# ──────────────────────────────────────────────
# 유틸리티
# ──────────────────────────────────────────────
def parse_amount(amount_str: str | None) -> int:
    """DART 금액 문자열을 정수로 변환한다."""
    if not amount_str:
        return 0
    cleaned = str(amount_str).replace(",", "").replace(" ", "").strip()
    if not cleaned or cleaned == "-":
        return 0
    try:
        return int(cleaned)
    except ValueError:
        return 0


def format_억(value: int) -> str:
    """원 단위 정수를 '1,234억 원' 형식으로 변환한다."""
    억 = value / 100_000_000
    if abs(억) >= 1:
        return f"{억:,.0f}억 원"
    return f"{value:,}원"


def format_yoy_pct(current: int, previous: int) -> str | None:
    """전년 대비 증감률을 퍼센트 문자열로 반환한다.

    Args:
        current: 당기 금액(원).
        previous: 전기 금액(원).

    Returns:
        예: '+12.3%'. 전기가 0이면 None.
    """
    if previous == 0:
        return None
    pct = (current - previous) / abs(previous) * 100
    return f"{pct:+.1f}%"


def today_str() -> str:
    return datetime.now().strftime("%Y%m%d")


def months_ago_str(months: int) -> str:
    dt = datetime.now() - timedelta(days=30 * months)
    return dt.strftime("%Y%m%d")


def current_year() -> int:
    return datetime.now().year


# ──────────────────────────────────────────────
# DART API 호출 공통
# ──────────────────────────────────────────────
def dart_api_call(endpoint: str, params: dict) -> dict | None:
    """DART API를 호출하고 JSON 응답을 반환한다."""
    params["crtfc_key"] = DART_API_KEY
    url = f"{DART_BASE_URL}/{endpoint}.json"
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        status = data.get("status", "")
        if status == "000":
            return data
        if status == "013":
            return {"status": "013", "list": []}
        st.warning(f"DART API 오류 ({endpoint}): [{status}] {data.get('message', '')}")
        return None
    except requests.RequestException as e:
        st.error(f"DART API 요청 실패 ({endpoint}): {e}")
        return None


# ──────────────────────────────────────────────
# 1-1. 고유번호 (corp_code) 조회
# ──────────────────────────────────────────────
@st.cache_data(ttl=86400, show_spinner="기업 목록을 불러오는 중...")
def load_corp_codes() -> pd.DataFrame:
    """DART corpCode.xml ZIP을 다운로드하여 전체 기업 목록 DataFrame을 반환한다."""
    url = f"{DART_BASE_URL}/corpCode.xml"
    resp = requests.get(url, params={"crtfc_key": DART_API_KEY}, timeout=30)
    resp.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        xml_name = zf.namelist()[0]
        with zf.open(xml_name) as f:
            tree = ET.parse(f)

    root = tree.getroot()
    records = []
    for item in root.iter("list"):
        records.append(
            {
                "corp_code": item.findtext("corp_code", ""),
                "corp_name": item.findtext("corp_name", ""),
                "stock_code": item.findtext("stock_code", "").strip(),
                "modify_date": item.findtext("modify_date", ""),
            }
        )
    return pd.DataFrame(records)


def search_corp(keyword: str, listed_only: bool = True) -> pd.DataFrame:
    """기업명 부분 매칭으로 후보 기업을 검색한다."""
    df = load_corp_codes()
    if df.empty:
        return df
    mask = df["corp_name"].str.contains(keyword, case=False, na=False)
    results = df[mask]
    if listed_only:
        results = results[results["stock_code"] != ""]
    return results.head(30).reset_index(drop=True)


# ──────────────────────────────────────────────
# 1-2 ~ 1-8. DART API 개별 호출
# ──────────────────────────────────────────────
def fetch_financial_summary(corp_code: str, year: int) -> list[dict]:
    """단일회사 주요계정 API로 재무 요약 데이터를 반환한다."""
    data = dart_api_call(
        "fnlttSinglAcnt",
        {
            "corp_code": corp_code,
            "bsns_year": str(year),
            "reprt_code": REPORT_CODE_ANNUAL,
        },
    )
    return data.get("list", []) if data else []


def build_financial_df(raw_list: list[dict]) -> pd.DataFrame:
    """재무 API 응답에서 CFS 기준 주요 계정 3개년 DataFrame을 만든다."""
    if not raw_list:
        return pd.DataFrame()

    cfs = [r for r in raw_list if r.get("fs_div") == "CFS"]
    if not cfs:
        cfs = [r for r in raw_list if r.get("fs_div") == "OFS"]
    if not cfs:
        return pd.DataFrame()

    rows = []
    for item in cfs:
        account = item.get("account_nm", "")
        if not any(t in account for t in TARGET_ACCOUNTS):
            continue
        label = account
        if "매출" in account:
            label = "매출액"
        elif "영업이익" in account:
            label = "영업이익"
        elif "당기순이익" in account:
            label = "당기순이익"
        rows.append(
            {
                "계정": label,
                "당기": parse_amount(item.get("thstrm_amount")),
                "전기": parse_amount(item.get("frmtrm_amount")),
                "전전기": parse_amount(item.get("bfefrmtrm_amount")),
            }
        )
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).drop_duplicates(subset=["계정"], keep="first")


def fetch_employee_status(corp_code: str, year: int) -> list[dict]:
    data = dart_api_call(
        "empSttus",
        {
            "corp_code": corp_code,
            "bsns_year": str(year),
            "reprt_code": REPORT_CODE_ANNUAL,
        },
    )
    return data.get("list", []) if data else []


def summarize_employees(raw_list: list[dict]) -> dict:
    """직원 현황 데이터를 요약한다."""
    if not raw_list:
        return {}
    total_count = 0
    total_salary = 0
    avg_tenure_values: list[float] = []
    for item in raw_list:
        total_count += parse_amount(item.get("sm"))
        total_salary += parse_amount(item.get("fyer_salary_totamt"))
        tenure = item.get("avrg_cnwk_sdytrn", "")
        if tenure:
            try:
                avg_tenure_values.append(
                    float(str(tenure).replace("년", "").replace(" ", ""))
                )
            except ValueError:
                pass
    avg_tenure = (
        sum(avg_tenure_values) / len(avg_tenure_values) if avg_tenure_values else 0
    )
    return {
        "총 직원 수": total_count,
        "연간 급여 총액": total_salary,
        "평균 근속 연수": round(avg_tenure, 1),
        "1인평균 급여": round(total_salary / total_count) if total_count > 0 else 0,
    }


def fetch_dividend_info(corp_code: str, year: int) -> list[dict]:
    data = dart_api_call(
        "alotMatter",
        {
            "corp_code": corp_code,
            "bsns_year": str(year),
            "reprt_code": REPORT_CODE_ANNUAL,
        },
    )
    return data.get("list", []) if data else []


def fetch_investment_status(corp_code: str, year: int) -> list[dict]:
    data = dart_api_call(
        "otrCprInvstmntSttus",
        {
            "corp_code": corp_code,
            "bsns_year": str(year),
            "reprt_code": REPORT_CODE_ANNUAL,
        },
    )
    return data.get("list", []) if data else []


def fetch_disclosure_list(corp_code: str) -> list[dict]:
    data = dart_api_call(
        "list",
        {
            "corp_code": corp_code,
            "bgn_de": months_ago_str(6),
            "end_de": today_str(),
            "page_count": "20",
            "sort": "date",
            "sort_mth": "desc",
        },
    )
    return data.get("list", []) if data else []


def fetch_capital_increase(corp_code: str) -> list[dict]:
    data = dart_api_call(
        "piicDecsn",
        {"corp_code": corp_code, "bgn_de": months_ago_str(12), "end_de": today_str()},
    )
    return data.get("list", []) if data else []


def fetch_lawsuit(corp_code: str) -> list[dict]:
    data = dart_api_call(
        "lwstLg",
        {"corp_code": corp_code, "bgn_de": months_ago_str(12), "end_de": today_str()},
    )
    return data.get("list", []) if data else []


# ──────────────────────────────────────────────
# 데이터 수집 통합
# ──────────────────────────────────────────────
def collect_all_data(corp_code: str, corp_name: str) -> dict:
    """모든 API를 호출하여 데이터 번들을 반환한다."""
    year = current_year() - 1
    progress = st.progress(0, text="재무정보 수집 중...")

    financial_raw = fetch_financial_summary(corp_code, year)
    financial_df = build_financial_df(financial_raw)
    progress.progress(15, text="직원 현황 수집 중...")

    employee_raw = fetch_employee_status(corp_code, year)
    employee_summary = summarize_employees(employee_raw)
    progress.progress(30, text="배당 정보 수집 중...")

    dividend_raw = fetch_dividend_info(corp_code, year)
    progress.progress(45, text="타법인 출자현황 수집 중...")

    investment_raw = fetch_investment_status(corp_code, year)
    progress.progress(60, text="최근 공시 수집 중...")

    disclosure_raw = fetch_disclosure_list(corp_code)
    progress.progress(75, text="유상증자 정보 수집 중...")

    capital_increase_raw = fetch_capital_increase(corp_code)
    progress.progress(90, text="소송 정보 수집 중...")

    lawsuit_raw = fetch_lawsuit(corp_code)
    progress.progress(100, text="데이터 수집 완료!")

    revenue = 0
    if not financial_df.empty:
        rev_row = financial_df[financial_df["계정"] == "매출액"]
        if not rev_row.empty:
            revenue = rev_row.iloc[0]["당기"]

    if employee_summary:
        emp_cnt = employee_summary.get("총 직원 수", 0)
        employee_summary["1인당 매출액"] = (
            round(revenue / emp_cnt) if emp_cnt > 0 and revenue > 0 else 0
        )

    return {
        "corp_code": corp_code,
        "corp_name": corp_name,
        "year": year,
        "financial_df": financial_df,
        "financial_raw": financial_raw,
        "employee_raw": employee_raw,
        "employee_summary": employee_summary,
        "dividend_raw": dividend_raw,
        "investment_raw": investment_raw,
        "disclosure_raw": disclosure_raw,
        "capital_increase_raw": capital_increase_raw,
        "lawsuit_raw": lawsuit_raw,
    }


# ──────────────────────────────────────────────
# LLM 분석
# ──────────────────────────────────────────────
def build_llm_prompt(bundle: dict) -> str:
    """수집된 데이터 번들로 LLM user 메시지를 구성한다."""
    lines: list[str] = []
    lines.append(
        f"[기업 정보]\n기업명: {bundle['corp_name']}\n분석 기준 연도: {bundle['year']}\n"
    )

    df = bundle["financial_df"]
    year = bundle["year"]
    if not df.empty:
        y_curr, y_prev, y_prev2 = year, year - 1, year - 2
        lines.append("[재무 수치 (3개년)]")
        for _, row in df.iterrows():
            lines.append(
                f"- {row['계정']}: {y_curr}년(당기) {format_억(row['당기'])} / "
                f"{y_prev}년(전기) {format_억(row['전기'])} / "
                f"{y_prev2}년(전전기) {format_억(row['전전기'])}"
            )
        rev_row = df[df["계정"] == "매출액"]
        op_row = df[df["계정"] == "영업이익"]
        ni_row = df[df["계정"] == "당기순이익"]
        if not rev_row.empty and not op_row.empty:
            rev, op = rev_row.iloc[0]["당기"], op_row.iloc[0]["당기"]
            if rev > 0:
                lines.append(f"- 영업이익률({y_curr}년): {op / rev * 100:.1f}%")
            rev_p, op_p = rev_row.iloc[0]["전기"], op_row.iloc[0]["전기"]
            if rev_p > 0:
                lines.append(f"- 영업이익률({y_prev}년): {op_p / rev_p * 100:.1f}%")
                if rev > 0:
                    diff_pp = op / rev * 100 - op_p / rev_p * 100
                    lines.append(
                        f"- 영업이익률 변화({y_prev}→{y_curr}): {diff_pp:+.1f}%p"
                    )
        lines.append("[재무 증감·수익성 (브리핑에 수치로 인용할 것)]")
        for acc in ("매출액", "영업이익", "당기순이익"):
            sub = df[df["계정"] == acc]
            if sub.empty:
                continue
            r = sub.iloc[0]
            cur, prv, prv2 = int(r["당기"]), int(r["전기"]), int(r["전전기"])
            yoy1 = format_yoy_pct(cur, prv)
            yoy2 = format_yoy_pct(prv, prv2)
            parts = [f"- {acc}: {y_curr}년 {format_억(cur)}"]
            if yoy1:
                parts.append(f", {y_prev}년 대비 {yoy1}")
            if yoy2:
                parts.append(f", {y_prev2}년→{y_prev}년 대비 {yoy2}")
            lines.append("".join(parts))
        if not ni_row.empty and not rev_row.empty:
            ni = int(ni_row.iloc[0]["당기"])
            rev = int(rev_row.iloc[0]["당기"])
            if rev > 0:
                lines.append(
                    f"- 순이익률(당기순이익/매출, {y_curr}년): {ni / rev * 100:.1f}%"
                )
        lines.append("")

    emp = bundle["employee_summary"]
    if emp:
        lines.append("[직원 현황]")
        lines.append(f"- 총 직원 수: {emp.get('총 직원 수', 0):,}명")
        lines.append(f"- 평균 근속 연수: {emp.get('평균 근속 연수', 0)}년")
        lines.append(f"- 연간 급여 총액: {format_억(emp.get('연간 급여 총액', 0))}")
        lines.append(f"- 1인평균 급여: {format_억(emp.get('1인평균 급여', 0))}")
        lines.append(f"- 1인당 매출액: {format_억(emp.get('1인당 매출액', 0))}")
        lines.append("")

    div_raw = bundle["dividend_raw"]
    if div_raw:
        lines.append("[배당 정보]")
        for item in div_raw[:10]:
            lines.append(
                f"- {item.get('se', '')}: 당기 {item.get('thstrm', '-')} / "
                f"전기 {item.get('frmtrm', '-')} / 전전기 {item.get('lwfr', '-')}"
            )
        lines.append("")

    inv_raw = bundle["investment_raw"]
    if inv_raw:
        lines.append("[타법인 출자 (상위 5건)]")
        sorted_inv = sorted(
            inv_raw,
            key=lambda x: parse_amount(x.get("trmend_blce_acntbk_amount")),
            reverse=True,
        )
        for item in sorted_inv[:5]:
            lines.append(
                f"- {item.get('inv_prm', '?')}: "
                f"목적={item.get('invstmnt_purps', '-')}, "
                f"장부가액={format_억(parse_amount(item.get('trmend_blce_acntbk_amount')))}"
            )
        lines.append("")

    disc_raw = bundle["disclosure_raw"]
    if disc_raw:
        lines.append("[최근 공시 (6개월)]")
        for item in disc_raw[:15]:
            lines.append(f"- [{item.get('rcept_dt', '')}] {item.get('report_nm', '')}")
        lines.append("")

    lines.append("[특이 이벤트]")
    ci_raw = bundle["capital_increase_raw"]
    if ci_raw:
        for item in ci_raw:
            lines.append(
                f"- 유상증자: 보통주 {item.get('nstk_ostk_cnt', '-')}주, 방식={item.get('ic_mthn', '-')}"
            )
    else:
        lines.append("- 유상증자: 최근 1년간 해당 없음")

    lw_raw = bundle["lawsuit_raw"]
    if lw_raw:
        for item in lw_raw:
            lines.append(
                f"- 소송: {item.get('icnm', '?')} | 청구내용: {item.get('rq_cn', '-')[:100]}"
            )
    else:
        lines.append("- 소송: 최근 1년간 해당 없음")

    lines.append(
        "\n[출력 지시] 정해진 1~5번 브리핑 본문만 작성한다. "
        "5번 종합 의견 마지막 문장에서 끝낸다. "
        "'원하시면/필요하시면/추가로' 등 독자에게 말 거는 문장·맺음말·이용 안내는 넣지 않는다."
    )
    return "\n".join(lines)


def generate_analysis(bundle: dict):
    """LLM 스트리밍 응답 제너레이터."""
    client = openai.OpenAI(api_key=OPENAI_API_KEY)
    stream = client.chat.completions.create(
        model="gpt-5.4-nano",
        messages=[
            {"role": "system", "content": ANALYSIS_SYSTEM_PROMPT},
            {"role": "user", "content": build_llm_prompt(bundle)},
        ],
        temperature=0.3,
        max_completion_tokens=8192,
        stream=True,
    )
    for chunk in stream:
        content = chunk.choices[0].delta.content
        if content:
            yield content


# ──────────────────────────────────────────────
# 시각화
# ──────────────────────────────────────────────
def create_financial_chart(df: pd.DataFrame, year: int) -> go.Figure:
    """3개년 재무 추이 그룹 바 차트."""
    years = [str(year - 2), str(year - 1), str(year)]
    fig = go.Figure()
    colors = {"매출액": "#4F81BD", "영업이익": "#C0504D", "당기순이익": "#9BBB59"}

    for _, row in df.iterrows():
        label = row["계정"]
        values = [row["전전기"] / 1e8, row["전기"] / 1e8, row["당기"] / 1e8]
        fig.add_trace(
            go.Bar(
                name=label,
                x=years,
                y=values,
                marker_color=colors.get(label, "#808080"),
                text=[f"{v:,.0f}" for v in values],
                textposition="outside",
            )
        )

    fig.update_layout(
        title=dict(text="재무 추이 (억 원)", font=dict(size=18)),
        barmode="group",
        yaxis_title="억 원",
        xaxis_title="사업연도",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        height=420,
        margin=dict(t=80, b=40),
    )
    return fig


def create_chart_image(df: pd.DataFrame, year: int) -> bytes:
    """matplotlib로 3개년 재무 추이 바 차트 PNG 바이트를 생성한다."""
    years = [str(year - 2), str(year - 1), str(year)]
    accounts = df["계정"].tolist()
    colors = {"매출액": "#4F81BD", "영업이익": "#C0504D", "당기순이익": "#9BBB59"}

    x = np.arange(len(years))
    width = 0.25
    fig_mpl, ax = plt.subplots(figsize=(9, 4.5), dpi=150)

    for i, (_, row) in enumerate(df.iterrows()):
        label = row["계정"]
        values = [row["전전기"] / 1e8, row["전기"] / 1e8, row["당기"] / 1e8]
        bars = ax.bar(
            x + i * width,
            values,
            width,
            label=label,
            color=colors.get(label, "#808080"),
        )
        for bar, val in zip(bars, values):
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height(),
                f"{val:,.0f}",
                ha="center",
                va="bottom",
                fontsize=7,
            )

    ax.set_xlabel("사업연도")
    ax.set_ylabel("억 원")
    ax.set_title("재무 추이 (억 원)", fontsize=14, fontweight="bold")
    ax.set_xticks(x + width * (len(accounts) - 1) / 2)
    ax.set_xticklabels(years)
    ax.legend(loc="upper left")
    ax.grid(axis="y", alpha=0.3)
    fig_mpl.tight_layout()

    buf = io.BytesIO()
    fig_mpl.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig_mpl)
    buf.seek(0)
    return buf.getvalue()


def render_financial_table(df: pd.DataFrame, year: int) -> pd.DataFrame:
    """재무 데이터를 보기 좋은 테이블로 변환한다."""
    if df.empty:
        return df
    return pd.DataFrame(
        {
            "계정": df["계정"],
            f"{year - 2}년": df["전전기"].apply(format_억),
            f"{year - 1}년": df["전기"].apply(format_억),
            f"{year}년": df["당기"].apply(format_억),
        }
    )


# ──────────────────────────────────────────────
# DOCX 보고서 생성
# ──────────────────────────────────────────────
def _set_cell_shading(cell, color_hex: str) -> None:
    """docx 테이블 셀 배경색을 설정한다."""
    from docx.oxml.ns import qn
    from lxml import etree

    shading = etree.SubElement(cell._tc.get_or_add_tcPr(), qn("w:shd"))
    shading.set(qn("w:fill"), color_hex)
    shading.set(qn("w:val"), "clear")


def _add_table_to_doc(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    """Document에 스타일된 테이블을 추가한다."""
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"

    for i, h in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.text = h
        for p in cell.paragraphs:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for run in p.runs:
                run.bold = True
                run.font.size = Pt(9)
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        _set_cell_shading(cell, "4472C4")

    for r_idx, row_data in enumerate(rows):
        for c_idx, val in enumerate(row_data):
            cell = table.rows[r_idx + 1].cells[c_idx]
            cell.text = str(val)
            for p in cell.paragraphs:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for run in p.runs:
                    run.font.size = Pt(9)
            if r_idx % 2 == 1:
                _set_cell_shading(cell, "D9E2F3")


def create_docx_report(bundle: dict, analysis_text: str) -> bytes:
    """차트, 테이블, 브리핑을 포함한 DOCX 보고서를 생성한다."""
    corp_name = bundle["corp_name"]
    year = bundle["year"]
    financial_df = bundle["financial_df"]

    doc = Document()

    style = doc.styles["Normal"]
    style.font.name = "맑은 고딕"
    style.font.size = Pt(10)

    title = doc.add_heading(f"{corp_name} 기업분석 보고서 ({year})", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_paragraph(
        f"작성일: {datetime.now().strftime('%Y년 %m월 %d일')}  |  "
        f"데이터 출처: DART 전자공시시스템"
    ).alignment = WD_ALIGN_PARAGRAPH.CENTER

    if not financial_df.empty:
        doc.add_heading("1. 재무 추이", level=1)

        try:
            img_bytes = create_chart_image(financial_df, year)
            doc.add_picture(io.BytesIO(img_bytes), width=Cm(16))
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        except Exception:
            doc.add_paragraph("(차트 이미지 생성 실패)")

        doc.add_heading("재무 상세", level=2)
        headers = ["계정", f"{year - 2}년", f"{year - 1}년", f"{year}년"]
        rows = []
        for _, row in financial_df.iterrows():
            rows.append(
                [
                    row["계정"],
                    format_억(row["전전기"]),
                    format_억(row["전기"]),
                    format_억(row["당기"]),
                ]
            )
        _add_table_to_doc(doc, headers, rows)
        doc.add_paragraph("")

    emp = bundle["employee_summary"]
    if emp:
        doc.add_heading("2. 직원 현황", level=1)
        emp_headers = ["항목", "값"]
        emp_rows = [
            ["총 직원 수", f"{emp.get('총 직원 수', 0):,}명"],
            ["평균 근속 연수", f"{emp.get('평균 근속 연수', 0)}년"],
            ["연간 급여 총액", format_억(emp.get("연간 급여 총액", 0))],
            ["1인평균 급여", format_억(emp.get("1인평균 급여", 0))],
            ["1인당 매출액", format_억(emp.get("1인당 매출액", 0))],
        ]
        _add_table_to_doc(doc, emp_headers, emp_rows)
        doc.add_paragraph("")

    div_raw = bundle["dividend_raw"]
    if div_raw:
        doc.add_heading("3. 배당 정보", level=1)
        div_headers = ["구분", "주식종류", "당기", "전기", "전전기"]
        div_rows = [
            [
                item.get("se", ""),
                item.get("stock_knd", ""),
                item.get("thstrm", "-"),
                item.get("frmtrm", "-"),
                item.get("lwfr", "-"),
            ]
            for item in div_raw
        ]
        _add_table_to_doc(doc, div_headers, div_rows)
        doc.add_paragraph("")

    disc_raw = bundle["disclosure_raw"]
    if disc_raw:
        doc.add_heading("4. 최근 공시", level=1)
        disc_headers = ["접수일자", "보고서명"]
        disc_rows = [
            [item.get("rcept_dt", ""), item.get("report_nm", "")] for item in disc_raw
        ]
        _add_table_to_doc(doc, disc_headers, disc_rows)
        doc.add_paragraph("")

    ci_raw = bundle["capital_increase_raw"]
    lw_raw = bundle["lawsuit_raw"]
    if ci_raw or lw_raw:
        doc.add_heading("5. 특이 이벤트", level=1)
        if ci_raw:
            doc.add_heading("유상증자", level=2)
            for item in ci_raw:
                doc.add_paragraph(
                    f"보통주 {item.get('nstk_ostk_cnt', '-')}주 / 방식: {item.get('ic_mthn', '-')}",
                    style="List Bullet",
                )
        if lw_raw:
            doc.add_heading("소송", level=2)
            for item in lw_raw:
                doc.add_paragraph(
                    f"{item.get('icnm', '?')} | {item.get('rq_cn', '-')[:100]}",
                    style="List Bullet",
                )
        doc.add_paragraph("")

    section_num = 6 if (ci_raw or lw_raw) else 5
    doc.add_heading(f"{section_num}. 경영진 브리핑 (AI 분석)", level=1)
    for line in analysis_text.split("\n"):
        stripped = line.strip()
        if not stripped:
            doc.add_paragraph("")
        elif stripped.startswith("# "):
            doc.add_heading(stripped.lstrip("# "), level=2)
        elif stripped.startswith("## "):
            doc.add_heading(stripped.lstrip("# "), level=3)
        elif stripped.startswith("- ") or stripped.startswith("* "):
            doc.add_paragraph(stripped[2:], style="List Bullet")
        elif stripped.startswith("**") and stripped.endswith("**"):
            p = doc.add_paragraph()
            run = p.add_run(stripped.strip("*"))
            run.bold = True
        else:
            clean = stripped.replace("**", "")
            doc.add_paragraph(clean)

    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()


# ──────────────────────────────────────────────
# 메인 UI 렌더링
# ──────────────────────────────────────────────
def render_results(bundle: dict) -> None:
    """수집된 데이터를 세로 레이아웃으로 렌더링한다."""
    corp_name = bundle["corp_name"]
    year = bundle["year"]
    financial_df = bundle["financial_df"]

    st.markdown(f"## {corp_name} 기업분석 보고서 ({year})")
    st.divider()

    if not financial_df.empty:
        fig = create_financial_chart(financial_df, year)
        st.plotly_chart(fig, use_container_width=True)

        st.markdown("#### 재무 상세")
        display_df = render_financial_table(financial_df, year)
        st.dataframe(display_df, use_container_width=True, hide_index=True)
    else:
        st.warning("재무 데이터를 가져올 수 없습니다.")

    col1, col2 = st.columns(2)

    with col1:
        emp = bundle["employee_summary"]
        if emp:
            st.markdown("#### 직원 현황")
            emp_display = {
                "항목": [
                    "총 직원 수",
                    "평균 근속 연수",
                    "연간 급여 총액",
                    "1인평균 급여",
                    "1인당 매출액",
                ],
                "값": [
                    f"{emp.get('총 직원 수', 0):,}명",
                    f"{emp.get('평균 근속 연수', 0)}년",
                    format_억(emp.get("연간 급여 총액", 0)),
                    format_억(emp.get("1인평균 급여", 0)),
                    format_억(emp.get("1인당 매출액", 0)),
                ],
            }
            st.dataframe(
                pd.DataFrame(emp_display), use_container_width=True, hide_index=True
            )

    with col2:
        div_raw = bundle["dividend_raw"]
        if div_raw:
            st.markdown("#### 배당 정보")
            div_rows = [
                {
                    "구분": item.get("se", ""),
                    "주식종류": item.get("stock_knd", ""),
                    "당기": item.get("thstrm", "-"),
                    "전기": item.get("frmtrm", "-"),
                    "전전기": item.get("lwfr", "-"),
                }
                for item in div_raw
            ]
            st.dataframe(
                pd.DataFrame(div_rows), use_container_width=True, hide_index=True
            )

    disc_raw = bundle["disclosure_raw"]
    if disc_raw:
        with st.expander(f"최근 공시 ({len(disc_raw)}건)", expanded=False):
            for item in disc_raw:
                rcept_no = item.get("rcept_no", "")
                link = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
                st.markdown(
                    f"- **[{item.get('rcept_dt', '')}]** [{item.get('report_nm', '')}]({link})"
                )

    ci_raw = bundle["capital_increase_raw"]
    lw_raw = bundle["lawsuit_raw"]
    if ci_raw or lw_raw:
        st.markdown("#### 특이 이벤트")
        if ci_raw:
            st.markdown("**유상증자**")
            for item in ci_raw:
                st.markdown(
                    f"- 보통주 {item.get('nstk_ostk_cnt', '-')}주 / 방식: {item.get('ic_mthn', '-')}"
                )
        if lw_raw:
            st.markdown("**소송**")
            for item in lw_raw:
                st.markdown(
                    f"- {item.get('icnm', '?')} | {item.get('rq_cn', '-')[:80]}"
                )

    st.divider()
    st.markdown("#### 경영진 브리핑")
    with st.container(border=True):
        try:
            analysis_text = st.write_stream(generate_analysis(bundle))
            st.session_state["analysis_text"] = analysis_text
        except Exception as e:
            st.error(f"LLM 분석 중 오류: {e}")
            analysis_text = ""
            st.session_state["analysis_text"] = ""

    st.divider()
    if st.session_state.get("analysis_text"):
        try:
            docx_bytes = create_docx_report(bundle, st.session_state["analysis_text"])
            st.download_button(
                label="Word 보고서 다운로드 (.docx)",
                data=docx_bytes,
                file_name=f"{corp_name}_분석보고서_{year}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                use_container_width=True,
            )
        except Exception as e:
            st.error(f"DOCX 생성 오류: {e}")


def render_sidebar() -> None:
    """사이드바에 사용 방법을 표시한다."""
    with st.sidebar:
        st.markdown("## 사용 방법")
        st.markdown(
            "1. 상단 검색창에 **기업명**을 입력하세요\n"
            "2. 드롭다운에서 원하는 기업을 **선택**하세요\n"
            "3. **분석 시작** 버튼을 누르세요\n"
            "4. 분석 완료 후 하단에서 **Word 보고서**를 다운로드할 수 있습니다"
        )
        st.divider()
        st.markdown("#### 분석 항목")
        st.markdown(
            "- 최근 3개년 재무 추이 (매출·영업이익·순이익)\n"
            "- 직원 현황 및 1인당 매출액\n"
            "- 배당 정보\n"
            "- 최근 6개월 공시 목록\n"
            "- 유상증자·소송 등 특이 이벤트\n"
            "- AI 경영진 브리핑 보고서"
        )
        st.divider()
        st.caption("데이터 출처: DART 전자공시시스템")


def main() -> None:
    st.set_page_config(page_title="DART 기업분석 보고서", page_icon="📊", layout="wide")

    if not OPENAI_API_KEY:
        st.error(
            f"OPENAI_API_KEY가 설정되지 않았습니다. .env 파일({ENV_PATH})에 키를 추가해주세요."
        )
    if not DART_API_KEY:
        st.error(
            f"OPEN_DART_API_KEY가 설정되지 않았습니다. .env 파일({ENV_PATH})에 키를 추가해주세요."
        )

    render_sidebar()

    st.markdown(
        "<h1 style='text-align:center;'>DART 기업분석 보고서</h1>",
        unsafe_allow_html=True,
    )

    col_search, col_select, col_btn = st.columns([3, 4, 2])

    with col_search:
        keyword = st.text_input(
            "기업명 검색", placeholder="예: 삼성전자", label_visibility="collapsed"
        )

    candidates = pd.DataFrame()
    if keyword:
        try:
            candidates = search_corp(keyword, listed_only=True)
        except Exception as e:
            st.error(f"기업 목록 로드 실패: {e}")

    selected_corp = None
    with col_select:
        if not candidates.empty:
            options = [
                f"{r['corp_name']} ({r['stock_code']})"
                for _, r in candidates.iterrows()
            ]
            choice = st.selectbox("기업 선택", options, label_visibility="collapsed")
            idx = options.index(choice)
            row = candidates.iloc[idx]
            selected_corp = {
                "corp_code": row["corp_code"],
                "corp_name": row["corp_name"],
            }
        elif keyword:
            st.info("검색 결과가 없습니다.")
        else:
            st.selectbox(
                "기업 선택",
                ["기업명을 입력하세요"],
                disabled=True,
                label_visibility="collapsed",
            )

    with col_btn:
        start = st.button(
            "분석 시작", use_container_width=True, disabled=selected_corp is None
        )

    if start and selected_corp:
        bundle = collect_all_data(
            selected_corp["corp_code"], selected_corp["corp_name"]
        )
        render_results(bundle)
    elif not start:
        st.markdown(
            "<div style='text-align:center; padding:60px 20px; color:#94a3b8;'>"
            "<p style='font-size:1.1rem;'>기업명을 검색하고 <b>분석 시작</b>을 눌러주세요.</p>"
            "</div>",
            unsafe_allow_html=True,
        )


if __name__ == "__main__":
    main()
