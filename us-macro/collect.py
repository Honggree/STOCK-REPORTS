#!/usr/bin/env python3
"""미국 매크로 자동 추적기 (STOCK REPORTS · 매크로 → 미국).

공식 출처에서 CPI·ISM 제조업·FOMC·연준 연설·지수 종가를 확인해 us-macro/data.json을 갱신한다.
표준 라이브러리만 사용한다.

    python3 us-macro/collect.py --mode full          # 전체 확인(매일 예약 실행)
    python3 us-macro/collect.py --mode auto          # 발표 직후 확인이 필요한 출처만 수집
    python3 us-macro/collect.py --mode full --dry-run --output /tmp/us-macro.json   # 저장 없이 수집·검증
    python3 us-macro/collect.py --validate           # data.json 검증만
"""

import argparse
import contextlib
import copy
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import html
import json
from math import isfinite
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "data.json"
CRITERIA_PATH = ROOT / "criteria.json"
NEW_YORK = ZoneInfo("America/New_York")
SEOUL = ZoneInfo("Asia/Seoul")
UTC = timezone.utc
USER_AGENT = "Mozilla/5.0 (compatible; macro-tracker/1.0)"
SCHEMA_VERSION = 1

BLS_V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
CPI_SERIES = {
    "headline": "CUSR0000SA0",
    "headlineNsa": "CUUR0000SA0",
    "core": "CUSR0000SA0L1E",
    "coreNsa": "CUUR0000SA0L1E",
    "shelter": "CUSR0000SAH1",
    "energy": "CUSR0000SA0E",
}
ISM_LIST = "https://www.prnewswire.com/news/institute-for-supply-management/"
ISM_OFFICIAL = "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-report-on-business/pmi/{month}/"
FED = "https://www.federalreserve.gov"
FED_PRESS_FEED = FED + "/feeds/press_monetary.xml"
FED_SPEECH_FEED = FED + "/feeds/speeches.xml"
FED_CALENDAR = FED + "/monetarypolicy/fomccalendars.htm"
YAHOO_CHART = "https://{host}/v8/finance/chart/{symbol}?interval=1d&range=3mo"
OFFICIAL_HOSTS = ("www.bls.gov", "api.bls.gov", "www.federalreserve.gov", "www.ismworld.org",
                  "www.prnewswire.com", "finance.yahoo.com")
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
STATUS_LABELS = {
    "updated": "새 발표 반영",
    "corrected": "정정 반영",
    "no-new": "새 발표 없음",
    "delayed": "갱신 지연",
    "review": "검토 필요",
    "waiting": "확인 대기",
}


class SourceError(Exception):
    """출처 접근·파싱 실패. 해당 출처만 '갱신 지연'으로 표시한다."""


# ---------------------------------------------------------------- 공통 유틸

def iso(moment):
    return moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(value):
    if not value:
        return None
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError(f"시간대 없는 시각: {value}")
    return moment


def kst_day(moment):
    return moment.astimezone(SEOUL).date().isoformat()


def round1(value):
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def pct_change(current, previous):
    if current is None or previous in (None, 0):
        return None
    return round1((Decimal(str(current)) / Decimal(str(previous)) - 1) * 100)


def page_text(markup):
    markup = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", markup)
    markup = re.sub(r"<[^>]+>", " ", markup)
    return re.sub(r"\s+", " ", html.unescape(markup)).strip()


