#!/usr/bin/env python3
"""STOCK REPORTS 공통 최신 종가 수집기.

index.html에 게시된 보고서의 종목마다 거래소의 직전 완료 정규장 종가를 저장한다.
- 거래소 시간대·서머타임: Yahoo chart 응답의 exchangeTimezoneName(IANA)을 zoneinfo로 처리.
- 휴장일: 휴장일에는 새 일봉이 없으므로 마지막 거래일 종가를 그대로 유지.
- 조기 폐장: 당일 봉은 응답의 정규장 종료 시각(currentTradingPeriod.regular.end)과
  공급원 반영 여유(SETTLE_MINUTES)가 지난 뒤에만 완료 종가로 인정.
- 이전 거래일 응답은 저장된 더 최신 종가를 덮어쓰지 않는다. 같은 거래일 값이 바뀌면 정정으로 기록.
- 실패하면 마지막 검증 종가·기준일·마지막 성공 시각을 유지하고 '갱신 지연'으로 표시.
표준 라이브러리만 사용한다.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from urllib.parse import quote as urlquote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
DATA = ROOT / "data.json"
INDEX = REPO / "index.html"
SCHEMA = 1
SETTLE_MINUTES = 20
SOURCE_NAME = "Yahoo Finance chart API"
SOURCE_URL = "https://finance.yahoo.com/quote/{symbol}/history/"
REPORT_PAYLOAD = re.compile(r'(?s)<script\s+id="payload"\s+type="application/octet-stream"\s*>(.*?)</script>')
EXCHANGES = {  # Yahoo exchangeName → 화면 표기
    "KSC": "KRX 유가증권시장", "KOE": "KRX 코스닥", "NMS": "NASDAQ", "NGM": "NASDAQ", "NCM": "NASDAQ",
    "NYQ": "NYSE", "PCX": "NYSE Arca", "ASE": "NYSE American", "JPX": "도쿄증권거래소", "TYO": "도쿄증권거래소",
    "TAI": "대만증권거래소", "TWO": "대만 장외시장", "HKG": "홍콩증권거래소",
}


class SourceError(Exception):
    pass


SECRET_PARAM = re.compile(r"((?:serviceKey|crtfc_key)=)[^&\s'\"]+", re.I)


def redact(text: str) -> str:
    """공개 data.json에 저장되는 오류 문구에서 API 키를 지운다."""
    text = SECRET_PARAM.sub(r"\1***", text)
    for name in ("DATA_GO_KR_KEY", "DART_API_KEY"):
        value = os.environ.get(name)
        if value and len(value) >= 6:
            text = text.replace(value, "***").replace(urlquote(value, safe=""), "***")
    return text


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------- 종목 목록
def load_reports(page: str) -> dict[str, str]:
    payload = REPORT_PAYLOAD.search(page)
    if payload is None:
        raise ValueError("index.html에서 공개 보고서 목록을 찾을 수 없음")
    reports: dict[str, tuple[str, str]] = {}
    for line in payload[1].strip().splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        symbol = base64.b64decode(parts[0]).decode("utf-8").strip()
        if symbol not in reports or reports[symbol][0] < parts[1]:
            reports[symbol] = (parts[1], base64.b64decode(parts[2]).decode("utf-8"))
    return {symbol: row[1] for symbol, row in reports.items()}


def yahoo_symbols(symbol: str, report: str) -> tuple[str, ...]:
    """outputs/stock_quotes.py와 같은 규칙으로 보고서의 거래소 표기에서 상장 종목을 정한다."""
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.^=-]{0,19}", symbol):
        return ()
    found = re.search(r"(?im)^[-* ]*(?:거래소|시장)\s*[:：]\s*([^\r\n]+)", report)
    market = found[1] if found else ""
    if re.fullmatch(r"[0-9]{6}", symbol):
        if re.search(r"상하이|\b(?:SSE|XSHG)\b", market, re.I):
            return (symbol + ".SS",)
        if re.search(r"선전|심천|\b(?:SZSE|XSHE)\b", market, re.I):
            return (symbol + ".SZ",)
        if re.search(r"중국|대만|일본|홍콩|\b(?:TWSE|TPEX|TSE|JPX|HKEX)\b", market, re.I):
            return ()
        if re.search(r"코스닥|\bKOSDAQ\b", market, re.I):
            return (symbol + ".KQ",)
        if re.search(r"코스피|유가증권|\bKOSPI\b", market, re.I):
            return (symbol + ".KS",)
        return (symbol + ".KS", symbol + ".KQ")
    if symbol.isdecimal():
        if re.search(r"일본|도쿄|\b(?:TSE|JPX|XTKS)\b", market, re.I):
            return (symbol + ".T",)
        if re.search(r"대만|타이완|\b(?:TWSE|TPEX|XTAI)\b", market, re.I):
            return (symbol + ".TW", symbol + ".TWO")
        if re.search(r"홍콩|\b(?:HKEX|XHKG)\b", market, re.I):
            return (symbol.zfill(4) + ".HK",)
        return ()
    if re.fullmatch(r"[A-Z0-9]+\.[A-Z]{1,2}", symbol):
        return (symbol,) if symbol.endswith((".T", ".KS", ".KQ", ".TW", ".HK")) else (symbol, symbol.replace(".", "-"))
    return (symbol,)


# ---------------------------------------------------------------- 수집
class Http:
    def get_json(self, url: str) -> dict:
        request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        try:
            with urlopen(request, timeout=15) as response:
                return json.load(response)
        except Exception as error:  # noqa: BLE001 - 출처 실패 사유를 그대로 기록
            raise SourceError(f"{type(error).__name__}: {error}") from error


def select_close(result: dict, symbol: str, now: datetime) -> dict:
    """응답에서 직전 완료 정규장 종가 하나를 고른다."""
    meta = result.get("meta") or {}
    currency = meta.get("currency") or ""
    if meta.get("symbol") != symbol or not re.fullmatch(r"[A-Z]{3}", currency):
        raise SourceError("상장 종목 또는 통화 불일치")
    if symbol.endswith((".KS", ".KQ")) and currency != "KRW":
        raise SourceError("한국 종목 통화 불일치")
    zone = ZoneInfo(meta["exchangeTimezoneName"])
    market_today = now.astimezone(zone).date()
    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    end_epoch = regular.get("end")
    regular_epoch = meta.get("regularMarketTime")
    hint = meta.get("priceHint")
    digits = hint if type(hint) is int and 0 <= hint <= 6 else 2
    quote = (result.get("indicators") or {}).get("quote") or [{}]
    closes = quote[0].get("close") or []
    adjusted = ((result.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or []
    stamps = result.get("timestamp") or []
    rows = [(stamp, close, adjusted[i] if i < len(adjusted) else None) for i, (stamp, close) in enumerate(zip(stamps, closes))]
    settled = lambda end: now.timestamp() >= end + SETTLE_MINUTES * 60  # noqa: E731
    if end_epoch and regular_epoch and end_epoch <= regular_epoch and settled(end_epoch):
        closed_day = datetime.fromtimestamp(end_epoch, zone).date()
        if datetime.fromtimestamp(regular_epoch, zone).date() == closed_day and not any(
            isinstance(price, (int, float)) and datetime.fromtimestamp(stamp, zone).date() == closed_day
            for stamp, price, _ in rows
        ):
            # 일부 응답은 당일 일봉을 비워 두고 정규장 종가만 메타에 담는다.
            rows.append((regular_epoch, meta.get("regularMarketPrice"), None))
    for stamp, price, adj in sorted(rows, key=lambda row: row[0], reverse=True):
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not isfinite(price) or price <= 0:
            continue
        day = datetime.fromtimestamp(stamp, zone).date()
        if day > market_today:
            continue
        if day == market_today:
            # 당일 봉은 오늘 정규장 종료(조기 폐장 포함)와 반영 여유가 지난 경우에만 완료 종가.
            if not end_epoch or datetime.fromtimestamp(end_epoch, zone).date() != day or not settled(end_epoch):
                continue
        row = {
            "price": round(float(price), digits), "currency": currency, "day": day.isoformat(),
            "zone": zone.key, "exchange": EXCHANGES.get(meta.get("exchangeName", ""), meta.get("fullExchangeName") or meta.get("exchangeName") or "미확인"),
            "basis": "regular-close", "sourceSymbol": symbol,
        }
        if isinstance(adj, (int, float)) and isfinite(adj) and adj > 0:
            row["adjustedClose"] = round(float(adj), digits)
        return row
    raise SourceError("완료된 정규장 종가 없음")


LICENSES = {
    "yahoo": {"confirmed": False, "label": "Yahoo 약관상 재배포 제한 · 공개 게시 이용 조건 미확인"},
    "datagokr": {"confirmed": True, "label": "공공데이터포털 금융위원회_주식시세정보 · 공공누리 제4유형(출처표시·상업적 이용금지·변경금지)"},
}
DATA_GO_KR_URL = os.environ.get("DATA_GO_KR_STOCK_URL") or \
    "https://apis.data.go.kr/1160100/service/GetStockSecuritiesInfoService/getStockPriceInfo"


def fetch_kr_official(http: Http, key: str, code: str, now: datetime) -> dict:
    """금융위원회 주식시세정보: 기준일 다음 영업일 13시 이후 갱신되는 KRX 종가."""
    begin = (now.astimezone(ZoneInfo("Asia/Seoul")).date() - timedelta(days=20)).strftime("%Y%m%d")
    query = {"serviceKey": key, "resultType": "json", "numOfRows": "30", "pageNo": "1", "likeSrtnCd": code, "beginBasDt": begin}
    from urllib.parse import urlencode
    data = http.get_json(DATA_GO_KR_URL + "?" + urlencode(query))
    try:
        header = data["response"]["header"]
        if header.get("resultCode") not in ("00", "0"):
            raise SourceError(f"공공데이터포털 {header.get('resultCode')} {header.get('resultMsg', '')}")
        items = data["response"]["body"]["items"]
        items = items.get("item", []) if isinstance(items, dict) else []
    except (KeyError, TypeError) as error:
        raise SourceError("공공데이터포털 응답 형식 불일치") from error
    items = [items] if isinstance(items, dict) else items
    rows = [row for row in items if str(row.get("srtnCd", "")).lstrip("A") == code and str(row.get("clpr", "")).strip()]
    if not rows:
        raise SourceError("공공데이터포털 종가 없음")
    latest = max(rows, key=lambda row: row["basDt"])
    day = f"{latest['basDt'][:4]}-{latest['basDt'][4:6]}-{latest['basDt'][6:8]}"
    market = {"KOSPI": "KRX 유가증권시장", "KOSDAQ": "KRX 코스닥", "KONEX": "KRX 코넥스"}.get(latest.get("mrktCtg", ""), "KRX")
    return {"price": float(str(latest["clpr"]).replace(",", "")), "currency": "KRW", "day": day, "zone": "Asia/Seoul",
            "exchange": market, "basis": "regular-close", "sourceSymbol": code, "provider": "datagokr"}


def fetch_close(http: Http, candidates: tuple[str, ...], now: datetime) -> dict:
    errors = []
    for candidate in candidates:
        for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
            url = f"https://{host}/v8/finance/chart/{urlquote(candidate, safe='')}?interval=1d&range=1mo&events=div%7Csplit"
            try:
                result = http.get_json(url)["chart"]["result"][0]
                return select_close(result, candidate, now)
            except (SourceError, KeyError, IndexError, TypeError, ValueError) as error:
                errors.append(f"{candidate}@{host}: {error}")
    raise SourceError("; ".join(errors[-2:]) or "조회 가능한 상장 종목 없음")


# ---------------------------------------------------------------- 병합
STATUS_LABELS = {
    "updated": "새 종가 반영", "no-new": "새 거래일 없음", "corrected": "같은 거래일 종가 정정",
    "stale": "이전 거래일 응답 · 기존 값 유지", "delayed": "갱신 지연 · 마지막 검증 종가 유지",
    "unsupported": "자동 수집 미지원 거래소",
}


def merge(previous: dict | None, fresh: dict | None, error: str | None, now: datetime) -> dict:
    at = iso(now)
    if fresh is None:
        if previous and previous.get("price"):
            kept = dict(previous)
            kept.update(status="delayed", label=STATUS_LABELS["delayed"], checkedAt=at, error=error)
            return kept
        return {"status": "delayed" if error != "unsupported" else "unsupported",
                "label": STATUS_LABELS["delayed" if error != "unsupported" else "unsupported"],
                "checkedAt": at, "error": None if error == "unsupported" else error}
    row = dict(fresh)
    provider = row.pop("provider", "yahoo")
    if provider == "datagokr":
        row.update(source="금융위원회_주식시세정보(공공데이터포털)", sourceUrl="https://www.data.go.kr/data/15094808/openapi.do")
    else:
        row.update(source=SOURCE_NAME, sourceUrl=SOURCE_URL.format(symbol=urlquote(fresh["sourceSymbol"], safe="")))
    row.update(checkedAt=at, collectedAt=at, lastSuccessAt=at, license=LICENSES[provider], error=None)
    if not previous or not previous.get("day"):
        row.update(status="updated", label=STATUS_LABELS["updated"])
        return row
    if fresh["day"] < previous["day"]:
        kept = dict(previous)
        kept.update(status="stale", label=STATUS_LABELS["stale"], checkedAt=at, lastSuccessAt=at, error=None)
        return kept
    revisions = list(previous.get("revisions") or [])
    if fresh["day"] == previous["day"]:
        if abs(fresh["price"] - previous["price"]) < 1e-9 and fresh["currency"] == previous["currency"]:
            kept = dict(previous)
            kept.update(status="no-new", label=STATUS_LABELS["no-new"], checkedAt=at, lastSuccessAt=at, error=None)
            if "adjustedClose" in fresh:
                kept["adjustedClose"] = fresh["adjustedClose"]
            return kept
        revisions.append({"day": previous["day"], "from": previous["price"], "to": fresh["price"], "at": at})
        row.update(status="corrected", label=STATUS_LABELS["corrected"], revisions=revisions[-5:],
                   collectedAt=previous.get("collectedAt", at))
        return row
    row.update(status="updated", label=STATUS_LABELS["updated"])
    if revisions:
        row["revisions"] = revisions[-5:]
    return row


def collect(page: str, previous: dict | None, http: Http, now: datetime, kr_key: str | None = None) -> dict:
    old = (previous or {}).get("quotes") or {}
    quotes = {}
    for symbol, report in sorted(load_reports(page).items()):
        candidates = yahoo_symbols(symbol, report)
        if not candidates:
            quotes[symbol] = merge(old.get(symbol), None, "unsupported", now)
            continue
        try:
            if kr_key and candidates[0].endswith((".KS", ".KQ")):
                # 이용 조건이 확인된 공공데이터를 우선 사용. 실패하면 Yahoo로 대체하지 않고 지연으로 둔다.
                fresh, error = fetch_kr_official(http, kr_key, symbol, now), None
            else:
                fresh, error = fetch_close(http, candidates, now), None
        except SourceError as failure:
            fresh, error = None, redact(str(failure))[:300]
        quotes[symbol] = merge(old.get(symbol), fresh, error, now)
    markets: dict[str, dict] = {}
    for row in quotes.values():
        if not row.get("day"):
            continue
        market = markets.setdefault(row["exchange"], {"zone": row["zone"], "lastSession": row["day"]})
        market["lastSession"] = max(market["lastSession"], row["day"])
    ok = sum(1 for row in quotes.values() if row.get("status") in {"updated", "no-new", "corrected", "stale"})
    return {
        "schemaVersion": SCHEMA,
        "run": {"at": iso(now), "symbols": len(quotes), "succeeded": ok,
                "failed": sum(1 for row in quotes.values() if row.get("status") == "delayed")},
        "basis": "각 거래소의 직전 완료 정규장 종가(공식 종가). 수정주가는 adjustedClose에 별도 표기.",
        "source": {"name": SOURCE_NAME, "note": "기존 STOCK REPORTS 종가 출처와 동일. DATA_GO_KR_KEY가 있으면 한국 종목은 공공데이터포털 종가 사용",
                   "krOfficial": bool(kr_key)},
        "markets": dict(sorted(markets.items())),
        "quotes": quotes,
    }


# ---------------------------------------------------------------- 검증
def validate(data: dict, previous: dict | None = None) -> list[str]:
    problems = []
    if data.get("schemaVersion") != SCHEMA:
        problems.append("schemaVersion 불일치")
    quotes = data.get("quotes")
    if not isinstance(quotes, dict) or not quotes:
        return problems + ["quotes 없음"]
    run_at = parse_time(data["run"]["at"]) if data.get("run", {}).get("at") else None
    for symbol, row in quotes.items():
        if row.get("status") not in STATUS_LABELS:
            problems.append(f"{symbol}: 상태값 오류")
        if "price" not in row:
            continue
        if not (isinstance(row["price"], (int, float)) and row["price"] > 0):
            problems.append(f"{symbol}: 가격 오류")
        if not re.fullmatch(r"[A-Z]{3}", row.get("currency", "")):
            problems.append(f"{symbol}: 통화 오류")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row.get("day", "")):
            problems.append(f"{symbol}: 기준일 형식 오류")
            continue
        if row.get("basis") != "regular-close":
            problems.append(f"{symbol}: 정규장 종가가 아님")
        if run_at and row["day"] > run_at.astimezone(ZoneInfo(row["zone"])).date().isoformat():
            problems.append(f"{symbol}: 기준일이 수집 시각보다 미래")
        before = ((previous or {}).get("quotes") or {}).get(symbol)
        if before and before.get("day") and row["day"] < before["day"]:
            problems.append(f"{symbol}: 이전 거래일 자료가 최신 자료({before['day']})를 덮어씀")
    return problems


# ---------------------------------------------------------------- 입출력
def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    pending = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False)
    try:
        with pending:
            pending.write(text)
        os.replace(pending.name, path)
    finally:
        Path(pending.name).unlink(missing_ok=True)


def main(argv: list[str] | None = None, http: Http | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--index", type=Path, default=INDEX)
    parser.add_argument("--dry-run", action="store_true", help="저장하지 않고 --output에 결과 기록")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--validate", action="store_true", help="저장된 자료만 검증")
    parser.add_argument("--against", type=Path, help="검증 시 비교할 이전 data.json")
    parser.add_argument("--now", help="테스트용 기준 시각(ISO 8601)")
    args = parser.parse_args(argv)

    if args.validate:
        data = read_json(args.data)
        problems = ["자료 없음"] if data is None else validate(data, read_json(args.against) if args.against else None)
        for problem in problems:
            print("검증 실패 ·", problem)
        print("검증 통과" if not problems else f"검증 실패 {len(problems)}건")
        return 1 if problems else 0

    now = parse_time(args.now) if args.now else utc_now()
    previous = read_json(args.data)
    data = collect(args.index.read_text(encoding="utf-8"), previous, http or Http(), now, os.environ.get("DATA_GO_KR_KEY"))
    problems = validate(data, previous)
    if problems:
        for problem in problems:
            print("검증 실패 ·", problem)
        return 1
    for symbol, row in data["quotes"].items():
        print(f"{symbol} · {row.get('label')} · {row.get('day', '-')} · {row.get('currency', '')} {row.get('price', '')}")
    destination = args.output if args.dry_run else args.data
    if args.dry_run and not destination:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0
    write_atomic(destination, data)
    print("저장 ·", destination)
    return 0


if __name__ == "__main__":
    sys.exit(main())
