"""prices/collect.py 오프라인 테스트: 시간대·서머타임·휴장일·조기 폐장·실패·정정·역행 방지."""

import base64
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect  # noqa: E402

NY, SEOUL, TOKYO = ZoneInfo("America/New_York"), ZoneInfo("Asia/Seoul"), ZoneInfo("Asia/Tokyo")


def epoch(day: str, clock: str, zone: ZoneInfo) -> int:
    hour, minute = map(int, clock.split(":"))
    return int(datetime.combine(date.fromisoformat(day), time(hour, minute), zone).timestamp())


def chart(symbol, zone, bars, session_day, session_end, exchange="NMS", currency="USD", regular_time=None):
    """bars: [(day, close)], 일봉 시각은 현지 09:30(미국)·09:00(아시아)."""
    open_clock = "09:30" if zone is NY else "09:00"
    return {"chart": {"result": [{
        "meta": {"symbol": symbol, "currency": currency, "exchangeTimezoneName": zone.key, "exchangeName": exchange,
                 "priceHint": 2, "currentTradingPeriod": {"regular": {"end": epoch(session_day, session_end, zone)}},
                 "regularMarketTime": regular_time or epoch(session_day, session_end, zone),
                 "regularMarketPrice": bars[-1][1]},
        "timestamp": [epoch(day, open_clock, zone) for day, _ in bars],
        "indicators": {"quote": [{"close": [close for _, close in bars]}],
                       "adjclose": [{"adjclose": [close * 0.99 if close else None for _, close in bars]}]},
    }]}}


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


class FakeHttp(collect.Http):
    def __init__(self, responses):
        self.responses = responses  # symbol -> response or Exception
        self.calls = 0

    def get_json(self, url):
        self.calls += 1
        if "apis.data.go.kr" in url:
            found = self.responses.get("datagokr")
            if isinstance(found, Exception):
                raise found
            return found
        symbol = url.split("/chart/")[1].split("?")[0].replace("%5E", "^")
        found = self.responses.get(symbol)
        if found is None:
            raise collect.SourceError("HTTP 404")
        if isinstance(found, Exception):
            raise found
        return found


def page(reports):
    lines = []
    for symbol, market in reports.items():
        body = f"# 보고서\n- 종목명: {symbol}\n- 거래소: {market}\n"
        lines.append("\t".join([base64.b64encode(symbol.encode()).decode(), "2026-12-10T00:00:00",
                                base64.b64encode(body.encode()).decode()]))
    return '<script id="payload" type="application/octet-stream">\n' + "\n".join(lines) + "\n</script>"


US_PAGE = page({"NVDA": "NASDAQ"})
KR_PAGE = page({"005930": "KRX 코스피"})


