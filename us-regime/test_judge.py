import copy
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge  # noqa: E402


def daily(start, values):
    day = date.fromisoformat(start)
    out = []
    for value in values:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        out.append([day.isoformat(), value])
        day += timedelta(days=1)
    return out


def weekly(start, values):
    day = date.fromisoformat(start)
    return [[(day + timedelta(days=7 * i)).isoformat(), v] for i, v in enumerate(values)]


def monthly(values, last="2026-11"):
    year, month = map(int, last.split("-"))
    out = []
    for i, v in enumerate(reversed(values)):
        m = month - i
        y = year + (m - 1) // 12
        m = (m - 1) % 12 + 1
        out.append([f"{y:04d}-{m:02d}-01", v])
    return list(reversed(out))


def fixtures():
    """현재 공개 자료와 비슷한 상태: 경기·금리 개선, 신용 혼재, 정책 악화, S&P 50·200일선 아래."""
    credit = {"schemaVersion": 1, "run": {"at": "2026-12-13T09:59:03Z"}, "series": {
        "ust10y": {"points": daily("2026-09-01", [5.10] * 45 + [5.05] * 15 + [4.88] * 5)},  # 20거래일 −17bp → 지지
        "real10y": {"points": daily("2026-09-01", [2.80] * 65)},                            # 중립
        "ust2y": {"points": daily("2026-09-01", [4.7] * 65)},
        "gz": {"points": monthly([0.9, 0.95, 1.0, 1.08])},                                   # 3개월 +18bp → 부담
        "fsi": {"points": daily("2026-09-01", [-1.5] * 64 + [-1.7])},                         # 지지
        "wti": {"points": daily("2026-09-01", [90.0] * 64 + [80.0])},                         # 평균 대비 −11% → 지지
        "brent": {"points": daily("2026-09-01", [100.0] * 64 + [92.0])},                      # −8% → 지지
        "dollar": {"points": daily("2026-09-01", [120.0] * 64 + [124.0])},                    # +3% → 부담
        "payrolls": {"points": monthly([159000, 159100, 159150, 159140])},                    # 3개월 평균 +47 → 중립
        "unrate": {"points": monthly([4.1, 4.0, 4.0, 4.0])},
        "claims": {"points": weekly("2025-10-18", [250000] * 56 + [240000] * 4)},              # 전년 대비 −4% → 중립
    }}
    macro = {"schemaVersion": 1, "run": {"at": "2026-12-13T09:51:35Z"},
             "current": {"cpi": "cpi:2026-11", "ism": "ism:2026-11", "fomc": "fomc:2026-12-09"},
             "releases": [
                 {"id": "cpi:2026-11", "values": {"coreMoM": 0.2, "coreMoMPrev": 0.3, "shelterMoM": 0.4, "shelterMoMPrev": 0.3}},  # 혼재
                 {"id": "ism:2026-11", "values": {"pmi": 55.4, "newOrders": 56.9, "prices": 70.2, "pricesPrev": 71.0}},             # 지지 · 가격 혼재
                 {"id": "fomc:2026-12-09", "values": {"range": [4.0, 4.25], "action": "raise"}},                                    # 부담
             ]}
    equity = {"schemaVersion": 1, "day": "2026-12-10", "close": 7046.57, "maDay": "2026-12-09", "below50": True, "below200": True,
              "market": {"fedwatch": {"hikeProb": 75.8, "cutProb": 0}, "vix": {"close": 26.2},
                         "hyOas": {"value": 3.65, "weekAgo": 3.48}, "valuation": {"forwardPE": 17.5, "avg10y": 19.1}}}
    return credit, macro, equity


class JudgeTest(unittest.TestCase):
    def test_current_like_state_is_bottoming_attempt(self):
        result = judge.judge(*fixtures())
        self.assertEqual(result["axes"]["경기"], "개선")
        self.assertEqual(result["axes"]["금리·채권"], "개선")
        self.assertEqual(result["axes"]["신용·위험"], "혼재")
        self.assertEqual(result["axes"]["유동성·정책"], "악화")
        self.assertEqual([result["conditions"][k]["ok"] for k in "ABCD"], [True, False, False, False])
        self.assertEqual(result["stage"], "바닥 형성 시도")
        self.assertEqual(result["stageNote"], "거시가 먼저 개선 · 가격 확인 대기")

    def test_stage_ladder(self):
        credit, macro, equity = fixtures()
        equity["below50"] = False
        self.assertEqual(judge.judge(credit, macro, equity)["stage"], "반등 초기")
        equity["below200"] = False
        macro["releases"][2]["values"]["action"] = "hold"
        equity["market"]["fedwatch"]["hikeProb"] = 20
        credit["series"]["dollar"]["points"][-1][1] = 120.0
        self.assertEqual(judge.judge(credit, macro, equity)["stage"], "추세 전환 확인")
        # 거시 개선 축이 하나도 없고 가격도 아래면 하락 지속
        credit, macro, equity = fixtures()
        credit["series"]["ust10y"]["points"][-1][1] = 5.10
        macro["releases"][1]["values"].update(pmi=48, newOrders=47)
        self.assertEqual(judge.judge(credit, macro, equity)["stage"], "하락 지속")
        # 신용·위험 축이 악화면 A 미충족
        credit, macro, equity = fixtures()
        credit["series"]["fsi"]["points"][-1][1] = 0.5
        result = judge.judge(credit, macro, equity)
        self.assertEqual(result["axes"]["신용·위험"], "악화")
        self.assertFalse(result["conditions"]["A"]["ok"])

    def test_missing_price_is_unknown(self):
        credit, macro, _ = fixtures()
        result = judge.judge(credit, macro, None)
        self.assertEqual(result["stage"], "미확인")
        self.assertIsNone(result["conditions"]["B"]["ok"])

    def test_history_appends_only_on_change(self):
        now = datetime(2026, 1, 14, 16, 0, tzinfo=timezone.utc)  # 검증의 '미래 시각' 검사에 걸리지 않도록 과거 시각
        result = judge.judge(*fixtures())
        history = judge.update(None, result, now)
        self.assertEqual(history["entries"][0]["change"], "첫 기록")
        self.assertEqual(history["entries"][0]["date"], "2026-01-15")  # 한국 날짜
        self.assertIsNone(judge.update(history, copy.deepcopy(result), now + timedelta(hours=1)))
        credit, macro, equity = fixtures()
        equity["below50"] = False
        later = judge.update(history, judge.judge(credit, macro, equity), now + timedelta(days=1))
        self.assertEqual(len(later["entries"]), 2)
        self.assertIn("단계 바닥 형성 시도 → 반등 초기", later["entries"][1]["change"])
        self.assertIn("B 미충족 → 충족", later["entries"][1]["change"])
        self.assertEqual(judge.validate(later), [])

    def test_validate_rejects_duplicates_and_bad_stage(self):
        now = datetime(2026, 12, 14, 1, 0, tzinfo=timezone.utc)
        history = judge.update(None, judge.judge(*fixtures()), now)
        bad = copy.deepcopy(history)
        bad["entries"].append(copy.deepcopy(bad["entries"][0]))
        self.assertTrue(any("중복" in e for e in judge.validate(bad)))
        bad = copy.deepcopy(history)
        bad["entries"][0]["stage"] = "매수"
        self.assertTrue(any("stage" in e for e in judge.validate(bad)))


if __name__ == "__main__":
    unittest.main()
