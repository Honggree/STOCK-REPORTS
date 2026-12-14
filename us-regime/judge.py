"""미국 매크로 국면 판정 이력(#macro/us '판정 이력').

화면(index.html의 renderUsEquityLens·renderUsRegime)과 같은 규칙으로 공개 자료 세 개
(us-credit/data.json, us-macro/data.json, us-equity/data.json)에서 축 상태·조건 A~D·국면 단계를 계산하고,
단계·조건·축 상태가 직전 기록과 달라졌을 때만 us-regime/history.json에 한 줄을 추가한다.

규칙을 바꿀 때는 화면 코드와 이 파일을 함께 고친다. 임계값은 2026-12-14 사용자가 승인한 기존 점검표 값이고,
국면 단계 조건은 가중치·점수 없이 축 판정과 S&P 500 이동평균선 위치만 쓴다.

사용:
  python us-regime/judge.py            # 판정 후 바뀌었으면 history.json에 추가
  python us-regime/judge.py --dry-run  # 판정만 출력
  python us-regime/judge.py --validate # history.json 형식 검사
"""
import argparse
import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "us-regime" / "history.json"
KEEP = 500
KST = timezone(timedelta(hours=9))
STAGES = ["하락 지속", "바닥 형성 시도", "반등 초기", "추세 전환 확인"]
AXIS_STATES = {"개선", "악화", "혼재", "중립", "미확인"}
AXES = [
    ("유동성·정책", ["통화정책 · FOMC", "금리 기대 · 금리선물(FedWatch)", "달러 · 광의 달러지수"]),
    ("금리·채권", ["장기금리 · 미 국채 10년", "실질금리 · 10년 TIPS"]),
    ("경기", ["경기 · ISM 제조업", "고용 · 비농업 고용·실업률", "고용 · 신규 실업수당 청구"]),
    ("물가", ["물가 · CPI", "원가 · ISM 가격지수", "에너지 · 국제유가"]),
    ("신용·위험", ["신용 · 회사채 스프레드(GZ)", "신용 · 하이일드 스프레드", "금융여건 · OFR 금융 스트레스"]),
    ("시장 내부 강도", ["주가 추세 · S&P 500"]),
    ("심리·밸류에이션", ["변동성 · VIX", "밸류에이션 · S&P 500 선행 P/E"]),
]
RULE = ("A 거시 개선 시작(경기·물가·금리·채권·신용·위험 축 중 개선 1개 이상, 신용·위험 축 악화 아님) · "
        "B S&P 500 50일선 위 · C 200일선 위 · D 유동성·정책 축 악화 아님 · "
        "A·B 모두 미충족 하락 지속, 하나만 충족 바닥 형성 시도, 둘 다 충족 반등 초기, A~D 모두 충족 추세 전환 확인")


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def valid_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def epoch(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()


def mmdd(day):
    return day[5:].replace("-", ".", 1)


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def series(credit, key):
    """화면 liveCreditSeries와 같음 · 날짜 형식이 맞고 값이 유한한 관측치가 2개 이상일 때만."""
    row = ((credit or {}).get("series") or {}).get(key) or {}
    points = [p for p in row.get("points") or [] if isinstance(p, list) and len(p) == 2 and valid_day(p[0]) and finite(p[1])]
    return points if len(points) >= 2 else None


def release(macro, kind):
    rid = ((macro or {}).get("current") or {}).get(kind)
    for item in (macro or {}).get("releases") or []:
        if item.get("id") == rid:
            return item.get("values") or {}
    return None


def equity_of(data):
    """화면 usEquity와 같음 · 다만 내장 대체값은 쓰지 않는다(없으면 가격 조건 미확인)."""
    if data and data.get("schemaVersion") == 1 and finite(data.get("close")) and valid_day(data.get("day")):
        return data
    return None


def oil_stat(points):
    if not points or len(points) < 22:
        return None
    values = [p[1] for p in points]
    recent = values[-50:]
    average = sum(recent) / len(recent)
    return {"gap": (values[-1] / average - 1) * 100}


def lens_rows(credit, macro, equity):
    """점검표 17행의 판정(지지·부담·혼재·중립·미확인). 화면 renderUsEquityLens의 순서·규칙과 같다."""
    rows = {}
    market = (equity or {}).get("market") or {}

    cpi = release(macro, "cpi")
    if cpi and finite(cpi.get("coreMoM")) and finite(cpi.get("coreMoMPrev")):
        core_down, core_up = cpi["coreMoM"] < cpi["coreMoMPrev"], cpi["coreMoM"] > cpi["coreMoMPrev"]
        shelter_up = finite(cpi.get("shelterMoMPrev")) and finite(cpi.get("shelterMoM")) and cpi["shelterMoM"] > cpi["shelterMoMPrev"]
        rows["물가 · CPI"] = "부담" if core_up else "지지" if core_down and not shelter_up else "혼재"
    else:
        rows["물가 · CPI"] = "미확인"

    pay, une = series(credit, "payrolls"), series(credit, "unrate")
    if pay and len(pay) >= 4 and une and len(une) >= 4:
        monthly = pay[-1][1] - pay[-2][1]
        avg3 = (pay[-1][1] - pay[-4][1]) / 3
        rise = une[-1][1] - min(p[1] for p in une[-4:-1])
        rows["고용 · 비농업 고용·실업률"] = "부담" if rise >= 0.3 else "지지" if avg3 >= 50 and monthly > 0 and rise <= 0 else "중립"
    else:
        rows["고용 · 비농업 고용·실업률"] = "미확인"

    claims = series(credit, "claims")
    if claims and len(claims) >= 56:
        avg = lambda part: sum(p[1] for p in part) / len(part)
        recent = avg(claims[-4:])
        target = epoch(claims[-1][0]) - 364 * 86400
        index = next((i for i, p in enumerate(claims) if abs(epoch(p[0]) - target) <= 3 * 86400), -1)
        yoy = (recent / avg(claims[index - 3:index + 1]) - 1) * 100 if index >= 3 else None
        rows["고용 · 신규 실업수당 청구"] = "미확인" if yoy is None else "부담" if yoy >= 10 else "지지" if yoy <= -5 else "중립"
    else:
        rows["고용 · 신규 실업수당 청구"] = "미확인"

    ism = release(macro, "ism")
    if ism and finite(ism.get("pmi")) and finite(ism.get("newOrders")):
        pmi, orders = ism["pmi"], ism["newOrders"]
        rows["경기 · ISM 제조업"] = "지지" if pmi >= 50 and orders >= 50 else "부담" if pmi < 50 and orders < 50 else "혼재"
        if finite(ism.get("prices")) and finite(ism.get("pricesPrev")):
            easing = ism["prices"] < ism["pricesPrev"]
            rows["원가 · ISM 가격지수"] = "부담" if not easing else "지지" if ism["prices"] <= 60 else "혼재"
    else:
        rows["경기 · ISM 제조업"] = "미확인"

    fomc = release(macro, "fomc")
    if fomc and isinstance(fomc.get("range"), list) and len(fomc["range"]) == 2:
        rows["통화정책 · FOMC"] = {"raise": "부담", "cut": "지지"}.get(fomc.get("action"), "중립")
    else:
        rows["통화정책 · FOMC"] = "미확인"
    fed = market.get("fedwatch") or {}
    if finite(fed.get("hikeProb")):
        cut = fed.get("cutProb") or 0
        rows["금리 기대 · 금리선물(FedWatch)"] = "부담" if fed["hikeProb"] >= 50 else "지지" if cut >= 50 else "중립"
    else:
        rows["금리 기대 · 금리선물(FedWatch)"] = "미확인"

    ten = series(credit, "ust10y")
    if ten and len(ten) > 21:
        change = (ten[-1][1] - ten[-21][1]) * 100
        rows["장기금리 · 미 국채 10년"] = "지지" if change <= -15 else "부담" if change >= 15 else "중립"
    else:
        rows["장기금리 · 미 국채 10년"] = "미확인"
    real = series(credit, "real10y")
    if real and len(real) > 21 and ten:
        change = (real[-1][1] - real[-21][1]) * 100
        rows["실질금리 · 10년 TIPS"] = "지지" if change <= -15 else "부담" if change >= 15 else "중립"
    else:
        rows["실질금리 · 10년 TIPS"] = "미확인"

    gz = series(credit, "gz")
    if gz and len(gz) > 3:
        change3 = (gz[-1][1] - gz[-4][1]) * 100
        rows["신용 · 회사채 스프레드(GZ)"] = "부담" if change3 >= 10 else "지지" if change3 <= -10 else "중립"
    else:
        rows["신용 · 회사채 스프레드(GZ)"] = "미확인"
    hy = market.get("hyOas") or {}
    if finite(hy.get("value")):
        change = (hy["value"] - hy["weekAgo"]) * 100 if finite(hy.get("weekAgo")) else None
        rows["신용 · 하이일드 스프레드"] = "중립" if change is None else "부담" if change >= 10 else "지지" if change <= -10 else "중립"
    else:
        rows["신용 · 하이일드 스프레드"] = "미확인"
    fsi = series(credit, "fsi")
    if fsi and len(fsi) > 21:
        last, change = fsi[-1][1], fsi[-1][1] - fsi[-21][1]
        rows["금융여건 · OFR 금융 스트레스"] = "부담" if last > 0 or change >= 1 else "지지" if last <= 0 and change < 0.5 else "중립"
    else:
        rows["금융여건 · OFR 금융 스트레스"] = "미확인"

    w, b = oil_stat(series(credit, "wti")), oil_stat(series(credit, "brent"))
    if w:
        below = lambda s: bool(s) and s["gap"] <= -5
        above = lambda s: bool(s) and s["gap"] >= 5
        rows["에너지 · 국제유가"] = ("지지" if below(w) and (not b or below(b)) else "부담" if above(w) or above(b)
                                 else "혼재" if below(w) or below(b) else "중립")
    else:
        rows["에너지 · 국제유가"] = "미확인"
    usd = series(credit, "dollar")
    if usd and len(usd) > 21:
        gap = oil_stat(usd)["gap"]
        rows["달러 · 광의 달러지수"] = "부담" if gap >= 1.5 else "지지" if gap <= -1.5 else "중립"
    else:
        rows["달러 · 광의 달러지수"] = "미확인"

    vix = market.get("vix") or {}
    rows["변동성 · VIX"] = ("부담" if vix["close"] > 25 else "지지" if vix["close"] < 20 else "중립") if finite(vix.get("close")) else "미확인"
    val = market.get("valuation") or {}
    if finite(val.get("forwardPE")):
        gap = val["forwardPE"] - val["avg10y"] if finite(val.get("avg10y")) else None
        rows["밸류에이션 · S&P 500 선행 P/E"] = "중립" if gap is None else "지지" if gap <= -1 else "부담" if gap >= 1 else "중립"
    else:
        rows["밸류에이션 · S&P 500 선행 P/E"] = "미확인"

    if equity and isinstance(equity.get("below50"), bool) and isinstance(equity.get("below200"), bool):
        b50, b200 = equity["below50"], equity["below200"]
        rows["주가 추세 · S&P 500"] = "부담" if b50 and b200 else "지지" if not b50 and not b200 else "혼재"
    else:
        rows["주가 추세 · S&P 500"] = "미확인"
    return rows


def axis_state(impacts):
    known = [i for i in impacts if i != "미확인"]
    if not known:
        return "미확인"
    up = any(i in ("지지", "혼재") for i in known)
    down = any(i in ("부담", "혼재") for i in known)
    return "혼재" if up and down else "개선" if up else "악화" if down else "중립"


def judge(credit, macro, equity_data):
    equity = equity_of(equity_data)
    rows = lens_rows(credit, macro, equity)
    axes = {name: axis_state([rows.get(f, "미확인") for f in factors]) for name, factors in AXES}
    price_known = bool(equity) and isinstance(equity.get("below50"), bool) and isinstance(equity.get("below200"), bool)
    macro_names = ["경기", "물가", "금리·채권", "신용·위험"]
    macro_known = any(axes[n] != "미확인" for n in macro_names)
    better = [n for n in macro_names if axes[n] == "개선"]
    credit_state = axes["신용·위험"]
    a = (bool(better) and credit_state != "악화") if macro_known and credit_state != "미확인" else None
    b = (not equity["below50"]) if price_known else None
    c = (not equity["below200"]) if price_known else None
    d = None if axes["유동성·정책"] == "미확인" else axes["유동성·정책"] != "악화"
    ma_day = (equity or {}).get("maDay") or (equity or {}).get("day") or ""
    side = lambda flag: "미확인" if not price_known else ("아래" if flag else "위")
    conditions = {
        "A": {"ok": a, "note": f"경기·물가·금리·채권·신용·위험 중 개선 {'·'.join(better) if better else '없음'} · 신용·위험 {credit_state}(악화가 아니어야 함)"},
        "B": {"ok": b, "note": f"S&P 500 50일선 {side(price_known and equity['below50'])}({mmdd(ma_day) if ma_day else '미확인'} 기준 · 수기)"},
        "C": {"ok": c, "note": f"S&P 500 200일선 {side(price_known and equity['below200'])}"},
        "D": {"ok": d, "note": f"유동성·정책 축 {axes['유동성·정책']}(악화가 아니어야 함)"},
    }
    stage, note = None, ""
    if a is not None and b is not None:
        stage = (3 if c and d else 2) if a and b else 1 if a or b else 0
        if stage == 1:
            note = "거시가 먼저 개선 · 가격 확인 대기" if a else "가격이 먼저 회복 · 거시 확인 대기"
            if a and c:
                note = "200일선 위 단기 조정 · 거시 개선 유지"
        if stage == 2:
            note = " · ".join(x for x in ["" if c else "200일선 회복 대기", "" if d else "정책 부담 지속"] if x)
    return {
        "stage": STAGES[stage] if stage is not None else "미확인",
        "stageNote": note,
        "conditions": conditions,
        "axes": axes,
        "inputs": {
            "sp500Day": (equity or {}).get("day"),
            "sp500MaDay": (equity or {}).get("maDay"),
            "usCreditRun": ((credit or {}).get("run") or {}).get("at"),
            "usMacroRun": ((macro or {}).get("run") or {}).get("at"),
        },
    }


def signature(entry):
    return (entry["stage"], tuple((k, entry["conditions"][k]["ok"]) for k in "ABCD"), tuple(sorted(entry["axes"].items())))


def describe(previous, current):
    if not previous:
        return "첫 기록"
    word = lambda ok: "미확인" if ok is None else "충족" if ok else "미충족"
    parts = []
    if previous["stage"] != current["stage"]:
        parts.append(f"단계 {previous['stage']} → {current['stage']}")
    for key in "ABCD":
        old, new = previous["conditions"][key]["ok"], current["conditions"][key]["ok"]
        if old != new:
            parts.append(f"{key} {word(old)} → {word(new)}")
    for name, _ in AXES:
        old, new = previous["axes"].get(name), current["axes"].get(name)
        if old != new:
            parts.append(f"{name} {old} → {new}")
    return " · ".join(parts)


def update(history, result, now):
    entries = list((history or {}).get("entries") or [])
    if entries and signature(entries[-1]) == signature(result):
        return None
    entry = {"at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "date": now.astimezone(KST).strftime("%Y-%m-%d"),
             **result, "change": describe(entries[-1] if entries else None, result)}
    entries.append(entry)
    return {"schemaVersion": 1, "rule": RULE,
            "notice": "단계·조건·축 상태가 바뀐 때만 기록 · 자동 판정이며 매수·매도 신호가 아님",
            "entries": entries[-KEEP:]}


def validate(data):
    errors = []
    if not isinstance(data, dict) or data.get("schemaVersion") != 1:
        return ["schemaVersion 1 아님"]
    entries = data.get("entries")
    if not isinstance(entries, list) or not entries:
        return ["entries 없음"]
    if len(entries) > KEEP:
        errors.append("보관 개수 초과")
    previous = ""
    for i, e in enumerate(entries):
        at = e.get("at")
        if not isinstance(at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", at):
            errors.append(f"{i}: at 형식")
            continue
        if at < previous:
            errors.append(f"{i}: 시간 역순")
        if at > (datetime.now(timezone.utc) + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"):
            errors.append(f"{i}: 미래 시각")
        previous = at
        if e.get("stage") not in STAGES + ["미확인"]:
            errors.append(f"{i}: stage")
        cond = e.get("conditions") or {}
        if set(cond) != set("ABCD") or any(cond[k].get("ok") not in (True, False, None) for k in cond):
            errors.append(f"{i}: conditions")
        axes = e.get("axes") or {}
        if set(axes) != {n for n, _ in AXES} or not set(axes.values()) <= AXIS_STATES:
            errors.append(f"{i}: axes")
        if i and signature(e) == signature(entries[i - 1]):
            errors.append(f"{i}: 직전과 같은 판정 중복")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    root = Path(args.root)
    history_path = root / "us-regime" / "history.json"
    if args.validate:
        errors = validate(load(history_path))
        print("검증 통과" if not errors else "\n".join(errors))
        return 1 if errors else 0
    credit, macro, equity = (load(root / p) for p in ("us-credit/data.json", "us-macro/data.json", "us-equity/data.json"))
    result = judge(credit, macro, equity)
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    updated = update(load(history_path), result, datetime.now(timezone.utc))
    if updated is None:
        print(f"판정 변화 없음 · {result['stage']}")
        return 0
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(updated, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"판정 기록 추가 · {result['stage']} · {updated['entries'][-1]['change']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