class SelectCloseTests(unittest.TestCase):
    def pick(self, response, symbol, now):
        return collect.select_close(response["chart"]["result"][0], symbol, utc(now))

    def test_error_messages_hide_api_keys(self):
        import os
        os.environ["DATA_GO_KR_KEY"] = "abc+def/123=="
        try:
            text = collect.redact("URLError: https://x/?serviceKey=abc%2Bdef%2F123%3D%3D&a=1 raw abc+def/123==")
        finally:
            del os.environ["DATA_GO_KR_KEY"]
        self.assertNotIn("abc", text)
        self.assertIn("serviceKey=***", text)

    def test_us_before_close_uses_previous_session(self):
        r = chart("NVDA", NY, [("2026-12-09", 132.8), ("2026-12-10", 129.0)], "2026-12-10", "16:00")
        self.assertEqual(self.pick(r, "NVDA", "2026-12-10T20:00:00")["day"], "2026-12-09")

    def test_us_after_close_and_settle_window(self):
        r = chart("NVDA", NY, [("2026-12-09", 132.8), ("2026-12-10", 129.0)], "2026-12-10", "16:00")
        self.assertEqual(self.pick(r, "NVDA", "2026-12-10T21:10:00")["day"], "2026-12-09")  # 16:10 ET, 반영 여유 전
        row = self.pick(r, "NVDA", "2026-12-10T21:30:00")
        self.assertEqual((row["day"], row["price"], row["exchange"]), ("2026-12-10", 129.0, "NASDAQ"))
        self.assertEqual(row["adjustedClose"], round(129.0 * 0.99, 2))

    def test_daylight_saving_close_time(self):
        r = chart("NVDA", NY, [("2026-06-30", 150.0), ("2026-07-01", 151.0)], "2026-07-01", "16:00")
        self.assertEqual(self.pick(r, "NVDA", "2026-07-01T20:25:00")["day"], "2026-07-01")  # EDT 16:25
        r = chart("NVDA", NY, [("2026-12-01", 150.0), ("2026-12-02", 151.0)], "2026-12-02", "16:00")
        self.assertEqual(self.pick(r, "NVDA", "2026-12-02T20:25:00")["day"], "2026-12-01")  # EST 15:25

    def test_us_holiday_keeps_last_session(self):
        # 2026-11-26 추수감사절 휴장: 다음 정규장(11-27 조기 폐장)이 currentTradingPeriod에 들어 있다.
        r = chart("NVDA", NY, [("2026-11-24", 140.0), ("2026-11-25", 141.0)], "2026-11-27", "13:00",
                  regular_time=epoch("2026-11-25", "16:00", NY))
        self.assertEqual(self.pick(r, "NVDA", "2026-11-26T23:00:00")["day"], "2026-11-25")

    def test_us_early_close(self):
        r = chart("NVDA", NY, [("2026-11-25", 141.0), ("2026-11-27", 142.5)], "2026-11-27", "13:00")
        self.assertEqual(self.pick(r, "NVDA", "2026-11-27T18:10:00")["day"], "2026-11-25")  # 13:10 ET
        self.assertEqual(self.pick(r, "NVDA", "2026-11-27T18:30:00")["day"], "2026-11-27")  # 13:30 ET

    def test_kr_close_and_holiday(self):
        r = chart("005930.KS", SEOUL, [("2026-12-23", 180000), ("2026-12-24", 181000)], "2026-12-24", "15:30",
                  exchange="KSC", currency="KRW")
        self.assertEqual(self.pick(r, "005930.KS", "2026-12-24T06:40:00")["day"], "2026-12-23")  # 15:40 KST
        row = self.pick(r, "005930.KS", "2026-12-24T07:00:00")
        self.assertEqual((row["day"], row["exchange"]), ("2026-12-24", "KRX 유가증권시장"))
        # 12-25 성탄절 휴장: 다음 정규장은 12-28.
        r = chart("005930.KS", SEOUL, [("2026-12-23", 180000), ("2026-12-24", 181000)], "2026-12-28", "15:30",
                  exchange="KSC", currency="KRW", regular_time=epoch("2026-12-24", "15:30", SEOUL))
        self.assertEqual(self.pick(r, "005930.KS", "2026-12-25T08:00:00")["day"], "2026-12-24")

    def test_currency_mismatch_rejected(self):
        r = chart("005930.KS", SEOUL, [("2026-12-23", 180000)], "2026-12-23", "15:30", exchange="KSC", currency="USD")
        with self.assertRaises(collect.SourceError):
            self.pick(r, "005930.KS", "2026-12-24T07:00:00")

    def test_symbol_mapping(self):
        self.assertEqual(collect.yahoo_symbols("066970", "- 거래소: KRX 코스닥"), ("066970.KQ",))
        self.assertEqual(collect.yahoo_symbols("373220", "- 거래소: KRX 유가증권시장"), ("373220.KS",))
        self.assertEqual(collect.yahoo_symbols("7936.T", "- 거래소: 도쿄증권거래소"), ("7936.T",))
        self.assertEqual(collect.yahoo_symbols("BRK.B", "- 거래소: NYSE"), ("BRK.B", "BRK-B"))


