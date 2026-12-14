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
FIXTURES = HERE / "test_fixtures"  # 2026-12-14 수집 자료 사본(us-credit·us-macro·us-equity) · 실제 자료가 바뀌어도 테스트 기대값 고정
sys.path.insert(0, str(HERE))
import engine  # noqa: E402
import run  # noqa: E402

RULES = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
INPUTS = run.load_inputs(FIXTURES)
# 승인 임계값 판정 기대값 · 2026-12-14 화면 점검표(JS)와 us-regime/judge.py가 같은 자료로 낸 결과를 고정(두 사본은 통합으로 폐지)
GOLDEN = {
    "실제": {"cpi": "혼재", "employment": "중립", "claims": "우호", "ism": "우호", "ismPrices": "혼재", "fomc": "비우호", "fedwatch": "비우호",
            "tenYear": "우호", "realYield": "중립", "gz": "비우호", "hy": "비우호", "fsi": "우호", "oil": "우호", "dollar": "비우호",
            "vix": "비우호", "pe": "우호", "sp500": "비우호"},
    "안정": {"cpi": "혼재", "employment": "중립", "claims": "우호", "ism": "우호", "ismPrices": "혼재", "fomc": "비우호", "fedwatch": "비우호",
            "tenYear": "우호", "realYield": "중립", "gz": "비우호", "hy": "우호", "fsi": "우호", "oil": "우호", "dollar": "비우호",
            "vix": "우호", "pe": "우호", "sp500": "우호"},
    "짧은 시계열": {"cpi": "혼재", "employment": "중립", "claims": "미확인", "ism": "우호", "ismPrices": "혼재", "fomc": "비우호",
                "fedwatch": "비우호", "tenYear": "미확인", "realYield": "미확인", "gz": "비우호", "hy": "비우호", "fsi": "미확인",
                "oil": "미확인", "dollar": "미확인", "vix": "비우호", "pe": "우호", "sp500": "비우호"},
}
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
    def test_same_as_retired_checklist(self):
        """승인 임계값 판정이 통합 전 화면 점검표·judge.py의 결과(고정값)와 같아야 한다."""
        rules_by_name = {i["rule"] for i in RULES["indicators"] if i.get("rule")}
        self.assertEqual(rules_by_name, set(GOLDEN["실제"]))
        for name, data in variants():
            for rule, expected in GOLDEN[name].items():
                impact, _ = engine.rule_impact(rule, data, RULES["rules"][rule])
                self.assertEqual(impact, expected, f"{name} · {rule}")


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
    """국면 9종 · 매크로 환경(A)·방향(B)·주가 추세(C) 분리. 이평은 필수 아님."""
    ma_below = {"above50": False, "above200": False}
    ma_above = {"above50": True, "above200": True}
    ma_none = {"above50": None, "above200": None}

    def decide(self, trend, mom, prev=None, env="중립", direction="유지", ma=None):
        sep = {"environment": env, "direction": direction, "trend": trend}
        return engine.decide_phase(sep, mom, prev, ma or self.ma_below)

    def state(self, *args, **kw):
        return self.decide(*args, **kw)[0]

    def test_ladder(self):
        self.assertEqual(self.state("하락", "하락 가속"), "하락 심화")
        self.assertEqual(self.state("하락", "하락 유지", env="비우호"), "하락 심화")
        self.assertEqual(self.state("하락", "하락 유지", direction="악화"), "하락 심화")
        self.assertEqual(self.state("하락", "하락 둔화", env="비우호"), "하락 둔화")
        self.assertEqual(self.state("하락", "하락 둔화", env="비우호", direction="개선"), "바닥 탐색")
        self.assertEqual(self.state("하락", "하락 유지", direction="개선"), "바닥 탐색")
        self.assertEqual(self.state("하락", "하락 유지"), "하락 초기")
        self.assertEqual(self.state("하락", "하락 유지", prev="하락 둔화"), "하락 둔화")  # 직전 하락 계열 유지
        self.assertEqual(self.state("하락", "하락 가속", prev="상승 둔화"), "하락 초기")
        self.assertEqual(self.state("하락", "하락 가속", ma={"above50": False, "above200": True}), "하락 초기")
        self.assertEqual(self.state("횡보", "하락 둔화", direction="개선"), "바닥 탐색")
        self.assertEqual(self.state("횡보", "하락 둔화"), "하락 둔화")
        self.assertEqual(self.state("횡보", "보합", prev="상승 가속"), "상승 둔화")
        self.assertEqual(self.state("상승", "상승 유지", prev="반등 초기", ma=self.ma_above), "상승 추세 전환")
        self.assertEqual(self.state("상승", "상승 가속", prev="상승 추세 전환", ma=self.ma_above), "상승 가속")
        self.assertEqual(self.state("상승", "상승 가속", prev="상승 추세 전환", ma=self.ma_above, env="비우호"), "상승 둔화")
        self.assertEqual(self.state("상승", "상승 유지", prev="상승 가속", ma=self.ma_above), "상승 둔화")
        self.assertEqual(len(RULES["phase"]["states"]), 9)
        self.assertNotIn("하락 둔화 및 바닥 탐색", RULES["phase"]["states"])

    def test_short_rebound_vs_trend(self):
        state, _, kind = self.decide("반등", "상승 유지", env="비우호", direction="개선")
        self.assertEqual((state, kind), ("반등 초기", "단기 기술적 반등"))
        state, _, kind = self.decide("반등", "상승 유지", direction="개선")
        self.assertEqual((state, kind), ("반등 초기", "중기 추세 전환 후보"))
        state, _, kind = self.decide("반등", "상승 유지", direction="악화")
        self.assertEqual(kind, "단기 기술적 반등")
        # 이평이 모두 위여도 직전 국면이 반등 계열이 아니면 '추세 전환'이 아니다
        self.assertNotEqual(self.state("상승", "상승 유지", prev="하락 심화", ma=self.ma_above), "상승 추세 전환")
        # 매크로 방향이 악화면 반등 뒤라도 추세 전환이 아니다
        self.assertNotEqual(self.state("상승", "상승 유지", prev="반등 초기", ma=self.ma_above, direction="악화"), "상승 추세 전환")

    def test_moving_average_not_required(self):
        """이평 미확인이어도 가격 모멘텀과 매크로로 판정한다(구 규칙은 판단 유보)."""
        self.assertEqual(self.state("하락", "하락 가속", ma=self.ma_none), "하락 심화")
        self.assertEqual(self.state("하락", "하락 유지", direction="개선", ma=self.ma_none), "바닥 탐색")
        mom = {"label": "상승 유지", "month": 3.0}
        self.assertEqual(engine.price_trend(mom, self.ma_none)[0], "반등")  # 이평 없이는 '상승' 확정 안 함
        self.assertEqual(engine.price_trend(mom, self.ma_above)[0], "상승")
        self.assertEqual(engine.price_trend({"label": "하락 유지", "month": -2.0}, {"above50": True, "above200": False})[0], "횡보")
        self.assertEqual(engine.price_trend({"label": "미확인"}, self.ma_above)[0], "미확인")

    def test_missing_input_holds(self):
        self.assertEqual(self.state("미확인", "미확인"), "판단 유보")
        self.assertEqual(self.state("하락", "하락 유지", env="미확인"), "판단 유보")
        empty = engine.evaluate({"credit": None, "macro": None, "equity": None}, RULES, TODAY)
        self.assertEqual(empty["phase"]["state"], "판단 유보")
        self.assertTrue(all(a["environment"] == "미확인" and a["direction"] == "미확인" for a in empty["areas"].values()))
        self.assertTrue(all(c["status"] == "원인 미확인" for c in empty["causes"]))
        self.assertEqual(empty["separation"]["environment"], "미확인")

    def test_stale_data_not_used(self):
        later = engine.evaluate(INPUTS, RULES, date(2027, 4, 1))
        self.assertEqual(later["phase"]["state"], "판단 유보")
        self.assertGreater(later["coverage"]["byStatus"]["오래됨"], 20)
        for i in later["indicators"]:
            if i["status"] == "오래됨":
                self.assertEqual((i["effective"], i["environment"], i["direction"]), ("미확인", "미확인", "미확인"), i["id"])