def local_event(day, clock, zone_name):
    hour, minute = (int(part) for part in clock.split(":"))
    return datetime.combine(date.fromisoformat(day), time(hour, minute), ZoneInfo(zone_name))


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp")
    try:
        with handle:
            handle.write(text)
        os.replace(handle.name, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(handle.name)


def dump(state):
    return json.dumps(state, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


@contextlib.contextmanager
def file_lock(path):
    """같은 작업 폴더에서 동시에 실행될 때 한 번에 하나만 data.json을 쓴다."""
    try:
        import fcntl
    except ImportError:  # Windows 로컬 실행
        yield
        return
    with open(str(path) + ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Http:
    """네트워크 접근. 테스트에서는 같은 메서드를 가진 가짜 객체로 바꾼다."""

    def get(self, url, accept="text/html,application/xhtml+xml,application/xml,application/json;q=0.9,*/*;q=0.8",
            agent=USER_AGENT):
        request = Request(url, headers={"User-Agent": agent, "Accept": accept})
        try:
            with urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8", "replace")
        except HTTPError as error:
            raise SourceError(f"HTTP {error.code} · {url}") from error
        except (URLError, OSError) as error:
            raise SourceError(f"접속 실패 · {url}") from error

    def exists(self, url):
        try:
            self.get(url)
            return True
        except SourceError:
            return False

    def post_json(self, url, body):
        request = Request(url, data=json.dumps(body).encode(), method="POST",
                          headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=45) as response:
                return response.read().decode("utf-8", "replace")
        except HTTPError as error:
            raise SourceError(f"HTTP {error.code} · {url}") from error
        except (URLError, OSError) as error:
            raise SourceError(f"접속 실패 · {url}") from error


# ---------------------------------------------------------------- CPI (BLS API)

def month_key(year, month):
    return f"{year:04d}-{month:02d}"


def previous_month(key):
    year, month = (int(part) for part in key.split("-"))
    return month_key(year - 1, 12) if month == 1 else month_key(year, month - 1)


def schedule_entry(criteria, kind, period):
    block = criteria.get("schedule", {}).get(kind, {})
    for item in block.get("releases", []):
        if item.get("period") == period:
            return item, block
    return None, block


def fetch_cpi(http, now, criteria, api_key=None):
    year = now.astimezone(NEW_YORK).year
    body = {"seriesid": list(CPI_SERIES.values()), "startyear": str(year - 2), "endyear": str(year)}
    url = BLS_V1
    if api_key:
        body["registrationkey"] = api_key
        url = BLS_V2
    try:
        result = json.loads(http.post_json(url, body))
    except ValueError as error:
        raise SourceError("BLS API 응답 형식 오류") from error
    if result.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError("BLS API · " + "; ".join(result.get("message") or ["요청 실패"]))
    values = {}
    for series in result.get("Results", {}).get("series", []):
        observed = {}
        for row in series.get("data", []):
            period = row.get("period", "")
            if not re.fullmatch(r"M(0[1-9]|1[0-2])", period):
                continue
            try:
                number = float(row["value"])
            except (KeyError, ValueError):
                continue  # BLS는 미발표 월을 '-'로 표시한다.
            observed[month_key(int(row["year"]), int(period[1:]))] = number
        values[series.get("seriesID")] = observed
    missing = [sid for sid in CPI_SERIES.values() if not values.get(sid)]
    if missing:
        raise SourceError("BLS API 시계열 누락 · " + ", ".join(missing))
    latest = max(values[CPI_SERIES["headline"]])
    if any(latest not in values[sid] for sid in CPI_SERIES.values()):
        raise SourceError(f"CPI {latest} 시계열 일부 미발표")
    prior = previous_month(latest)
    year_ago = month_key(int(latest[:4]) - 1, int(latest[5:]))

    def mom(name, period):
        series = values[CPI_SERIES[name]]
        return pct_change(series.get(period), series.get(previous_month(period)))

    def yoy(name):
        series = values[CPI_SERIES[name]]
        return pct_change(series.get(latest), series.get(year_ago))

    metrics = {
        "headlineMoM": mom("headline", latest), "headlineMoMPrev": mom("headline", prior),
        "headlineYoY": yoy("headlineNsa"),
        "coreMoM": mom("core", latest), "coreMoMPrev": mom("core", prior), "coreYoY": yoy("coreNsa"),
        "shelterMoM": mom("shelter", latest), "shelterMoMPrev": mom("shelter", prior),
        "energyMoM": mom("energy", latest), "energyMoMPrev": mom("energy", prior),
    }
    if metrics["headlineMoM"] is None or metrics["coreMoM"] is None:
        raise SourceError(f"CPI {latest} 전월비 계산 불가")
    entry, block = schedule_entry(criteria, "cpi", latest)
    released = None
    notes = []
    url = "https://www.bls.gov/news.release/cpi.nr0.htm"
    if entry:
        moment = local_event(entry["date"], block.get("time", "08:30"), block.get("timezone", "America/New_York"))
        released = moment.isoformat()
        stamp = moment.strftime("%m%d%Y")
        url = f"https://www.bls.gov/news.release/archives/cpi_{stamp}.htm"
    else:
        notes.append("발표 시각 미확인 · criteria.json 일정에 해당 월 추가 필요")
    return {
        "id": f"cpi:{latest}",
        "kind": "cpi",
        "period": latest,
        "releasedAt": released,
        "url": url,
        "sourceUrl": url,
        "dataUrl": "https://data.bls.gov/timeseries/CUSR0000SA0L1E",
        "values": metrics,
        "basis": "BLS 공개 API 계절조정 지수로 전월비, 원계열 지수로 전년비 산출(소수 첫째 자리 반올림)",
        "notes": notes,
    }


# ---------------------------------------------------------------- ISM 제조업

def fetch_ism(http, now, criteria):
    listing = http.get(ISM_LIST)
    candidates = {}
    pattern = (r'href="(/news-releases/manufacturing-pmi-at-[0-9-]+-(' + "|".join(MONTHS) +
               r')-(\d{4})-ism-manufacturing-pmi-report-\d+\.html)"')
    for link, month, year in re.findall(pattern, listing, flags=re.I):
        key = month_key(int(year), MONTHS.index(month.lower()) + 1)
        candidates.setdefault(key, "https://www.prnewswire.com" + link)
    if not candidates:
        raise SourceError("ISM 보고서 목록 파싱 실패")
    period = max(candidates)
    url = candidates[period]
    text = page_text(http.get(url))
    month_name = MONTHS[int(period[5:]) - 1].capitalize()
    glance_at = text.find(f"MANUFACTURING AT A GLANCE {month_name} {period[:4]}")
    if glance_at < 0:
        raise SourceError(f"ISM 보고서 연도·기준월 검증 실패 · {period}")
    glance = text[glance_at:text.find("OVERALL ECONOMY", glance_at)]
    number = r"(\d{2}(?:\.\d)?)"

    def row(label):
        match = re.search(label + r"\s+" + number + r"\s+" + number + r"\s+[+-]?\d", glance)
        if not match:
            raise SourceError(f"ISM 표 항목 파싱 실패 · {label}")
        return float(match[1]), float(match[2])

    pmi = row(r"Manufacturing PMI\s*®?")
    orders = row(r"New Orders")
    inventories = row(r"(?<=\d )Inventories")
    customers = row(r"Customers[’'] Inventories")
    prices = row(r"Prices")
    dateline = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}), (\d{4}) /PRNewswire/", text)
    if not dateline:
        raise SourceError("ISM 발표일 파싱 실패")
    month_index = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(dateline[1][:3].lower())
    release_day = date(int(dateline[3]), month_index + 1, int(dateline[2]))
    expected_month = int(period[5:]) % 12 + 1
    if release_day.month != expected_month:
        raise SourceError(f"ISM 발표일과 기준월 불일치 · {period} · {release_day}")
    block = criteria.get("schedule", {}).get("ism", {})
    released = local_event(release_day.isoformat(), block.get("time", "10:00"), block.get("timezone", "America/New_York"))
    too_high = []
    notes = []
    sentence = re.search(r"\(([^)]*)\) reported that customers[’'] inventories were too high", text)
    if sentence:
        too_high = [part.strip() for part in re.split(r";\s*(?:and\s+)?|\s+and\s+", sentence[1]) if part.strip()]
    elif re.search(r"No industr(?:y|ies) reported customers[’'] inventories as too high", text, re.I):
        too_high = []
    else:
        notes.append("고객 재고 과다 업종 문장 파싱 실패 · 원문 확인 필요")
    return {
        "id": f"ism:{period}",
        "kind": "ism",
        "period": period,
        "releasedAt": released.isoformat(),
        "url": ISM_OFFICIAL.format(month=MONTHS[int(period[5:]) - 1]),
        "sourceUrl": url,
        "values": {
            "pmi": pmi[0], "pmiPrev": pmi[1],
            "newOrders": orders[0], "newOrdersPrev": orders[1],
            "inventories": inventories[0], "inventoriesPrev": inventories[1],
            "customersInventories": customers[0], "customersInventoriesPrev": customers[1],
            "prices": prices[0], "pricesPrev": prices[1],
            "customersInventoriesTooHigh": too_high,
        },
        "basis": "ISM이 PR Newswire로 배포한 보고서 원문의 'Manufacturing at a Glance' 표",
        "notes": notes,
    }


# ---------------------------------------------------------------- 연준

def fraction(text):
    text = text.strip()
    whole, _, part = text.partition("-")
    if "/" in whole:
        numerator, denominator = whole.split("/")
        return int(numerator) / int(denominator)
    value = float(whole)
    if part:
        numerator, denominator = part.split("/")
        value += int(numerator) / int(denominator)
    return value


def feed_items(xml):
    items = []
    for block in re.findall(r"(?s)<item>(.*?)</item>", xml):
        def field(name):
            match = re.search(rf"(?s)<{name}>(.*?)</{name}>", block)
            if not match:
                return ""
            value = match[1].strip()
            value = re.sub(r"^<!\[CDATA\[(.*)\]\]>$", r"\1", value, flags=re.S)
            return html.unescape(value).strip()
        items.append({"title": field("title"), "link": field("link"), "pubDate": field("pubDate")})
    return items


def parse_statement(text):
    match = re.search(
        r"decided to (raise|lower|maintain) the target range for the federal funds rate"
        r"(?: by ([0-9/ -]+?) percentage points?)? (?:to|at) ([0-9/-]+) to ([0-9/-]+) percent", text)
    if not match:
        raise SourceError("FOMC 성명 금리 결정 문장 파싱 실패")
    action, step, low, high = match.groups()
    low, high = fraction(low), fraction(high)
    change = fraction(step) if step else 0.0
    sign = {"raise": 1, "lower": -1, "maintain": 0}[action]
    change_bp = int(round(change * 100)) * sign
    previous = [low - change_bp / 100, high - change_bp / 100]
    vote = re.search(r"by a (\d+)-(\d+) vote", text)
    inflation = re.search(r"(Inflation [^.]{0,200}\.)", text)
    released = re.search(r"For release at (\d{1,2}):(\d{2}) (a\.m\.|p\.m\.)", text)
    return {
        "action": action, "changeBp": change_bp, "range": [low, high], "previousRange": previous,
        "vote": f"{vote[1]}-{vote[2]}" if vote else None,
        "inflationSentence": inflation[1] if inflation else None,
        "releaseClock": (int(released[1]) % 12 + (12 if released[3] == "p.m." else 0), int(released[2])) if released else None,
    }


def parse_projection_medians(text):
    years = re.search(r"(\d{4}) (\d{4}) (\d{4}) (\d{4}) Longer run", text)
    funds = re.search(r"Federal funds rate ((?:\d+\.\d+ ){4}\d+\.\d+)", text)
    if not years or not funds:
        return None
    values = [float(part) for part in funds[1].split()]
    labels = list(years.groups()) + ["longerRun"]
    return dict(zip(labels, values))


def fetch_fomc(http, now, criteria):
    items = feed_items(http.get(FED_PRESS_FEED))
    statements = []
    for item in items:
        found = re.search(r"/newsevents/pressreleases/monetary(\d{8})a\.htm$", item["link"])
        if item["title"].strip().lower() == "federal reserve issues fomc statement" and found:
            statements.append((found[1], item["link"]))
    if not statements:
        raise SourceError("연준 보도자료 피드에서 FOMC 성명을 찾지 못함")
    stamp, link = max(statements)
    day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
    decision = parse_statement(page_text(http.get(link)))
    clock = decision.pop("releaseClock") or (14, 0)
    released = datetime.combine(date.fromisoformat(day), time(*clock), NEW_YORK)
    conference = f"{FED}/monetarypolicy/fomcpresconf{stamp}.htm"
    projections = f"{FED}/monetarypolicy/fomcprojtabl{stamp}.htm"
    notes = []
    medians = None
    if http.exists(projections):
        try:
            medians = parse_projection_medians(page_text(http.get(projections)))
        except SourceError:
            medians = None
        if medians is None:
            notes.append("경제전망 정책금리 중간값 파싱 실패 · 원문 확인 필요")
    else:
        projections = None
    if not http.exists(conference):
        conference = None
        notes.append("기자회견 자료 미확인")
    return {
        "id": f"fomc:{day}",
        "kind": "fomc",
        "period": day,
        "releasedAt": released.isoformat(),
        "url": link,
        "sourceUrl": link,
        "pressConferenceUrl": conference,
        "projectionsUrl": projections,
        "values": {**decision, "fedFundsMedians": medians},
        "basis": "연준 FOMC 성명의 금리 결정 문장. 기자회견·연설 해석은 별도 '검토 필요'로 분리",
        "notes": notes,
    }


def fetch_speeches(http, now, since_day):
    speeches = []
    for item in feed_items(http.get(FED_SPEECH_FEED)):
        found = re.search(r"/newsevents/speech/([a-z]+)(\d{8})[a-z]\.htm$", item["link"])
        if not found:
            continue
        stamp = found[2]
        day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
        if since_day and day < since_day:
            continue
        speaker, _, title = item["title"].partition(",")
        speeches.append({
            "id": "speech:" + item["link"].rsplit("/", 1)[-1].removesuffix(".htm"),
            "date": day,
            "speaker": speaker.strip(),
            "title": title.strip() or item["title"],
            "url": item["link"],
            "classification": "검토 필요",
            "note": "연설의 정책 시사점은 자동 분류하지 않는다. 원문 확인 후 판단 이력에 기록",
        })
    return sorted(speeches, key=lambda row: (row["date"], row["id"]), reverse=True)


def month_number(name):
    name = name.strip().lower()
    for index, month in enumerate(MONTHS):
        if month.startswith(name[:3]):
            return index + 1
    raise SourceError(f"연준 일정표 월 이름 확인 불가 · {name}")


def fetch_fomc_calendar(http, now):
    markup = http.get(FED_CALENDAR)
    meetings = []
    year_now = now.astimezone(NEW_YORK).year
    for year in (year_now, year_now + 1):
        start = markup.find(f"{year} FOMC Meetings")
        if start < 0:
            continue
        stop = markup.find("FOMC Meetings", start + 20)
        section = markup[start:stop if stop > 0 else len(markup)]
        # 일정표의 월·날짜 칸만 읽는다. 아래 주석(예: 이듬해 1월 회의 안내)은 제외된다.
        for months, days in re.findall(
                r'fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<',
                section, flags=re.S):
            found = re.match(r"\s*(\d{1,2})\s*-\s*(\d{1,2})", days)
            if not found:
                continue  # 화상 회의 등 단일 일정은 FOMC 정례회의가 아니다.
            names = months.split("/")
            start_month = month_number(names[0])
            end_month = month_number(names[-1])
            meetings.append({"start": date(year, start_month, int(found[1])).isoformat(),
                             "end": date(year, end_month, int(found[2])).isoformat()})
    if not meetings:
        raise SourceError("연준 FOMC 일정표 파싱 실패")
    unique = {row["end"]: row for row in meetings}
    return [unique[key] for key in sorted(unique)]


# ---------------------------------------------------------------- 지수 종가 (기존 사이트와 같은 Yahoo 차트 출처·확정 종가 규칙)

def confirmed_closes(result, symbol, now):
    meta = result["meta"]
    if meta.get("symbol") != symbol:
        raise SourceError(f"{symbol} 응답 종목 불일치")
    zone = ZoneInfo(meta["exchangeTimezoneName"])
    market_today = now.astimezone(zone).date()
    end_epoch = meta.get("currentTradingPeriod", {}).get("regular", {}).get("end")
    rows = {}
    for epoch, price in zip(result.get("timestamp") or [], result["indicators"]["quote"][0].get("close") or []):
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not isfinite(price) or price <= 0:
            continue
        day = datetime.fromtimestamp(epoch, zone).date()
        if day > market_today:
            continue
        if day == market_today and (not end_epoch or datetime.fromtimestamp(end_epoch, zone).date() != day
                                    or now.timestamp() < end_epoch):
            continue  # 장중 값은 확정 종가가 아니다.
        rows[day.isoformat()] = round(price, 2)
    if not rows:
        raise SourceError(f"{symbol} 확정 종가 없음")
    return [[day, rows[day]] for day in sorted(rows)][-60:], zone.key


def fetch_index(http, symbol, now):
    last_error = None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = YAHOO_CHART.format(host=host, symbol=quote(symbol, safe=""))
        try:
            payload = json.loads(http.get(url, accept="application/json", agent="Mozilla/5.0"))
            return confirmed_closes(payload["chart"]["result"][0], symbol, now)
        except (SourceError, ValueError, KeyError, IndexError, TypeError) as error:
            last_error = error
    raise SourceError(f"{symbol} 종가 조회 실패 · {last_error}")


# ---------------------------------------------------------------- 상태 병합

def new_state(criteria):
    initial = criteria["initialJudgment"]
    return {
        "schemaVersion": SCHEMA_VERSION,
        "checkedAt": None,
        "lastNewRelease": None,
        "judgment": {"asOf": initial["asOf"], "macro": initial["macro"], "price": initial["price"],
                     "basis": initial["basis"], "priceBasis": initial.get("priceBasis"), "rule": None},
        "sources": {},
        "current": {},
        "releases": [],
        "speeches": [],
        "prices": {"asOf": None, "series": {}, "reaction": None},
        "upcoming": [],
        "conditions": [],
        "history": [],
        "run": {},
    }


def release_sort_key(release):
    return (release.get("period") or "", release.get("releasedAt") or "")


def add_history(state, entry):
    key = entry.get("key")
    if key and any(row.get("key") == key for row in state["history"]):
        return False  # 같은 발표·판단은 한 번만 기록한다.
    state["history"].append(entry)
    state["history"].sort(key=lambda row: row["at"])  # 이력은 지우지 않고 누적(화면은 최근 30건만 표시)
    return True


def merge_release(state, release, now):
    """새 발표·정정·중복·과거 자료를 구분해 반영한다."""
    release = copy.deepcopy(release)
    kind = release["kind"]
    existing = next((row for row in state["releases"] if row["id"] == release["id"]), None)
    current_id = state["current"].get(kind)
    current = next((row for row in state["releases"] if row["id"] == current_id), None)
    if existing is None:
        if current and release_sort_key(release) < release_sort_key(current):
            return "stale"  # 오래된 응답이 최신 값을 덮어쓰지 않는다.
        release["collectedAt"] = iso(now)
        release["revision"] = 0
        state["releases"].append(release)
        state["releases"].sort(key=lambda row: (row["kind"], release_sort_key(row)))
        state["current"][kind] = release["id"]
        add_history(state, {
            "key": f"release:{release['id']}", "at": iso(now), "date": kst_day(now), "type": "release",
            "releaseId": release["id"], "summary": summarize_release(release), "url": release["url"],
        })
        stamp = release.get("releasedAt") or iso(now)
        if not state["lastNewRelease"] or (state["lastNewRelease"].get("releasedAt") or "") <= stamp:
            state["lastNewRelease"] = {"id": release["id"], "releasedAt": release.get("releasedAt"),
                                       "collectedAt": iso(now), "kind": kind}
        return "updated"
    if existing["values"] != release["values"]:
        revision = existing.get("revision", 0) + 1
        existing.setdefault("revisions", []).append({"revision": existing.get("revision", 0),
                                                     "values": existing["values"],
                                                     "collectedAt": existing.get("collectedAt")})
        existing.update({key: value for key, value in release.items() if key not in ("collectedAt", "revision")})
        existing["revision"] = revision
        existing["correctedAt"] = iso(now)
        add_history(state, {
            "key": f"correction:{release['id']}:{revision}", "at": iso(now), "date": kst_day(now),
            "type": "correction", "releaseId": release["id"],
            "summary": "정정 · " + summarize_release(existing), "url": existing["url"],
        })
        return "corrected"
    for key in ("url", "sourceUrl", "pressConferenceUrl", "projectionsUrl", "notes", "releasedAt"):
        if key in release and release[key] != existing.get(key):
            existing[key] = release[key]
    return "no-new"


def signed(value, unit="%"):
    if value is None:
        return "미확인"
    return f"{value:+.1f}{unit}"


def summarize_release(release):
    values = release["values"]
    if release["kind"] == "cpi":
        return (f"{release['period']} CPI · 헤드라인 전월비 {signed(values['headlineMoM'])}, "
                f"근원 {signed(values['coreMoM'])}, 주거비 {signed(values['shelterMoM'])}")
    if release["kind"] == "ism":
        return (f"{release['period']} ISM 제조업 · 신규 주문 {values['newOrders']}, "
                f"투입가격 {values['prices']}, 고객 재고 {values['customersInventories']}")
    if release["kind"] == "fomc":
        low, high = values["range"]
        return f"{release['period']} FOMC · 정책금리 {low:.2f}~{high:.2f}% ({values['changeBp']:+d}bp)"
    return release["id"]


def set_source(state, name, status, now, message=None, success=True):
    source = state["sources"].setdefault(name, {})
    source["lastAttemptAt"] = iso(now)
    source["status"] = status
    source["label"] = STATUS_LABELS[status]
    source["message"] = message
    if success:
        source["lastSuccessAt"] = iso(now)


# ---------------------------------------------------------------- 조건·판단

def compare(actual, op, expected):
    return {">": actual > expected, ">=": actual >= expected, "<": actual < expected,
            "<=": actual <= expected, "==": actual == expected}[op]


def find_release(state, condition):
    target = f"{condition['source']}:{condition.get('period') or condition.get('meeting')}"
    return next((row for row in state["releases"] if row["id"] == target), None)


def evaluate_conditions(state, criteria, now):
    results = []
    for condition in criteria.get("conditions", []):
        release = find_release(state, condition)
        row = {key: condition.get(key) for key in ("id", "kind", "source", "period", "meeting", "text")}
        row["evaluatedAt"] = iso(now)
        if release is None:
            row.update(status="pending", label="발표 대기", detail=None, releaseId=None)
        elif condition.get("review"):
            row.update(status="review", label="검토 필요", releaseId=release["id"], url=release["url"],
                       detail="자동 판정하지 않는 항목 · 원문 확인")
            if release["kind"] == "ism":
                industries = release["values"].get("customersInventoriesTooHigh") or []
                row["detail"] = (f"고객 재고 {release['values']['customersInventories']} · 과다 응답 업종: "
                                 + (", ".join(industries) if industries else "없음"))
        else:
            actual = release["values"].get(condition["metric"])
            if actual is None:
                row.update(status="review", label="검토 필요", releaseId=release["id"], url=release["url"],
                           detail=f"{condition['metric']} 값 없음")
            else:
                met = compare(actual, condition["op"], condition["value"])
                row.update(status="met" if met else "unmet", label="충족" if met else "미충족",
                           releaseId=release["id"], url=release["url"],
                           detail=f"실제 {actual} · 기준 {condition['op']} {condition['value']}")
        results.append(row)
    state["conditions"] = results
    return results


def apply_rules(state, criteria, results, now):
    statuses = {row["id"]: row["status"] for row in results}
    for rule in criteria.get("rules", []):
        when = rule.get("when", {})
        ids = when.get("all") or when.get("any") or []
        if not ids:
            continue
        if "all" in when:
            applies = all(statuses.get(key) == "met" for key in ids)
        else:
            applies = any(statuses.get(key) == "met" for key in ids)
        if not applies:
            continue
        judgment = state["judgment"]
        if judgment.get("macro") == rule["macro"]:
            return None
        before = judgment.get("macro")
        judgment.update({"asOf": kst_day(now), "macro": rule["macro"], "basis": rule["reason"],
                         "rule": rule["id"], "decidedAt": iso(now)})
        add_history(state, {
            "key": f"judgment:{rule['id']}:{kst_day(now)}", "at": iso(now), "date": kst_day(now),
            "type": "judgment", "summary": f"매크로 판단 변경 · {before} → {rule['macro']}",
            "basis": rule["reason"], "conditions": ids,
            "judgment": {"macro": rule["macro"], "price": judgment.get("price")},
        })
        return rule["id"]
    return None


def build_upcoming(state, criteria, now, meetings):
    window = timedelta(hours=criteria.get("checkWindowHours", 48))
    captured = {row["id"] for row in state["releases"]}
    events = []
    for kind, title in (("cpi", "CPI"), ("ism", "ISM 제조업")):
        block = criteria.get("schedule", {}).get(kind, {})
        for item in block.get("releases", []):
            moment = local_event(item["date"], block["time"], block["timezone"])
            release_id = f"{kind}:{item['period']}"
            if release_id in captured or moment + window < now:
                continue
            month = int(item["period"][5:])
            events.append({
                "id": release_id, "kind": kind, "period": item["period"],
                "title": f"{month}월 {title}", "at": moment.isoformat(), "timeKnown": True,
                "timezone": block["timezone"], "verified": item.get("verified", False),
                "source": block.get("source"), "status": "확인 중" if moment <= now else "예정",
            })
            break
    fomc = criteria.get("schedule", {}).get("fomc", {})
    for meeting in meetings:
        release_id = f"fomc:{meeting['end']}"
        end_moment = local_event(meeting["end"], fomc.get("statementTime", "14:00"), fomc.get("timezone", "America/New_York"))
        if release_id in captured or end_moment + window < now:
            continue
        events.append({
            "id": release_id, "kind": "fomc", "period": meeting["end"], "title": "FOMC",
            "start": meeting["start"], "end": meeting["end"], "timeKnown": False,
            "timezone": fomc.get("timezone", "America/New_York"), "verified": True,
            "source": fomc.get("source"), "status": "확인 중" if end_moment <= now else "예정",
        })
        break
    for event in events:
        event["conditions"] = [row["id"] for row in criteria.get("conditions", [])
                               if row["source"] == event["kind"] and
                               (row.get("period") or row.get("meeting")) == event["period"]]
    state["upcoming"] = sorted(events, key=lambda row: row.get("at") or row["start"] + "T23:59:59-05:00")
    return state["upcoming"]


def due_sources(state, criteria, now, meetings):
    """발표 직후 확인이 필요한 출처. 첫 확인에 자료가 없으면 창 안의 다음 실행에서 다시 확인한다."""
    window = timedelta(hours=criteria.get("checkWindowHours", 48))
    captured = {row["id"] for row in state["releases"]}
    due = set()
    for kind in ("cpi", "ism"):
        block = criteria.get("schedule", {}).get(kind, {})
        for item in block.get("releases", []):
            moment = local_event(item["date"], block["time"], block["timezone"])
            if moment <= now <= moment + window and f"{kind}:{item['period']}" not in captured:
                due.add(kind)
    fomc = criteria.get("schedule", {}).get("fomc", {})
    for meeting in meetings:
        moment = local_event(meeting["end"], fomc.get("statementTime", "14:00"), fomc.get("timezone", "America/New_York"))
        if moment <= now <= moment + window and f"fomc:{meeting['end']}" not in captured:
            due.update({"fomc", "speeches"})
    if due & {"cpi", "fomc"}:
        due.add("prices")
    return due


def update_reaction(state):
    """최신 CPI 발표일의 종가와 직전 거래일 종가 비교. 확정 종가가 없으면 미확인."""
    cpi = next((row for row in state["releases"] if row["id"] == state["current"].get("cpi")), None)
    if not cpi or not cpi.get("releasedAt"):
        state["prices"]["reaction"] = None
        return
    day = parse_time(cpi["releasedAt"]).astimezone(NEW_YORK).date().isoformat()
    reaction = {"releaseId": cpi["id"], "day": day, "series": {}}
    for symbol, rows in state["prices"].get("series", {}).items():
        closes = rows.get("closes", [])
        on_day = next((value for stamp, value in closes if stamp == day), None)
        before = [row for row in closes if row[0] < day]
        if on_day is None or not before:
            reaction["series"][symbol] = {"status": "미확인", "change": None}
        else:
            reaction["series"][symbol] = {"status": "확인", "change": pct_change(on_day, before[-1][1]),
                                          "close": on_day, "previousDay": before[-1][0], "previousClose": before[-1][1]}
    state["prices"]["reaction"] = reaction


# ---------------------------------------------------------------- 실행

def collect(state, criteria, http, now, mode="full", api_key=None):
    state = copy.deepcopy(state) if state else new_state(criteria)
    report = {"mode": mode, "at": iso(now), "sources": {}}
    meetings = criteria.get("schedule", {}).get("fomc", {}).get("meetings", [])
    calendar_ok = False
    if mode == "full":
        try:
            meetings = fetch_fomc_calendar(http, now)
            calendar_ok = True
            set_source(state, "calendar", "no-new", now, "연준 일정표 확인")
        except SourceError as error:
            set_source(state, "calendar", "delayed", now, f"연준 일정표 확인 실패 · 설정 파일 일정 사용 · {error}", success=False)
        state["fomcMeetings"] = meetings
    elif state.get("fomcMeetings"):
        meetings = state["fomcMeetings"]
    targets = {"cpi", "ism", "fomc", "speeches", "prices"} if mode == "full" else due_sources(state, criteria, now, meetings)
    report["due"] = sorted(targets)
    successes = 0
    fetchers = {
        "cpi": lambda: fetch_cpi(http, now, criteria, api_key),
        "ism": lambda: fetch_ism(http, now, criteria),
        "fomc": lambda: fetch_fomc(http, now, criteria),
    }
    for name in ("cpi", "ism", "fomc"):
        if name not in targets:
            continue
        try:
            release = fetchers[name]()
        except SourceError as error:
            set_source(state, name, "delayed", now, f"갱신 지연 · {error}", success=False)
            report["sources"][name] = "delayed"
            continue
        successes += 1
        outcome = merge_release(state, release, now)
        if outcome == "stale":
            set_source(state, name, "no-new", now, "과거 자료 응답 · 최신 값 유지")
        else:
            notes = release.get("notes") or []
            status = "review" if notes else outcome
            set_source(state, name, status, now, " · ".join(notes) or STATUS_LABELS[outcome])
        report["sources"][name] = state["sources"][name]["status"]
    if "speeches" in targets:
        try:
            fomc_id = state["current"].get("fomc")
            since = fomc_id.split(":", 1)[1] if fomc_id else None
            fresh = fetch_speeches(http, now, since)
            known = {row["id"] for row in state["speeches"]}
            added = [row for row in fresh if row["id"] not in known]
            for row in added:
                row["collectedAt"] = iso(now)
            # 연준 연설 목록은 지우지 않고 누적(화면은 최근 몇 건만 표시)
            state["speeches"] = sorted(state["speeches"] + added, key=lambda row: (row["date"], row["id"]), reverse=True)
            for row in added:
                add_history(state, {"key": row["id"], "at": iso(now), "date": kst_day(now), "type": "speech",
                                    "summary": f"연준 연설 · {row['speaker']} · {row['title']} · 검토 필요", "url": row["url"]})
            set_source(state, "speeches", "review" if added else "no-new", now,
                       f"새 연설 {len(added)}건 · 원문 검토 필요" if added else "새 연설 없음")
            successes += 1
        except SourceError as error:
            set_source(state, "speeches", "delayed", now, f"갱신 지연 · {error}", success=False)
        report["sources"]["speeches"] = state["sources"]["speeches"]["status"]
    if "prices" in targets:
        updated_any = False
        failed = []
        for item in criteria.get("priceTrend", {}).get("symbols", []):
            symbol = item["symbol"]
            try:
                closes, zone = fetch_index(http, symbol, now)
            except SourceError as error:
                failed.append(f"{symbol} {error}")
                continue
            series = state["prices"]["series"].setdefault(symbol, {"name": item["name"], "closes": []})
            merged = dict(series.get("closes", []))
            before = max(merged) if merged else ""
            for day, value in closes:
                merged[day] = value  # 확정 종가만 들어온다. 같은 날의 값은 최신 응답으로 교체.
            series.update({"name": item["name"], "zone": zone,
                           # 지수 종가는 재배포 권한이 확인되지 않아 누적하지 않고 발표 반응 확인용 최근 60개만 둔다.
                           "closes": [[day, merged[day]] for day in sorted(merged)][-60:],
                           "source": f"https://finance.yahoo.com/quote/{quote(symbol, safe='')}/history/"})
            updated_any = updated_any or max(merged) > before
        days = [rows["closes"][-1][0] for rows in state["prices"]["series"].values() if rows.get("closes")]
        state["prices"]["asOf"] = min(days) if days else None
        update_reaction(state)
        reaction = state["prices"].get("reaction") or {}
        if any(row.get("status") == "확인" for row in reaction.get("series", {}).values()):
            # 초기 자료의 '반응 미확인' 안내를 가격 추세 규칙 설명으로 바꾼다.
            state["judgment"]["priceBasis"] = criteria.get("priceTrend", {}).get("rule")
            state["prices"].pop("note", None)
        if failed and not updated_any and len(failed) == len(criteria.get("priceTrend", {}).get("symbols", [])):
            set_source(state, "prices", "delayed", now, "갱신 지연 · " + " · ".join(failed), success=False)
        else:
            successes += 1
            set_source(state, "prices", "review" if failed else ("updated" if updated_any else "no-new"), now,
                       (" · ".join(failed) + " · 나머지 정상 반영") if failed else
                       ("확정 종가 반영" if updated_any else "새 확정 종가 없음(휴장 또는 장 마감 전)"))
        report["sources"]["prices"] = state["sources"]["prices"]["status"]
    results = evaluate_conditions(state, criteria, now)
    report["judgmentRule"] = apply_rules(state, criteria, results, now)
    build_upcoming(state, criteria, now, meetings)
    if successes:
        state["checkedAt"] = iso(now)
    state["run"] = {"at": iso(now), "mode": mode, "due": report["due"], "succeeded": successes,
                    "calendar": calendar_ok if mode == "full" else None}
    report["changed"] = True
    return state, report


# ---------------------------------------------------------------- 검증

def validate(state, criteria=None):
    problems = []

    def need(condition, message):
        if not condition:
            problems.append(message)

    need(state.get("schemaVersion") == SCHEMA_VERSION, "schemaVersion 불일치")
    for key in ("judgment", "sources", "current", "releases", "prices", "upcoming", "conditions", "history"):
        need(key in state, f"{key} 누락")
    if problems:
        return problems
    judgment = state["judgment"]
    for key in ("asOf", "macro", "price", "basis"):
        need(bool(judgment.get(key)), f"judgment.{key} 누락")
    ids = [row.get("id") for row in state["releases"]]
    need(len(ids) == len(set(ids)), "발표 이력 중복")
    for kind, release_id in state["current"].items():
        need(release_id in ids, f"current.{kind}가 발표 이력에 없음")
    for row in state["releases"]:
        need(re.fullmatch(r"(cpi|ism):\d{4}-\d{2}|fomc:\d{4}-\d{2}-\d{2}", row.get("id", "")) is not None, f"발표 ID 형식 오류 {row.get('id')}")
        need(row["id"] == f"{row.get('kind')}:{row.get('period')}", f"발표 ID·기준 기간 불일치 {row.get('id')}")
        for key in ("releasedAt", "collectedAt"):
            try:
                if row.get(key):
                    parse_time(row[key])
            except ValueError:
                problems.append(f"{row['id']}.{key} 시각 형식 오류")
        need(bool(row.get("collectedAt")), f"{row['id']} 수집 시각 누락")
        for key in ("url", "sourceUrl", "pressConferenceUrl", "projectionsUrl"):
            value = row.get(key)
            if value:
                need(re.match(r"https://([^/]+)/", value) is not None and
                     re.match(r"https://([^/]+)/", value)[1] in OFFICIAL_HOSTS, f"{row['id']}.{key} 출처 도메인 확인 필요")
        for key, value in row.get("values", {}).items():
            if isinstance(value, float):
                need(isfinite(value), f"{row['id']}.{key} 수치 오류")
    keys = [row.get("key") for row in state["history"] if row.get("key")]
    need(len(keys) == len(set(keys)), "판단 이력 중복")
    stamps = [row.get("at") for row in state["history"]]
    need(stamps == sorted(stamps), "판단 이력 시간 순서 오류")
    need(any(row.get("type") == "initial" for row in state["history"]), "초기 판단 이력 누락")
    for symbol, rows in state["prices"].get("series", {}).items():
        days = [row[0] for row in rows.get("closes", [])]
        need(days == sorted(set(days)), f"{symbol} 종가 날짜 중복 또는 역순")
        need(all(isinstance(row[1], (int, float)) and row[1] > 0 for row in rows.get("closes", [])), f"{symbol} 종가 값 오류")
    for name, source in state["sources"].items():
        need(source.get("status") in STATUS_LABELS, f"sources.{name}.status 오류")
    if criteria:
        known = {row["id"] for row in criteria.get("conditions", [])}
        for rule in criteria.get("rules", []):
            for key in rule.get("when", {}).get("all", []) + rule.get("when", {}).get("any", []):
                need(key in known, f"규칙 {rule.get('id')}의 조건 {key} 없음")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description="미국 매크로 자동 추적")
    parser.add_argument("--mode", choices=("full", "auto"), default="full")
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    parser.add_argument("--criteria", type=Path, default=CRITERIA_PATH)
    parser.add_argument("--dry-run", action="store_true", help="data.json을 바꾸지 않고 수집·검증만 실행")
    parser.add_argument("--output", type=Path, help="dry-run 결과를 저장할 경로")
    parser.add_argument("--validate", action="store_true", help="data.json 검증만 실행")
    parser.add_argument("--now", help="테스트용 기준 시각(ISO 8601)")
    args = parser.parse_args(argv)
    criteria = json.loads(args.criteria.read_text(encoding="utf-8"))
    if args.validate:
        problems = validate(json.loads(args.data.read_text(encoding="utf-8")), criteria)
        for problem in problems:
            print("검증 실패 ·", problem, file=sys.stderr)
        print("검증 통과" if not problems else f"검증 실패 {len(problems)}건")
        return 1 if problems else 0
    now = parse_time(args.now) if args.now else datetime.now(UTC)
    with file_lock(args.data):
        state = json.loads(args.data.read_text(encoding="utf-8")) if args.data.exists() else None
        if state is not None:
            problems = validate(state, criteria)
            if problems:
                print("기존 data.json 검증 실패 · 저장하지 않음 · " + "; ".join(problems), file=sys.stderr)
                return 1
        if args.mode == "auto" and state is not None:
            meetings = state.get("fomcMeetings") or criteria.get("schedule", {}).get("fomc", {}).get("meetings", [])
            if not due_sources(state, criteria, now, meetings):
                print("발표 직후 확인 대상 없음 · 수집 생략")
                return 0
        updated, report = collect(state, criteria, Http(), now, args.mode, os.environ.get("BLS_API_KEY") or None)
        problems = validate(updated, criteria)
        print(json.dumps({key: report[key] for key in ("mode", "due", "sources", "judgmentRule")}, ensure_ascii=False))
        if problems:
            for problem in problems:
                print("검증 실패 ·", problem, file=sys.stderr)
            return 1
        if args.dry_run:
            if args.output:
                write_atomic(args.output, dump(updated))
                print(f"dry-run 결과 · {args.output}")
            print("dry-run · data.json 변경 없음")
            return 0
        write_atomic(args.data, dump(updated))
        print(f"저장 · {args.data}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
