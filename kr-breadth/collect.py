#!/usr/bin/env python3
"""코스피·코스닥 업종별 20영업일 신고가·신저가 종목 수, 이동평균 골든·데드크로스, 5·20·60거래일 등락률.

- 시세: KRX OPEN API 유가증권·코스닥 일별매매정보(KRX_API_KEY, 서비스별 이용신청 필요).
- 업종: 종목정보 파일의 KRX 업종 코드. 보통주만(우선주·스팩·ETF·ETN·리츠 제외).
- 대상: 최근 거래일 시가총액 상위 코스피 300개·코스닥 200개(LARGEST). 사용자가 준 예시 표와 가장 가까운 범위.
- 업종 등락률: 시가총액 가중. 최근 시가총액을 기간 시작일 값으로 되돌려 합계끼리 비교한다. 배당은 반영하지 않는다.
- 저장: 집계한 종목 수·업종 등락률과 최근일 해당 종목 이름만. 종목별 시세 원본은 저장하지 않는다.
- 실패하면 저장된 마지막 자료를 그대로 둔다. 표준 라이브러리만 사용한다.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DATA = Path(__file__).resolve().parent / "data.json"
WINDOW, SHOWN = 20, 5
PERIODS = (5, 20, 60)                    # 업종 등락률 기간(거래일)
CROSSES = {"5-20": (5, 20), "20-60": (20, 60)}   # 종가 단순 이동평균
NEEDED = max(WINDOW + SHOWN - 1, max(PERIODS) + 1, max(long for _, long in CROSSES.values()) + SHOWN)
LARGEST = {"kospi": 300, "kosdaq": 200}
BASIS = "close"                          # close = 종가끼리, intraday = 장중 고가·저가끼리 비교
KST = timezone(timedelta(hours=9))
API = "https://data-dbg.krx.co.kr/svc/apis/sto/{}?basDd={:%Y%m%d}"
SERVICES = {"kospi": "stk_bydd_trd", "kosdaq": "ksq_bydd_trd"}
NAMES = {"kospi": "코스피", "kosdaq": "코스닥"}
FEWEST = {"kospi": 700, "kosdaq": 1400}  # 하루 응답이 이보다 적으면 일부만 온 것으로 본다
MASTER = "https://new.real.download.dws.co.kr/common/master/{}_code.mst.zip"
LAYOUT = {  # 시장: (뒤쪽 길이, 스팩 위치, 우선주 위치, 그 사이 필드 폭)
    "kospi": (228, 19, 54, [2, 1, 4, 4, 4] + [1] * 26 + [9, 5, 5, 1, 1, 1, 2, 1, 1, 1, 2, 2, 2, 3, 1, 3, 12, 12, 8, 15, 21, 2, 7, 1]),
    "kosdaq": (222, 14, 49, [2, 1, 4, 4, 4] + [1] * 21 + [9, 5, 5, 1, 1, 1, 2, 1, 1, 1, 2, 2, 2, 3, 1, 3, 12, 12, 8, 15, 21, 2, 7, 1]),
}
INDUSTRY = {
    "kospi": {"0005": "음식료·담배", "0006": "섬유·의류", "0007": "종이·목재", "0008": "화학", "0009": "제약", "0010": "비금속",
              "0011": "금속", "0012": "기계·장비", "0013": "전기·전자", "0014": "의료·정밀기기", "0015": "운송장비·부품", "0016": "유통",
              "0017": "전기·가스", "0018": "건설", "0019": "운송·창고", "0020": "통신", "0021": "금융", "0024": "증권", "0025": "보험",
              "0026": "일반서비스", "0027": "기타제조", "0028": "부동산", "0029": "IT 서비스", "0030": "오락·문화"},
    "kosdaq": {"1006": "일반서비스", "1009": "기타제조", "1010": "건설", "1011": "유통", "1013": "운송·창고", "1014": "금융", "1015": "오락·문화",
               "1019": "음식료·담배", "1020": "섬유·의류", "1021": "종이·목재", "1022": "출판·매체복제", "1023": "화학", "1024": "제약",
               "1025": "비금속", "1026": "금속", "1027": "기계·장비", "1028": "전기·전자", "1029": "의료·정밀기기", "1030": "운송장비·부품",
               "1031": "기타제조", "1032": "통신", "1033": "IT 서비스"},
}
# 종목정보 파일의 코스닥 종목에는 통신(1032)·IT 서비스(1033) 코드가 비어 있어 둘을 나누지 못하고 한 묶음으로 둔다.
UNKNOWN = {"kospi": "업종 미분류", "kosdaq": "코스닥 IT·통신 등"}


class SourceError(Exception):
    pass


def number(text):
    text = str(text).replace(",", "").strip()
    return float(text) if text not in ("", "-") else 0.0


# ── 자료 받기 ─────────────────────────────────────────────
def fetch(request, tries=3):
    for left in range(tries - 1, -1, -1):
        try:
            with urlopen(request, timeout=40) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise SourceError(f"HTTP {exc.code} · KRX OPEN API에서 해당 서비스 이용신청과 승인을 확인해 주세요.") from None
            problem = f"HTTP {exc.code}"
        except (URLError, TimeoutError, ConnectionError) as exc:
            problem = type(exc).__name__
        if left:
            time.sleep(3)
    raise SourceError(f"자료 요청 실패 · {problem}")


def day_rows(market, day, key):
    """하루치 전 종목. 휴장일·공표 전이면 빈 dict."""
    raw = fetch(Request(API.format(SERVICES[market], day), headers={"AUTH_KEY": key, "Accept": "application/json"}))
    try:
        listed = json.loads(raw)["OutBlock_1"]
    except (ValueError, KeyError, TypeError):
        raise SourceError(f"{NAMES[market]} {day} 응답 형식 확인 필요") from None
    return parse_day(listed, market, day)


def parse_day(listed, market, day):
    rows = {}
    for item in listed:
        if item["BAS_DD"] != f"{day:%Y%m%d}":
            raise SourceError(f"{NAMES[market]} {day} 요청에 다른 날짜가 들어 있음")
        close = number(item["TDD_CLSPRC"])
        if close <= 0:
            continue
        code = item["ISU_CD"].strip()
        code = code[3:9] if len(code) == 12 else code
        if code in rows:
            raise SourceError(f"{NAMES[market]} {day} 종목 중복")
        high, low = number(item["TDD_HGPRC"]), number(item["TDD_LWPRC"])
        traded = number(item["ACC_TRDVOL"]) > 0 and high > 0 and low > 0
        if traded and not low <= close <= high:
            raise SourceError(f"{NAMES[market]} {day} 고가·저가·종가 순서 오류")
        rows[code] = {"close": close, "high": high if traded else close, "low": low if traded else close,
                      "base": close - number(item["CMPPREVDD_PRC"]), "rate": number(item["FLUC_RT"]), "cap": number(item["MKTCAP"]), "traded": traded}
    if rows and len(rows) < FEWEST[market]:
        raise SourceError(f"{NAMES[market]} {day} 종목 수 {len(rows)}개 · 일부만 수신")
    return rows


def recent_days(key, today, since=None, load=day_rows):
    """최근 거래일 NEEDED일. 가장 최근 거래일이 since와 같으면 None(새 자료 없음)."""
    found, day = [], today
    while len(found) < NEEDED:
        if (today - day).days > NEEDED * 2 + 20:
            raise SourceError("필요한 거래일 수를 채우지 못함")
        if day.weekday() < 5:
            both = {market: load(market, day, key) for market in SERVICES}
            filled = [bool(rows) for rows in both.values()]
            if all(filled):
                if not found and since == day.isoformat():
                    return None
                found.append((day.isoformat(), both))
            elif any(filled) and found:
                raise SourceError(f"{day} 한 시장 자료만 있음")
        day -= timedelta(days=1)
    return found[::-1]


def parse_master(text, market):
    tail, spac_at, preferred_at, widths = LAYOUT[market]
    result = {}
    for line in text.splitlines():
        if len(line) <= tail:
            continue
        head, rest, fields, at = line[:len(line) - tail + 1], line[-(tail - 1):], [], 0
        for width in widths:
            fields.append(rest[at:at + width].strip())
            at += width
        if fields[0] != "ST" or fields[spac_at] == "Y" or fields[preferred_at] not in ("", "0"):
            continue
        names = [INDUSTRY[market][code] for code in (fields[4], fields[3], fields[2]) if code in INDUSTRY[market]]
        result[head[:9].strip()] = {"name": head[21:].strip(), "sector": names[0] if names else UNKNOWN[market]}
    if len(result) < FEWEST[market]:
        raise SourceError(f"{NAMES[market]} 종목정보 {len(result)}개 · 형식 확인 필요")
    return result


def load_master(market):
    archive = zipfile.ZipFile(io.BytesIO(fetch(MASTER.format(market))))
    return parse_master(archive.read(archive.namelist()[0]).decode("cp949"), market)


# ── 계산 ─────────────────────────────────────────────────
def series(days, market, code):
    """액면분할·권리락은 거래소 기준가(종가−대비)와 전일 종가의 비율로 과거 값을 맞춘다."""
    result, factor = [None] * len(days), 1.0
    for at in range(len(days) - 1, -1, -1):
        row = days[at][1][market].get(code)
        if not row:
            break
        result[at] = {"close": row["close"] * factor, "high": row["high"] * factor, "low": row["low"] * factor, "traded": row["traded"]}
        before = days[at - 1][1][market].get(code) if at else None
        if before and row["base"] > 0:
            factor *= row["base"] / before["close"]
    return result


def extreme(values, at, basis=BASIS, window=WINDOW):
    """그날 값이 직전 window−1거래일의 모든 값을 넘으면 high, 모두 밑돌면 low. 자료가 모자라거나 거래정지면 None."""
    span = values[at - window + 1:at + 1]
    if at < window - 1 or None in span or not span[-1]["traded"]:
        return None
    top, bottom = ("high", "low") if basis == "intraday" else ("close", "close")
    slack = 1e-9
    if span[-1][top] > max(item[top] for item in span[:-1]) * (1 + slack):
        return "high"
    if span[-1][bottom] < min(item[bottom] for item in span[:-1]) * (1 - slack):
        return "low"
    return None


def crosses(values, short, long):
    """최근 SHOWN일의 (크로스 종류, 단기선 위치). 위치는 1=장기선 위, -1=아래, None=자료 부족. 두 선이 같으면 직전 위치를 잇는다."""
    places = []
    for at in range(len(values) - SHOWN - 1, len(values)):
        span = values[at - long + 1:at + 1] if at >= long - 1 else [None]
        if None in span:
            places.append(None)
            continue
        closes = [item["close"] for item in span]
        fast, slow = sum(closes[-short:]) / short, sum(closes) / long
        place = 0 if abs(fast - slow) <= slow * 1e-9 else 1 if fast > slow else -1
        places.append(place or (places[-1] if places else 0))
    kinds = {(-1, 1): "golden", (1, -1): "dead"}
    return [kinds.get(pair) for pair in zip(places, places[1:])], places[1:]


def cross_counts(members):
    """[(종류 배열, 위치 배열)] 묶음의 날짜별 골든·데드크로스 종목 수와 단기선이 장기선 위인 종목 비율(%)."""
    result = {"golden": [], "dead": [], "above": []}
    for slot in range(SHOWN):
        known = [places[slot] for _, places in members if places[slot] is not None]
        for kind in ("golden", "dead"):
            result[kind].append(sum(kinds[slot] == kind for kinds, _ in members))
        result["above"].append(round(sum(place == 1 for place in known) / len(known) * 100) if known else None)
    return result


def moves(members):
    """[(시가총액, 조정 주가 배열)] 묶음의 기간별 등락률(%)과 오른 종목 비율(%). 기간 시작일 자료가 없는 종목은 그 기간에서 뺀다."""
    result = {"change": {}, "rising": {}}
    for period in PERIODS:
        ratios = [(cap, values[-1]["close"] / values[-1 - period]["close"]) for cap, values in members
                  if len(values) > period and values[-1 - period] and cap > 0]
        start = sum(cap / ratio for cap, ratio in ratios)
        result["change"][str(period)] = round((sum(cap for cap, _ in ratios) / start - 1) * 100, 2) if start else None
        result["rising"][str(period)] = round(sum(ratio > 1 for _, ratio in ratios) / len(ratios) * 100) if ratios else None
    return result


def build(days, masters, now, basis=BASIS):
    shown = range(len(days) - SHOWN, len(days))
    blank = lambda: {"listed": 0, "high": [0] * SHOWN, "low": [0] * SHOWN}
    markets, sectors, stocks, lines = {}, {}, {"high": [], "low": []}, {}
    marks, crossed = {}, {name: {"golden": [], "dead": []} for name in CROSSES}
    for market, master in masters.items():
        total = markets[market] = {"name": NAMES[market], **blank()}
        today = days[-1][1][market]
        largest = sorted((code for code in master if code in today), key=lambda code: (-today[code]["cap"], code))[:LARGEST[market]]
        for code in largest:
            info, last = master[code], today[code]
            group = sectors.setdefault(info["sector"], blank())
            total["listed"] += 1
            group["listed"] += 1
            values = series(days, market, code)
            for key in ("", market, info["sector"]):
                lines.setdefault(key, []).append((last["cap"], values))
            for pair, (short, long) in CROSSES.items():
                found = crosses(values, short, long)
                for key in ("", market, info["sector"]):
                    marks.setdefault((key, pair), []).append(found)
                if found[0][-1]:
                    crossed[pair][found[0][-1]].append({"name": info["name"], "market": market, "sector": info["sector"], "change": round(last["rate"], 2)})
            for slot, at in enumerate(shown):
                kind = extreme(values, at, basis)
                if kind:
                    total[kind][slot] += 1
                    group[kind][slot] += 1
                    if at == len(days) - 1:
                        stocks[kind].append({"name": info["name"], "market": market, "sector": info["sector"], "change": round(last["rate"], 2)})
    for groups in (markets, sectors):
        for name, group in groups.items():
            group.update(moves(lines.get(name, [])), cross={pair: cross_counts(marks.get((name, pair), [])) for pair in CROSSES})
    total = {**moves(lines.get("", [])), "cross": {pair: cross_counts(marks.get(("", pair), [])) for pair in CROSSES}}
    for group in (stocks, *crossed.values()):
        for kind in group:
            group[kind].sort(key=lambda item: (item["sector"], item["name"]))
    return {"schemaVersion": 1, "asOf": days[-1][0], "updatedAt": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "한국거래소 통계정보(KRX OPEN API)", "window": WINDOW, "basis": basis, "largest": LARGEST, "periods": list(PERIODS), "total": total,
             "days": [days[at][0] for at in shown],
            "markets": markets, "sectors": [{"name": name, **group} for name, group in sorted(sectors.items())], "stocks": stocks, "crossStocks": crossed}


def validate(data, before=None, today=None):
    today = today or datetime.now(KST).date()
    if data.get("schemaVersion") != 1 or len(data["days"]) != SHOWN or data["days"] != sorted(set(data["days"])):
        raise ValueError("날짜 또는 형식 오류")
    if data["asOf"] != data["days"][-1] or date.fromisoformat(data["asOf"]) > today:
        raise ValueError("기준일 오류")
    if before and before.get("asOf", "") > data["asOf"]:
        raise ValueError("저장본보다 오래된 자료")
    for kind in ("high", "low"):
        for slot in range(SHOWN):
            if sum(m[kind][slot] for m in data["markets"].values()) != sum(s[kind][slot] for s in data["sectors"]):
                raise ValueError("시장 합계와 업종 합계 불일치")
        if len(data["stocks"][kind]) != sum(m[kind][-1] for m in data["markets"].values()):
            raise ValueError("종목 목록과 종목 수 불일치")
    for pair in CROSSES:
        whole = data["total"]["cross"][pair]
        for kind in ("golden", "dead"):
            for groups in (data["markets"].values(), data["sectors"]):
                if [sum(slot) for slot in zip(*(group["cross"][pair][kind] for group in groups))] != whole[kind]:
                    raise ValueError("크로스 합계 불일치")
            if len(data["crossStocks"][pair][kind]) != whole[kind][-1]:
                raise ValueError("크로스 종목 목록과 종목 수 불일치")
        if None in whole["above"]:
            raise ValueError("이동평균 자료 없음")
    for group in (data["total"], *data["markets"].values()):
        if any(not isinstance(group["change"][str(period)], float) for period in data["periods"]):
            raise ValueError("시장 등락률 없음")
    for group in data["sectors"]:
        if any(value is not None and not -95 < value < 900 for value in group["change"].values()):
            raise ValueError("업종 등락률 범위 확인 필요")
    for slot in range(SHOWN):
        if any(s["high"][slot] + s["low"][slot] > s["listed"] for s in data["sectors"]):
            raise ValueError("종목 수 초과")


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=DATA)
    parser.add_argument("--validate", action="store_true", help="저장된 파일만 검사")
    parser.add_argument("--compare", action="store_true", help="저장하지 않고 종가·장중 기준 결과를 함께 출력")
    parser.add_argument("--force", action="store_true", help="새 거래일이 없어도 다시 계산")
    args = parser.parse_args()
    key = os.environ.get("KRX_API_KEY", "").strip()
    try:
        saved = read(args.output)
        if args.validate:
            validate(saved)
            return
        if not key:
            raise SourceError("KRX_API_KEY가 없습니다.")
        now = datetime.now(KST)
        days = recent_days(key, now.date(), None if args.force or args.compare else (saved or {}).get("asOf"))
        if days is None:
            print(f"새 거래일 없음 · 최근 {saved['asOf']}")
            return
        masters = {market: load_master(market) for market in SERVICES}
        if args.compare:
            for basis in ("close", "intraday"):
                result = build(days, masters, now, basis)
                print(basis, result["days"], {m: (v["high"], v["low"]) for m, v in result["markets"].items()})
            return
        result = build(days, masters, now)
        validate(result, saved)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False) as handle:
            json.dump(result, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
        os.chmod(handle.name, 0o644)
        os.replace(handle.name, args.output)
        print(f"{result['asOf']} · 신고가 {len(result['stocks']['high'])} · 신저가 {len(result['stocks']['low'])}")
    except (SourceError, ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile) as exc:
        text = str(exc).replace(key, "***") if key else str(exc)
        sys.exit(f"업종별 신고가·신저가 갱신 실패 · {text} · 기존 자료 유지")


if __name__ == "__main__":
    main()