class Assessment(unittest.TestCase):
    """현재 환경·최근 방향·변화 속도 분리."""

    def setUp(self):
        self.result = engine.evaluate(INPUTS, RULES, TODAY)
        self.by_id = {i["id"]: i for i in self.result["indicators"]}

    def test_vocabulary_and_reasons(self):
        for i in self.result["indicators"]:
            self.assertIn(i["environment"], ("긍정", "중립", "부정", "미확인"), i["id"])
            self.assertIn(i["direction"], ("개선", "유지", "악화", "미확인"), i["id"])
            self.assertIn(i["speed"], ("개선 가속", "개선 둔화", "악화 가속", "악화 둔화", "미확인"), i["id"])
            if i["environment"] == "미확인":
                self.assertTrue(i["environmentReason"], i["id"])  # 자료 부족과 기준 없음을 구분
            if i["direction"] == "미확인":
                self.assertTrue(i["directionReason"], i["id"])
            if i["speed"] != "미확인":
                self.assertTrue(i["speed"].startswith(i["direction"]), i["id"])
            self.assertEqual(i["leading"], i["environment"] == "부정" and i["direction"] == "개선", i["id"])
        aux = [i for i in self.result["indicators"] if i["role"] != "대표" and i["status"] == "정상"]
        self.assertTrue(all(i["environment"] == "미확인" and "기준 없음" in i["environmentReason"] for i in aux))
        unconnected = self.by_id["mortgage"]
        self.assertEqual(unconnected["environmentReason"], "미연결")

    def test_direction_band(self):
        """승인 임계값보다 작은 변화는 '유지'."""
        self.assertEqual(engine.classify(10, "down", 15, 0), "유지")
        self.assertEqual(engine.classify(16, "down", 15, 0), "악화")
        self.assertEqual(engine.classify(-16, "down", 15, 0), "개선")
        self.assertEqual(engine.classify(0.04, "up", 0, 1), "유지")  # 표시 정밀도 0
        self.assertEqual(engine.classify(0.3, "up", 0, 1), "개선")
        self.assertIsNone(engine.classify(None, "up", 0, 1))

    def test_special_directions(self):
        fomc = self.by_id["fomc"]
        self.assertIn(fomc["direction"], ("개선", "유지", "악화"))
        claims = self.by_id["claims"]
        if claims["direction"] != "미확인":
            self.assertIn("전년 대비", claims["directionBasis"])
        series, _ = engine.credit_series(INPUTS["credit"], "claims")
        self.assertIsNone(engine.claims_yoy(series, 2))

    def test_group_direction_conflict_and_proxy(self):
        rows = [{"role": "대표", "environment": "부정", "direction": "개선", "speed": "개선 가속", "impact": "비우호", "id": "a", "asOf": None},
                {"role": "대표", "environment": "부정", "direction": "악화", "speed": "악화 둔화", "impact": "비우호", "id": "b", "asOf": None}]
        s = engine.summarize(rows)
        self.assertEqual((s["environment"], s["direction"], s["directionConflict"], s["speed"]), ("부정", "유지", True, "미확인"))
        rows = [{"role": "대표", "environment": "부정", "direction": "미확인", "speed": "미확인", "impact": "비우호", "id": "a", "asOf": None},
                {"role": "보조", "environment": "미확인", "direction": "개선", "speed": "개선 둔화", "impact": "중립", "id": "c", "asOf": None}]
        s = engine.summarize(rows)
        self.assertEqual((s["direction"], s["directionProxy"], s["leading"], s["speed"]), ("개선", True, True, "개선 둔화"))
        self.assertEqual(engine.combine_level(["긍정", "부정"]), ("중립", True))
        self.assertEqual(engine.combine_level(["미확인"]), ("미확인", False))


