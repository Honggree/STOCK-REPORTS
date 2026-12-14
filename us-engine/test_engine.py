"""us-engine 테스트 · 실행: python -m unittest discover -s us-engine -v (저장소 루트에서)."""
import copy
import json
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "us-regime"))
import engine  # noqa: E402
import judge  # noqa: E402
import run  # noqa: E402

RULES = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
INPUTS = run.load_inputs(ROOT)
LENS = {"cpi": "물가 · CPI", "employment": "고용 · 비농업 고용·실업률", "claims": "고용 · 신규 실업수당 청구",
        "ism": "경기 · ISM 제조업", "ismPrices": "원가 · ISM 가격지수", "fomc": "통화정책 · FOMC",
        "fedwatch": "금리 기대 · 금리선물(FedWatch)", "tenYear": "장기금리 · 미 국채 10년", "realYield": "실질금리 · 10년 TIPS",
        "gz": "신용 · 회사채 스프레드(GZ)", "hy": "신용 · 하이일드 스프레드", "fsi": "금융여건 · OFR 금융 스트레스",
        "oil": "에너지 · 국제유가", "dollar": "달러 · 광의 달러지수", "vix": "변동성 · VIX",
        "pe": "밸류에이션 · S&P 500 선행 P/E", "sp500": "주가 추세 · S&P 500"}
TO_IMPACT = {"지지": "우호", "부담": "비우호", "혼재": "혼재", "중립": "중립", "미확인": "미확인"}
TODAY = date(2026, 12, 14)


def variants():
    yield "실제", INPUTS
    calm = copy.deepcopy(INPUTS)
    market = calm["equity"]["market"]
    if market.get("vix"):
        market["vix"]["close"] = 17.0
    if market.get("hyOas"):
        market["hyOas"]["weekAgo"] = market["hyOas"]["value"] + 0.2
    calm["equity"].update({"below50": False, "below200": False})
    yield "안정", calm
    short = copy.deepcopy(INPUTS)
    for row in short["credit"]["series"].values():
        row["points"] = row["points"][-10:]
    yield "짧은 시계열", short


class RuleParity(unittest.TestCase):
    def test_same_as_page_lens(self):
        """승인 임계값 판정이 화면 점검표(us-regime/judge.py로 이식)와 같아야 한다."""
        rules_by_name = {i["rule"] for i in RULES["indicators"] if i.get("rule")}
        self.assertEqual(rules_by_name, set(LENS))
        for name, data in variants():
            lens = judge.lens_rows(data["credit"], data["macro"], judge.equity_of(data["equity"]))
            for rule, factor in LENS.items():
                impact, _ = engine.rule_impact(rule, data, RULES["rules"][rule])
                self.assertEqual(impact, TO_IMPACT[lens.get(factor, "미확인")], f"{name} · {rule}")


class Indicators(unittest.TestCase):
    def setUp(self):
        self.result = engine.evaluate(INPUTS, RULES, TODAY)
        self.by_id = {i["id"]: i for i in self.result["indicators"]}

    def test_common_fields(self):
        keys = {"current", "level", "changes", "direction", "speed", "impact", "asOf", "source", "basis", "status", "origin"}
        for ind in self.result["indicators"]:
            self.assertTrue(keys <= set(ind), ind["id"])
            self.assertIn(ind["origin"], ("자동", "수동", "계산"))
        self.assertEqual(len(self.result["indicators"]), len(RULES["indicators"]))

    def test_windows_follow_frequency(self):
        for ind in self.result["indicators"]:
            labels = [c["window"] for c in ind["changes"]]
            if ind["frequency"] == "monthly" and labels:
                self.assertEqual(labels, ["1개월", "3개월", "6개월"], ind["id"])
            elif ind["frequency"] in ("daily", "weekly") and labels:
                self.assertEqual(labels, ["1주", "1개월", "3개월"], ind["id"])
            elif ind["frequency"] in ("snapshot", "event", "quarterly"):
                self.assertTrue(labels in ([], ["1주"]), ind["id"])  # 하이일드만 수기 1주 전 값

    def test_monthly_change_same_month(self):
        ind = {"frequency": "monthly", "change": "pt", "input": {"kind": "ism"}}
        points = [["2026-05-01", 50.0], ["2026-08-01", 52.0], ["2026-10-01", 53.0], ["2026-11-01", 55.0]]
        changes, _ = engine.window_changes(ind, points, RULES)
        self.assertEqual([c["change"] for c in changes], [2.0, 3.0, 5.0])
        changes, _ = engine.window_changes(ind, points[1:], RULES)
        self.assertIsNone(changes[2]["change"])  # 6개월 전 자료 없으면 만들지 않는다

    def test_unconnected_marked(self):
        self.assertEqual(self.by_id["z1NetIssuance"]["status"], "미연결")
        self.assertEqual(self.by_id["mortgage"]["status"], "미연결")
        self.assertEqual(self.result["groups"]["기업 자금조달"]["state"], "판단 유보")

    def test_auxiliary_not_in_area(self):
        for ind in self.result["indicators"]:
            if ind["role"] != "대표":
                self.assertEqual(ind["effective"], "미확인", ind["id"])


