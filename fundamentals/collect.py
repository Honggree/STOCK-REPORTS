#!/usr/bin/env python3
"""STOCK REPORTS 확정 실적·주주환원 수집기.

- 미국: SEC EDGAR XBRL companyfacts(미국 정부 공개 자료). 키 불필요. SEC_USER_AGENT로 연락처 지정 권장.
- 한국: OpenDART(금융감독원). DART_API_KEY가 있을 때만 수집하고, 없으면 '데이터 미연결'.
- 그 밖의 거래소: 미연결.

저장하는 값은 모두 공시 원값과 그 출처(접수번호·공시일)이며, 화면에서 공통 종가와 결합해
과거 실적 기준 PER·PBR을 계산한다(EPS 0 이하 → '산출 불가'). 컨센서스·자체 전망은 담지 않는다.
표준 라이브러리만 사용한다.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
DATA = ROOT / "data.json"
INDEX = REPO / "index.html"
SCHEMA = 1
REPORT_PAYLOAD = re.compile(r'(?s)<script\s+id="payload"\s+type="application/octet-stream"\s*>(.*?)</script>')
DART = "https://opendart.fss.or.kr/api/"
TODAY: date | None = None  # 테스트에서 기준일 고정
DART_REPORTS = [("11011", "사업보고서", 12), ("11014", "3분기보고서", 9), ("11012", "반기보고서", 6), ("11013", "1분기보고서", 3)]


class SourceError(Exception):
    pass


SECRET_PARAM = re.compile(r"((?:serviceKey|crtfc_key)=)[^&\s'\"]+", re.I)


def redact(text: str) -> str:
    """공개 data.json에 저장되는 오류 문구에서 API 키를 지운다."""
    text = SECRET_PARAM.sub(r"\1***", text)
    for name in ("DATA_GO_KR_KEY", "DART_API_KEY"):
        value = os.environ.get(name)
        if value and len(value) >= 6:
            text = text.replace(value, "***").replace(quote(value, safe=""), "***")
    return text


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Http:
    def __init__(self) -> None:
        self.sec_agent = os.environ.get("SEC_USER_AGENT") or "stock-reports-site research-bot admin@example.org"

    def get(self, url: str, sec: bool = False) -> bytes:
        headers = {"User-Agent": self.sec_agent if sec else "Mozilla/5.0 (compatible; stock-reports/1.0)", "Accept-Encoding": "identity"}
        try:
            with urlopen(Request(url, headers=headers), timeout=40) as response:
                return response.read()
        except Exception as error:  # noqa: BLE001
            raise SourceError(f"{type(error).__name__}: {error}") from error

    def get_json(self, url: str, sec: bool = False) -> dict:
        return json.loads(self.get(url, sec))


# ---------------------------------------------------------------- 종목
def load_markets(page: str) -> dict[str, str]:
    """보고서 종목 → US / KR / OTHER."""
    payload = REPORT_PAYLOAD.search(page)
    if payload is None:
        raise ValueError("index.html에서 공개 보고서 목록을 찾을 수 없음")
    reports: dict[str, tuple[str, str]] = {}
    for line in payload[1].strip().splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        symbol = base64.b64decode(parts[0]).decode().strip()
        if symbol not in reports or reports[symbol][0] < parts[1]:
            reports[symbol] = (parts[1], base64.b64decode(parts[2]).decode("utf-8"))
    markets = {}
    for symbol, (_, body) in reports.items():
        found = re.search(r"(?im)^[-* ]*(?:거래소|시장)\s*[:：]\s*([^\r\n]+)", body)
        market = found[1] if found else ""
        if re.fullmatch(r"\d{6}", symbol) and not re.search(r"중국|대만|일본|홍콩|상하이|선전", market):
            markets[symbol] = "KR"
        elif re.fullmatch(r"[A-Z]{1,5}(?:\.[A-Z])?", symbol) and not re.search(r"도쿄|일본|홍콩|대만|런던", market):
            markets[symbol] = "US"
        else:
            markets[symbol] = "OTHER"
    return dict(sorted(markets.items()))


# ---------------------------------------------------------------- SEC
def days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def filing_url(cik: int, accn: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/"


def latest_by_period(rows: list[dict]) -> dict[tuple, dict]:
    """같은 기간 값이 여러 공시에 있으면 가장 늦게 공시된 값(정정 반영)을 쓴다."""
    chosen: dict[tuple, dict] = {}
    for row in rows:
        key = (row.get("start"), row["end"])
        if key not in chosen or row.get("filed", "") > chosen[key].get("filed", ""):
            chosen[key] = row
    return chosen


def facts_rows(facts: dict, *tags: str, unit: str | None = None) -> tuple[str | None, list[dict]]:
    gaap = facts.get("facts", {}).get("us-gaap", {})
    for tag in tags:
        units = gaap.get(tag, {}).get("units", {})
        if not units:
            continue
        name = unit if unit in units else next(iter(units))
        return tag, [row for row in units[name] if row.get("form", "").startswith(("10-Q", "10-K", "20-F", "40-F"))]
    return None, []


def quarterly_eps(facts: dict, cik: int) -> list[dict]:
    tag, rows = facts_rows(facts, "EarningsPerShareDiluted", unit="USD/shares")
    if not rows:
        return []
    periods = latest_by_period([row for row in rows if row.get("start")])
    quarters = {key: row for key, row in periods.items() if 80 <= days(*key) <= 100}
    annual = {key: row for key, row in periods.items() if 350 <= days(*key) <= 380}
    result = {}
    for (start, end), row in quarters.items():
        result[end] = {"start": start, "end": end, "value": row["val"], "derived": False,
                       "filed": row["filed"], "form": row["form"], "url": filing_url(cik, row["accn"]), "fy": row.get("fy"), "fp": row.get("fp")}
    for (start, end), row in annual.items():
        if end in result:
            continue
        inside = [q for q in quarters if q[0] >= start and q[1] < end]
        if len(inside) != 3:
            continue
        value = round(row["val"] - sum(quarters[q]["val"] for q in inside), 4)
        q3_end = max(q[1] for q in inside)
        result[end] = {"start": q3_end, "end": end, "value": value, "derived": True, "filed": row["filed"],
                       "form": row["form"], "url": filing_url(cik, row["accn"]), "fy": row.get("fy"), "fp": "Q4"}
    return [result[key] for key in sorted(result)]


def sec_company(http: Http, cik: int, symbol: str) -> dict:
    facts = http.get_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", sec=True)
    out: dict = {"market": "US", "source": "SEC EDGAR XBRL companyfacts", "sourceUrl":
                 f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=10-&dateb=&owner=include&count=40",
                 "scope": "연결", "currency": "USD", "accounting": "US GAAP"}
    eps = quarterly_eps(facts, cik)
    last = eps[-4:]
    if len(last) == 4 and all(days(a["end"], b["end"]) <= 100 for a, b in zip(last, last[1:])):
        out["ttmEps"] = {"value": round(sum(q["value"] for q in last), 4), "basis": "최근 4개 분기 희석 EPS 합계(GAAP)",
                         "asOf": max(q["filed"] for q in last), "periodEnd": last[-1]["end"], "quarters": last,
                         "note": "4분기는 연간 값에서 1~3분기를 뺀 계산값" if any(q["derived"] for q in last) else ""}
    else:
        out["ttmEps"] = {"value": None, "basis": "최근 4개 분기 희석 EPS 합계(GAAP)", "missing": "연속 4개 분기 미확보"}
    out["bps"] = sec_bps(facts, cik)
    out["returns"] = sec_returns(facts, cik)
    return out


def sec_bps(facts: dict, cik: int) -> dict:
    """최근 분기말 주주지분 ÷ 표지의 보통주 발행주식수. 주식 클래스가 여럿이거나 시점이 어긋나면 산정 보류."""
    shares_rows = facts.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    if not shares_rows:
        return {"value": None, "missing": "표지 기준 발행주식수 미확보"}
    latest_end = max(row["end"] for row in shares_rows)
    same_day = {row["val"] for row in shares_rows if row["end"] == latest_end}
    if len(same_day) > 1:
        return {"value": None, "missing": "보통주 클래스가 여럿이라 주당 자본 산정 보류"}
    shares = max((row for row in shares_rows if row["end"] == latest_end), key=lambda r: r["filed"])
    _, parent = facts_rows(facts, "StockholdersEquity", unit="USD")
    _, minority = facts_rows(facts, "MinorityInterest", unit="USD")
    _, total = facts_rows(facts, "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", unit="USD")
    candidates = [(row, "주주지분(지배)") for row in parent]
    recent_minority = [row for row in minority if row["end"] >= str(int(latest_end[:4]) - 1) + latest_end[4:] and row["val"]]
    if not recent_minority:
        candidates += [(row, "자본총계(비지배지분 없음)") for row in total]
    if not candidates:
        return {"value": None, "missing": "주주지분 미확보"}
    equity, label = max(candidates, key=lambda item: (item[0]["end"], item[0]["filed"]))
    if days(equity["end"], shares["end"]) > 200 or days(equity["end"], shares["end"]) < -30:
        return {"value": None, "missing": f"자본 기준일({equity['end']})과 주식수 기준일({shares['end']})이 어긋나 산정 보류"}
    if shares["val"] <= 0:
        return {"value": None, "missing": "주식수 오류"}
    return {"value": round(equity["val"] / shares["val"], 4), "equity": equity["val"], "equityEnd": equity["end"],
            "shares": shares["val"], "sharesAsOf": shares["end"], "asOf": max(equity["filed"], shares["filed"]),
            "basis": f"최근 분기말 {label} ÷ 표지 기준 보통주 발행주식수", "url": filing_url(cik, equity["accn"])}


def annual_and_ytd(rows: list[dict], count: int = 3) -> list[dict]:
    dated = [row for row in rows if row.get("start")]
    if not dated:
        return []
    newest = max(row["end"] for row in dated)
    # 오래전에 공시를 멈춘 태그(예: 과거 자사주 보유 방식)는 현재 주주환원으로 보지 않는다.
    if days(newest, (TODAY or date.today()).isoformat()) > 550:
        return []
    floor = (date.fromisoformat(newest).replace(day=1).replace(year=int(newest[:4]) - 4)).isoformat()
    periods = latest_by_period([row for row in dated if row["end"] >= floor])
    annual = sorted((row for key, row in periods.items() if 350 <= days(*key) <= 380), key=lambda r: r["end"])[-count:]
    ytd = sorted((row for key, row in periods.items() if 80 <= days(*key) < 350 and row.get("fp") in {"Q1", "Q2", "Q3"}),
                 key=lambda r: (r["end"], -days(r["start"], r["end"])))
    latest_ytd = None
    if ytd:
        end = ytd[-1]["end"]
        candidates = [row for row in ytd if row["end"] == end]
        latest_ytd = max(candidates, key=lambda r: days(r["start"], r["end"]))
        if annual and latest_ytd["end"] <= annual[-1]["end"]:
            latest_ytd = None
    return annual + ([latest_ytd] if latest_ytd else [])


def period_label(row: dict) -> str:
    """companyfacts의 fy는 '공시한 보고서'의 회계연도라 기간 표기에 쓰지 않고 기간 종료일로 표기한다."""
    months = round(days(row["start"], row["end"]) / 30.4)
    end = row["end"].replace("-", ".")
    return f"{end} 종료 회계연도" if months >= 12 else f"{end}까지 누적 {months}개월"


def sec_returns(facts: dict, cik: int) -> dict:
    def series(*tags: str, unit: str = "USD") -> tuple[str | None, list[dict]]:
        # 앞 태그가 공시를 멈춰 비면(예: 선언 기준 → 지급 기준으로 태그 변경) 다음 태그를 쓴다.
        for candidate in tags:
            tag, rows = facts_rows(facts, candidate, unit=unit)
            picked = annual_and_ytd(rows)
            if picked:
                return tag, picked
        return None, []

    def as_rows(tag, rows, field):
        return [{"period": period_label(r), "start": r["start"], "end": r["end"], field: r["val"], "filed": r["filed"],
                 "form": r["form"], "url": filing_url(cik, r["accn"]), "tag": tag} for r in rows]

    dps_tag, dps = series("CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid", unit="USD/shares")
    paid_tag, paid = series("PaymentsOfDividendsCommonStock", "PaymentsOfDividends")
    _, income = series("NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss")
    income_by_period = {(r["start"], r["end"]): r["val"] for r in income}
    dividends = []
    for row in as_rows(paid_tag, paid, "paid"):
        item = dict(row)
        match = next((r for r in dps if r["start"] == row["start"] and r["end"] == row["end"]), None)
        item["dps"] = match["val"] if match else None
        net = income_by_period.get((row["start"], row["end"]))
        item["netIncome"] = net
        item["payoutRatio"] = round(row["paid"] / net * 100, 1) if net and net > 0 else None
        dividends.append(item)
    if not dividends and dps:
        dividends = [dict(r, dps=r.pop("value", None)) for r in as_rows(dps_tag, dps, "value")]
    repo_tag, repo = series("PaymentsForRepurchaseOfCommonStock")
    retired_tag, retired = series("StockRepurchasedAndRetiredDuringPeriodShares", unit="shares")
    retired_value_tag, retired_value = series("StockRepurchasedAndRetiredDuringPeriodValue")
    treasury_tag, treasury = series("TreasuryStockSharesAcquired", unit="shares")
    _, remaining_rows = facts_rows(facts, "StockRepurchaseProgramRemainingAuthorizedRepurchaseAmount1", unit="USD")
    remaining = max(remaining_rows, key=lambda r: (r["end"], r["filed"]), default=None)
    retired_rows = as_rows(retired_tag, retired, "shares")
    for row in retired_rows:
        match = next((r for r in retired_value if r["start"] == row["start"] and r["end"] == row["end"]), None)
        row["value"] = match["val"] if match else None
    return {
        "dividends": dividends,
        "buybackExecuted": as_rows(repo_tag, repo, "amount"),
        "buybackRetired": retired_rows,
        "treasuryAcquired": as_rows(treasury_tag, treasury, "shares"),
        "plan": ({"remaining": remaining["val"], "asOf": remaining["end"], "filed": remaining["filed"],
                  "url": filing_url(cik, remaining["accn"]), "basis": "공시 기준 잔여 자사주 매입 승인 한도(분기말)"} if remaining else None),
        "notes": ["실제 집행은 현금흐름표의 자사주 매입 지급액, 계획은 이사회 승인 잔여 한도로 구분",
                  "소각은 '매입 후 소각(retired)'으로 공시된 수량만 표시"],
    }


def sec_ciks(http: Http) -> dict[str, int]:
    raw = http.get_json("https://www.sec.gov/files/company_tickers.json", sec=True)
    return {row["ticker"].upper(): int(row["cik_str"]) for row in raw.values()}


# ---------------------------------------------------------------- OpenDART
def dart_get(http: Http, key: str, name: str, **params) -> dict:
    data = http.get_json(DART + name + ".json?" + urlencode({"crtfc_key": key, **params}))
    status = data.get("status")
    if status == "013":
        return {"list": []}
    if status != "000":
        raise SourceError(f"DART {name} {status} {data.get('message', '')}".strip())
    return data


def dart_corp_codes(http: Http, key: str) -> dict[str, str]:
    archive = zipfile.ZipFile(io.BytesIO(http.get(DART + "corpCode.xml?" + urlencode({"crtfc_key": key}))))
    root = ElementTree.fromstring(archive.read(archive.namelist()[0]))
    codes = {}
    for item in root.iter("list"):
        stock = (item.findtext("stock_code") or "").strip()
        if stock:
            codes[stock] = item.findtext("corp_code").strip()
    return codes


def number(value) -> float | None:
    text = str(value or "").replace(",", "").strip()
    if not text or text in {"-", "－"}:
        return None
    negative = text.startswith("(") and text.endswith(")")
    try:
        result = float(text.strip("()"))
    except ValueError:
        return None
    return -result if negative else result


def dart_latest_report(http: Http, key: str, corp: str, today: date) -> tuple[int, str, str, int, list[dict]]:
    """가장 최근 정기보고서의 연결 전체 재무제표."""
    for year in (today.year, today.year - 1, today.year - 2):
        for code, name, months in DART_REPORTS:
            rows = dart_get(http, key, "fnlttSinglAcntAll", corp_code=corp, bsns_year=year, reprt_code=code, fs_div="CFS").get("list") or []
            if rows:
                return year, code, name, months, rows
    raise SourceError("정기보고서 재무제표 없음")


def account(rows: list[dict], ids: tuple[str, ...], names: tuple[str, ...]) -> dict | None:
    for row in rows:
        if row.get("account_id") in ids:
            return row
    for row in rows:
        label = re.sub(r"\s", "", row.get("account_nm", ""))
        if any(name in label for name in names) and row.get("sj_div") in {"IS", "CIS", "BS", None}:
            return row
    return None


def dart_company(http: Http, key: str, corp: str, symbol: str, today: date) -> dict:
    year, code, name, months, rows = dart_latest_report(http, key, corp, today)
    rcept = rows[0].get("rcept_no", "")
    url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}" if rcept else "https://dart.fss.or.kr/"
    out: dict = {"market": "KR", "source": "OpenDART(금융감독원 전자공시)", "sourceUrl": url, "scope": "연결",
                 "currency": "KRW", "accounting": "K-IFRS", "report": {"year": year, "code": code, "name": name, "rceptNo": rcept}}
    eps_ids = ("ifrs-full_BasicEarningsLossPerShare", "ifrs_BasicEarningsLossPerShare")
    eps_row = account(rows, eps_ids, ("기본주당이익", "기본주당순이익", "기본주당손익"))
    ttm = None
    if eps_row:
        if months == 12:
            ttm = number(eps_row.get("thstrm_amount"))
            basis = f"{year} 사업연도 기본 EPS(연결)"
        else:
            current = number(eps_row.get("thstrm_add_amount")) or number(eps_row.get("thstrm_amount"))
            prior_same = number(eps_row.get("frmtrm_add_amount")) or number(eps_row.get("frmtrm_amount"))
            annual = dart_get(http, key, "fnlttSinglAcntAll", corp_code=corp, bsns_year=year - 1, reprt_code="11011", fs_div="CFS").get("list") or []
            annual_row = account(annual, eps_ids, ("기본주당이익", "기본주당순이익", "기본주당손익"))
            last_year = number(annual_row.get("thstrm_amount")) if annual_row else None
            if None not in (current, prior_same, last_year):
                ttm = round(last_year + current - prior_same, 2)
            basis = f"{year - 1} 연간 + {year} {months}개월 누적 − {year - 1} {months}개월 누적 기본 EPS(연결)"
        out["ttmEps"] = {"value": ttm, "basis": basis, "asOf": rcept[:8] and f"{rcept[:4]}-{rcept[4:6]}-{rcept[6:8]}",
                         "periodEnd": f"{year}-{months:02d}", "url": url}
        if ttm is None:
            out["ttmEps"]["missing"] = "비교 기간 EPS 미확보"
    else:
        out["ttmEps"] = {"value": None, "missing": "기본주당이익 계정 미확인", "url": url}
    equity_row = account(rows, ("ifrs-full_EquityAttributableToOwnersOfParent",), ("지배기업의소유주에게귀속되는자본", "지배기업소유주지분"))
    shares = dart_get(http, key, "stockTotqySttus", corp_code=corp, bsns_year=year, reprt_code=code).get("list") or []
    total = next((r for r in shares if re.sub(r"\s", "", r.get("se", "")) in {"합계", "계"}), None)
    floating = number(total.get("distb_stock_co")) if total else None
    equity = number(equity_row.get("thstrm_amount")) if equity_row else None
    if equity and floating:
        out["bps"] = {"value": round(equity / floating, 2), "equity": equity, "shares": floating, "asOf": out["ttmEps"].get("asOf"),
                      "basis": "지배기업 소유주지분 ÷ 유통주식수(보통주+우선주 합계, 자기주식 제외)", "url": url}
    else:
        out["bps"] = {"value": None, "missing": "지배주주지분 또는 유통주식수 미확보", "url": url}
    out["returns"] = dart_returns(http, key, corp, today)
    return out


def dart_returns(http: Http, key: str, corp: str, today: date) -> dict:
    dividends, buybacks = [], []
    for year in (today.year - 1, today.year - 2):
        for row in dart_get(http, key, "alotMatter", corp_code=corp, bsns_year=year, reprt_code="11011").get("list") or []:
            label = re.sub(r"\s", "", row.get("se", ""))
            kind = row.get("stock_knd") or ""
            if "주당현금배당금" in label and kind in {"보통주", ""}:
                dividends.append({"year": year, "field": "dps", "value": number(row.get("thstrm")), "unit": "원", "rceptNo": row.get("rcept_no")})
            elif "현금배당성향" in label:
                dividends.append({"year": year, "field": "payoutRatio", "value": number(row.get("thstrm")), "unit": "%",
                                  "basis": "연결" if "연결" in label else "별도", "rceptNo": row.get("rcept_no")})
            elif "현금배당금총액" in label:
                dividends.append({"year": year, "field": "paid", "value": number(row.get("thstrm")), "unit": "백만원", "rceptNo": row.get("rcept_no")})
        for row in dart_get(http, key, "tesstkAcqsDspsSttus", corp_code=corp, bsns_year=year, reprt_code="11011").get("list") or []:
            if "총계" in (row.get("acqs_mth1", "") + row.get("acqs_mth2", "")) and (row.get("stock_knd") or "") in {"보통주", ""}:
                buybacks.append({"year": year, "begin": number(row.get("bsis_qy")), "acquired": number(row.get("change_qy_acqs")),
                                 "disposed": number(row.get("change_qy_dsps")), "retired": number(row.get("change_qy_incnr")),
                                 "end": number(row.get("trmend_qy")), "unit": "주", "rceptNo": row.get("rcept_no")})
    begin = today.replace(year=today.year - 1).strftime("%Y%m%d")
    plans = []
    for row in dart_get(http, key, "tsstkAqDecsn", corp_code=corp, bgn_de=begin, end_de=today.strftime("%Y%m%d")).get("list") or []:
        plans.append({"kind": "자기주식 취득 결정", "decided": row.get("aq_dd"), "shares": number(row.get("aqpln_stk_ostk")),
                      "amount": number(row.get("aqpln_prc_ostk")), "from": row.get("aqexpd_bgd"), "to": row.get("aqexpd_edd"),
                      "purpose": row.get("aq_pp"), "rceptNo": row.get("rcept_no"),
                      "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={row.get('rcept_no')}"})
    disclosures = []
    for row in dart_get(http, key, "list", corp_code=corp, bgn_de=begin, end_de=today.strftime("%Y%m%d"), page_count=100).get("list") or []:
        title = row.get("report_nm", "")
        if re.search(r"주식소각결정|자기주식\s*소각|현금ㆍ현물배당결정|현금·현물배당결정|자기주식취득결정|주주환원|밸류업", title):
            disclosures.append({"date": row.get("rcept_dt"), "title": re.sub(r"\s+", " ", title).strip(), "rceptNo": row.get("rcept_no"),
                                "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={row.get('rcept_no')}"})
    return {"dividends": dividends, "treasury": buybacks, "plans": plans, "disclosures": disclosures[:12],
            "notes": ["계획은 이사회 결정 공시, 실제 집행은 사업보고서의 자기주식 취득·처분·소각 수량으로 구분"]}


# ---------------------------------------------------------------- 실행
def collect(page: str, previous: dict | None, http: Http, now: datetime, dart_key: str | None) -> dict:
    global TODAY
    TODAY = now.date()
    markets = load_markets(page)
    old = (previous or {}).get("companies") or {}
    companies: dict[str, dict] = {}
    sources = {"sec": {"status": "waiting"}, "dart": {"status": "unconfigured" if not dart_key else "waiting"}}
    at = iso(now)
    ciks = corp = None
    for symbol, market in markets.items():
        if market == "OTHER":
            companies[symbol] = {"market": "OTHER", "status": "unconnected", "label": "데이터 미연결 · 해당 거래소 공시 수집 미구현"}
            continue
        if market == "KR" and not dart_key:
            companies[symbol] = {"market": "KR", "status": "unconnected", "label": "데이터 미연결 · DART_API_KEY 미설정"}
            continue
        try:
            if market == "US":
                ciks = ciks or sec_ciks(http)
                if symbol.replace(".", "-") not in ciks and symbol not in ciks:
                    raise SourceError("SEC 티커 목록에 없음(해외 발행사일 수 있음)")
                row = sec_company(http, ciks.get(symbol) or ciks[symbol.replace(".", "-")], symbol)
                sources["sec"] = {"status": "ok", "lastSuccessAt": at}
            else:
                corp = corp or dart_corp_codes(http, dart_key)
                if symbol not in corp:
                    raise SourceError("DART 고유번호 없음")
                row = dart_company(http, dart_key, corp[symbol], symbol, now.date())
                sources["dart"] = {"status": "ok", "lastSuccessAt": at}
            row.update(status="updated", label="공시 자료 확인", checkedAt=at, lastSuccessAt=at)
            companies[symbol] = row
        except (SourceError, KeyError, ValueError, zipfile.BadZipFile, ElementTree.ParseError) as error:
            keep = old.get(symbol)
            message = redact(str(error))[:300]
            if keep and keep.get("lastSuccessAt"):
                companies[symbol] = dict(keep, status="delayed", label="갱신 지연 · 마지막 확인 자료 유지", checkedAt=at, error=message)
            else:
                companies[symbol] = {"market": market, "status": "delayed", "label": "수집 실패", "checkedAt": at, "error": message}
            key = "sec" if market == "US" else "dart"
            sources[key] = {"status": "delayed", "error": message,
                            "lastSuccessAt": ((previous or {}).get("sources") or {}).get(key, {}).get("lastSuccessAt")}
    return {"schemaVersion": SCHEMA, "run": {"at": at}, "sources": sources, "companies": companies,
            "notice": "공시 확정 실적·주주환원 원값. 컨센서스·자체 전망 아님."}


def validate(data: dict) -> list[str]:
    problems = []
    if data.get("schemaVersion") != SCHEMA:
        problems.append("schemaVersion 불일치")
    for symbol, row in (data.get("companies") or {}).items():
        if row.get("status") not in {"updated", "delayed", "unconnected"}:
            problems.append(f"{symbol}: 상태값 오류")
        for field in ("ttmEps", "bps"):
            item = row.get(field)
            if item and item.get("value") is not None and not isinstance(item["value"], (int, float)):
                problems.append(f"{symbol}: {field} 형식 오류")
        for link in re.findall(r'"(?:url|sourceUrl)":\s*"([^"]+)"', json.dumps(row)):
            if not re.match(r"https://(?:www\.sec\.gov|data\.sec\.gov|dart\.fss\.or\.kr|opendart\.fss\.or\.kr)/", link):
                problems.append(f"{symbol}: 허용되지 않은 출처 링크 {link}")
    return problems


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False)
    try:
        with pending:
            pending.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        os.replace(pending.name, path)
    finally:
        Path(pending.name).unlink(missing_ok=True)


def main(argv: list[str] | None = None, http: Http | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--index", type=Path, default=INDEX)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--now")
    args = parser.parse_args(argv)
    if args.validate:
        data = read_json(args.data)
        problems = ["자료 없음"] if data is None else validate(data)
        for problem in problems:
            print("검증 실패 ·", problem)
        print("검증 통과" if not problems else f"검증 실패 {len(problems)}건")
        return 1 if problems else 0
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else datetime.now(timezone.utc)
    global TODAY
    TODAY = now.date()
    data = collect(args.index.read_text(encoding="utf-8"), read_json(args.data), http or Http(), now, os.environ.get("DART_API_KEY"))
    problems = validate(data)
    if problems:
        for problem in problems:
            print("검증 실패 ·", problem)
        return 1
    for symbol, row in data["companies"].items():
        eps = (row.get("ttmEps") or {}).get("value")
        bps = (row.get("bps") or {}).get("value")
        print(f"{symbol} · {row['label']} · TTM EPS {eps} · BPS {bps}")
    if args.dry_run and not args.output:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0
    write_atomic(args.output if args.dry_run else args.data, data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
