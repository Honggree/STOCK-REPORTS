#!/usr/bin/env python3
"""미국 신용환경(#macro/us-credit) 금리·신용스프레드 자동 수집기.

- 미 국채 2년·10년: 미 재무부 Daily Treasury Par Yield Curve Rates CSV(미국 정부 저작물).
- 회사채 신용스프레드·초과 채권 프리미엄: 연준 FEDS Notes의 GZ spread / EBP 월간 CSV.
- 기준금리: 같은 저장소의 us-macro/data.json(연준 FOMC 성명 원문에서 수집)의 현재 결정.
- WTI·브렌트 현물 유가: 미 에너지정보청(EIA) 일간 현물가격 표(미국 정부 저작물). EIA는 주 1회(보통 수요일) 갱신한다.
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
}
RANGES = {"ust2y": (0.0, 20.0), "ust10y": (0.0, 20.0), "gz": (-1.0, 15.0), "ebp": (-5.0, 10.0),
          "wti": (-50.0, 300.0), "brent": (0.0, 300.0)}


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


def merge_series(key: str, old: dict | None, points: list | None, error: str | None, at: str) -> dict:
    meta = dict(SERIES[key])
    if points is None:
        if old and old.get("points"):
            return {**old, **meta, "status": "delayed", "label": "갱신 지연 · 마지막 확인 자료 유지", "checkedAt": at, "error": error}
        return dict(meta, status="delayed", label="수집 실패", checkedAt=at, error=error, points=[])
    if old and old.get("points") and points[-1][0] < old["points"][-1][0]:
        return {**old, **meta, "status": "stale", "label": "이전 기준일 응답 · 기존 자료 유지", "checkedAt": at, "error": None}
    newer = not old or not old.get("points") or points[-1][0] > old["points"][-1][0]
    revised = bool(old and old.get("points") and not newer and points != old["points"])
    status = "updated" if newer else "revised" if revised else "no-new"
    label = {"updated": "새 관측치 반영", "revised": "과거 값 수정 반영", "no-new": "새 관측치 없음"}[status]
    collected = at if newer or revised or not old else old.get("collectedAt", at)
    return dict(meta, status=status, label=label, checkedAt=at, collectedAt=collected, lastSuccessAt=at,
                asOf=points[-1][0], points=points, error=None)


def collect(previous: dict | None, http: Http, now: datetime, macro_path: Path = MACRO) -> dict:
    at = iso(now)
    old = (previous or {}).get("series") or {}
    fetched: dict[str, list | None] = {}
    errors: dict[str, str] = {}
    loaders = ((lambda: treasury(http, now), ("ust2y", "ust10y")), (lambda: ebp(http), ("gz", "ebp")),
               (lambda: oil(http, now), ("wti", "brent")))
    for loader, keys in loaders:
        try:
            fetched.update(loader())
        except (SourceError, KeyError, ValueError) as error:
            for key in keys:
                fetched[key], errors[key] = None, str(error)[:300]
    series = {key: merge_series(key, old.get(key), fetched.get(key), errors.get(key), at) for key in SERIES}
    policy = policy_rate(macro_path) or (previous or {}).get("policy")
    return {"schemaVersion": SCHEMA, "run": {"at": at, "succeeded": sum(s["status"] != "delayed" for s in series.values()),
                                             "failed": sum(s["status"] == "delayed" for s in series.values())},
            "series": series, "policy": policy,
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
        if not url.startswith(("https://home.treasury.gov/", "https://www.federalreserve.gov/", "https://www.eia.gov/")):
            problems.append(f"{key}: 허용되지 않은 출처 링크")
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