class WindowTolerance(unittest.TestCase):
    def test_base_inside_tolerance(self):
        ind = {"frequency": "daily", "change": "bp", "input": {"kind": "credit"}}
        changes, _ = engine.window_changes(ind, [["2026-12-01", 4.0], ["2026-12-10", 4.2]], RULES)
        self.assertAlmostEqual(changes[0]["change"], 20.0)
        self.assertEqual(changes[0]["baseDate"], "2026-12-01")
        changes, _ = engine.window_changes(ind, [["2026-11-20", 4.0], ["2026-12-10", 4.2]], RULES)
        self.assertIsNone(changes[0]["change"])  # 12-03 기준 앞 7일 밖


class Aggregation(unittest.TestCase):
    def test_combine(self):
        self.assertEqual(engine.combine(["우호", "중립"]), ("우호", False))
        self.assertEqual(engine.combine(["비우호", "미확인"]), ("비우호", False))
        self.assertEqual(engine.combine(["우호", "비우호"]), ("중립", True))
        self.assertEqual(engine.combine(["혼재"]), ("중립", True))
        self.assertEqual(engine.combine(["미확인", "판단 유보"]), ("판단 유보", False))

    def test_duplicates_counted_once(self):
        """같은 그룹 대표 지표가 둘 다 비우호여도 영역에는 그룹 하나로만 들어간다."""
        result = engine.evaluate(INPUTS, RULES, TODAY)
        for area, value in result["areas"].items():
            self.assertEqual(set(value["groupStates"]), {g for g, m in RULES["groups"].items() if m["area"] == area})


class Phase(unittest.TestCase):
    base = {"above50": False, "above200": False, "below50": True, "below200": True, "creditNotBad": True, "riskNotBad": True,
            "growthOrJobsGood": True, "macroSupport": True, "stress": False, "noStress": True, "policyNotBad": True}

    def decide(self, mom, prev=None, **flags):
        return engine.decide_phase({**self.base, **flags}, mom, prev)[0]

    def test_ladder(self):
        self.assertEqual(self.decide("하락 가속", stress=True), "하락 심화")
        self.assertEqual(self.decide("하락 유지", stress=True), "하락 심화")
        self.assertEqual(self.decide("하락 둔화", stress=True), "하락 둔화 및 바닥 탐색")
        self.assertEqual(self.decide("하락 유지"), "하락 둔화 및 바닥 탐색")
        self.assertEqual(self.decide("하락 유지", prev="상승 둔화"), "하락 초기")
        self.assertEqual(self.decide("하락 둔화", above50=True, below50=False), "반등 초기")
        self.assertEqual(self.decide("상승 유지", prev="반등 초기", above50=True, above200=True), "상승 추세 전환")
        self.assertEqual(self.decide("상승 가속", prev="상승 추세 전환", above50=True, above200=True), "상승 가속")
        self.assertEqual(self.decide("상승 유지", prev="상승 가속", above50=True, above200=True), "상승 둔화")
        self.assertEqual(self.decide("하락 유지", prev="상승 가속", above50=True, above200=True), "하락 초기")
        self.assertEqual(self.decide("상승 유지", above200=True, below200=False, stress=True), "하락 초기")

    def test_short_rebound_vs_trend(self):
        state, _, kind = engine.decide_phase({**self.base, "above50": True, "below50": False, "stress": True}, "상승 유지", None)
        self.assertEqual((state, kind), ("반등 초기", "단기 기술적 반등"))
        state, _, kind = engine.decide_phase({**self.base, "above50": True, "below50": False}, "상승 유지", None)
        self.assertEqual((state, kind), ("반등 초기", "중기 추세 전환 후보"))
        # 이평이 모두 위여도 직전 국면이 반등 계열이 아니면 '추세 전환'으로 보지 않는다
        self.assertNotEqual(self.decide("상승 유지", prev="하락 심화", above50=True, above200=True), "상승 추세 전환")

    def test_missing_input_holds(self):
        self.assertEqual(self.decide("하락 유지", above50=None), "판단 유보")
        self.assertEqual(self.decide("미확인"), "판단 유보")
        empty = engine.evaluate({"credit": None, "macro": None, "equity": None}, RULES, TODAY)
        self.assertEqual(empty["phase"]["state"], "판단 유보")
        self.assertTrue(all(a["state"] == "판단 유보" for a in empty["areas"].values()))

    def test_stale_data_not_used(self):
        later = engine.evaluate(INPUTS, RULES, date(2027, 4, 1))
        self.assertEqual(later["phase"]["state"], "판단 유보")
        self.assertGreater(later["coverage"]["byStatus"]["오래됨"], 20)
        self.assertTrue(all(i["effective"] == "미확인" for i in later["indicators"] if i["status"] == "오래됨"))