class CollectTests(unittest.TestCase):
    def run_collect(self, page_text, previous, responses, now):
        return collect.collect(page_text, previous, FakeHttp(responses), utc(now))

    def us(self, bars, session_day="2026-12-10"):
        return {"NVDA": chart("NVDA", NY, bars, session_day, "16:00")}

    def test_new_session_then_no_new_then_correction(self):
        first = self.run_collect(US_PAGE, None, self.us([("2026-12-09", 132.8), ("2026-12-10", 129.0)]), "2026-12-10T23:10:00")
        row = first["quotes"]["NVDA"]
        self.assertEqual((row["status"], row["day"], row["price"]), ("updated", "2026-12-10", 129.0))
        self.assertEqual(first["markets"]["NASDAQ"]["lastSession"], "2026-12-10")
        second = self.run_collect(US_PAGE, first, self.us([("2026-12-09", 132.8), ("2026-12-10", 129.0)]), "2026-12-11T07:40:00")
        self.assertEqual(second["quotes"]["NVDA"]["status"], "no-new")
        self.assertEqual(second["quotes"]["NVDA"]["collectedAt"], row["collectedAt"])
        third = self.run_collect(US_PAGE, second, self.us([("2026-12-09", 132.8), ("2026-12-10", 129.2)]), "2026-12-11T23:00:00")
        fixed = third["quotes"]["NVDA"]
        self.assertEqual((fixed["status"], fixed["price"]), ("corrected", 129.2))
        self.assertEqual(fixed["revisions"][0], {"day": "2026-12-10", "from": 129.0, "to": 129.2, "at": "2026-12-11T23:00:00Z"})

    def test_older_response_does_not_overwrite(self):
        stored = self.run_collect(US_PAGE, None, self.us([("2026-12-10", 129.0)]), "2026-12-10T23:10:00")
        older = self.run_collect(US_PAGE, stored, self.us([("2026-12-08", 130.0), ("2026-12-09", 132.8)], "2026-12-09"),
                                 "2026-12-11T23:00:00")
        row = older["quotes"]["NVDA"]
        self.assertEqual((row["status"], row["day"], row["price"]), ("stale", "2026-12-10", 129.0))
        self.assertEqual(collect.validate(older, stored), [])

    def test_failure_keeps_last_verified_close(self):
        stored = self.run_collect(US_PAGE, None, self.us([("2026-12-10", 129.0)]), "2026-12-10T23:10:00")
        failed = self.run_collect(US_PAGE, stored, {"NVDA": collect.SourceError("HTTP 503")}, "2026-12-11T23:00:00")
        row = failed["quotes"]["NVDA"]
        self.assertEqual((row["status"], row["day"], row["price"]), ("delayed", "2026-12-10", 129.0))
        self.assertEqual(row["lastSuccessAt"], "2026-12-10T23:10:00Z")
        self.assertIn("HTTP 503", row["error"])
        self.assertEqual(failed["run"]["failed"], 1)
        self.assertEqual(collect.validate(failed, stored), [])

    def test_failure_without_history(self):
        failed = self.run_collect(US_PAGE, None, {}, "2026-12-11T23:00:00")
        self.assertEqual(failed["quotes"]["NVDA"]["status"], "delayed")
        self.assertNotIn("price", failed["quotes"]["NVDA"])

    def test_kr_holiday_keeps_last_session(self):
        responses = {"005930.KS": chart("005930.KS", SEOUL, [("2026-12-24", 181000)], "2026-12-28", "15:30",
                                        exchange="KSC", currency="KRW", regular_time=epoch("2026-12-24", "15:30", SEOUL))}
        stored = self.run_collect(KR_PAGE, None, responses, "2026-12-24T23:00:00")
        holiday = self.run_collect(KR_PAGE, stored, responses, "2026-12-25T07:40:00")
        self.assertEqual((holiday["quotes"]["005930"]["status"], holiday["quotes"]["005930"]["day"]), ("no-new", "2026-12-24"))

    def test_kr_official_source_when_key_configured(self):
        official = {"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."}, "body": {"items": {"item": [
            {"basDt": "20261209", "srtnCd": "005930", "mrktCtg": "KOSPI", "clpr": "182400"},
            {"basDt": "20261210", "srtnCd": "005930", "mrktCtg": "KOSPI", "clpr": "186900"}]}}}}
        data = collect.collect(KR_PAGE, None, FakeHttp({"datagokr": official}), utc("2026-12-11T04:30:00"), "kr-key")
        row = data["quotes"]["005930"]
        self.assertEqual((row["day"], row["price"], row["exchange"]), ("2026-12-10", 186900.0, "KRX 유가증권시장"))
        self.assertTrue(row["license"]["confirmed"])
        self.assertIn("공공누리", row["license"]["label"])
        error = {"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}}
        failed = collect.collect(KR_PAGE, data, FakeHttp({"datagokr": error}), utc("2026-12-12T04:30:00"), "kr-key")
        self.assertEqual((failed["quotes"]["005930"]["status"], failed["quotes"]["005930"]["day"]), ("delayed", "2026-12-10"))

    def test_yahoo_license_marked_unconfirmed(self):
        data = self.run_collect(US_PAGE, None, self.us([("2026-12-10", 129.0)]), "2026-12-10T23:10:00")
        self.assertFalse(data["quotes"]["NVDA"]["license"]["confirmed"])

    def test_unsupported_exchange(self):
        data = self.run_collect(page({"2330": "기타"}), None, {}, "2026-12-11T23:00:00")
        self.assertEqual(data["quotes"]["2330"]["status"], "unsupported")
        self.assertEqual(collect.validate(data), [])

    def test_validate_detects_regression_and_future_day(self):
        stored = self.run_collect(US_PAGE, None, self.us([("2026-12-10", 129.0)]), "2026-12-10T23:10:00")
        broken = json.loads(json.dumps(stored))
        broken["quotes"]["NVDA"]["day"] = "2026-12-09"
        self.assertTrue(any("덮어씀" in p for p in collect.validate(broken, stored)))
        broken["quotes"]["NVDA"]["day"] = "2026-12-12"
        self.assertTrue(any("미래" in p for p in collect.validate(broken)))

    def test_main_dry_run_validate_and_repeat(self):
        with tempfile.TemporaryDirectory() as folder:
            index = Path(folder) / "index.html"
            index.write_text(US_PAGE, encoding="utf-8")
            data = Path(folder) / "data.json"
            http = FakeHttp(self.us([("2026-12-10", 129.0)]))
            out = Path(folder) / "dry.json"
            self.assertEqual(collect.main(["--index", str(index), "--data", str(data), "--dry-run", "--output", str(out),
                                           "--now", "2026-12-10T23:10:00Z"], http), 0)
            self.assertFalse(data.exists())
            self.assertEqual(collect.main(["--validate", "--data", str(out)]), 0)
            for _ in range(2):  # 같은 시각 중복 실행에도 결과가 같다.
                self.assertEqual(collect.main(["--index", str(index), "--data", str(data), "--now", "2026-12-10T23:10:00Z"], http), 0)
            saved = json.loads(data.read_text(encoding="utf-8"))
            self.assertEqual(saved["quotes"]["NVDA"]["status"], "no-new")
            self.assertEqual(collect.main(["--validate", "--data", str(data), "--against", str(out)]), 0)


if __name__ == "__main__":
    unittest.main()