class Causes(unittest.TestCase):
    def setUp(self):
        self.result = engine.evaluate(INPUTS, RULES, TODAY)

    def test_eight_causes_traceable(self):
        causes = self.result["causes"]
        self.assertEqual([c["label"] for c in causes], ["인플레이션", "통화정책 및 긴축", "경기 둔화", "고용 악화", "유동성 부족",
                                                        "신용 및 기업 자금조달 부담", "금융시장 위험", "밸류에이션 부담"])
        for c in causes:
            self.assertIn(c["status"], ("해당", "해당 없음", "원인 미확인"))
            if c["status"] == "해당":
                self.assertIn(c["resolution"], ("일부 해소", "미해소", "악화", "미확인"))
                self.assertTrue(c["evidence"] or c["checks"], c["id"])
                self.assertTrue(all(e["asOf"] for e in c["evidence"]), c["id"])
            elif c["status"] == "원인 미확인":
                self.assertIsNone(c["resolution"])

    def test_resolution_rules(self):
        def run_case(directions, stress=False, prior=None, env="부정"):
            ind = [{"id": f"x{n}", "label": "x", "group": "소비자물가", "role": "대표", "environment": env, "direction": d,
                    "basis": "b", "asOf": "2026-12-01"} for n, d in enumerate(directions)]
            groups = {g: {"representatives": [i["id"] for i in ind] if g == "소비자물가" else []} for g in RULES["groups"]}
            checks = [{"id": "inflation-jobs-policy", "title": "t", "status": "동반 악화", "text": "", "stress": stress}]
            causes = engine.find_causes(ind, groups, checks, RULES, "하락", prior)
            return next(c for c in causes if c["id"] == "inflation")
        self.assertEqual(run_case(["개선"])["resolution"], "일부 해소")
        self.assertEqual(run_case(["개선", "유지"])["resolution"], "미해소")
        self.assertEqual(run_case(["악화"])["resolution"], "악화")
        self.assertEqual(run_case(["악화", "개선"])["resolution"], "미해소")
        self.assertEqual(run_case(["미확인"])["resolution"], "미확인")
        self.assertEqual(run_case(["중립"], env="중립", prior=["inflation"])["resolution"], "해소")
        self.assertEqual(run_case(["유지"], env="중립")["status"], "해당 없음")
        self.assertEqual(run_case(["유지"], env="미확인")["status"], "원인 미확인")
        self.assertEqual(run_case(["개선"])["role"], "하락 원인")


