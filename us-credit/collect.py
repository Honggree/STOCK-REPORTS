#!/usr/bin/env python3
"""미국 매크로·신용환경(#macro/us) 금리·신용·유가·고용·달러 자동 수집기.

- 미 국채 2년·10년: 미 재무부 Daily Treasury Par Yield Curve Rates CSV(미국 정부 저작물).
- 회사채 신용스프레드·초과 채권 프리미엄: 연준 FEDS Notes의 GZ spread / EBP 월간 CSV.
- 기준금리: 같은 저장소의 us-macro/data.json(연준 FOMC 성명 원문에서 수집)의 현재 결정.
- WTI·브렌트 현물 유가: 미 에너지정보청(EIA) 일간 현물가격 표(미국 정부 저작물). EIA는 주 1회(보통 수요일) 갱신한다.
- 고용: BLS 공개 API의 비농업 고용(CES0000000001)·실업률(LNS14000000) 월간, 노동부 ETA 539 주별 신규 실업수당 청구
  (주별 합계 · 계절조정 전이라 화면은 전년 같은 주와 비교).
- 10년 실질금리: 미 재무부 Daily Treasury Real Yield Curve(물가연동국채) 일간. 기대인플레이션은 화면에서 명목−실질로 계산.
- 금융 스트레스: 미 재무부 금융조사국(OFR) Financial Stress Index 일간(신용·주식 가치·안전자산·자금조달·변동성 구성).
- 달러: 연준 H.10 광의 달러지수(명목, 일간).
- 물가(2026-12-14 확장): BLS CPI 지수(계절조정·비계절조정, 4년치 · 헤드라인·근원·주거비·에너지·에너지 상품·휘발유·연료유·IT 상품·컴퓨터)와
  BLS 생산자물가(최종수요·근원) 지수를 같은 요청으로 받고, 계절조정 지수의 처음 확인 값을 보관한다. 항목 비중은 BLS 상대 중요도 표(수기).
- 정제유: EIA 뉴욕항 초저유황 경유·일반 휘발유 일간 현물(약 3년치).
- ISM 제조업: PR Newswire 배포 원문에서 PMI·신규 주문·생산·재고·고객 재고·가격·수주잔고 · 최근 36개월(과거 목록 페이지에서 한 번 보충).
- 산업생산: 연준 G.17 현재 발표문 첫 문장의 전월비(당월·직전월).
- S&P 500 등 주가지수는 지수사 저작물이라 자동 수집·재배포하지 않는다(화면은 출처를 밝힌 수동 입력).
- 30년 고정 주택대출(Freddie Mac PMMS)은 사이트 약관이 서면 허가 없는 자동 수집을 금지하므로 수집하지 않는다.

실패하면 마지막 성공 자료를 유지하고 '갱신 지연'으로 표시한다. 더 오래된 기준일 자료로 덮어쓰지 않는다.
표준 라이브러리만 사용한다.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import sys
import tempfile
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data.json"
MACRO = ROOT.parent / "us-macro" / "data.json"
SCHEMA = 1
# 아래 *_KEEP은 '한 번에 받아 오는' 최근 구간 길이다. 저장은 merge_series·accumulate가 과거 관측치를 지우지 않고 누적한다.
TREASURY_KEEP = 65   # 약 3개월 거래일
MONTHLY_KEEP = 24

TREASURY_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                "{year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv")
TREASURY_PAGE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve"
EBP_URL = "https://www.federalreserve.gov/econresdata/notes/feds-notes/2016/files/ebp_csv.csv"
EIA_HIST = "https://www.eia.gov/dnav/pet/hist/{code}.htm"
EIA_PAGE = "https://www.eia.gov/dnav/pet/pet_pri_spt_s1_d.htm"
OIL_CODES = {"wti": "RWTCD", "brent": "RBRTED"}
EBP_PAGE ="https://www.federalreserve.gov/econres/notes/feds-notes/updating-the-recession-risk-and-the-excess-bond-premium-20161006.html"
REAL_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
            "{year}/all?type=daily_treasury_real_yield_curve&field_tdr_date_value={year}&page&_format=csv")
REAL_PAGE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_real_yield_curve"
BLS_V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_PAGE = "https://www.bls.gov/news.release/empsit.toc.htm"
CLAIMS_URL = "https://oui.doleta.gov/unemploy/csv/ar539.csv"
CLAIMS_PAGE = "https://oui.doleta.gov/unemploy/claims.asp"
FSI_URL = "https://www.financialresearch.gov/financial-stress-index/data/fsi.csv"
FSI_PAGE = "https://www.financialresearch.gov/financial-stress-index/"
DOLLAR_URL = ("https://www.federalreserve.gov/datadownload/Output.aspx?rel=H10&series=122e3bcb627e8e53f1bf72a1a09cfb81"
              "&lastobs={n}&from=&to=&filetype=csv&label=include&layout=seriescolumn&type=package")
DOLLAR_PAGE = "https://www.federalreserve.gov/releases/h10/"
WEEKLY_KEEP = 60
CPI_PAGE = "https://www.bls.gov/news.release/cpi.htm"
# 미국 매크로 CPI 차트·물가 변곡점 분석 · BLS 지수를 그대로 보관하고 전월비·전년비·3개월 연율은 지수로 계산한다.
CPI_DETAIL = [
    ("headline", "헤드라인", "CUSR0000SA0", True), ("core", "근원", "CUSR0000SA0L1E", True),
    ("shelter", "주거비", "CUSR0000SAH1", True), ("energy", "에너지", "CUSR0000SA0E", True),
    ("energyCommodities", "에너지 상품(연료)", "CUSR0000SACE", True),
    ("gasoline", "휘발유", "CUSR0000SETB01", True), ("fuelOil", "연료유", "CUSR0000SEHE01", True),
    ("itGoods", "IT 상품", "CUSR0000SEEEC", True), ("computers", "컴퓨터·주변기기·스마트홈", "CUUR0000SEEE01", False),
]
CPI_MONTHS = 7
CPI_YEARS = 4   # 한 번에 받는 연수(전년비 24개월+3개월 연율 계산에 필요한 구간). 저장은 누적
# BLS 'Relative importance of components in the CPI: U.S. city average, December 2025'(2024 가중치, CPI-U) 표에서
# 웹 브라우저로 확인해 옮긴 값(수기 · BLS 사이트가 자동 수집을 막아 매년 2월 새 표 공개 뒤 직접 갱신). 표에 없는 집계는 미확인.
CPI_WEIGHTS = {"asOf": "2025-12", "basis": "CPI-U 상대 중요도(2024 가중치) · 2025년 12월",
               "sourceUrl": "https://www.bls.gov/cpi/tables/relative-importance/2025.htm",
               "values": {"headline": 100.0, "core": 79.919, "shelter": 35.625, "energy": 6.383, "energyCommodities": 3.120,
                          "gasoline": 2.895, "fuelOil": 0.083, "computers": 0.293}}
PPI_SERIES = {"ppi": "WPSFD4", "ppiCore": "WPSFD49104"}
PPI_PAGE = "https://www.bls.gov/news.release/ppi.htm"
REFINED_CODES = {"ulsd": "EER_EPD2DXL0_PF4_Y35NY_DPGD", "gasolineNyh": "EER_EPMRU_PF4_Y35NY_DPGD"}
REFINED_KEEP = 800   # 약 3년 거래일(전년비 비교용)
G17_PAGE = "https://www.federalreserve.gov/releases/g17/current/default.htm"
ISM_KEEP = 36        # 확보할 최근 월 수(목록 페이지를 넘겨 과거 보고서까지 찾는다)
ISM_PAGES = 10       # 과거 보고서 목록을 찾을 최대 페이지 수(페이지당 25건 · 서비스업·병원 보고서와 섞여 페이지당 약 5~7개월분)
ISM_LIST = "https://www.prnewswire.com/news/institute-for-supply-management/"
MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august",
               "september", "october", "november", "december")
# ISM 'Manufacturing at a Glance' 표의 행 이름 → 저장 키(필수)
ISM_ROWS = (("pmi", r"Manufacturing PMI\s*®?"), ("newOrders", r"New Orders"), ("inventories", r"(?<=\d )Inventories"),
            ("customersInventories", r"Customers[’'] Inventories"), ("prices", r"Prices"))
# 2026-12-14 추가 · 생산·수주잔고(없거나 형식이 다르면 None으로 두고 필수 항목만으로 저장)
ISM_EXTRA_ROWS = (("production", r"Production"), ("backlog", r"Backlog of Orders"))

SERIES = {
    "ust2y": {"label": "미 국채 2년", "source": "미 재무부 Daily Treasury Par Yield Curve", "sourceUrl": TREASURY_PAGE,
              "frequency": "일간", "unit": "%", "license": "미국 정부 저작물"},
    "ust10y": {"label": "미 국채 10년", "source": "미 재무부 Daily Treasury Par Yield Curve", "sourceUrl": TREASURY_PAGE,
               "frequency": "일간", "unit": "%", "license": "미국 정부 저작물"},
    "gz": {"label": "회사채 신용스프레드(GZ)", "source": "연준 FEDS Notes · GZ spread", "sourceUrl": EBP_URL,
           "frequency": "월간", "unit": "%p", "license": "연준 공개 연구자료"},
    "ebp": {"label": "초과 채권 프리미엄(EBP)", "source": "연준 FEDS Notes · Excess Bond Premium", "sourceUrl": EBP_URL,
            "frequency": "월간", "unit": "%p", "license": "연준 공개 연구자료"},
    "wti": {"label": "WTI 현물(쿠싱)", "source": "미 EIA 일간 현물가격 · RWTC", "sourceUrl": EIA_PAGE,
            "frequency": "일간", "unit": "달러/배럴", "license": "미국 정부 저작물"},
    "brent": {"label": "브렌트 현물(유럽)", "source": "미 EIA 일간 현물가격 · RBRTE", "sourceUrl": EIA_PAGE,
              "frequency": "일간", "unit": "달러/배럴", "license": "미국 정부 저작물"},
    "payrolls": {"label": "비농업 고용(계절조정)", "source": "BLS 고용상황 · CES0000000001", "sourceUrl": BLS_PAGE,
                 "frequency": "월간", "unit": "천 명", "license": "미국 정부 저작물"},
    "unrate": {"label": "실업률(계절조정)", "source": "BLS 고용상황 · LNS14000000", "sourceUrl": BLS_PAGE,
               "frequency": "월간", "unit": "%", "license": "미국 정부 저작물"},
    "claims": {"label": "신규 실업수당 청구(주별 합계·계절조정 전)", "source": "미 노동부 ETA 539 · 주별 합계", "sourceUrl": CLAIMS_PAGE,
               "frequency": "주간", "unit": "건", "license": "미국 정부 저작물"},
    "real10y": {"label": "미 국채 10년 실질금리", "source": "미 재무부 Daily Treasury Real Yield Curve", "sourceUrl": REAL_PAGE,
                "frequency": "일간", "unit": "%", "license": "미국 정부 저작물"},
    "fsi": {"label": "OFR 금융 스트레스 지수", "source": "미 재무부 금융조사국(OFR) Financial Stress Index", "sourceUrl": FSI_PAGE,
            "frequency": "일간", "unit": "지수(0=평균)", "license": "미국 정부 저작물"},
    "dollar": {"label": "광의 달러지수(명목)", "source": "연준 H.10 · JRXWTFB_N.B", "sourceUrl": DOLLAR_PAGE,
               "frequency": "일간", "unit": "지수(2006.1=100)", "license": "연준 공개 통계"},
    "ppi": {"label": "생산자물가 최종수요(계절조정 지수)", "source": "BLS 생산자물가 · WPSFD4", "sourceUrl": PPI_PAGE,
            "frequency": "월간", "unit": "지수(2009.11=100)", "license": "미국 정부 저작물"},
    "ppiCore": {"label": "생산자물가 최종수요(식품·에너지·무역 제외, 계절조정 지수)", "source": "BLS 생산자물가 · WPSFD49104", "sourceUrl": PPI_PAGE,
                "frequency": "월간", "unit": "지수(2010.8=100)", "license": "미국 정부 저작물"},
    "ulsd": {"label": "뉴욕항 초저유황 경유 현물", "source": "미 EIA 일간 현물가격 · EER_EPD2DXL0_PF4_Y35NY_DPG", "sourceUrl": EIA_PAGE,
             "frequency": "일간", "unit": "달러/갤런", "license": "미국 정부 저작물"},
    "gasolineNyh": {"label": "뉴욕항 일반 휘발유 현물", "source": "미 EIA 일간 현물가격 · EER_EPMRU_PF4_Y35NY_DPG", "sourceUrl": EIA_PAGE,
                    "frequency": "일간", "unit": "달러/갤런", "license": "미국 정부 저작물"},
}
RANGES = {"ust2y": (0.0, 20.0), "ust10y": (0.0, 20.0), "gz": (-1.0, 15.0), "ebp": (-5.0, 10.0),
          "wti": (-50.0, 300.0), "brent": (0.0, 300.0), "payrolls": (100000.0, 250000.0), "unrate": (0.0, 30.0),
          "claims": (50000.0, 10000000.0), "real10y": (-5.0, 10.0), "fsi": (-10.0, 40.0), "dollar": (50.0, 250.0),
          "ppi": (50.0, 500.0), "ppiCore": (50.0, 500.0), "ulsd": (0.0, 20.0), "gasolineNyh": (0.0, 20.0)}
# 수정 가능성이 있는 월간 계열은 처음 확인한 값(최초 발표치 · 수집 시작 이후)을 따로 보관한다.
FIRST_PRINT = ("payrolls", "unrate", "gz", "ebp", "ppi", "ppiCore")
ALLOWED_HOSTS = ("https://home.treasury.gov/", "https://www.federalreserve.gov/", "https://www.eia.gov/",
                 "https://www.bls.gov/", "https://oui.doleta.gov/", "https://www.financialresearch.gov/")


class SourceError(Exception):
    pass


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Http:
    def get_text(self, url: str) -> str:
        request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; stock-reports/1.0)"})
        try:
            with urlopen(request, timeout=40) as response:
                return response.read().decode("utf-8-sig", errors="replace")
        except Exception as error:  # noqa: BLE001
            raise SourceError(f"{type(error).__name__}: {error}") from error

    def post_json(self, url: str, body: dict) -> str:
        request = Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                          headers={"User-Agent": "Mozilla/5.0 (compatible; stock-reports/1.0)", "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=40) as response:
                return response.read().decode("utf-8", errors="replace")
        except Exception as error:  # noqa: BLE001
            raise SourceError(f"{type(error).__name__}: {error}") from error


def number(text: str) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def treasury(http: Http, now: datetime) -> dict[str, list]:
    rows: dict[str, dict] = {}
    for year in (now.year, now.year - 1):
        text = http.get_text(TREASURY_URL.format(year=year))
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or "2 Yr" not in reader.fieldnames or "10 Yr" not in reader.fieldnames:
            raise SourceError("재무부 CSV 형식 불일치(2 Yr·10 Yr 열 없음)")
        for row in reader:
            month, day, yr = row["Date"].split("/")
            rows[f"{yr}-{int(month):02d}-{int(day):02d}"] = row
        if len(rows) >= TREASURY_KEEP:
            break
    days = sorted(rows)[-TREASURY_KEEP:]
    out = {}
    for key, column in (("ust2y", "2 Yr"), ("ust10y", "10 Yr")):
        points = [[d, number(rows[d][column])] for d in days if number(rows[d][column]) is not None]
        if len(points) < 2:
            raise SourceError(f"재무부 {column} 관측치 부족")
        out[key] = points
    return out


def ebp(http: Http) -> dict[str, list]:
    reader = csv.DictReader(io.StringIO(http.get_text(EBP_URL)))
    if not reader.fieldnames or not {"date", "gz_spread", "ebp"} <= set(reader.fieldnames):
        raise SourceError("연준 EBP CSV 형식 불일치")
    rows = [row for row in reader if row.get("date")]
    rows.sort(key=lambda r: r["date"])
    rows = rows[-MONTHLY_KEEP:]
    out = {}
    for key, column in (("gz", "gz_spread"), ("ebp", "ebp")):
        points = [[r["date"][:10], round(number(r[column]), 4)] for r in rows if number(r[column]) is not None]
        if len(points) < 2:
            raise SourceError(f"연준 {column} 관측치 부족")
        out[key] = points
    return out


WEEK_ROW = re.compile(r"<td class='B6'>(?:&nbsp;)*\s*(\d{4}) ([A-Z][a-z]{2})-\s*(\d{1,2}) to [^<]*</td>((?:\s*<td class='B3'>[^<]*</td>){5})")
MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}


def eia_daily(html: str) -> list:
    """EIA 일간 현물가격 표(주 단위 행, 월~금 5칸)를 [날짜, 값] 목록으로 바꾼다. 빈 칸(휴장·미발표)은 건너뛴다."""
    points = []
    for year, month, day, cells in WEEK_ROW.findall(html):
        if month not in MONTHS:
            raise SourceError(f"EIA 표 형식 불일치(월 표기 {month})")
        start = date(int(year), MONTHS[month], int(day))
        for offset, cell in enumerate(re.findall(r"<td class='B3'>([^<]*)</td>", cells)):
            value = number(cell.strip().replace(",", ""))
            if value is not None:
                points.append([(start + timedelta(days=offset)).isoformat(), round(value, 2)])
    points.sort()
    return points


def oil(http: Http, now: datetime) -> dict[str, list]:
    out = {}
    for key, code in OIL_CODES.items():
        points = eia_daily(http.get_text(EIA_HIST.format(code=code)))
        if len(points) < 2:
            raise SourceError(f"EIA {code} 형식 불일치 또는 관측치 부족")
        out[key] = points[-TREASURY_KEEP:]
    return out


def refined(http: Http) -> dict[str, list]:
    """정제유(경유·휘발유) 뉴욕항 현물 · 전년 대비 비교를 위해 약 3년치를 받는다(저장은 누적)."""
    out = {}
    for key, code in REFINED_CODES.items():
        points = eia_daily(http.get_text(EIA_HIST.format(code=code)))
        if len(points) < 2:
            raise SourceError(f"EIA {code} 형식 불일치 또는 관측치 부족")
        out[key] = points[-REFINED_KEEP:]
    return out


def real_yield(http: Http, now: datetime) -> dict[str, list]:
    rows: dict[str, float] = {}
    for year in (now.year, now.year - 1):
        reader = csv.DictReader(io.StringIO(http.get_text(REAL_URL.format(year=year))))
        if not reader.fieldnames or "10 YR" not in reader.fieldnames:
            raise SourceError("재무부 실질금리 CSV 형식 불일치(10 YR 열 없음)")
        for row in reader:
            value = number(row.get("10 YR"))
            if value is not None and row.get("Date"):
                month, day, yr = row["Date"].split("/")
                rows[f"{yr}-{int(month):02d}-{int(day):02d}"] = value
        if len(rows) >= TREASURY_KEEP:
            break
    points = [[d, rows[d]] for d in sorted(rows)[-TREASURY_KEEP:]]
    if len(points) < 2:
        raise SourceError("재무부 실질금리 관측치 부족")
    return {"real10y": points}


def jobs(http: Http, now: datetime) -> dict[str, list]:
    body = {"seriesid": ["CES0000000001", "LNS14000000"], "startyear": str(now.year - 2), "endyear": str(now.year)}
    try:
        result = json.loads(http.post_json(BLS_V1, body))
    except ValueError as error:
        raise SourceError("BLS API 응답 형식 오류") from error
    if result.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError("BLS API · " + "; ".join(result.get("message") or ["요청 실패"]))
    out = {}
    names = {"CES0000000001": "payrolls", "LNS14000000": "unrate"}
    for series in result.get("Results", {}).get("series", []):
        key = names.get(series.get("seriesID"))
        if not key:
            continue
        points = []
        for row in series.get("data", []):
            period = row.get("period", "")
            value = number(row.get("value"))
            if re.fullmatch(r"M(0[1-9]|1[0-2])", period) and value is not None:
                points.append([f"{row['year']}-{period[1:]}-01", value])
        points.sort()
        if len(points) < 4:
            raise SourceError(f"BLS {series.get('seriesID')} 관측치 부족")
        out[key] = points[-MONTHLY_KEEP:]
    if set(out) != {"payrolls", "unrate"}:
        raise SourceError("BLS 응답에 고용·실업률 계열 없음")
    return out


def cpi_detail(http: Http, now: datetime) -> dict:
    # 전월비는 계절조정 지수, 전년비는 BLS 발표 관행대로 비계절조정 지수로 계산한다.
    # 같은 BLS 요청에 생산자물가(PPI) 지수도 함께 받는다(공개 API v1 · 요청당 25개 계열 이내 · 하루 요청 수 절약).
    unadjusted = lambda series_id: series_id.replace("CUSR", "CUUR", 1)
    ids = sorted({row[2] for row in CPI_DETAIL} | {unadjusted(row[2]) for row in CPI_DETAIL} | set(PPI_SERIES.values()))
    body = {"seriesid": ids, "startyear": str(now.year - CPI_YEARS), "endyear": str(now.year)}
    try:
        result = json.loads(http.post_json(BLS_V1, body))
    except ValueError as error:
        raise SourceError("BLS API 응답 형식 오류") from error
    if result.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError("BLS API · " + "; ".join(result.get("message") or ["요청 실패"]))
    indexes: dict[str, dict[str, float]] = {}
    for series in result.get("Results", {}).get("series", []):
        values = {}
        for row in series.get("data", []):
            period, value = row.get("period", ""), number(row.get("value"))
            if re.fullmatch(r"M(0[1-9]|1[0-2])", period) and value is not None:
                values[f"{row['year']}-{period[1:]}"] = value
        indexes[series.get("seriesID")] = values
    out = []
    for key, label, series_id, adjusted in CPI_DETAIL:
        values = indexes.get(series_id) or {}
        months = sorted(values)
        mom = [[m, round((values[m] / values[p] - 1) * 100, 1)] for p, m in zip(months, months[1:])]
        if len(mom) < 2:
            raise SourceError(f"BLS {series_id} 관측치 부족")
        last = months[-1]
        year_ago = f"{int(last[:4]) - 1}{last[4:]}"
        raw = indexes.get(unadjusted(series_id)) or {}
        yoy = round((raw[last] / raw[year_ago] - 1) * 100, 1) if last in raw and year_ago in raw else None
        weight = CPI_WEIGHTS["values"].get(key)
        out.append({"key": key, "label": label, "id": series_id, "seasonallyAdjusted": adjusted,
                    "mom": mom[-CPI_MONTHS:], "yoy": yoy,
                    "index": [[m, values[m]] for m in months],
                    "indexNsa": [[m, raw[m]] for m in sorted(raw)],
                    "weight": {"value": weight, "asOf": CPI_WEIGHTS["asOf"], "basis": CPI_WEIGHTS["basis"],
                               "sourceUrl": CPI_WEIGHTS["sourceUrl"]} if weight is not None else None})
    as_of = max(row["mom"][-1][0] for row in out)
    ppi = {}
    for key, series_id in PPI_SERIES.items():
        values = indexes.get(series_id) or {}
        if len(values) >= 2:
            ppi[key] = [[f"{m}-01", values[m]] for m in sorted(values)]
    return {"_cpiDetail": {"asOf": as_of, "source": "BLS 소비자물가 지수(전월비·전년비·3개월 연율은 지수로 계산)", "sourceUrl": CPI_PAGE,
                           "weights": {k: v for k, v in CPI_WEIGHTS.items() if k != "values"}, "series": out}, **ppi}


G17_SENTENCE = re.compile(
    r"Industrial production(?: \(IP\))? (increased|decreased|rose|fell|declined|edged up|edged down|was unchanged)"
    r"(?: (\d+(?:\.\d+)?) percent)? in (" + "|".join(m.capitalize() for m in MONTH_NAMES) + r")"
    r"(?:,? after (?:having )?(increasing|decreasing|rising|falling|declining|edging up|edging down|being unchanged|moving up|moving down)"
    r"(?: (\d+(?:\.\d+)?) percent)? in (" + "|".join(m.capitalize() for m in MONTH_NAMES) + r"))?")
G17_DATE = re.compile(r"Release Date:\s*(" + "|".join(m.capitalize() for m in MONTH_NAMES) + r")\s+\d{1,2},\s+(\d{4})")


def g17_change(word: str, amount: str | None) -> float | None:
    if word in ("was unchanged", "being unchanged"):
        return 0.0
    if amount is None:
        return None
    sign = -1 if word in ("decreased", "fell", "declined", "edged down", "decreasing", "falling", "declining", "edging down", "moving down") else 1
    return round(sign * float(amount), 1)


def industrial_production(http: Http, previous: dict | None, at: str) -> dict:
    """연준 G.17 현재 발표문 첫 문장에서 산업생산 전월비(당월·직전월)를 읽는다. 처음 확인한 값(first)은 바꾸지 않는다."""
    text = html_text(http.get_text(G17_PAGE))
    found, dated = G17_SENTENCE.search(text), G17_DATE.search(text)
    if not found or not dated:
        raise SourceError("연준 G.17 발표문 형식 불일치(산업생산 문장·발표일 없음)")
    release_month, release_year = MONTH_NAMES.index(dated[1].lower()) + 1, int(dated[2])
    period = lambda name: (f"{release_year if MONTH_NAMES.index(name.lower()) + 1 <= release_month else release_year - 1}"
                           f"-{MONTH_NAMES.index(name.lower()) + 1:02d}")
    months = {m: dict(v) for m, v in (((previous or {}).get("industrialProduction") or {}).get("months") or {}).items()}
    pairs = [(period(found[3]), g17_change(found[1], found[2]))]
    if found[6]:
        pairs.append((period(found[6]), g17_change(found[4], found[5])))
    for month, value in pairs:
        if value is None:
            continue
        row = months.setdefault(month, {"first": value, "firstSeenAt": at})
        row["mom"] = value
    return {"source": "연준 G.17 산업생산 발표문(전월비 · 계절조정)", "sourceUrl": G17_PAGE, "months": dict(sorted(months.items()))}


def html_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", page)
    page = re.sub(r"<[^>]+>", " ", page).replace("&nbsp;", " ").replace("&amp;", "&").replace("&#174;", "®").replace("&#8217;", "’")
    return re.sub(r"\s+", " ", page)


def ism_report(text: str, period: str) -> dict:
    title = f"MANUFACTURING AT A GLANCE {MONTH_NAMES[int(period[5:]) - 1].capitalize()} {period[:4]}"
    at = text.find(title)
    if at < 0:
        raise SourceError(f"ISM 보고서 기준월 확인 실패 · {period}")
    glance = text[at:text.find("OVERALL ECONOMY", at)]
    values = {}
    for key, label in ISM_ROWS:
        match = re.search(label + r"\s+(\d{2}(?:\.\d)?)\s+\d{2}(?:\.\d)?\s+[+-]?\d", glance)
        if not match:
            raise SourceError(f"ISM 표 항목 파싱 실패 · {period} · {key}")
        values[key] = float(match[1])
    for key, label in ISM_EXTRA_ROWS:
        match = re.search(label + r"\s+(\d{2}(?:\.\d)?)\s+\d{2}(?:\.\d)?\s+[+-]?\d", glance)
        values[key] = float(match[1]) if match else None
    return values


ISM_LINK = (r'href="(/news-releases/manufacturing-pmi-at-[0-9-]+-(' + "|".join(MONTH_NAMES) +
            r')-(\d{4})-(?:ism-manufacturing-pmi-report|manufacturing-ism-report-on-business)-\d+\.html)"')


def ism_links(page: str) -> dict:
    links = {}
    for link, month, year in re.findall(ISM_LINK, page, flags=re.I):
        links.setdefault(f"{year}-{MONTH_NAMES.index(month.lower()) + 1:02d}", "https://www.prnewswire.com" + link)
    return links


def ism_history(http: Http, previous: dict | None) -> dict:
    """ISM이 PR Newswire로 배포한 월간 보고서에서 아직 없는 달만 읽어 월별 이력을 만든다.
    - 최근 ISM_KEEP개월이 채워지지 않았으면 목록 다음 페이지(최대 ISM_PAGES)에서 과거 보고서를 한 번 찾아 채운다.
    - 생산·수주잔고가 없는 기존 달은 저장된 원문 주소를 한 번 다시 읽어 두 항목만 보탠다(다른 값은 처음 읽은 값 그대로 · 최초 발표치 보존).
    - 한 달의 원문 형식이 달라 읽지 못해도 다른 달은 저장하고 실패한 달만 skipped에 남긴다."""
    old = (previous or {}).get("ismHistory") or {}
    months = {month: dict(values) for month, values in (old.get("months") or {}).items()}
    links = ism_links(http.get_text(ISM_LIST))
    if not links and not months:
        raise SourceError("ISM 보고서 목록 파싱 실패")
    backfill = dict(old.get("backfill") or {})
    target = sorted(set(links) | set(months))[-1:] if (links or months) else []
    if target and not backfill.get("done"):
        last = target[0]
        start = f"{int(last[:4]) - ISM_KEEP // 12}{last[4:]}"
        for page in range(2, ISM_PAGES + 1):
            if len([m for m in set(links) | set(months) if m > start]) >= ISM_KEEP:
                break
            more = ism_links(http.get_text(f"{ISM_LIST}?page={page}&pagesize=25"))
            if not more:
                break
            for period, url in more.items():
                links.setdefault(period, url)
        backfill = {"done": True, "pages": page if target else 0}
    skipped = {}
    for period in sorted(links)[-ISM_KEEP:]:
        if period in months:
            continue
        try:
            months[period] = {**ism_report(html_text(http.get_text(links[period])), period), "url": links[period]}
        except SourceError as error:
            skipped[period] = str(error)[:160]
    for period, row in months.items():
        if "production" in row or not row.get("url"):
            continue
        try:
            extra = ism_report(html_text(http.get_text(row["url"])), period)
            row.update({key: extra.get(key) for key, _ in ISM_EXTRA_ROWS})
        except SourceError:
            row.update({key: None for key, _ in ISM_EXTRA_ROWS})
    if not months:
        raise SourceError("ISM 보고서 원문 파싱 실패 · " + "; ".join(skipped.values()))
    return {"source": "ISM 제조업 보고서 'Manufacturing at a Glance' 표(PR Newswire 배포 원문)",
            "sourceUrl": "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-report-on-business/",
            "backfill": backfill, "skipped": skipped,
            "months": dict(sorted(months.items()))}  # 이미 확보한 달은 지우지 않고 누적


def claims(http: Http) -> dict[str, list]:
    reader = csv.DictReader(io.StringIO(http.get_text(CLAIMS_URL)))
    if not reader.fieldnames or not {"st", "rptdate", "c3"} <= set(reader.fieldnames):
        raise SourceError("노동부 ETA 539 CSV 형식 불일치")
    totals: dict[str, float] = {}
    reporters: dict[str, int] = {}
    for row in reader:
        value = number(row.get("c3"))
        day = (row.get("rptdate") or "")[:10]
        if value is None or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        totals[day] = totals.get(day, 0.0) + value
        reporters[day] = reporters.get(day, 0) + 1
    # 50개 주 이상이 보고한 주만 쓴다(최근 주 일부 미보고 방지).
    points = [[d, round(totals[d])] for d in sorted(totals) if reporters[d] >= 50]
    if len(points) < 10:
        raise SourceError("신규 실업수당 청구 관측치 부족")
    return {"claims": points[-WEEKLY_KEEP:]}


def fsi(http: Http) -> dict:
    reader = csv.DictReader(io.StringIO(http.get_text(FSI_URL)))
    if not reader.fieldnames or not {"Date", "OFR FSI"} <= set(reader.fieldnames):
        raise SourceError("OFR FSI CSV 형식 불일치")
    rows = [row for row in reader if row.get("Date") and number(row.get("OFR FSI")) is not None]
    rows.sort(key=lambda r: r["Date"])
    rows = rows[-TREASURY_KEEP:]
    if len(rows) < 2:
        raise SourceError("OFR FSI 관측치 부족")
    last = rows[-1]
    parts = {name: number(last.get(name)) for name in ("Credit", "Equity valuation", "Safe assets", "Funding", "Volatility")}
    return {"fsi": [[r["Date"][:10], number(r["OFR FSI"])] for r in rows], "_fsiParts": {"date": last["Date"][:10], **parts}}


def dollar(http: Http) -> dict[str, list]:
    lines = http.get_text(DOLLAR_URL.format(n=TREASURY_KEEP + 30)).splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith('"Time Period"')), None)
    if start is None or "JRXWTFB_N.B" not in lines[start]:
        raise SourceError("연준 H.10 CSV 형식 불일치(광의 달러지수 열 없음)")
    column = next(csv.reader([lines[start]])).index("JRXWTFB_N.B")
    points = []
    for row in csv.reader(lines[start + 1:]):
        if len(row) > column and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[0]) and number(row[column]) is not None:
            points.append([row[0], number(row[column])])
    points.sort()
    if len(points) < 2:
        raise SourceError("광의 달러지수 관측치 부족")
    return {"dollar": points[-TREASURY_KEEP:]}


def policy_rate(macro_path: Path) -> dict | None:
    try:
        macro = json.loads(macro_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    current = (macro.get("current") or {}).get("fomc")
    release = next((r for r in macro.get("releases", []) if r.get("id") == current), None)
    values = (release or {}).get("values") or {}
    if not release or len(values.get("range") or []) != 2:
        return None
    return {"range": values["range"], "changeBp": values.get("changeBp"), "action": values.get("action"),
            "decidedAt": release.get("releasedAt"), "url": release.get("url"),
            "source": "연준 FOMC 성명 · us-macro/data.json"}


def accumulate(old_points: list, new_points: list) -> list:
    """보관 자료를 지우지 않고 누적한다 · 같은 날짜는 새 응답 값(수정치)으로 바꾸고, 응답 범위 밖의 과거 관측치는 그대로 둔다."""
    merged = {day: value for day, value in old_points or []}
    merged.update({day: value for day, value in new_points})
    return [[day, merged[day]] for day in sorted(merged)]


def merge_series(key: str, old: dict | None, points: list | None, error: str | None, at: str) -> dict:
    meta = dict(SERIES[key])
    if points is None:
        if old and old.get("points"):
            return {**old, **meta, "status": "delayed", "label": "갱신 지연 · 마지막 확인 자료 유지", "checkedAt": at, "error": error}
        return dict(meta, status="delayed", label="수집 실패", checkedAt=at, error=error, points=[])
    if old and old.get("points") and points[-1][0] < old["points"][-1][0]:
        return {**old, **meta, "status": "stale", "label": "이전 기준일 응답 · 기존 자료 유지", "checkedAt": at, "error": None}
    newer = not old or not old.get("points") or points[-1][0] > old["points"][-1][0]
    points = accumulate((old or {}).get("points"), points)
    revised = bool(old and old.get("points") and not newer and points != old["points"])
    status = "updated" if newer else "revised" if revised else "no-new"
    label = {"updated": "새 관측치 반영", "revised": "과거 값 수정 반영", "no-new": "새 관측치 없음"}[status]
    collected = at if newer or revised or not old else old.get("collectedAt", at)
    out = dict(meta, status=status, label=label, checkedAt=at, collectedAt=collected, lastSuccessAt=at,
               asOf=points[-1][0], points=points, error=None)
    if key in FIRST_PRINT:
        # 처음 확인한 값은 바꾸지 않는다 · 이후 수정되면 points만 새 값으로 바뀌고 first와 달라진다
        first = dict((old or {}).get("first") or {})
        for day, value in points:
            first.setdefault(day, value)
        out["first"] = dict(sorted(first.items()))
        out["revisedCount"] = sum(1 for day, value in points if first.get(day) != value)
    return out


def collect(previous: dict | None, http: Http, now: datetime, macro_path: Path = MACRO) -> dict:
    at = iso(now)
    old = (previous or {}).get("series") or {}
    fetched: dict[str, list | None] = {}
    errors: dict[str, str] = {}
    loaders = ((lambda: treasury(http, now), ("ust2y", "ust10y")), (lambda: ebp(http), ("gz", "ebp")),
               (lambda: oil(http, now), ("wti", "brent")), (lambda: jobs(http, now), ("payrolls", "unrate")),
               (lambda: claims(http), ("claims",)), (lambda: real_yield(http, now), ("real10y",)),
               (lambda: fsi(http), ("fsi",)), (lambda: dollar(http), ("dollar",)),
               (lambda: cpi_detail(http, now), ("ppi", "ppiCore")), (lambda: refined(http), ("ulsd", "gasolineNyh")))
    fsi_parts = (previous or {}).get("fsiParts")
    cpi = (previous or {}).get("cpiDetail")
    if cpi:
        cpi = {**cpi, "status": "delayed"}
    for loader, keys in loaders:
        try:
            try:
                result = loader()
            except SourceError:
                result = loader()  # 일시적 오류(빈 응답·점검 페이지)에 대비해 한 번 더 시도
            fsi_parts = result.pop("_fsiParts", fsi_parts)
            if "_cpiDetail" in result:
                fresh = result.pop("_cpiDetail")
                # 이전 기준월 응답으로 더 최신 자료를 덮어쓰지 않는다.
                if not cpi or fresh["asOf"] >= cpi.get("asOf", ""):
                    # 응답은 최근 CPI_MONTHS개월만 오므로 이전에 보관한 달을 지우지 않고 누적한다.
                    old_rows = {row.get("key"): row for row in (cpi or {}).get("series") or []}
                    rows = []
                    for row in fresh["series"]:
                        before = old_rows.get(row["key"], {})
                        merged = {**row, "mom": accumulate(before.get("mom"), row["mom"]),
                                  "index": accumulate(before.get("index"), row["index"]),
                                  "indexNsa": accumulate(before.get("indexNsa"), row["indexNsa"])}
                        # 계절조정 지수는 매년 2월 과거 5년이 수정된다 · 처음 확인한 지수(최초 발표치)를 따로 보관
                        first = dict(before.get("firstIndex") or {})
                        for month, value in merged["index"]:
                            first.setdefault(month, value)
                        merged["firstIndex"] = dict(sorted(first.items()))
                        rows.append(merged)
                    fresh["series"] = rows
                    cpi = {**fresh, "status": "updated", "checkedAt": at, "lastSuccessAt": at, "error": None}
                else:
                    cpi = {**cpi, "status": "stale", "checkedAt": at}
            fetched.update(result)
        except (SourceError, KeyError, ValueError) as error:
            for key in keys:
                fetched[key], errors[key] = None, str(error)[:300]
    series = {key: merge_series(key, old.get(key), fetched.get(key), errors.get(key), at) for key in SERIES}
    if cpi and cpi.get("status") == "delayed":
        cpi = {**cpi, "checkedAt": at, "error": errors.get("ppi") or cpi.get("error"),
               "label": "갱신 지연 · 마지막 확인 자료 유지"}
    policy = policy_rate(macro_path) or (previous or {}).get("policy")
    ism = (previous or {}).get("ismHistory")
    try:
        try:
            ism = {**ism_history(http, previous), "status": "updated", "checkedAt": at, "lastSuccessAt": at, "error": None}
        except SourceError:
            ism = {**ism_history(http, previous), "status": "updated", "checkedAt": at, "lastSuccessAt": at, "error": None}
    except (SourceError, KeyError, ValueError) as error:
        ism = {**ism, "status": "delayed", "checkedAt": at, "error": str(error)[:300]} if ism else None
    ip = (previous or {}).get("industrialProduction")
    try:
        ip = {**industrial_production(http, previous, at), "status": "updated", "checkedAt": at, "lastSuccessAt": at, "error": None}
    except (SourceError, KeyError, ValueError) as error:
        ip = {**ip, "status": "delayed", "checkedAt": at, "error": str(error)[:300]} if ip else \
            {"status": "delayed", "checkedAt": at, "error": str(error)[:300], "months": {}, "sourceUrl": G17_PAGE}
    return {"schemaVersion": SCHEMA, "run": {"at": at, "succeeded": sum(s["status"] != "delayed" for s in series.values()),
                                             "failed": sum(s["status"] == "delayed" for s in series.values())},
            "series": series, "policy": policy, "fsiParts": fsi_parts, "cpiDetail": cpi,
            "ismHistory": ism, "industrialProduction": ip,
            "mortgage": {"status": "manual", "label": "수동 입력 · Freddie Mac 약관상 자동 수집 보류",
                         "sourceUrl": "https://www.freddiemac.com/pmms"},
            "notice": "공식 원자료 관측치. 해석·코멘트는 화면에서 별도 표시."}


def validate(data: dict, previous: dict | None = None, now: datetime | None = None) -> list[str]:
    problems = []
    if data.get("schemaVersion") != SCHEMA:
        problems.append("schemaVersion 불일치")
    today = (now or datetime.now(timezone.utc)).date().isoformat()
    for key, (low, high) in RANGES.items():
        row = (data.get("series") or {}).get(key)
        if not row:
            problems.append(f"{key}: 항목 없음")
            continue
        points = row.get("points") or []
        dates = [p[0] for p in points]
        if dates != sorted(set(dates)):
            problems.append(f"{key}: 날짜 순서·중복 오류")
        if any(not isinstance(v, (int, float)) or not low <= v <= high for _, v in points):
            problems.append(f"{key}: 값 범위 밖")
        if dates and dates[-1] > today:
            problems.append(f"{key}: 미래 기준일")
        old = ((previous or {}).get("series") or {}).get(key) or {}
        if dates and old.get("points") and dates[-1] < old["points"][-1][0]:
            problems.append(f"{key}: 기준일 역행 {old['points'][-1][0]} → {dates[-1]}")
        url = row.get("sourceUrl", "")
        if not url.startswith(ALLOWED_HOSTS):
            problems.append(f"{key}: 허용되지 않은 출처 링크")
    cpi = data.get("cpiDetail")
    if cpi:
        if cpi.get("asOf", "") > today[:7]:
            problems.append("cpiDetail: 미래 기준월")
        for row in cpi.get("series") or []:
            months = [m for m, _ in row.get("mom") or []]
            if months != sorted(set(months)) or any(not isinstance(v, (int, float)) or not -60 <= v <= 60 for _, v in row["mom"]):
                problems.append(f"cpiDetail.{row.get('key')}: 월 순서 또는 값 범위 오류")
            for field in ("index", "indexNsa"):
                points = row.get(field) or []
                keys = [m for m, _ in points]
                if (keys != sorted(set(keys)) or any(not re.fullmatch(r"\d{4}-\d{2}", str(m)) or m > today[:7] for m in keys)
                        or any(not isinstance(v, (int, float)) or not 1 <= v <= 5000 for _, v in points)):
                    problems.append(f"cpiDetail.{row.get('key')}.{field}: 월 순서·기준월 또는 지수 범위 오류")
        old_cpi = (previous or {}).get("cpiDetail") or {}
        if old_cpi.get("asOf") and cpi.get("asOf", "") < old_cpi["asOf"]:
            problems.append(f"cpiDetail: 기준월 역행 {old_cpi['asOf']} → {cpi.get('asOf')}")
    for month, values in ((data.get("ismHistory") or {}).get("months") or {}).items():
        numbers = [values.get(key) for key, _ in ISM_ROWS]
        if (not re.fullmatch(r"\d{4}-\d{2}", month) or month > today[:7]
                or any(not (isinstance(v, (int, float)) and 0 <= v <= 100) for v in numbers)
                or not str(values.get("url", "")).startswith("https://www.prnewswire.com/news-releases/")
                or any(values.get(key) is not None and not (isinstance(values.get(key), (int, float)) and 0 <= values[key] <= 100)
                       for key, _ in ISM_EXTRA_ROWS)):
            problems.append(f"ismHistory.{month}: 형식 또는 값 범위 오류")
    for month, row in ((data.get("industrialProduction") or {}).get("months") or {}).items():
        if (not re.fullmatch(r"\d{4}-\d{2}", month) or month > today[:7]
                or not all(isinstance(row.get(k), (int, float)) and -20 <= row[k] <= 20 for k in ("mom", "first"))):
            problems.append(f"industrialProduction.{month}: 형식 또는 값 범위 오류")
    return problems


def write_json(path: Path, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp") as handle:
        handle.write(text)
    Path(handle.name).replace(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--macro", type=Path, default=MACRO)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--against", type=Path)
    args = parser.parse_args(argv)
    load = lambda p: json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else None  # noqa: E731
    if args.validate:
        problems = validate(load(args.data), load(args.against))
        for problem in problems:
            print("검증 실패 ·", problem, file=sys.stderr)
        print("검증 통과" if not problems else f"검증 실패 {len(problems)}건")
        return 1 if problems else 0
    data = collect(load(args.data), Http(), datetime.now(timezone.utc), args.macro)
    for key, row in data["series"].items():
        last = row["points"][-1] if row.get("points") else None
        print(f"{key} · {row['label']} · {last}")
    print("기준금리 ·", (data.get("policy") or {}).get("range"))
    target = args.output or (None if args.dry_run else args.data)
    if target:
        write_json(target, data)
        print("저장 ·", target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
