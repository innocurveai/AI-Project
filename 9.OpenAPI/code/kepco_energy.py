"""
한전 빅데이터 Open API 10종을 활용하여 계통연계 타당성, 전력 수급 구조,
신재생에너지 시장을 분석하고 GPT-4o-mini 기반 컨설팅 리포트를 자동 생성한다.
"""

import io
import os
from datetime import datetime, timedelta
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import openai
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
from dotenv import load_dotenv

matplotlib.use("Agg")
plt.rcParams["font.family"] = "Malgun Gothic"
plt.rcParams["axes.unicode_minus"] = False

# ══════════════════════════════════════════════════════════════
# 환경 변수
# ══════════════════════════════════════════════════════════════
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=ENV_PATH)

def _get_secret(key: str) -> str:
    """Read secret from Streamlit secrets first, then environment variables."""
    try:
        value = st.secrets.get(key)
        if value:
            return str(value)
    except Exception:
        pass
    return os.getenv(key, "")


OPENAI_API_KEY = _get_secret("OPENAI_API_KEY")
KEPCO_API_KEY = _get_secret("KEPCO_API_KEY")

KEPCO_BASE = "https://bigdata.kepco.co.kr/openapi/v1"
LOGO_PATH = Path(__file__).resolve().parents[2] / "logo.png"

# ══════════════════════════════════════════════════════════════
# AI 시스템 프롬프트
# ══════════════════════════════════════════════════════════════
GRID_SYSTEM_PROMPT = """당신은 한국전력 출신 20년 경력의 배전계획 전문가입니다.
아래에 제공되는 분산전원 연계정보와 신재생에너지 현황 데이터를 분석하여
계통연계 타당성 소견을 작성하세요.

소견 구조:
1. **변전소 여유용량 현황**: 여유가 있는 변전소와 포화에 가까운 변전소를 구분
2. **배전선로(DL) 분석**: 포화율이 높은 DL을 식별하고 위험도를 평가
3. **신재생 밀집도**: 해당 지역의 기 연계 신재생 발전기 밀집도 평가
4. **연계 추천**: 신규 발전기 연계 시 추천 변전소/DL과 그 근거
5. **추가 검토 필요사항**: 전용 선로 인출, 계통 보강, PSS/E 해석 필요 여부

작성 규칙:
- 용량은 kW 단위로 표기
- Markdown 형식
- 데이터가 없는 항목은 "데이터 없음"으로 표기하고 분석에서 제외"""

PROFILE_SYSTEM_PROMPT = """당신은 에너지 시장 분석 전문가입니다.
아래에 제공되는 전력사용량 데이터를 분석하여 해당 지역의 전력 수급 특성을 요약하세요.

분석 구조:
1. **수요 구조**: 계약종별(주택/산업/일반 등) 비중과 특징
2. **산업 분석**: 주요 전력 소비 산업과 그 비중
3. **성장 추세**: 신설/증설이 활발한 산업과 해지가 많은 산업
4. **RE100 잠재력**: 제조업 비중이 높은 경우 RE100 수요 잠재력 평가
5. **사업 기회**: 이 수요 구조에서 제안할 수 있는 사업

작성 규칙:
- 전력사용량은 MWh 또는 GWh 단위로 환산
- Markdown 형식"""

RENEW_SYSTEM_PROMPT = """당신은 신재생에너지 시장 전략가입니다.
아래에 제공되는 신재생에너지 계약현황과 계통 여유용량 데이터를 분석하세요.

분석 구조:
1. **발전원별 분포**: 태양광 편중도, 풍력/ESS 등 다양성 평가
2. **시장 포화도**: 설치 밀집 지역 vs 미개발 지역 식별
3. **계통 연계 가능성**: 여유용량 대비 신재생 설치 비율로 추가 연계 여력 평가
4. **PSS/E 해석 시사점**: 계통 해석 시 주의할 발전기 밀집 구간
5. **전략 권고**: 태양광+ESS 패키지, 풍력, 연료전지 등 추천 사업 방향

작성 규칙:
- 용량은 kW 또는 MW 단위
- Markdown 형식"""

CONSULTING_SYSTEM_PROMPT = """당신은 수석 전력계통 컨설턴트이며,
발송배전기술사 자격을 보유한 20년 경력의 전문가입니다.
아래의 한전 빅데이터 분석 결과를 종합하여 고객사에 제출할 컨설팅 리포트를 작성하세요.

리포트 구조:
1. **대상지역 개요**: 위치, 전력 수급 특성 요약
2. **계통연계 현황**: 변전소/DL 여유용량, 연계 가능성 종합 판단
3. **신재생에너지 현황**: 기 설치 현황, 발전원별 분포, 포화도
4. **전력 수요 분석**: 계약종별/산업별 수요 구조, 성장 추세
5. **PSS/E 해석 사전 검토**: 필요한 해석 범위, 예상 이슈
6. **사업 기회 및 권고사항**:
   - 계통연계 방안 (추천 변전소/DL)
   - RE100/ESS/태양광 패키지 등 연계 사업
   - 전력계통 영향평가 수행 시 고려사항
7. **종합 의견**: 2~3문장의 전략적 결론

작성 규칙:
- 전문 용어를 사용하되 고객이 이해할 수 있도록 부연
- 용량은 kW/MW, 전력사용량은 MWh/GWh 단위
- Markdown 형식"""