class Separation(unittest.TestCase):
    def areas(self, **override):
        base = {a: {"environment": "중립", "direction": "유지"} for a in RULES["areas"]}
        for name, (env, d) in override.items():
            base[name.replace("_", " ")] = {"environment": env, "direction": d}
        return base

    def test_environment_and_direction(self):
        sep = engine.separate(self.areas(경기=("긍정", "개선"), 고용=("긍정", "유지")), [], [], RULES, "하락", "")
        self.assertEqual((sep["environment"], sep["direction"]), ("우호", "개선"))
        self.assertEqual([d["id"] for d in sep["divergences"]], ["macro-up-price-down"])
        areas = self.areas(경기=("긍정", "개선"))
        areas["신용 및 기업 자금조달"] = {"environment": "부정", "direction": "악화"}
        sep = engine.separate(areas, [], [{"status": "해당", "resolution": "악화", "label": "신용"}], RULES, "반등", "")
        self.assertEqual((sep["environment"], sep["direction"]), ("비우호", "악화"))
        self.assertEqual([d["id"] for d in sep["divergences"]], ["macro-down-price-up"])
        sep = engine.separate(areas, [], [{"status": "해당", "resolution": "일부 해소", "label": "신용"}], RULES, "횡보", "")
        self.assertEqual(sep["direction"], "개선")  # 엇갈리지만 원인이 모두 해소 중
        sep = engine.separate(self.areas(), [], [], RULES, "횡보", "")
        self.assertEqual((sep["environment"], sep["direction"]), ("중립", "유지"))

    def test_current_result_consistent(self):
        result = engine.evaluate(INPUTS, RULES, TODAY)
        sep = result["separation"]
        self.assertIn(sep["environment"], ("우호", "중립", "비우호", "미확인"))
        self.assertIn(sep["direction"], ("개선", "유지", "악화", "미확인"))
        self.assertIn(sep["trend"], ("상승", "반등", "횡보", "하락", "미확인"))
        self.assertIn(result["phase"]["state"], RULES["phase"]["states"])