class CrossChecks(unittest.TestCase):
    def test_six_relations(self):
        result = engine.evaluate(INPUTS, RULES, TODAY)
        ids = [c["id"] for c in result["crossChecks"]]
        self.assertEqual(ids, ["rates-growth-credit", "inflation-jobs-policy", "ism-inventory", "treasury-corporate",
                               "liquidity-stress-equity", "valuation-rates-earnings"])
        for c in result["crossChecks"]:
            self.assertIn(c["status"], ("동반 개선", "동반 악화", "상충", "부분 확인", "자료 부족"))
        self.assertEqual(len([c for c in result["conflicts"] if c["kind"] == "교차 검증"]),
                         len([c for c in result["crossChecks"] if c["status"] == "상충"]))

    def test_ism_inventory_cases(self):
        data = copy.deepcopy(INPUTS)
        months = data["credit"]["ismHistory"]["months"]
        last = sorted(months)[-1]
        months[last].update({"newOrders": 47.0, "customersInventories": 55.0})
        result = engine.evaluate(data, RULES, TODAY)
        check = next(c for c in result["crossChecks"] if c["id"] == "ism-inventory")
        self.assertEqual((check["status"], check["stress"]), ("동반 악화", True))


class AsOfView(unittest.TestCase):
    def test_no_future_data(self):
        day = date(2026, 11, 20)
        view = engine.as_of_view(INPUTS, day, RULES)
        for row in view["credit"]["series"].values():
            self.assertTrue(all(p[0] <= day.isoformat() for p in row["points"]))
        self.assertTrue(all(m <= "2026-10" for m in view["credit"]["ismHistory"]["months"]))
        self.assertTrue(all(v is None for v in view["equity"]["market"].values()))
        self.assertTrue(all(r["releasedAt"][:10] <= day.isoformat() for r in view["macro"]["releases"]))
        result = engine.evaluate(view, RULES, day)
        self.assertEqual(result["asOf"], "2026-11-20")
        self.assertTrue(all((i["asOf"] or "") <= "2026-11-20" for i in result["indicators"]))
        self.assertEqual(INPUTS["equity"]["day"], "2026-12-10")  # 원본은 그대로


class Storage(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for rel in run.INPUTS.values():
            (self.tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, self.tmp / rel)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_save_once_per_change_and_validate(self):
        now = datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc)
        result, index, current = run.judge_today(self.tmp, RULES, now)
        self.assertTrue(run.save(self.tmp, result, index, current))
        again, index, current = run.judge_today(self.tmp, RULES, now.replace(hour=2))
        self.assertFalse(run.save(self.tmp, again, index, current))  # 판정 시각만 다르면 저장 안 함
        self.assertEqual(run.validate(self.tmp, RULES), [])
        saved = json.loads((self.tmp / "us-engine/history/2026-12-13.json").read_text(encoding="utf-8"))
        self.assertIn("inputs", saved)
        self.assertTrue(all("sha256" in v for v in saved["inputs"].values()))
        self.assertTrue(any(i["changes"] for i in saved["indicators"]))  # 당시 비교 기준값까지 저장

    def test_week_compare_and_previous_phase(self):
        folder = self.tmp / "us-engine"
        week_ago = {"date": "2026-12-06", "phase": "하락 둔화 및 바닥 탐색",
                    "areas": {a: "중립" for a in RULES["areas"]}, "coverage": 90, "ruleVersion": RULES["ruleVersion"]}
        run.dump(folder / "index.json", {"schemaVersion": 1, "entries": [week_ago]})
        result, _, _ = run.judge_today(self.tmp, RULES, datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc))
        self.assertEqual(result["phase"]["previous"], "하락 둔화 및 바닥 탐색")
        self.assertEqual(result["changes"]["week"]["date"], "2026-12-06")
        self.assertIn("→", result["changes"]["week"]["text"])
        self.assertIsNone(result["changes"]["month"]["date"])


if __name__ == "__main__":
    unittest.main()
