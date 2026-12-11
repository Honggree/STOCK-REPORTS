"""collect.py 오프라인 테스트: python3 -m unittest discover -s us-macro -v"""

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect as c  # noqa: E402

ROOT = Path(__file__).resolve().parent
CRITERIA = json.loads((ROOT / "criteria.json").read_text(encoding="utf-8"))
# 운영 중인 data.json은 매일 바뀌므로, 테스트는 최초 게시 시점(2026-12-11)의 초기 자료 사본을 고정 입력으로 쓴다.
SEED = json.loads((ROOT / "test_fixtures" / "seed-data.json").read_text(encoding="utf-8"))
NEW_YORK = c.NEW_YORK


BLS_FIXTURE = json.loads((ROOT / "test_fixtures" / "bls-2026-11.json").read_text(encoding="utf-8"))


def bls_payload(latest="2026-12", core_last=341.4, shelter_last=436.0):
    """실제 BLS API 응답(2026년 11월까지, 2025년 10월은 미발표 '-')에 가상의 12월 값을 덧붙인다."""
    payload = copy.deepcopy(BLS_FIXTURE)
    if latest == "2026-12":
        december = {"CUSR0000SA0": 337.5, "CUUR0000SA0": 336.2, "CUSR0000SA0L1E": core_last,
                    "CUUR0000SA0L1E": 340.2, "CUSR0000SAH1": shelter_last, "CUSR0000SA0E": 322.0}
        for series in payload["Results"]["series"]:
            series["data"].insert(0, {"year": "2026", "period": "M12", "value": f"{december[series['seriesID']]:.3f}"})
    return json.dumps(payload)


DECEMBER_ISM = {"pmi": ("53.1", "55.4"), "orders": ("52.4", "56.9"), "inventories": ("50.5", "51.0"),
                "customers": ("43.0", "42.6"), "prices": ("66.0", "70.2")}
# 2026년 11월 실제 보고서 값(초기 자료와 같아야 '새 발표 없음'으로 판정된다).
NOVEMBER_ISM = {"pmi": ("55.4", "55.5"), "orders": ("56.9", "55.5"), "inventories": ("51.0", "51.4"),
                "customers": ("42.6", "41.6"), "prices": ("70.2", "75.2")}


def ism_pages(month="December", year="2026", values=DECEMBER_ISM, glance_month=None, dateline="Jan. 5, 2027"):
    slug = f"/news-releases/manufacturing-pmi-at-53-1-{month.lower()}-{year}-ism-manufacturing-pmi-report-302999999.html"
    old = "/news-releases/manufacturing-pmi-at-55-4-october-2026-ism-manufacturing-pmi-report-302900000.html"
    listing = f'<a href="{slug}">new</a><a href="{old}">old</a>'
    v = values
    page = (f"<p>TEMPE, Ariz. , {dateline} /PRNewswire/ -- Economic activity ...</p>"
            "<p>Two industries (Miscellaneous Manufacturing; and Computer &amp; Electronic Products) "
            f"reported that customers' inventories were too high in {month}.</p>"
            f"<p>MANUFACTURING AT A GLANCE {glance_month or month} {year} Index Series Index</p>"
            f"<p>Manufacturing PMI ® {v['pmi'][0]} {v['pmi'][1]} -2.3 Growing Slower 12 "
            f"New Orders {v['orders'][0]} {v['orders'][1]} -4.5 Growing Slower 12 "
            "Production 54.0 54.8 -0.8 Growing Slower 14 Employment 53.0 54.2 -1.2 Growing Slower 6 "
            f"Supplier Deliveries 58.0 60.2 -2.2 Slowing Slower 13 Inventories {v['inventories'][0]} {v['inventories'][1]} -0.5 Growing Slower 3 "
            f"Customers' Inventories {v['customers'][0]} {v['customers'][1]} +0.4 Too Low Slower 27 "
            f"Prices {v['prices'][0]} {v['prices'][1]} -4.2 Increasing Slower 27 OVERALL ECONOMY Growing</p>")
    return listing, "https://www.prnewswire.com" + slug, page


def fed_feed(items):
    body = "".join(f"<item><title>{title}</title><link><![CDATA[{link}]]></link><pubDate>x</pubDate></item>"
                   for title, link in items)
    return f"<rss><channel><title>FRB</title>{body}</channel></rss>"


STATEMENT_DEC = ("For release at 2:00 p.m. EST The Federal Open Market Committee approved the following statement "
                 "for release by a 12-0 vote: The Committee decided to raise the target range for the federal funds rate "
                 "by 1/4 percentage point to 4 to 4-1/4 percent, in support of ... Inflation remains elevated. Today's")