class Comment(unittest.TestCase):
    def test_comment_from_result(self):
        result = engine.evaluate(INPUTS, RULES, TODAY)
        keys = [c["key"] for c in result["comment"]]
        self.assertEqual(keys, ["phase", "causes", "resolution", "turns", "rebound", "trend", "invalidation",
                                "inflationTurn", "manufacturingCycle"])  # 마지막 두 줄은 별도 진단(국면 미반영)
        self.assertTrue(result["comment"][0]["text"].startswith(result["phase"]["state"]))
        for c in result["comment"]:
            self.assertTrue(c["text"])
            for ref in c["refs"]:
                self.assertIn(ref["id"], {i["id"] for i in result["indicators"]})
        self.assertNotRegex(json.dumps(result["comment"], ensure_ascii=False), r"확률\s*\d|점수")


class CrossChecks(unittest.TestCase):
    def test_six_relations(self):
        result = engine.evaluate(INPUTS, RULES, TODAY)
        ids = [c["id"] for c in result["crossChecks"]]
        self.assertEqual(ids, ["rates-growth-credit", "inflation-jobs-policy", "ism-inventory", "treasury-corporate",
                               "liquidity-stress-equity", "valuation-rates-earnings", "oil-demand"])
        self.assertEqual(set(ids), set(RULES["crossChecks"]) - {"note"})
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
        # 이전 4단계의 '수요 둔화형 유가 하락' 점검 · 유가 하락(우호) + 신규 주문 50 미만이면 스트레스
        oil = next(c for c in result["crossChecks"] if c["id"] == "oil-demand")
        if next(i for i in result["indicators"] if i["id"] == "oil")["effective"] == "우호":
            self.assertEqual((oil["status"], oil["stress"]), ("동반 악화", True))
            growth = next(c for c in result["causes"] if c["id"] == "growth")
            self.assertEqual(growth["status"], "해당")


def cpi_index(rates, end="2026-11"):
    """월별 상승률(%) 목록 → 끝 달이 end인 지수 [[월, 값]]."""
    months = [engine.ym_add(end, -(len(rates) - 1 - i)) for i in range(len(rates))]
    level, out = 100.0, []
    for month, rate in zip(months, rates):
        level *= 1 + rate / 100
        out.append([month, round(level, 3)])
    return out


def with_cpi(inputs, pattern, hike=None):
    data = copy.deepcopy(inputs)
    rows = data["credit"]["cpiDetail"]["series"]
    for row in rows:
        points = cpi_index(pattern(row["key"]))
        row.update({"index": points, "indexNsa": points,
                    "weight": {"value": {"headline": 100.0, "core": 79.919, "gasoline": 2.895}.get(row["key"])}
                    if row["key"] in ("headline", "core", "gasoline") else None})
    if hike:
        data["equity"]["market"]["fedwatch"].update({"prevHikeProb": hike[0], "hikeProb": hike[1]})
    return data


SLOWING = lambda key: [0.4] * 30 + [0.3] * 3 + [0.1] * 3
REACCEL = lambda key: [0.1] * 30 + [0.2] * 3 + [0.5] * 3


