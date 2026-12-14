"""미국 매크로 판단 엔진 실행기 — 파일 입출력과 날짜별 저장만 담당한다(판정은 engine.py).

저장
- us-engine/latest.json          최신 종합 판단(화면·외부에서 읽는 표시용 자료)
- us-engine/history/YYYY-MM-DD.json  그날(KST) 판단과 당시 사용한 관측치(지표별 현재값·비교 기준값·출처·시점)
- us-engine/index.json           날짜별 국면·영역 요약(전주·전월 비교와 백테스트 대조용)
같은 날 여러 번 돌면 내용(판정 시각 제외)이 바뀐 때만 그날 파일을 덮어쓴다.

사용
  python us-engine/run.py                    # 오늘(KST) 판정 → 바뀌었으면 저장
  python us-engine/run.py --dry-run          # 판정 요약만 출력
  python us-engine/run.py --validate         # 저장 파일 형식 검사
  python us-engine/run.py --backtest 2026-11-01 2026-12-11   # 지금 가진 자료를 날짜별로 잘라 다시 판정(저장 안 함)
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine  # noqa: E402

ROOT = HERE.parent
KST = timezone(timedelta(hours=9))
INPUTS = {"credit": "us-credit/data.json", "macro": "us-macro/data.json", "equity": "us-equity/data.json"}


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def dump(path, data, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(data, ensure_ascii=False, indent=1)
    path.write_text(text + "\n", encoding="utf-8")


def load_inputs(root):
    return {name: load(root / rel) for name, rel in INPUTS.items()}


def input_stamp(root, inputs):
    """당시 입력 파일의 수집 시각과 내용 해시(재현·감사용)."""
    out = {}
    for name, rel in INPUTS.items():
        raw = (root / rel).read_bytes() if (root / rel).exists() else b""
        data = inputs.get(name) or {}
        run = data.get("run") or {}
        out[name] = {"file": rel, "sha256": hashlib.sha256(raw).hexdigest()[:16],
                     "collectedAt": run.get("at") or data.get("updatedAt") or data.get("checkedAt")}
    return out


def summary_of(result):
    sep = result["separation"]
    return {"date": result["asOf"], "phase": result["phase"]["state"],
            "environment": sep["environment"], "direction": sep["direction"], "trend": sep["trend"],
            "areas": {a: v["environment"] for a, v in result["areas"].items()},
            "causes": {c["id"]: c["resolution"] for c in result["causes"] if c["status"] == "해당"},
            "coverage": result["coverage"]["ratio"], "ruleVersion": result["ruleVersion"]}


def context_of(root, index, asof, rule_version):
    """저장 판단에서 최근 30일 원인과 1주 전 지표 방향(같은 규칙 버전만)."""
    entries = [e for e in (index or {}).get("entries") or [] if e["date"] < asof.isoformat() and e.get("ruleVersion") == rule_version]
    recent = [e for e in entries if date.fromisoformat(e["date"]) >= asof - timedelta(days=30)]
    prior = sorted({c for e in recent for c in (e.get("causes") or {})})
    week = past_entry({"entries": entries}, asof, 7, 7)
    past = None
    if week:
        data = load(root / "us-engine" / "history" / f"{week['date']}.json")
        if data:
            past = {"date": week["date"], "directions": {i["id"]: i.get("direction") for i in data.get("indicators") or []}}
    return {"priorCauses": prior, "past": past}


def past_entry(index, asof, days, slack):
    """asof보다 days일 이전(앞으로 slack일까지 허용)의 가장 늦은 기록."""
    target = asof - timedelta(days=days)
    best = None
    for entry in (index or {}).get("entries") or []:
        d = date.fromisoformat(entry["date"])
        if target - timedelta(days=slack) <= d <= target:
            best = entry
    return best


def previous_phase(index, asof):
    earlier = [e for e in (index or {}).get("entries") or [] if e["date"] < asof.isoformat()]
    return earlier[-1]["phase"] if earlier else None


def fingerprint(result):
    body = {k: v for k, v in result.items() if k not in ("judgedAt", "inputs")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def judge_today(root, rules, now):
    asof = now.astimezone(KST).date()
    inputs = load_inputs(root)
    index = load(root / "us-engine" / "index.json") or {"schemaVersion": 1, "entries": []}
    result = engine.evaluate(inputs, rules, asof, previous_phase(index, asof),
                             context_of(root, index, asof, rules["ruleVersion"]))
    current = summary_of(result)
    same = {"entries": [e for e in index.get("entries") or [] if e.get("ruleVersion") == rules["ruleVersion"]]}
    result["changes"] = {
        "week": engine.compare(current, past_entry(same, asof, 7, 7), "전주"),
        "month": engine.compare(current, past_entry(same, asof, 30, 15), "전월"),
        "note": "같은 규칙 버전의 저장 판단끼리만 비교",
    }
    result["judgedAt"] = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result["inputs"] = input_stamp(root, inputs)
    return result, index, current


def save(root, result, index, current):
    folder = root / "us-engine"
    day_file = folder / "history" / f"{result['asOf']}.json"
    previous = load(day_file)
    if previous and fingerprint(previous) == fingerprint(result):
        return False
    dump(day_file, result, compact=True)
    dump(folder / "latest.json", result)
    entries = [e for e in index.get("entries") or [] if e["date"] != current["date"]] + [current]
    entries.sort(key=lambda e: e["date"])
    dump(folder / "index.json", {"schemaVersion": 1, "notice": "날짜별 판단 요약 · 상세와 당시 관측치는 history/날짜.json", "entries": entries})
    return True


def validate(root, rules):
    errors = []
    states = set(rules["phase"]["states"])
    folder = root / "us-engine"
    index = load(folder / "index.json")
    if not index or index.get("schemaVersion") != 1 or not isinstance(index.get("entries"), list):
        return ["index.json 형식"]
    days = [e.get("date") for e in index["entries"]]
    if days != sorted(set(days)):
        errors.append("index 날짜 순서·중복")
    old_states = states | {"하락 둔화 및 바닥 탐색"}  # 규칙 2026-12-14.1 기록 허용
    old_areas = set(engine.AREA_STATES) | {"우호", "비우호", "판단 유보"}
    for e in index["entries"]:
        current = e.get("ruleVersion") == rules["ruleVersion"]
        if e.get("phase") not in (states if current else old_states):
            errors.append(f"{e.get('date')}: 국면 값")
        if set((e.get("areas") or {})) != set(rules["areas"]) or not set(e["areas"].values()) <= (set(engine.AREA_STATES) if current else old_areas):
            errors.append(f"{e.get('date')}: 영역")
        if not (folder / "history" / f"{e['date']}.json").exists():
            errors.append(f"{e['date']}: history 파일 없음")
    for path in sorted((folder / "history").glob("*.json")):
        data = load(path)
        if not data or not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", path.name) or data.get("asOf") != path.stem:
            errors.append(f"{path.name}: 파일명과 asOf 불일치")
            continue
        if data.get("phase", {}).get("state") not in (states if data.get("ruleVersion") == rules["ruleVersion"] else old_states):
            errors.append(f"{path.name}: 국면 값")
        if len(data.get("indicators") or []) != len(rules["indicators"]):
            errors.append(f"{path.name}: 지표 수")
        if path.stem > datetime.now(KST).date().isoformat():
            errors.append(f"{path.name}: 미래 날짜")
    latest = load(folder / "latest.json")
    if index["entries"] and (not latest or latest.get("asOf") != index["entries"][-1]["date"]):
        errors.append("latest.json이 index 마지막 날짜와 다름")
    return errors


def backtest(root, rules, start, end):
    inputs = load_inputs(root)
    previous, rows = None, []
    day = start
    while day <= end:
        if day.weekday() < 5:
            view = engine.as_of_view(inputs, day, rules)
            result = engine.evaluate(view, rules, day, previous)
            sep = result["separation"]
            rows.append((day.isoformat(), result["phase"]["state"], f"A {sep['environment']}·B {sep['direction']}·C {sep['trend']}",
                         result["phase"]["momentum"]["label"], result["coverage"]["representativeRatio"],
                         "·".join(f"{a[:2]}{v['environment'][0]}{v['direction'][0]}" for a, v in result["areas"].items())))
            previous = result["phase"]["state"]
        day += timedelta(days=1)
    return rows


def describe(result):
    p, sep = result["phase"], result["separation"]
    lines = [f"판단 기준일 {result['asOf']} · 국면 {p['state']}" + (f" ({p['rebound']})" if p["rebound"] else ""),
             "  근거: " + " / ".join(p["reasons"]),
             f"  A 환경 {sep['environment']} ({sep['environmentReason']})",
             f"  B 방향 {sep['direction']} ({sep['directionReason']})",
             f"  C 주가 {sep['trend']} ({sep['trendReason']}) · 모멘텀 {p['momentum']['label']} · {p['momentum'].get('note', '')}",
             "  영역: " + " · ".join(f"{a} {v['environment']}/{v['direction']}/{v['speed']}" for a, v in result["areas"].items()),
             "  원인: " + " · ".join(f"{c['label']} {c['status']}" + (f"({c['resolution']})" if c["resolution"] else "") for c in result["causes"]),
             f"  괴리: {[d['label'] for d in sep['divergences']]} · 선행 후보: {[x['label'] for x in result['leading']['indicators']]}",
             f"  상충 {len(result['conflicts'])}건 · 충족률 {result['coverage']['ratio']}% (대표 {result['coverage']['representativeRatio']}%)"]
    lines += [f"  [{c['title']}] {c['text']}" for c in result["comment"]]
    if "changes" in result:
        lines.append(f"  전주: {result['changes']['week']['text']} / 전월: {result['changes']['month']['text']}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--backtest", nargs=2, metavar=("START", "END"))
    parser.add_argument("--json", action="store_true", help="--dry-run에서 전체 JSON 출력")
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    root = Path(args.root)
    rules = load(HERE / "rules.json")
    if args.validate:
        errors = validate(root, rules)
        print("검증 통과" if not errors else "\n".join(errors))
        return 1 if errors else 0
    if args.backtest:
        for row in backtest(root, rules, date.fromisoformat(args.backtest[0]), date.fromisoformat(args.backtest[1])):
            print(" | ".join(str(x) for x in row))
        return 0
    result, index, current = judge_today(root, rules, datetime.now(timezone.utc))
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=1) if args.json else describe(result))
        return 0
    changed = save(root, result, index, current)
    print(("판단 저장 · " if changed else "판단 변화 없음 · ") + describe(result).splitlines()[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