STATEMENT_JAN = ("For release at 2:00 p.m. EST ... by a 11-1 vote: The Committee decided to maintain the target range "
                 "for the federal funds rate at 4 to 4-1/4 percent. Inflation has eased but remains somewhat elevated.")
PROJECTIONS = "Median 1 2026 2027 2028 2029 Longer run Federal funds rate 4.1 4.6 4.1 3.6 3.4 4.1 4.6–4.9"
CALENDAR = ('<h4>2027 FOMC Meetings</h4><div class="fomc-meeting__month"><strong>January</strong></div>'
            '<div class="fomc-meeting__date">26-27</div><div class="fomc-meeting__month"><strong>March</strong></div>'
            '<div class="fomc-meeting__date">16-17*</div><p>Note: A two-day meeting is scheduled for January 25-26, 2028.</p>')


def chart(symbol, rows, end_epoch):
    return json.dumps({"chart": {"result": [{
        "meta": {"symbol": symbol, "currency": "USD", "exchangeTimezoneName": "America/New_York",
                 "currentTradingPeriod": {"regular": {"end": end_epoch}}},
        "timestamp": [int(datetime.fromisoformat(day + "T14:30:00+00:00").timestamp()) for day, _ in rows],
        "indicators": {"quote": [{"close": [value for _, value in rows]}]},
    }]}})


class FakeHttp:
    def __init__(self, pages=None, bls=None, fail=()):
        self.pages = pages or {}
        self.bls = bls
        self.fail = set(fail)
        self.calls = []

    def _failing(self, url):
        return any(token in url for token in self.fail)

    def get(self, url, accept=None, agent=None):
        self.calls.append(url)
        if self._failing(url):
            raise c.SourceError(f"HTTP 503 · {url}")
        for key, value in self.pages.items():
            if url == key or (key.startswith("yahoo:") and key[6:] in url):
                return value
        raise c.SourceError(f"HTTP 404 · {url}")

    def exists(self, url):
        try:
            self.get(url)
            return True
        except c.SourceError:
            return False

    def post_json(self, url, body):
        self.calls.append(url)
        if self._failing(url) or self.bls is None:
            raise c.SourceError("HTTP 503 · BLS")
        return self.bls


def world(statement_day="20261209", statement=STATEMENT_DEC, ism=None, closes=None, end_epoch=None, speeches=()):
    listing, ism_url, ism_page = ism or ism_pages(month="November", year="2026", values=NOVEMBER_ISM,
                                                  dateline="Dec. 1, 2026")
    closes = closes or [("2026-12-08", 23000.0), ("2026-12-09", 23100.0), ("2026-12-10", 23400.0)]
    end_epoch = end_epoch or int(datetime(2026, 12, 10, 21, 0, tzinfo=timezone.utc).timestamp())
    pages = {
        c.ISM_LIST: listing, ism_url: ism_page,
        c.FED_PRESS_FEED: fed_feed([("Federal Reserve issues FOMC statement",
                                     f"https://www.federalreserve.gov/newsevents/pressreleases/monetary{statement_day}a.htm")]),
        f"https://www.federalreserve.gov/newsevents/pressreleases/monetary{statement_day}a.htm": statement,
        f"https://www.federalreserve.gov/monetarypolicy/fomcpresconf{statement_day}.htm": "<p>conference</p>",
        f"https://www.federalreserve.gov/monetarypolicy/fomcprojtabl{statement_day}.htm": PROJECTIONS,
        c.FED_SPEECH_FEED: fed_feed(list(speeches)),
        c.FED_CALENDAR: CALENDAR,
        "yahoo:%5EIXIC": chart("^IXIC", closes, end_epoch),
        "yahoo:%5ESOX": chart("^SOX", [(d, v / 4) for d, v in closes], end_epoch),
    }
    return pages


def at(text):
    return datetime.fromisoformat(text)


