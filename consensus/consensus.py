#!/usr/bin/env python3
"""컨센서스 스냅샷 저장 구조와 규칙.

공개 게시 조건이 확인된 공급원이 연결되면 그 수집기가 add_snapshot()으로 스냅샷을 쌓는다.
현재는 연결된 공급원이 없으므로 data.json의 snapshots는 비어 있고 화면은 '데이터 미연결'을 표시한다.

스냅샷 한 건:
{"symbol","metric":"매출|영업이익|EPS|순이익","period":"2026 Q3|FY2026","periodType":"quarter|annual",
 "scope":"연결|별도","basis":"GAAP|조정|K-IFRS","currency":"USD","unit":"백만 USD","value":숫자,
 "estimateCount":정수|null,"asOf":"공급원 기준일 YYYY-MM-DD","capturedAt":"저장 시각 ISO","provider":"공급원 키",
 "kind":"market-consensus|collected-sample", 표본 집계면 "median","brokers":[...]}
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data.json"
REQUIRED = ("symbol", "metric", "period", "periodType", "scope", "basis", "currency", "unit", "value", "asOf", "capturedAt", "provider", "kind")
KINDS = {"market-consensus", "collected-sample"}


def parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def snapshot_problems(row: dict, providers: dict) -> list[str]:
    problems = [f"필드 누락 {name}" for name in REQUIRED if row.get(name) in (None, "")]
    if problems:
        return problems
    if row["periodType"] not in {"quarter", "annual"}:
        problems.append("periodType 오류")
    if row["scope"] not in {"연결", "별도"}:
        problems.append("scope 오류")
    if row["kind"] not in KINDS:
        problems.append("kind 오류")
    if not isinstance(row["value"], (int, float)):
        problems.append("value 형식 오류")
    provider = providers.get(row["provider"])
    if not provider or provider.get("status") != "connected":
        problems.append(f"공개 게시 조건이 확인되지 않은 공급원({row['provider']})")
    if row["kind"] == "collected-sample":
        if not isinstance(row.get("brokers"), list) or not row["brokers"] or row.get("median") is None:
            problems.append("수집 리포트 표본 평균에는 증권사 목록·중앙값 필요")
    if row["asOf"] > row["capturedAt"][:10]:
        problems.append("기준일이 저장 시각보다 늦음")
    return problems


def validate(data: dict) -> list[str]:
    problems = []
    if data.get("schemaVersion") != 1:
        problems.append("schemaVersion 불일치")
    providers = data.get("providers") or {}
    for symbol, rows in (data.get("snapshots") or {}).items():
        seen = set()
        for row in rows:
            for problem in snapshot_problems(row, providers):
                problems.append(f"{symbol} {row.get('metric')} {row.get('period')}: {problem}")
            key = (row.get("metric"), row.get("period"), row.get("scope"), row.get("basis"), row.get("provider"), row.get("capturedAt"))
            if key in seen:
                problems.append(f"{symbol}: 중복 스냅샷 {key}")
            seen.add(key)
    return problems


def pre_release(snapshots: list[dict], *, metric: str, period: str, scope: str, basis: str, released_at: str) -> dict | None:
    """발표 시각 이전에 저장된 마지막 동일 기준 스냅샷. 없으면 None(=미확인)."""
    release = parse(released_at)
    candidates = [row for row in snapshots
                  if (row["metric"], row["period"], row["scope"], row["basis"]) == (metric, period, scope, basis)
                  and parse(row["capturedAt"]) < release]
    return max(candidates, key=lambda row: row["capturedAt"], default=None)


def surprise(actual: float | None, snapshot: dict | None, actual_unit: str) -> dict:
    if actual is None or snapshot is None:
        return {"state": "unknown", "label": "미확인"}
    if snapshot["unit"] != actual_unit:
        return {"state": "mismatch", "label": f"단위 불일치({snapshot['unit']} ≠ {actual_unit})"}
    diff = actual - snapshot["value"]
    pct = diff / snapshot["value"] * 100 if snapshot["value"] > 0 else None
    return {"state": "ok", "diff": diff, "pct": pct}


def aggregate_collected(estimates: list[dict], *, as_of: str) -> dict:
    """수집 리포트 표본 평균: 증권사별 최신 추정치만, 기간·회계 기준·단위가 모두 같아야 한다."""
    latest: dict[str, dict] = {}
    for row in estimates:
        if row["published"] > as_of:
            continue
        broker = row["broker"]
        if broker not in latest or row["published"] > latest[broker]["published"]:
            latest[broker] = row
    rows = list(latest.values())
    if not rows:
        raise ValueError("집계 기준일 이전 추정치 없음")
    keys = {(row["period"], row["scope"], row["basis"], row["unit"]) for row in rows}
    if len(keys) > 1:
        raise ValueError(f"기간·범위·회계 기준·단위 불일치: {sorted(keys)}")
    period, scope, basis, unit = keys.pop()
    values = [row["value"] for row in rows]
    return {"kind": "collected-sample", "label": "수집 리포트 표본 평균", "period": period, "scope": scope, "basis": basis, "unit": unit,
            "value": round(statistics.fmean(values), 4), "median": round(statistics.median(values), 4),
            "estimateCount": len(rows), "brokers": sorted(latest), "asOf": as_of}


def add_snapshot(data: dict, row: dict) -> bool:
    problems = snapshot_problems(row, data.get("providers") or {})
    if problems:
        raise ValueError("; ".join(problems))
    rows = data.setdefault("snapshots", {}).setdefault(row["symbol"], [])
    key = lambda r: (r["metric"], r["period"], r["scope"], r["basis"], r["provider"], r["capturedAt"])  # noqa: E731
    if any(key(r) == key(row) for r in rows):
        return False
    rows.append(row)
    rows.sort(key=lambda r: (r["period"], r["metric"], r["capturedAt"]))
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="컨센서스 스냅샷 검증·추가")
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--add", type=Path, help="스냅샷 JSON 파일(한 건 또는 배열)")
    args = parser.parse_args(argv)
    data = json.loads(args.data.read_text(encoding="utf-8"))
    if args.add:
        incoming = json.loads(args.add.read_text(encoding="utf-8"))
        added = sum(add_snapshot(data, row) for row in (incoming if isinstance(incoming, list) else [incoming]))
        args.data.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"스냅샷 {added}건 추가")
    problems = validate(data)
    for problem in problems:
        print("검증 실패 ·", problem)
    print("검증 통과" if not problems else f"검증 실패 {len(problems)}건")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