# ══════════════════════════════════════════════════════════════
# 유틸리티
# ══════════════════════════════════════════════════════════════
def safe_num(val) -> float:
    """빈 문자열·None·콤마 등을 안전하게 float으로 변환한다."""
    if val is None or str(val).strip() in ("", "-"):
        return 0.0
    try:
        return float(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        return 0.0


def fmt_kw(val: float) -> str:
    """kW 값을 읽기 쉬운 문자열로 변환한다."""
    if abs(val) >= 1_000:
        return f"{val / 1_000:,.1f} MW"
    return f"{val:,.0f} kW"


def fmt_kwh(val: float) -> str:
    """kWh 값을 MWh/GWh로 변환한다."""
    if abs(val) >= 1_000_000:
        return f"{val / 1_000_000:,.2f} GWh"
    if abs(val) >= 1_000:
        return f"{val / 1_000:,.1f} MWh"
    return f"{val:,.0f} kWh"


def fmt_won(val: float) -> str:
    """원 단위를 억 원 또는 만 원으로 변환한다."""
    if abs(val) >= 100_000_000:
        return f"{val / 100_000_000:,.1f}억 원"
    if abs(val) >= 10_000:
        return f"{val / 10_000:,.0f}만 원"
    return f"{val:,.0f}원"


# ══════════════════════════════════════════════════════════════
# KEPCO API 공통 호출
# ══════════════════════════════════════════════════════════════
def _call_kepco(endpoint: str, params: dict) -> list[dict]:
    """한전 Open API 공통 호출 함수. None 값 파라미터는 제거한다."""
    params["apiKey"] = KEPCO_API_KEY
    params["returnType"] = "json"
    params = {k: v for k, v in params.items() if v is not None}
    try:
        resp = requests.get(f"{KEPCO_BASE}/{endpoint}", params=params, timeout=20)
        if resp.status_code == 404:
            st.warning(f"데이터가 없습니다 ({endpoint}). 조회 연도·지역을 변경해 보세요.")
            return []
        resp.raise_for_status()
        body = resp.json()
        return body.get("data") or body.get("totData") or []
    except requests.RequestException as e:
        msg = str(e)
        if "apiKey=" in msg:
            msg = msg[: msg.index("apiKey=")] + "apiKey=***"
        st.warning(f"API 호출 실패 ({endpoint}): {msg}")
        return []
    except (ValueError, KeyError):
        st.warning(f"API 응답 파싱 실패 ({endpoint})")
        return []


# ══════════════════════════════════════════════════════════════
# 공통코드 로딩 (캐싱)
# ══════════════════════════════════════════════════════════════
@st.cache_data(ttl=86400, show_spinner="지역코드 로딩 중...")
def load_all_codes() -> dict:
    """법정동·일반 시도/시군구 코드를 모두 로딩하여 dict로 반환한다."""
    lgldng_metros = _call_kepco("commonCode.do", {"codeTy": "lglDngMetroCd"})
    lgldng_cities = _call_kepco("commonCode.do", {"codeTy": "lglDngCityCd"})
    regular_metros = _call_kepco("commonCode.do", {"codeTy": "metroCd"})
    regular_cities = _call_kepco("commonCode.do", {"codeTy": "cityCd"})
    return {
        "lgldng_metros": lgldng_metros,
        "lgldng_cities": lgldng_cities,
        "regular_metros": regular_metros,
        "regular_cities": regular_cities,
    }


def build_region_info(codes: dict, metro_name: str, city_name: str | None) -> dict:
    """선택된 지역의 법정동·일반 코드를 모두 포함하는 dict를 만든다."""
    metro_lgldng = next(
        (m["code"] for m in codes["lgldng_metros"] if m["codeNm"] == metro_name), None
    )
    metro_regular = next(
        (m["code"] for m in codes["regular_metros"] if m["codeNm"] == metro_name), None
    )

    city_lgldng = None
    city_regular = None
    if city_name:
        city_lgldng = next(
            (c["code"] for c in codes["lgldng_cities"]
             if c["codeNm"] == city_name and c.get("uppoCd") == metro_lgldng),
            None,
        )
        city_regular = next(
            (c["code"] for c in codes["regular_cities"]
             if c["codeNm"] == city_name and c.get("uppoCd") == metro_regular),
            None,
        )

    return {
        "metro_name": metro_name,
        "city_name": city_name,
        "metro_lgldng": metro_lgldng,
        "metro_regular": metro_regular,
        "city_lgldng": city_lgldng,
        "city_regular": city_regular,
    }


# ══════════════════════════════════════════════════════════════
# 개별 API 호출 함수
# ══════════════════════════════════════════════════════════════
def fetch_dispersed_generation(region: dict) -> list[dict]:
    """API 12 — 분산전원 연계정보."""
    return _call_kepco("dispersedGeneration.do", {
        "metroCd": region["metro_lgldng"],
        "cityCd": region["city_lgldng"],
    })


def fetch_renew_energy(year: str, region: dict) -> list[dict]:
    """API 8 — 신재생에너지 계약현황.
    metroCd를 보내면 404가 발생하는 API 특성이 있어 전체 조회 후 클라이언트에서 필터링한다.
    """
    all_data = _call_kepco("renewEnergy.do", {"year": year})
    metro_name = region.get("metro_name", "")
    if not metro_name or not all_data:
        return all_data
    return [d for d in all_data if metro_name in d.get("metro", "")]


def fetch_contract_usage(year: str, month: str, region: dict) -> list[dict]:
    """API 1 — 계약종별 전력사용량."""
    return _call_kepco("powerUsage/contractType.do", {
        "year": year, "month": month,
        "metroCd": region["metro_lgldng"],
        "cityCd": region["city_lgldng"],
    })


def fetch_industry_usage(year: str, month: str, region: dict) -> list[dict]:
    """API 2 — 산업분류별 전력사용량."""
    return _call_kepco("powerUsage/industryType.do", {
        "year": year, "month": month,
        "metroCd": region["metro_lgldng"],
        "cityCd": region["city_lgldng"],
    })


def fetch_house_avg(year: str, month: str, region: dict) -> list[dict]:
    """API 4 — 가구평균 전력사용량."""
    return _call_kepco("powerUsage/houseAve.do", {
        "year": year, "month": month,
        "metroCd": region["metro_lgldng"],
        "cityCd": region["city_lgldng"],
    })


def fetch_customer_change(year: str, month: str, region: dict) -> list[dict]:
    """API 5 — 산업분류별 전기사용고객 증감."""
    return _call_kepco("change/custNum/industryType.do", {
        "year": year, "month": month,
        "metroCd": region["metro_lgldng"],
        "cityCd": region["city_lgldng"],
    })


def fetch_ev_charge(region: dict) -> list[dict]:
    """API 7 — 전기차충전소 설치현황."""
    return _call_kepco("EVcharge.do", {
        "metroCd": region["metro_regular"],
        "cityCd": region["city_regular"],
    })


def fetch_elect_contract(begin_date: str, end_date: str) -> list[dict]:
    """API 10 — 전자입찰 계약정보."""
    return _call_kepco("electContract.do", {
        "noticeBeginDate": begin_date,
        "noticeEndDate": end_date,
    })


# ══════════════════════════════════════════════════════════════
# 데이터 가공
# ══════════════════════════════════════════════════════════════
def _calc_saturation(connected: float, spare: float, rated: float) -> float:
    """포화율(%)을 계산한다. rated(정격)가 0이면 누적+여유로 추정한다.
    여유용량 데이터가 없으면(spare==0, rated==0) -1을 반환하여 '데이터 없음'을 표시한다.
    """
    if rated > 0:
        return round(connected / rated * 100, 1)
    if spare > 0:
        return round(connected / (connected + spare) * 100, 1)
    if connected > 0:
        return -1.0
    return 0.0


def build_substation_summary(raw: list[dict]) -> pd.DataFrame:
    """분산전원 연계정보를 변전소 단위로 집계한다."""
    if not raw:
        return pd.DataFrame()
    rows = []
    seen = set()
    for item in raw:
        key = item.get("substCd", "")
        if key in seen:
            continue
        seen.add(key)
        rated = safe_num(item.get("jsSubstPwr"))
        connected = safe_num(item.get("substPwr"))
        spare = safe_num(item.get("vol1"))
        estimated = rated if rated > 0 else (connected + spare)
        rows.append({
            "변전소코드": key,
            "변전소명": item.get("substNm", ""),
            "추정용량(kW)": estimated,
            "누적연계(kW)": connected,
            "여유용량(kW)": spare,
            "포화율(%)": _calc_saturation(connected, spare, rated),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["비고"] = df["포화율(%)"].apply(lambda x: "여유용량 데이터 없음" if x < 0 else "")
    return df


def build_dl_detail(raw: list[dict]) -> pd.DataFrame:
    """분산전원 연계정보를 DL(배전선로) 단위로 정리한다."""
    if not raw:
        return pd.DataFrame()
    rows = []
    for item in raw:
        rated = safe_num(item.get("jsDlPwr"))
        connected = safe_num(item.get("dlPwr"))
        spare = safe_num(item.get("vol3"))
        estimated = rated if rated > 0 else (connected + spare)
        rows.append({
            "변전소명": item.get("substNm", ""),
            "변압기번호": item.get("mtrNo", ""),
            "DL코드": item.get("dlCd", ""),
            "DL명": item.get("dlNm", ""),
            "추정용량(kW)": estimated,
            "DL누적연계(kW)": connected,
            "DL여유용량(kW)": spare,
            "포화율(%)": _calc_saturation(connected, spare, rated),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["비고"] = df["포화율(%)"].apply(lambda x: "여유용량 데이터 없음" if x < 0 else "")
        df = df.sort_values("포화율(%)", ascending=False).reset_index(drop=True)
    return df


def build_renew_df(raw: list[dict]) -> pd.DataFrame:
    """신재생에너지 계약현황 데이터를 DataFrame으로 변환한다."""
    if not raw:
        return pd.DataFrame()
    df = pd.DataFrame(raw)
    for col in ("cnt", "capacity", "areaCnt", "areaCapacity"):
        if col in df.columns:
            df[col] = df[col].apply(safe_num)
    return df


def build_contract_df(raw: list[dict]) -> pd.DataFrame:
    """계약종별 전력사용량 데이터를 DataFrame으로 변환한다."""
    if not raw:
        return pd.DataFrame()
    df = pd.DataFrame(raw)
    for col in ("custCnt", "powerUsage", "bill", "unitCost", "cntrPwr"):
        if col in df.columns:
            df[col] = df[col].apply(safe_num)
    return df


def build_industry_df(raw: list[dict]) -> pd.DataFrame:
    """산업분류별 전력사용량 데이터를 DataFrame으로 변환한다.
    API 응답 필드 오타(powerUseage) 처리를 포함한다.
    """
    if not raw:
        return pd.DataFrame()
    df = pd.DataFrame(raw)
    if "powerUseage" in df.columns and "powerUsage" not in df.columns:
        df = df.rename(columns={"powerUseage": "powerUsage"})
    for col in ("custCnt", "powerUsage", "bill", "unitCost"):
        if col in df.columns:
            df[col] = df[col].apply(safe_num)
    return df


def build_house_df(raw: list[dict]) -> pd.DataFrame:
    """가구평균 전력사용량 데이터를 DataFrame으로 변환한다."""
    if not raw:
        return pd.DataFrame()
    df = pd.DataFrame(raw)
    if "powerUseage" in df.columns and "powerUsage" not in df.columns:
        df = df.rename(columns={"powerUseage": "powerUsage"})
    for col in ("houseCnt", "powerUsage", "bill"):
        if col in df.columns:
            df[col] = df[col].apply(safe_num)
    return df


def build_cust_change_df(raw: list[dict]) -> pd.DataFrame:
    """산업분류별 전기사용고객 증감 데이터를 DataFrame으로 변환한다."""
    if not raw:
        return pd.DataFrame()
    df = pd.DataFrame(raw)
    for col in ("new", "expansion", "cancel"):
        if col in df.columns:
            df[col] = df[col].apply(safe_num)
    if "new" in df.columns and "cancel" in df.columns:
        df["순증감"] = df["new"] + df["expansion"] - df["cancel"]
    return df


# ══════════════════════════════════════════════════════════════
# AI 분석 (스트리밍)
# ══════════════════════════════════════════════════════════════
def stream_analysis(system_prompt: str, user_data: str):
    """GPT-4o-mini에게 데이터를 전달하고 스트리밍 응답을 반환한다."""
    client = openai.OpenAI(api_key=OPENAI_API_KEY)
    stream = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0.3,
        stream=True,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_data},
        ],
    )
    for chunk in stream:
        text = chunk.choices[0].delta.content
        if text:
            yield text


# ══════════════════════════════════════════════════════════════
# DOCX 보고서 생성
# ══════════════════════════════════════════════════════════════
def _add_heading(doc: Document, text: str, level: int = 1) -> None:
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.color.rgb = RGBColor(0x1A, 0x56, 0xDB)


def _add_df_table(doc: Document, df: pd.DataFrame, max_rows: int = 30) -> None:
    """DataFrame을 Word 테이블로 삽입한다."""
    if df.empty:
        doc.add_paragraph("해당 데이터 없음")
        return
    display_df = df.head(max_rows)
    table = doc.add_table(rows=1 + len(display_df), cols=len(display_df.columns))
    table.style = "Light Grid Accent 1"
    for j, col_name in enumerate(display_df.columns):
        table.rows[0].cells[j].text = str(col_name)
    for i, (_, row) in enumerate(display_df.iterrows()):
        for j, val in enumerate(row):
            cell = table.rows[i + 1].cells[j]
            cell.text = str(val) if pd.notna(val) else ""


def create_report_docx(region: dict, analysis_text: str,
                       subst_df: pd.DataFrame | None = None,
                       renew_df: pd.DataFrame | None = None,
                       contract_df: pd.DataFrame | None = None) -> bytes:
    """종합 컨설팅 리포트를 DOCX로 생성한다."""
    doc = Document()

    style = doc.styles["Normal"]
    style.font.name = "맑은 고딕"
    style.font.size = Pt(10)

    title = doc.add_heading("전력계통 사업 인텔리전스 보고서", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in title.runs:
        run.font.color.rgb = RGBColor(0x1A, 0x56, 0xDB)

    meta_lines = [
        f"대상 지역: {region['metro_name']} {region.get('city_name') or '전체'}",
        f"작성일: {datetime.now().strftime('%Y년 %m월 %d일')}",
        "작성: 전력계통 사업 인텔리전스 시스템",
    ]
    for line in meta_lines:
        p = doc.add_paragraph(line)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_page_break()

    if subst_df is not None and not subst_df.empty:
        _add_heading(doc, "변전소 여유용량 현황", level=1)
        _add_df_table(doc, subst_df)
        doc.add_paragraph("")

    if renew_df is not None and not renew_df.empty:
        _add_heading(doc, "신재생에너지 현황", level=1)
        cols = [c for c in ("genSrc", "metro", "city", "cnt", "capacity") if c in renew_df.columns]
        _add_df_table(doc, renew_df[cols].head(20))
        doc.add_paragraph("")

    if contract_df is not None and not contract_df.empty:
        _add_heading(doc, "계약종별 전력사용량", level=1)
        cols = [c for c in ("metro", "city", "cntr", "custCnt", "powerUsage", "bill") if c in contract_df.columns]
        _add_df_table(doc, contract_df[cols].head(20))
        doc.add_paragraph("")

    _add_heading(doc, "AI 종합 분석", level=1)
    for line in analysis_text.split("\n"):
        doc.add_paragraph(line)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════
# Tab 1: 계통연계 타당성 검토
# ══════════════════════════════════════════════════════════════
def render_tab_grid(region: dict, year: str) -> None:
    st.header("계통연계 타당성 검토")
    st.caption("변전소·변압기·배전선로(DL) 여유용량을 조회하여 신규 발전기 연계 가능성을 판단합니다.")

    if st.button("분석 시작", key="btn_grid", type="primary", use_container_width=True):
        with st.spinner("분산전원 연계정보 조회 중..."):
            grid_raw = fetch_dispersed_generation(region)
        with st.spinner("신재생에너지 현황 조회 중..."):
            renew_raw = fetch_renew_energy(year, region)
        with st.spinner("EV 충전인프라 조회 중..."):
            ev_raw = fetch_ev_charge(region)

        if not grid_raw:
            st.warning("해당 지역의 분산전원 연계정보가 없습니다. 시군구를 변경해 보세요.")
            return

        subst_df = build_substation_summary(grid_raw)
        dl_df = build_dl_detail(grid_raw)
        renew_df = build_renew_df(renew_raw)

        st.session_state["grid_subst_df"] = subst_df
        st.session_state["grid_dl_df"] = dl_df
        st.session_state["grid_renew_df"] = renew_df

        # ── 변전소 요약 ──
        st.subheader("변전소별 여유용량")
        if not subst_df.empty:
            fig = go.Figure()
            fig.add_trace(go.Bar(
                y=subst_df["변전소명"], x=subst_df["누적연계(kW)"],
                name="누적 연계", orientation="h", marker_color="#ef4444",
            ))
            fig.add_trace(go.Bar(
                y=subst_df["변전소명"], x=subst_df["여유용량(kW)"],
                name="여유용량", orientation="h", marker_color="#22c55e",
            ))
            fig.update_layout(
                barmode="stack", height=max(300, len(subst_df) * 40),
                xaxis_title="용량 (kW)", yaxis_title="",
                legend=dict(orientation="h", yanchor="bottom", y=1.02),
                margin=dict(l=0, r=0, t=30, b=0),
            )
            st.plotly_chart(fig, use_container_width=True)

            display_df = subst_df.copy()
            display_df["포화율(%)"] = display_df["포화율(%)"].apply(
                lambda x: "데이터 없음" if x < 0 else f"{x:.1f}%"
            )
            st.dataframe(display_df, use_container_width=True, hide_index=True)

        # ── DL 상세 ──
        st.subheader("배전선로(DL) 포화율")
        if not dl_df.empty:
            active_dl = dl_df[(dl_df["DL누적연계(kW)"] > 0) & (dl_df["포화율(%)"] >= 0)].head(20)
            if active_dl.empty:
                st.info("연계된 DL이 없습니다. (모든 DL의 누적연계가 0)")
            else:
                colors = ["#ef4444" if r >= 80 else "#f59e0b" if r >= 50 else "#22c55e"
                           for r in active_dl["포화율(%)"]]
                fig2 = go.Figure(go.Bar(
                    y=active_dl["DL명"] + " (" + active_dl["변전소명"] + ")",
                    x=active_dl["포화율(%)"],
                    orientation="h", marker_color=colors,
                    text=[f"{v:.1f}%" for v in active_dl["포화율(%)"]],
                    textposition="outside",
                ))
                fig2.update_layout(
                    height=max(300, len(active_dl) * 35),
                    xaxis_title="포화율 (%)", yaxis_title="",
                    xaxis=dict(range=[0, max(active_dl["포화율(%)"].max() * 1.2, 10)]),
                    margin=dict(l=0, r=0, t=10, b=0),
                )
                st.plotly_chart(fig2, use_container_width=True)
            no_data_count = (dl_df["포화율(%)"] < 0).sum()
            if no_data_count > 0:
                st.caption(f"⚠️ {no_data_count}개 DL은 여유용량 데이터가 없어 포화율을 산출할 수 없습니다.")
            with st.expander(f"DL 전체 데이터 ({len(dl_df)}건)"):
                display_dl = dl_df.copy()
                display_dl["포화율(%)"] = display_dl["포화율(%)"].apply(
                    lambda x: "데이터 없음" if x < 0 else f"{x:.1f}%"
                )
                st.dataframe(display_dl, use_container_width=True, hide_index=True)

        # ── 신재생에너지 현황 ──
        if not renew_df.empty:
            st.subheader("해당 지역 신재생에너지 현황")
            col1, col2, col3 = st.columns(3)
            col1.metric("총 발전기 수", f"{int(renew_df['cnt'].sum()):,}개")
            col2.metric("총 발전용량", fmt_kw(renew_df["capacity"].sum()))
            col3.metric("발전원 종류", f"{renew_df['genSrc'].nunique()}종")

            by_src = renew_df.groupby("genSrc").agg(
                개수=("cnt", "sum"), 용량=("capacity", "sum")
            ).reset_index().sort_values("용량", ascending=False)
            fig3 = px.pie(by_src, names="genSrc", values="용량",
                          title="발전원별 용량 비중", hole=0.4)
            st.plotly_chart(fig3, use_container_width=True)

        # ── EV 충전소 ──
        if ev_raw:
            with st.expander(f"전기차 충전소 현황 ({len(ev_raw)}개소)"):
                total_rapid = sum(safe_num(e.get("rapidCnt")) for e in ev_raw)
                total_slow = sum(safe_num(e.get("slowCnt")) for e in ev_raw)
                st.markdown(f"- **급속충전기**: {int(total_rapid):,}대 / **완속충전기**: {int(total_slow):,}대")
                st.markdown("*(전기차 충전 부하는 계통 영향평가 시 추가 부하로 고려해야 합니다)*")

        # ── AI 분석 ──
        st.divider()
        st.subheader("AI 계통연계 소견")
        data_text = f"""[대상 지역] {region['metro_name']} {region.get('city_name') or '전체'}

[변전소 현황]
{subst_df.to_string(index=False) if not subst_df.empty else '데이터 없음'}

[DL 상위 포화율]
{dl_df.head(10).to_string(index=False) if not dl_df.empty else '데이터 없음'}

[신재생에너지]
{renew_df.groupby('genSrc').agg(개수=('cnt','sum'), 용량kW=('capacity','sum')).to_string() if not renew_df.empty else '데이터 없음'}"""

        with st.container(border=True):
            try:
                text = st.write_stream(stream_analysis(GRID_SYSTEM_PROMPT, data_text))
                st.session_state["grid_analysis"] = text
            except Exception as e:
                st.error(f"AI 분석 오류: {e}")

        st.success("계통연계 타당성 분석 완료")


# ══════════════════════════════════════════════════════════════
# Tab 2: 지역 전력 수급 프로파일
# ══════════════════════════════════════════════════════════════
def render_tab_profile(region: dict, year: str, month: str) -> None:
    st.header("지역 전력 수급 프로파일")
    st.caption("계약종별·산업분류별 전력사용량과 고객 증감 추이를 분석합니다.")

    if st.button("분석 시작", key="btn_profile", type="primary", use_container_width=True):
        with st.spinner("계약종별 전력사용량 조회 중..."):
            contract_raw = fetch_contract_usage(year, month, region)
        with st.spinner("산업분류별 전력사용량 조회 중..."):
            industry_raw = fetch_industry_usage(year, month, region)
        with st.spinner("가구평균 전력사용량 조회 중..."):
            house_raw = fetch_house_avg(year, month, region)
        with st.spinner("산업별 고객 증감 조회 중..."):
            change_raw = fetch_customer_change(year, month, region)

        contract_df = build_contract_df(contract_raw)
        industry_df = build_industry_df(industry_raw)
        house_df = build_house_df(house_raw)
        change_df = build_cust_change_df(change_raw)

        st.session_state["profile_contract_df"] = contract_df
        st.session_state["profile_industry_df"] = industry_df

        has_data = False

        # ── 핵심 지표 ──
        if not contract_df.empty:
            has_data = True
            total_cust = contract_df["custCnt"].sum()
            total_usage = contract_df["powerUsage"].sum()
            total_bill = contract_df["bill"].sum()
            industrial = contract_df[contract_df["cntr"].str.contains("산업", na=False)]["powerUsage"].sum()
            ind_ratio = industrial / total_usage * 100 if total_usage > 0 else 0

            c1, c2, c3, c4 = st.columns(4)
            c1.metric("총 고객수", f"{int(total_cust):,}호")
            c2.metric("총 전력사용량", fmt_kwh(total_usage))
            c3.metric("총 전기요금", fmt_won(total_bill))
            c4.metric("산업용 비중", f"{ind_ratio:.1f}%")

            st.subheader("계약종별 전력사용량 구성")
            by_cntr = contract_df.groupby("cntr").agg(사용량=("powerUsage", "sum")).reset_index()
            by_cntr = by_cntr.sort_values("사용량", ascending=False)
            fig = px.pie(by_cntr, names="cntr", values="사용량",
                         title=f"{year}년 {month}월 계약종별 비중", hole=0.4)
            st.plotly_chart(fig, use_container_width=True)

            with st.expander("계약종별 상세 데이터"):
                display_cols = ["metro", "city", "cntr", "custCnt", "powerUsage", "bill", "unitCost"]
                show_cols = [c for c in display_cols if c in contract_df.columns]
                st.dataframe(contract_df[show_cols], use_container_width=True, hide_index=True)

        # ── 산업분류별 ──
        if not industry_df.empty:
            has_data = True
            st.subheader("산업분류별 전력사용량 Top 10")
            by_biz = industry_df.groupby("biz").agg(사용량=("powerUsage", "sum")).reset_index()
            top10 = by_biz.sort_values("사용량", ascending=False).head(10)
            fig2 = px.bar(top10, x="사용량", y="biz", orientation="h",
                          title="산업분류별 전력사용량",
                          labels={"biz": "산업분류", "사용량": "전력사용량(kWh)"})
            fig2.update_layout(yaxis=dict(autorange="reversed"),
                               margin=dict(l=0, r=0, t=40, b=0))
            st.plotly_chart(fig2, use_container_width=True)

        # ── 가구평균 ──
        if not house_df.empty:
            has_data = True
            st.subheader("가구평균 전력사용량")
            show = house_df[["metro", "city", "houseCnt", "powerUsage", "bill"]].copy()
            show.columns = ["시도", "시군구", "가구수", "평균사용량(kWh)", "평균요금(원)"]
            st.dataframe(show, use_container_width=True, hide_index=True)

        # ── 고객 증감 ──
        if not change_df.empty:
            has_data = True
            st.subheader("산업별 고객 증감")
            by_biz_chg = change_df.groupby("biz").agg(
                신설=("new", "sum"), 증설=("expansion", "sum"),
                해지=("cancel", "sum"), 순증감=("순증감", "sum"),
            ).reset_index().sort_values("순증감", ascending=False)

            fig3 = go.Figure()
            fig3.add_trace(go.Bar(x=by_biz_chg["biz"], y=by_biz_chg["신설"],
                                  name="신설", marker_color="#22c55e"))
            fig3.add_trace(go.Bar(x=by_biz_chg["biz"], y=by_biz_chg["증설"],
                                  name="증설", marker_color="#3b82f6"))
            fig3.add_trace(go.Bar(x=by_biz_chg["biz"], y=-by_biz_chg["해지"],
                                  name="해지", marker_color="#ef4444"))
            fig3.update_layout(
                barmode="relative", title="산업별 고객 증감 현황",
                xaxis_title="", yaxis_title="건수",
                height=400, margin=dict(l=0, r=0, t=40, b=0),
            )
            st.plotly_chart(fig3, use_container_width=True)

            with st.expander("고객 증감 상세"):
                st.dataframe(by_biz_chg, use_container_width=True, hide_index=True)

        if not has_data:
            st.warning("해당 조건의 전력사용량 데이터가 없습니다. 연도·월 또는 지역을 변경해 보세요.")
            return

        # ── AI 분석 ──
        st.divider()
        st.subheader("AI 전력 수급 인사이트")
        data_text = f"""[대상 지역] {region['metro_name']} {region.get('city_name') or '전체'} ({year}년 {month}월)

[계약종별 전력사용량]
{contract_df.to_string(index=False) if not contract_df.empty else '데이터 없음'}

[산업분류별 전력사용량 Top 10]
{industry_df.groupby('biz').agg(사용량=('powerUsage','sum')).sort_values('사용량',ascending=False).head(10).to_string() if not industry_df.empty else '데이터 없음'}

[가구평균 전력사용량]
{house_df.to_string(index=False) if not house_df.empty else '데이터 없음'}

[고객 증감]
{change_df.groupby('biz').agg(신설=('new','sum'),증설=('expansion','sum'),해지=('cancel','sum')).to_string() if not change_df.empty else '데이터 없음'}"""

        with st.container(border=True):
            try:
                text = st.write_stream(stream_analysis(PROFILE_SYSTEM_PROMPT, data_text))
                st.session_state["profile_analysis"] = text
            except Exception as e:
                st.error(f"AI 분석 오류: {e}")

        st.success("전력 수급 프로파일 분석 완료")


# ══════════════════════════════════════════════════════════════
# Tab 3: 신재생에너지 시장 분석
# ══════════════════════════════════════════════════════════════
def render_tab_renew(region: dict, year: str) -> None:
    st.header("신재생에너지 시장 분석")
    st.caption("지역별 발전원 분포, 시장 포화도를 분석하고 PSS/E 기초 데이터를 생성합니다.")

    if st.button("분석 시작", key="btn_renew", type="primary", use_container_width=True):
        with st.spinner("신재생에너지 현황 조회 중..."):
            renew_raw = fetch_renew_energy(year, region)

        if not renew_raw:
            st.warning("해당 연도/지역의 신재생에너지 데이터가 없습니다.")
            return

        renew_df = build_renew_df(renew_raw)
        st.session_state["renew_market_df"] = renew_df

        # ── 핵심 지표 ──
        c1, c2, c3 = st.columns(3)
        c1.metric("총 발전기", f"{int(renew_df['cnt'].sum()):,}개")
        c2.metric("총 발전용량", fmt_kw(renew_df["capacity"].sum()))
        c3.metric("발전원 수", f"{renew_df['genSrc'].nunique()}종")

        # ── 발전원별 분포 ──
        st.subheader("발전원별 설치 현황")
        by_src = renew_df.groupby("genSrc").agg(
            발전기수=("cnt", "sum"), 용량kW=("capacity", "sum")
        ).reset_index().sort_values("용량kW", ascending=False)

        col_l, col_r = st.columns(2)
        with col_l:
            fig = px.pie(by_src, names="genSrc", values="용량kW",
                         title="발전원별 용량 비중", hole=0.4)
            st.plotly_chart(fig, use_container_width=True)
        with col_r:
            fig2 = px.bar(by_src, x="genSrc", y="발전기수",
                          title="발전원별 발전기 수", color="genSrc")
            fig2.update_layout(showlegend=False, margin=dict(l=0, r=0, t=40, b=0))
            st.plotly_chart(fig2, use_container_width=True)

        # ── 시군구별 Top 10 ──
        st.subheader("시군구별 발전용량 Top 10")
        by_city = renew_df.groupby("city").agg(
            용량kW=("capacity", "sum"), 발전기수=("cnt", "sum")
        ).reset_index().sort_values("용량kW", ascending=False).head(10)

        fig3 = px.bar(by_city, x="용량kW", y="city", orientation="h",
                      title="시군구별 총 발전용량",
                      labels={"city": "시군구", "용량kW": "발전용량(kW)"})
        fig3.update_layout(yaxis=dict(autorange="reversed"),
                           margin=dict(l=0, r=0, t=40, b=0))
        st.plotly_chart(fig3, use_container_width=True)

        # ── 시군구×발전원 히트맵 ──
        st.subheader("시군구별 발전원 분포")
        pivot = renew_df.pivot_table(
            index="city", columns="genSrc", values="capacity",
            aggfunc="sum", fill_value=0,
        )
        if not pivot.empty:
            fig4 = px.imshow(pivot, aspect="auto",
                             title="시군구×발전원 용량(kW) 히트맵",
                             labels=dict(x="발전원", y="시군구", color="용량(kW)"),
                             color_continuous_scale="YlOrRd")
            fig4.update_layout(height=max(400, len(pivot) * 25))
            st.plotly_chart(fig4, use_container_width=True)

        # ── PSS/E 데이터 다운로드 ──
        st.subheader("PSS/E 기초 데이터 다운로드")
        psse_df = renew_df[["genSrc", "metro", "city", "cnt", "capacity"]].copy()
        psse_df.columns = ["발전원", "시도", "시군구", "발전기수", "발전용량(kW)"]

        csv_bytes = psse_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            "CSV 다운로드 (PSS/E 입력용)",
            data=csv_bytes,
            file_name=f"신재생에너지_{region['metro_name']}_{year}.csv",
            mime="text/csv",
            use_container_width=True,
        )
        with st.expander("데이터 미리보기"):
            st.dataframe(psse_df, use_container_width=True, hide_index=True)

        # ── AI 분석 ──
        st.divider()
        st.subheader("AI 신재생에너지 시장 분석")

        grid_subst = st.session_state.get("grid_subst_df")
        grid_info = grid_subst.to_string(index=False) if grid_subst is not None and not grid_subst.empty else "Tab1 미분석"

        data_text = f"""[대상 지역] {region['metro_name']} {region.get('city_name') or '전체'} ({year}년)

[발전원별 현황]
{by_src.to_string(index=False)}

[시군구별 Top 10 발전용량]
{by_city.to_string(index=False)}

[변전소 여유용량 (Tab1 데이터)]
{grid_info}"""

        with st.container(border=True):
            try:
                text = st.write_stream(stream_analysis(RENEW_SYSTEM_PROMPT, data_text))
                st.session_state["renew_analysis"] = text
            except Exception as e:
                st.error(f"AI 분석 오류: {e}")

        st.success("신재생에너지 시장 분석 완료")


# ══════════════════════════════════════════════════════════════
# Tab 4: AI 종합 컨설팅 리포트
# ══════════════════════════════════════════════════════════════
def render_tab_report(region: dict, year: str, month: str) -> None:
    st.header("AI 종합 컨설팅 리포트")
    st.caption("Tab 1~3의 분석 결과를 종합하여 관점의 전문 리포트를 생성합니다.")

    available = []
    if st.session_state.get("grid_analysis"):
        available.append("계통연계 타당성 (Tab 1)")
    if st.session_state.get("profile_analysis"):
        available.append("전력 수급 프로파일 (Tab 2)")
    if st.session_state.get("renew_analysis"):
        available.append("신재생에너지 시장 (Tab 3)")

    if available:
        st.info(f"수집된 분석 데이터: {', '.join(available)}")
    else:
        st.warning("먼저 Tab 1~3에서 최소 1개 이상 분석을 실행해 주세요.")

    # ── 입찰 정보 (보조) ──
    with st.expander("한전 그룹사 최근 입찰 정보 조회"):
        col_d1, col_d2 = st.columns(2)
        default_end = datetime.now()
        default_begin = default_end - timedelta(days=30)
        with col_d1:
            bid_begin = st.date_input("조회 시작일", value=default_begin, key="bid_begin")
        with col_d2:
            bid_end = st.date_input("조회 종료일", value=default_end, key="bid_end")

        if st.button("입찰 조회", key="btn_bid"):
            with st.spinner("전자입찰 정보 조회 중..."):
                bid_raw = fetch_elect_contract(
                    bid_begin.strftime("%Y%m%d"),
                    bid_end.strftime("%Y%m%d"),
                )
            if bid_raw:
                bid_df = pd.DataFrame(bid_raw)
                show_cols = [c for c in ("name", "companyId", "noticeDate",
                                         "bidAttendReqCloseDatetime", "progressState",
                                         "presumedPrice", "competitionType") if c in bid_df.columns]
                st.dataframe(bid_df[show_cols] if show_cols else bid_df,
                             use_container_width=True, hide_index=True)
                st.session_state["bid_data"] = bid_raw
            else:
                st.info("해당 기간의 입찰 정보가 없습니다.")

    st.divider()

    if st.button("종합 리포트 생성", key="btn_report", type="primary", use_container_width=True):
        if not available:
            st.error("분석 데이터가 없습니다. Tab 1~3에서 먼저 분석을 실행하세요.")
            return

        sections = [f"[대상 지역] {region['metro_name']} {region.get('city_name') or '전체'} ({year}년 {month}월)\n"]

        if st.session_state.get("grid_analysis"):
            sections.append(f"[계통연계 분석 결과]\n{st.session_state['grid_analysis']}")
        if st.session_state.get("profile_analysis"):
            sections.append(f"[전력 수급 분석 결과]\n{st.session_state['profile_analysis']}")
        if st.session_state.get("renew_analysis"):
            sections.append(f"[신재생에너지 분석 결과]\n{st.session_state['renew_analysis']}")

        bid_data = st.session_state.get("bid_data")
        if bid_data:
            bid_names = [b.get("name", "") for b in bid_data[:10]]
            sections.append(f"[최근 입찰 건명]\n" + "\n".join(f"- {n}" for n in bid_names))

        data_text = "\n\n".join(sections)

        st.subheader("AI 종합 분석")
        with st.container(border=True):
            try:
                analysis_text = st.write_stream(
                    stream_analysis(CONSULTING_SYSTEM_PROMPT, data_text)
                )
                st.session_state["full_analysis"] = analysis_text
            except Exception as e:
                st.error(f"AI 분석 오류: {e}")
                analysis_text = ""

        if analysis_text:
            st.divider()
            docx_bytes = create_report_docx(
                region=region,
                analysis_text=analysis_text,
                subst_df=st.session_state.get("grid_subst_df"),
                renew_df=st.session_state.get("grid_renew_df"),
                contract_df=st.session_state.get("profile_contract_df"),
            )
            city_label = region.get("city_name") or "전체"
            st.download_button(
                "Word 보고서 다운로드 (.docx)",
                data=docx_bytes,
                file_name=f"전력계통_컨설팅_{region['metro_name']}_{city_label}_{year}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                use_container_width=True,
            )
            st.success("종합 컨설팅 리포트 생성 완료")


# ══════════════════════════════════════════════════════════════
# 사이드바 & 메인
# ══════════════════════════════════════════════════════════════
def render_sidebar(codes: dict) -> tuple[dict, str, str]:
    """사이드바를 렌더링하고 (region, year, month) 튜플을 반환한다."""
    with st.sidebar:
        st.markdown("## 분석 설정")

        metro_names = [m["codeNm"] for m in codes["lgldng_metros"]]
        if not metro_names:
            st.error("시도 코드를 불러올 수 없습니다. API 키를 확인해 주세요.")
            st.stop()

        selected_metro = st.selectbox("시도", metro_names)

        metro_lgldng_code = next(
            m["code"] for m in codes["lgldng_metros"] if m["codeNm"] == selected_metro
        )
        available_cities = [
            c for c in codes["lgldng_cities"]
            if c.get("uppoCd") == metro_lgldng_code
        ]
        city_names = [c["codeNm"] for c in available_cities]
        city_options = ["전체"] + city_names
        selected_city = st.selectbox("시군구", city_options)
        city_name = selected_city if selected_city != "전체" else None

        st.divider()

        current_year = datetime.now().year
        year_options = [str(y) for y in range(current_year, 2018, -1)]
        selected_year = st.selectbox("분석 연도", year_options, index=2)
        month_options = [f"{m:02d}" for m in range(1, 13)]
        selected_month = st.selectbox("분석 월", month_options, index=max(0, datetime.now().month - 2))

        st.divider()
        st.markdown("#### 사용 방법")
        st.markdown(
            "1. 시도·시군구를 선택하세요\n"
            "2. 각 탭에서 **분석 시작**을 클릭하세요\n"
            "3. Tab 4에서 **종합 리포트**를 생성하세요\n"
            "4. Word 보고서를 다운로드할 수 있습니다"
        )
        st.divider()
        st.caption("데이터 출처: 한전 빅데이터 포털 (bigdata.kepco.co.kr)")

    region = build_region_info(codes, selected_metro, city_name)
    return region, selected_year, selected_month


def main() -> None:
    st.set_page_config(
        page_title="전력계통 사업 인텔리전스",
        page_icon="⚡",
        layout="wide",
    )

    if not KEPCO_API_KEY:
        st.error(f"KEPCO_API_KEY가 설정되지 않았습니다. .env 파일({ENV_PATH})에 키를 추가해 주세요.")
        st.stop()
    if not OPENAI_API_KEY:
        st.error(f"OPENAI_API_KEY가 설정되지 않았습니다. .env 파일({ENV_PATH})에 키를 추가해 주세요.")
        st.stop()

    codes = load_all_codes()
    region, year, month = render_sidebar(codes)

    if LOGO_PATH.exists():
        col_logo, col_title = st.columns([1, 4])
        with col_logo:
            st.image(str(LOGO_PATH), width=160)
        with col_title:
            st.markdown(
                "<h1 style='margin-bottom:0;'>전력계통 사업 인텔리전스</h1>"
                "<p style='color:#6b7280; margin-top:0;'>"
                "한전 빅데이터 기반 계통 분석 도구</p>",
                unsafe_allow_html=True,
            )
    else:
        st.markdown(
            "<h1>전력계통 사업 인텔리전스</h1>"
            "<p style='color:#6b7280;'>"
            "한전 빅데이터 기반 계통 분석 도구</p>",
            unsafe_allow_html=True,
        )

    tab1, tab2, tab3, tab4 = st.tabs([  
        "계통연계 타당성",
        "전력 수급 프로파일",
        "신재생에너지 시장",
        "종합 컨설팅 리포트",
    ])

    with tab1:
        render_tab_grid(region, year)
    with tab2:
        render_tab_profile(region, year, month)
    with tab3:
        render_tab_renew(region, year)
    with tab4:
        render_tab_report(region, year, month)


if __name__ == "__main__":
    main()