class CollectTests(unittest.TestCase):
    def test_seed_is_valid_and_matches_initial_values(self):
        self.assertEqual(c.validate(SEED, CRITERIA), [])
        cpi = next(r for r in SEED["releases"] if r["kind"] == "cpi")["values"]
        self.assertEqual((cpi["headlineMoMPrev"], cpi["headlineMoM"], cpi["coreMoM"], cpi["shelterMoM"], cpi["energyMoM"]),
                         (0.4, -0.1, 0.2, 0.4, -4.6))
        self.assertEqual(SEED["judgment"]["macro"], "반등 초기 신호")
        self.assertEqual(SEED["prices"]["asOf"], "2026-12-09")
        self.assertEqual({row["status"] for row in SEED["prices"]["reaction"]["series"].values()}, {"미확인"})

    def test_no_new_release_updates_check_time_only(self):
        now = at("2026-12-11T23:00:00+00:00")
        http = FakeHttp(world(), bls_payload(latest="2026-11"))
        state, _ = c.collect(SEED, CRITERIA, http, now)
        self.assertEqual(state["checkedAt"], "2026-12-11T23:00:00Z")
        for name in ("cpi", "ism", "fomc"):
            self.assertEqual(state["sources"][name]["status"], "no-new", name)
            self.assertEqual(state["sources"][name]["label"], "새 발표 없음")
        self.assertEqual(len(state["releases"]), 3)
        self.assertEqual([row["type"] for row in state["history"]], ["initial"])
        # 12/10 확정 종가가 들어오면 CPI 발표일 반응이 계산된다.
        self.assertEqual(state["prices"]["asOf"], "2026-12-10")
        self.assertEqual(state["prices"]["reaction"]["series"]["^IXIC"]["status"], "확인")
        self.assertEqual(state["prices"]["reaction"]["series"]["^IXIC"]["change"], 1.3)
        self.assertEqual(state["judgment"]["priceBasis"], CRITERIA["priceTrend"]["rule"])
        self.assertEqual(state["judgment"]["price"], "전환 미확인")
        self.assertEqual(c.validate(state, CRITERIA), [])

    def test_new_cpi_release_evaluates_conditions(self):
        now = at("2027-01-13T14:00:00+00:00")  # 08:30 ET 발표 직후(동부 표준시)
        http = FakeHttp(world(), bls_payload(core_last=341.4))
        state, _ = c.collect(SEED, CRITERIA, http, now, mode="auto")
        cpi = next(r for r in state["releases"] if r["id"] == "cpi:2026-12")
        self.assertEqual(cpi["releasedAt"], "2027-01-13T08:30:00-05:00")
        self.assertEqual(cpi["url"], "https://www.bls.gov/news.release/archives/cpi_01132027.htm")
        self.assertEqual(state["current"]["cpi"], "cpi:2026-12")
        self.assertEqual(state["sources"]["cpi"]["status"], "updated")
        statuses = {row["id"]: row["status"] for row in state["conditions"]}
        self.assertEqual(statuses["cpi-core-le-0.2"], "met")       # 341.4/340.732 = +0.2%
        self.assertEqual(statuses["cpi-core-ge-0.3"], "unmet")
        self.assertEqual(statuses["ism-new-orders-above-50"], "pending")
        self.assertEqual(state["lastNewRelease"]["id"], "cpi:2026-12")
        self.assertIn("release", [row["type"] for row in state["history"]])
        self.assertEqual(c.validate(state, CRITERIA), [])

    def test_trigger_changes_judgment_and_records_history(self):
        now = at("2027-01-13T14:00:00+00:00")
        http = FakeHttp(world(), bls_payload(core_last=341.8))  # +0.3%
        state, report = c.collect(SEED, CRITERIA, http, now, mode="auto")
        self.assertEqual(report["judgmentRule"], "core-reacceleration")
        self.assertEqual(state["judgment"]["macro"], "반등 신호 재검토")
        self.assertEqual(state["judgment"]["price"], "전환 미확인")
        entry = [row for row in state["history"] if row["type"] == "judgment"][-1]
        self.assertEqual(entry["date"], "2027-01-13")
        self.assertIn("근원 CPI", entry["basis"])

    def test_source_failure_keeps_last_good_values_and_other_sources_continue(self):
        now = at("2026-12-11T23:00:00+00:00")
        http = FakeHttp(world(), bls_payload(latest="2026-11"), fail=("prnewswire",))
        state, _ = c.collect(SEED, CRITERIA, http, now)
        ism = state["sources"]["ism"]
        self.assertEqual(ism["status"], "delayed")
        self.assertEqual(ism["label"], "갱신 지연")
        self.assertIsNone(ism["lastSuccessAt"])  # 초기 자료 이후 성공 없음 → 이전 성공 시각 보존
        self.assertEqual(state["current"]["ism"], "ism:2026-11")
        self.assertEqual(state["sources"]["cpi"]["status"], "no-new")
        self.assertEqual(state["checkedAt"], "2026-12-11T23:00:00Z")
        # 다음 날 다시 실패해도 마지막 정상 시각은 유지된다.
        ok, _ = c.collect(SEED, CRITERIA, FakeHttp(world(), bls_payload(latest="2026-11")), now)
        later, _ = c.collect(ok, CRITERIA, http, at("2026-12-12T23:00:00+00:00"))
        self.assertEqual(later["sources"]["ism"]["lastSuccessAt"], "2026-12-11T23:00:00Z")
        self.assertEqual(later["sources"]["ism"]["status"], "delayed")

    def test_all_sources_fail_keeps_previous_check_time(self):
        http = FakeHttp({}, None, fail=("http",))
        state, _ = c.collect(SEED, CRITERIA, http, at("2026-12-11T23:00:00+00:00"))
        self.assertIsNone(state["checkedAt"])
        self.assertEqual({state["sources"][n]["status"] for n in ("cpi", "ism", "fomc", "speeches", "prices")}, {"delayed"})
        self.assertEqual(state["releases"], SEED["releases"])
        self.assertEqual(c.validate(state, CRITERIA), [])

    def test_repeated_and_overlapping_runs_do_not_duplicate(self):
        now = at("2027-01-13T14:00:00+00:00")
        pages = world(speeches=[("Waller, Outlook", "https://www.federalreserve.gov/newsevents/speech/waller20270112a.htm")])
        http = FakeHttp(pages, bls_payload())
        first, _ = c.collect(SEED, CRITERIA, http, now)
        second, _ = c.collect(first, CRITERIA, http, at("2027-01-13T14:30:00+00:00"))
        # 같은 시작 상태에서 동시에 실행된 다른 결과도 같은 발표를 한 번만 갖는다.
        parallel, _ = c.collect(SEED, CRITERIA, http, at("2027-01-13T14:05:00+00:00"))
        merged, _ = c.collect(parallel, CRITERIA, http, at("2027-01-13T14:31:00+00:00"))
        for state in (second, merged):
            ids = [row["id"] for row in state["releases"]]
            self.assertEqual(len(ids), len(set(ids)))
            keys = [row.get("key") for row in state["history"]]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertEqual(len([row for row in state["speeches"]]), 1)
            self.assertEqual(c.validate(state, CRITERIA), [])
        self.assertEqual(second["sources"]["cpi"]["status"], "no-new")

    def test_older_response_does_not_overwrite_newer_release(self):
        now = at("2027-01-13T14:00:00+00:00")
        newer, _ = c.collect(SEED, CRITERIA, FakeHttp(world(), bls_payload()), now)
        stale, _ = c.collect(newer, CRITERIA, FakeHttp(world(), bls_payload(latest="2026-11")), at("2027-01-13T15:00:00+00:00"))
        self.assertEqual(stale["current"]["cpi"], "cpi:2026-12")
        self.assertEqual(stale["sources"]["cpi"]["status"], "no-new")

    def test_revised_values_are_recorded_as_correction(self):
        now = at("2027-01-13T14:00:00+00:00")
        first, _ = c.collect(SEED, CRITERIA, FakeHttp(world(), bls_payload(shelter_last=436.0)), now)
        revised, _ = c.collect(first, CRITERIA, FakeHttp(world(), bls_payload(shelter_last=434.0)), at("2027-01-14T23:00:00+00:00"))
        cpi = next(r for r in revised["releases"] if r["id"] == "cpi:2026-12")
        self.assertEqual(cpi["revision"], 1)
        self.assertEqual(len(cpi["revisions"]), 1)
        self.assertEqual(revised["sources"]["cpi"]["status"], "corrected")
        self.assertEqual(len([r for r in revised["releases"] if r["kind"] == "cpi"]), 2)
        self.assertIn("correction", [row["type"] for row in revised["history"]])

    def test_ism_new_report_and_month_verification(self):
        now = at("2027-01-05T15:30:00+00:00")
        state, _ = c.collect(SEED, CRITERIA, FakeHttp(world(ism=ism_pages()), bls_payload(latest="2026-11")), now, mode="auto")
        ism = next(r for r in state["releases"] if r["id"] == "ism:2026-12")
        self.assertEqual(ism["values"]["newOrders"], 52.4)
        self.assertEqual(ism["values"]["customersInventoriesTooHigh"],
                         ["Miscellaneous Manufacturing", "Computer & Electronic Products"])
        self.assertEqual(ism["releasedAt"], "2027-01-05T10:00:00-05:00")
        statuses = {row["id"]: row["status"] for row in state["conditions"]}
        self.assertEqual(statuses["ism-new-orders-above-50"], "met")
        self.assertEqual(statuses["ism-prices-lower"], "met")
        self.assertEqual(statuses["ism-customer-inventories"], "review")
        wrong, _ = c.collect(SEED, CRITERIA, FakeHttp(world(ism=ism_pages(glance_month="November")), bls_payload()), now)
        self.assertEqual(wrong["sources"]["ism"]["status"], "delayed")
        self.assertIn("기준월", wrong["sources"]["ism"]["message"])
        self.assertNotIn("ism:2026-12", [r["id"] for r in wrong["releases"]])

    def test_fomc_hold_separates_decision_from_review(self):
        now = at("2027-01-27T19:30:00+00:00")
        pages = world(statement_day="20270127", statement=STATEMENT_JAN)
        state, _ = c.collect(SEED, CRITERIA, FakeHttp(pages, bls_payload(latest="2026-11")), now, mode="auto")
        fomc = next(r for r in state["releases"] if r["id"] == "fomc:2027-01-27")
        self.assertEqual(fomc["values"]["changeBp"], 0)
        self.assertEqual(fomc["values"]["range"], [4.0, 4.25])
        self.assertEqual(fomc["values"]["previousRange"], [4.0, 4.25])
        statuses = {row["id"]: row["status"] for row in state["conditions"]}
        self.assertEqual(statuses["fomc-no-further-hike"], "met")
        self.assertEqual(statuses["fomc-broad-disinflation"], "review")

    def test_auto_mode_only_collects_due_sources(self):
        quiet = at("2026-12-20T15:00:00+00:00")
        meetings = SEED["fomcMeetings"]
        self.assertEqual(c.due_sources(SEED, CRITERIA, quiet, meetings), set())
        # 서머타임(2027-03-14 시작): 2027-04-13 CPI 08:30 EDT = 12:30 UTC
        before = at("2027-04-13T12:29:00+00:00")
        after = at("2027-04-13T12:31:00+00:00")
        # 서머타임 시작 전 2027-03-10은 08:30 EST = 13:30 UTC
        self.assertNotIn("cpi", c.due_sources(SEED, CRITERIA, at("2027-03-10T12:31:00+00:00"), meetings))
        self.assertIn("cpi", c.due_sources(SEED, CRITERIA, at("2027-03-10T13:31:00+00:00"), meetings))
        self.assertNotIn("cpi", c.due_sources(SEED, CRITERIA, before, meetings))
        self.assertIn("cpi", c.due_sources(SEED, CRITERIA, after, meetings))
        self.assertIn("prices", c.due_sources(SEED, CRITERIA, after, meetings))
        # 겨울: 2027-01-13 08:30 EST = 13:30 UTC
        self.assertNotIn("cpi", c.due_sources(SEED, CRITERIA, at("2027-01-13T13:29:00+00:00"), meetings))
        self.assertIn("cpi", c.due_sources(SEED, CRITERIA, at("2027-01-13T13:31:00+00:00"), meetings))
        self.assertEqual(c.due_sources(SEED, CRITERIA, at("2027-01-15T14:00:00+00:00"), meetings), set())

    def test_calendar_ignores_footnote_and_upcoming_shows_conditions(self):
        meetings = c.fetch_fomc_calendar(FakeHttp(world()), at("2026-12-11T00:00:00+00:00"))
        self.assertEqual(meetings, [{"start": "2027-01-26", "end": "2027-01-27"}, {"start": "2027-03-16", "end": "2027-03-17"}])
        state = copy.deepcopy(SEED)
        events = c.build_upcoming(state, CRITERIA, at("2026-12-11T00:00:00+00:00"), meetings)
        self.assertEqual([row["id"] for row in events], ["ism:2026-12", "cpi:2026-12", "fomc:2027-01-27"])
        self.assertFalse(events[2]["timeKnown"])
        self.assertIn("cpi-core-ge-0.3", events[1]["conditions"])

    def test_main_dry_run_and_validate(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "data.json"
            path.write_text(json.dumps(SEED, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(c.main(["--validate", "--data", str(path)]), 0)
            broken = copy.deepcopy(SEED)
            broken["history"].append(copy.deepcopy(broken["history"][0]))
            path.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(c.main(["--validate", "--data", str(path)]), 1)
            path.write_text(json.dumps(SEED, ensure_ascii=False), encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            self.assertEqual(c.main(["--mode", "auto", "--data", str(path), "--now", "2026-12-20T15:00:00Z"]), 0)
            self.assertEqual(path.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