class Diagnostics(unittest.TestCase):
    """물가 변곡·제조업 재고 사이클 · 국면·영역·조건에 되먹임되지 않는 별도 진단."""

    def test_not_double_counted(self):
        plain = {k: v for k, v in RULES.items() if k != "diagnostics"}
        for data in (INPUTS, with_cpi(INPUTS, SLOWING, (80.0, 40.0)), with_cpi(INPUTS, REACCEL, (40.0, 80.0))):
            a, b = engine.evaluate(data, plain, TODAY), engine.evaluate(data, RULES, TODAY)
            for key in ("phase", "areas", "groups", "conditions", "flags", "separation", "causes", "crossChecks", "positives", "negatives"):
                self.assertEqual(a[key], b[key], key)
            self.assertNotIn("inflationTurn", a)
            self.assertIn("inflationTurn", b)

    def test_candidates(self):
        up = engine.evaluate(with_cpi(INPUTS, SLOWING, (80.0, 40.0)), RULES, TODAY)["inflationTurn"]
        self.assertEqual(up["candidate"]["state"], "반등 초기 신호 후보")
        self.assertTrue(up["recessionCheck"]["applies"])
        self.assertIn(up["recessionCheck"]["state"], ("성장·신용 악화 동반", "성장·신용 악화 동반 없음", "미확인"))
        down = engine.evaluate(with_cpi(INPUTS, REACCEL, (40.0, 80.0)), RULES, TODAY)["inflationTurn"]
        self.assertEqual(down["candidate"]["state"], "하락 초기 신호 후보")
        mixed = engine.evaluate(with_cpi(INPUTS, SLOWING, (40.0, 80.0)), RULES, TODAY)["inflationTurn"]
        self.assertEqual(mixed["candidate"]["state"], "해당 없음")  # 물가 둔화인데 인상 기대 강화
        # 옛 자료(지수 없음)는 임의로 판정하지 않는다
        self.assertEqual(engine.evaluate(INPUTS, RULES, TODAY)["inflationTurn"]["candidate"]["state"], "미확인")

    def test_inflection_and_contribution(self):
        turns = {"gasoline": [0.5] * 30 + [0.5] * 3 + [-0.5] * 3,   # 하락 전환
                 "fuelOil": [-0.5] * 33 + [0.4] * 3,                # 재상승
                 "itGoods": [1.0] * 33 + [0.3] * 3}                 # 상승세 둔화
        result = engine.evaluate(with_cpi(INPUTS, lambda k: turns.get(k, [0.2] * 36)), RULES, TODAY)["inflationTurn"]
        by = {s["key"]: s for s in result["series"]}
        self.assertEqual(by["gasoline"]["inflection"], "하락 전환")
        self.assertEqual(by["fuelOil"]["inflection"], "재상승")
        self.assertEqual(by["itGoods"]["inflection"], "상승세 둔화")
        self.assertEqual(result["groups"]["it"]["state"], "하방 변곡")
        head = by["headline"]["latest"]
        self.assertAlmostEqual(head["contribMom"], round(head["mom"], 3), places=2)  # 비중 100
        self.assertIsNone(by["itGoods"]["weight"])  # BLS 상대 중요도 표에 없는 집계 · 미확인
        self.assertNotIn("contribMom", by["itGoods"]["latest"])
        self.assertEqual(by["ulsd"]["status"], "미확인")  # 정제유 현물 자료 없음

    def test_manufacturing_cycle(self):
        data = copy.deepcopy(INPUTS)
        months = data["credit"]["ismHistory"]["months"]
        last = sorted(months)[-1]
        before = engine.ym_add(last, -3)
        cases = {(45.0, 52.0): ("낮은 재고+신규 주문 회복", True), (55.0, 52.0): ("높은 재고+신규 주문 회복", False),
                 (45.0, 40.0): ("낮은 재고+신규 주문 감소", False), (55.0, 40.0): ("높은 재고+신규 주문 감소", False)}
        months[before]["newOrders"] = 46.0
        for (cust, orders), (cycle, signal) in cases.items():
            months[last].update({"customersInventories": cust, "newOrders": orders})
            result = engine.evaluate(data, RULES, TODAY)["manufacturingCycle"]
            self.assertEqual(result["latest"]["cycle"], cycle)
            self.assertEqual(result["latest"]["signal"] is not None, signal)
            self.assertIn("확정하지 않음", result["summary"])
        row = result["latest"]["row"]
        self.assertEqual(row["spread"], round(row["newOrders"] - row["inventories"], 1))

    def test_as_of_view_filters_new_fields(self):
        data = with_cpi(INPUTS, SLOWING)
        data["credit"]["industrialProduction"] = {"months": {"2026-09": {"mom": 0.7, "first": 0.7}, "2026-10": {"mom": -0.4, "first": -0.4}}}
        view = engine.as_of_view(data, date(2026, 11, 10), RULES)
        head = next(r for r in view["credit"]["cpiDetail"]["series"] if r["key"] == "headline")
        self.assertEqual(head["index"][-1][0], "2026-09")  # 10월 CPI는 11월 중순 공개
        self.assertEqual(list(view["credit"]["industrialProduction"]["months"]), ["2026-09"])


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
            shutil.copy(FIXTURES / rel, self.tmp / rel)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_save_once_per_change_and_validate(self):
        now = datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc)
        result, index, current = run.judge_today(self.tmp, RULES, now)
        self.assertTrue(run.save(self.tmp, result, index, current, RULES))
        again, index, current = run.judge_today(self.tmp, RULES, now.replace(hour=2))
        self.assertFalse(run.save(self.tmp, again, index, current, RULES))  # 판정 시각만 다르면 저장 안 함
        self.assertEqual(run.validate(self.tmp, RULES), [])
        saved = json.loads((self.tmp / "us-engine/history/2026-12-13.json").read_text(encoding="utf-8"))
        self.assertIn("inputs", saved)
        self.assertTrue(all("sha256" in v for v in saved["inputs"].values()))
        self.assertTrue(any(i["changes"] for i in saved["indicators"]))  # 당시 비교 기준값까지 저장

    def test_week_compare_and_previous_phase(self):
        folder = self.tmp / "us-engine"
        week_ago = {"date": "2026-12-06", "phase": "하락 둔화",
                    "areas": {a: "중립" for a in RULES["areas"]}, "coverage": 90, "ruleVersion": RULES["ruleVersion"]}
        run.dump(folder / "index.json", {"schemaVersion": 1, "entries": [week_ago]})
        result, _, _ = run.judge_today(self.tmp, RULES, datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc))
        self.assertEqual(result["phase"]["previous"], "하락 둔화")
        self.assertEqual(result["changes"]["week"]["date"], "2026-12-06")
        self.assertIn("→", result["changes"]["week"]["text"])
        self.assertIsNone(result["changes"]["month"]["date"])

    def test_timeline_for_price_chart(self):
        """S&P 500 차트 위 국면 표시용 자료 · 실제 판단과 재판정 계열을 나누고 가격 값은 담지 않는다."""
        now = datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc)
        result, index, current = run.judge_today(self.tmp, RULES, now)
        run.save(self.tmp, result, index, current, RULES)
        timeline = json.loads((self.tmp / "us-engine/timeline.json").read_text(encoding="utf-8"))
        judged = timeline["judged"]["points"]
        self.assertEqual([p["date"] for p in judged], ["2026-12-13"])
        self.assertEqual(set(judged[0]), {"date", "phase", "rebound", "environment", "direction", "trend", "momentum", "priceDate", "ruleVersion"})
        self.assertEqual(judged[0]["priceDate"], result["phase"]["momentum"]["asOf"])
        rejudged = timeline["rejudged"]["points"]
        self.assertTrue(rejudged and all(p["date"] < "2026-12-13" for p in rejudged))
        self.assertTrue(all(p["phase"] in RULES["phase"]["states"] for p in rejudged))
        segments = timeline["rejudged"]["segments"]
        self.assertEqual(sum(1 for p in rejudged), len(rejudged))
        self.assertEqual((segments[0]["start"], segments[-1]["end"]), (rejudged[0]["date"], rejudged[-1]["date"]))
        self.assertTrue(all(a["end"] < b["start"] for a, b in zip(segments, segments[1:])))
        self.assertNotIn("close", json.dumps(timeline))
        self.assertEqual(run.segments_of([{"date": "d1", "phase": "x", "ruleVersion": "1"}, {"date": "d2", "phase": "x", "ruleVersion": "2"}])[1]["start"], "d2")


if __name__ == "__main__":
    unittest.main()
