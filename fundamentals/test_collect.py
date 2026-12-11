"""fundamentals/collect.py 오프라인 테스트(SEC·OpenDART 응답 형식 모의)."""

import base64
import io
import json
import sys
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect  # noqa: E402

NOW = datetime(2026, 12, 11, 23, 0, tzinfo=timezone.utc)


def page(reports):
    lines = []
    for symbol, market in reports.items():
        body = f"- 거래소: {market}\n"
        lines.append("\t".join([base64.b64encode(symbol.encode()).decode(), "2026-12-10T00:00:00", base64.b64encode(body.encode()).decode()]))
    return '<script id="payload" type="application/octet-stream">\n' + "\n".join(lines) + "\n</script>"


def fact(start, end, val, filed, form="10-Q", accn="0000000001-26-000001", fp="Q3"):
    row = {"end": end, "val": val, "filed": filed, "form": form, "accn": accn, "fy": 2027, "fp": fp}
    if start:
        row["start"] = start
    return row


def companyfacts(extra_shares=False):
    eps = [
        fact("2025-01-27", "2026-01-25", 4.9, "2026-02-25", "10-K", fp="FY"),
        fact("2025-01-27", "2025-04-27", 0.8, "2025-05-28", fp="Q1"),
        fact("2025-04-28", "2025-07-27", 1.0, "2025-08-27", fp="Q2"),
        fact("2025-07-28", "2025-10-26", 1.3, "2025-11-19", fp="Q3"),
        fact("2026-01-26", "2026-04-26", 2.39, "2026-05-28", fp="Q1"),
        fact("2026-04-27", "2026-07-26", 2.46, "2026-08-26", fp="Q2"),
        fact("2026-07-27", "2026-10-25", 2.70, "2026-12-09", fp="Q3"),
        fact("2026-07-27", "2026-10-25", 2.70, "2026-12-09", fp="Q3"),  # 중복 공시
    ]
    shares = [fact(None, "2026-12-07", 24_000_000_000, "2026-12-09")]
    if extra_shares:
        shares.append(fact(None, "2026-12-07", 1_000_000, "2026-12-09"))
    return {"facts": {
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": shares}}},
        "us-gaap": {
            "EarningsPerShareDiluted": {"units": {"USD/shares": eps}},
            "StockholdersEquity": {"units": {"USD": [fact(None, "2026-10-25", 266_666_000_000, "2026-12-09")]}},
            "PaymentsOfDividends": {"units": {"USD": [
                fact("2025-01-27", "2026-01-25", 974_000_000, "2026-02-25", "10-K", fp="FY"),
                fact("2026-01-26", "2026-10-25", 12_316_000_000, "2026-12-09")]}},
            "CommonStockDividendsPerShareDeclared": {"units": {"USD/shares": [
                fact("2025-01-27", "2026-01-25", 0.04, "2026-02-25", "10-K", fp="FY")]}},
            "NetIncomeLoss": {"units": {"USD": [fact("2025-01-27", "2026-01-25", 120_000_000_000, "2026-02-25", "10-K", fp="FY")]}},
            "PaymentsForRepurchaseOfCommonStock": {"units": {"USD": [
                fact("2025-01-27", "2026-01-25", 40_086_000_000, "2026-02-25", "10-K", fp="FY"),
                fact("2026-01-26", "2026-07-26", 39_044_000_000, "2026-08-26", fp="Q2"),
                fact("2026-01-26", "2026-10-25", 61_166_000_000, "2026-12-09")]}},
            "StockRepurchasedAndRetiredDuringPeriodShares": {"units": {"shares": [
                fact("2026-01-26", "2026-10-25", 303_000_000, "2026-12-09")]}},
            "TreasuryStockSharesAcquired": {"units": {"shares": [fact("2015-01-26", "2015-04-26", 2_400_000, "2015-05-20", fp="Q1")]}},
            "StockRepurchaseProgramRemainingAuthorizedRepurchaseAmount1": {"units": {"USD": [
                fact(None, "2026-10-25", 227_300_000_000, "2026-12-09")]}},
        }}}


def corp_zip():
    xml = "<result><list><corp_code>00126380</corp_code><stock_code>005930</stock_code></list></result>"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CORPCODE.xml", xml)
    return buffer.getvalue()


EPS_ID = "ifrs-full_BasicEarningsLossPerShare"
EQ_ID = "ifrs-full_EquityAttributableToOwnersOfParent"


class FakeHttp(collect.Http):
    def __init__(self, fail_sec=False, fail_dart=False):
        super().__init__()
        self.fail_sec, self.fail_dart = fail_sec, fail_dart

    def get(self, url, sec=False):
        if "corpCode.xml" in url:
            return corp_zip()
        return json.dumps(self.get_json(url, sec)).encode()

    def get_json(self, url, sec=False):
        if "sec.gov" in url:
            if self.fail_sec:
                raise collect.SourceError("HTTP 503")
            if "company_tickers" in url:
                return {"0": {"ticker": "NVDA", "cik_str": 1045810}, "1": {"ticker": "MULTI", "cik_str": 2}}
            return companyfacts(extra_shares="0000000002" in url)
        if self.fail_dart:
            raise collect.SourceError("HTTP 500")
        name = urlparse(url).path.rsplit("/", 1)[-1].replace(".json", "")
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        ok = lambda rows: {"status": "000", "list": rows}  # noqa: E731
        if name == "fnlttSinglAcntAll":
            if q["bsns_year"] == "2026" and q["reprt_code"] == "11014":
                return ok([{"rcept_no": "20261114000123", "account_id": EPS_ID, "account_nm": "기본주당이익", "sj_div": "IS",
                            "thstrm_amount": "2,000", "thstrm_add_amount": "6,000", "frmtrm_amount": "1,500", "frmtrm_add_amount": "4,000"},
                           {"rcept_no": "20261114000123", "account_id": EQ_ID, "account_nm": "지배기업 소유주지분", "sj_div": "BS",
                            "thstrm_amount": "400,000,000,000,000"}])
            if q["bsns_year"] == "2025" and q["reprt_code"] == "11011":
                return ok([{"rcept_no": "20260310000001", "account_id": EPS_ID, "account_nm": "기본주당이익", "sj_div": "IS", "thstrm_amount": "5,000"}])
            return {"status": "013", "message": "조회된 데이타가 없습니다."}
        if name == "stockTotqySttus":
            return ok([{"se": "합계", "istc_totqy": "6,792,669,250", "tesstk_co": "92,669,250", "distb_stock_co": "6,700,000,000"}])
        if name == "alotMatter":
            if q["bsns_year"] != "2025":
                return {"status": "013"}
            return ok([{"se": "주당 현금배당금(원)", "stock_knd": "보통주", "thstrm": "1,446", "rcept_no": "20260310000001"},
                       {"se": "(연결)현금배당성향(%)", "thstrm": "29.2", "rcept_no": "20260310000001"},
                       {"se": "현금배당금총액(백만원)", "thstrm": "9,810,000", "rcept_no": "20260310000001"}])
        if name == "tesstkAcqsDspsSttus":
            if q["bsns_year"] != "2025":
                return {"status": "013"}
            return ok([{"acqs_mth1": "총계", "acqs_mth2": "", "stock_knd": "보통주", "bsis_qy": "0", "change_qy_acqs": "50,000,000",
                        "change_qy_dsps": "0", "change_qy_incnr": "30,000,000", "trmend_qy": "20,000,000", "rcept_no": "20260310000001"}])
        if name == "tsstkAqDecsn":
            return ok([{"aq_dd": "2026-11-15", "aqpln_stk_ostk": "10,000,000", "aqpln_prc_ostk": "1,800,000,000,000",
                        "aqexpd_bgd": "2026-11-18", "aqexpd_edd": "2027-02-17", "aq_pp": "주주가치 제고(소각)", "rcept_no": "20261115000777"}])
        if name == "list":
            return ok([{"rcept_dt": "20261115", "report_nm": "주요사항보고서(자기주식취득결정)", "rcept_no": "20261115000777"},
                       {"rcept_dt": "20261020", "report_nm": "분기보고서 (2026.09)", "rcept_no": "20261020000001"}])
        return {"status": "013"}


class FundamentalTests(unittest.TestCase):
    def test_us_ttm_eps_with_derived_q4_and_bps(self):
        data = collect.collect(page({"NVDA": "NASDAQ"}), None, FakeHttp(), NOW, None)
        row = data["companies"]["NVDA"]
        ttm = row["ttmEps"]
        self.assertEqual([q["end"] for q in ttm["quarters"]], ["2026-01-25", "2026-04-26", "2026-07-26", "2026-10-25"])
        self.assertTrue(ttm["quarters"][0]["derived"])
        self.assertAlmostEqual(ttm["quarters"][0]["value"], 1.8)  # 4.9 − (0.8+1.0+1.3)
        self.assertAlmostEqual(ttm["value"], 9.35)
        self.assertIn("계산값", ttm["note"])
        self.assertAlmostEqual(row["bps"]["value"], 11.1111)
        self.assertEqual(collect.validate(data), [])

    def test_us_returns_separate_plan_execution_retirement(self):
        r = collect.collect(page({"NVDA": "NASDAQ"}), None, FakeHttp(), NOW, None)["companies"]["NVDA"]["returns"]
        self.assertEqual([x["period"] for x in r["buybackExecuted"]], ["2026.01.25 종료 회계연도", "2026.10.25까지 누적 9개월"])
        self.assertEqual(r["buybackExecuted"][-1]["amount"], 61_166_000_000)
        self.assertEqual(r["buybackRetired"][0]["shares"], 303_000_000)
        self.assertEqual(r["treasuryAcquired"], [])  # 2015년에 멈춘 태그는 제외
        self.assertEqual(r["plan"]["remaining"], 227_300_000_000)
        first = r["dividends"][0]
        self.assertEqual((first["dps"], first["payoutRatio"]), (0.04, 0.8))

    def test_stale_first_tag_falls_back_to_next(self):
        facts = companyfacts()
        gaap = facts["facts"]["us-gaap"]
        # 선언 기준 주당배당 태그가 2018년에 멈추고 지급 기준 태그로 바뀐 경우
        gaap["CommonStockDividendsPerShareDeclared"]["units"]["USD/shares"] = [
            fact("2017-01-27", "2018-01-25", 0.5, "2018-02-25", "10-K", fp="FY")]
        gaap["CommonStockDividendsPerShareCashPaid"] = {"units": {"USD/shares": [
            fact("2025-01-27", "2026-01-25", 0.04, "2026-02-25", "10-K", fp="FY")]}}
        # 순이익도 다른 태그로만 공시한 경우
        gaap["ProfitLoss"] = gaap.pop("NetIncomeLoss")
        first = collect.sec_returns(facts, 1045810)["dividends"][0]
        self.assertEqual((first["dps"], first["payoutRatio"]), (0.04, 0.8))

    def test_multiple_share_classes_hold_bps(self):
        data = collect.collect(page({"MULTI": "NYSE"}), None, FakeHttp(), NOW, None)
        self.assertIsNone(data["companies"]["MULTI"]["bps"]["value"])
        self.assertIn("클래스", data["companies"]["MULTI"]["bps"]["missing"])

    def test_kr_without_key_is_unconnected(self):
        data = collect.collect(page({"005930": "KRX 코스피", "7936.T": "도쿄증권거래소"}), None, FakeHttp(), NOW, None)
        self.assertEqual(data["companies"]["005930"]["status"], "unconnected")
        self.assertIn("DART_API_KEY", data["companies"]["005930"]["label"])
        self.assertEqual(data["companies"]["7936.T"]["status"], "unconnected")
        self.assertEqual(data["sources"]["dart"]["status"], "unconfigured")

    def test_kr_dart_ttm_bps_and_returns(self):
        data = collect.collect(page({"005930": "KRX 코스피"}), None, FakeHttp(), NOW, "test-key")
        row = data["companies"]["005930"]
        self.assertEqual(row["ttmEps"]["value"], 7000)  # 5,000 + 6,000 − 4,000
        self.assertEqual(row["ttmEps"]["asOf"], "2026-11-14")
        self.assertAlmostEqual(row["bps"]["value"], 59701.49, places=2)
        returns = row["returns"]
        fields = {d["field"]: d["value"] for d in returns["dividends"]}
        self.assertEqual(fields, {"dps": 1446, "payoutRatio": 29.2, "paid": 9_810_000})
        self.assertEqual((returns["treasury"][0]["acquired"], returns["treasury"][0]["retired"]), (50_000_000, 30_000_000))
        self.assertEqual(returns["plans"][0]["amount"], 1_800_000_000_000)
        self.assertEqual([d["title"] for d in returns["disclosures"]], ["주요사항보고서(자기주식취득결정)"])
        self.assertEqual(collect.validate(data), [])

    def test_failure_keeps_last_success(self):
        first = collect.collect(page({"NVDA": "NASDAQ"}), None, FakeHttp(), NOW, None)
        failed = collect.collect(page({"NVDA": "NASDAQ"}), first, FakeHttp(fail_sec=True), NOW, None)
        row = failed["companies"]["NVDA"]
        self.assertEqual((row["status"], row["ttmEps"]["value"]), ("delayed", first["companies"]["NVDA"]["ttmEps"]["value"]))
        self.assertEqual(row["lastSuccessAt"], first["companies"]["NVDA"]["lastSuccessAt"])
        self.assertEqual(failed["sources"]["sec"]["status"], "delayed")

    def test_validate_rejects_foreign_links(self):
        data = collect.collect(page({"NVDA": "NASDAQ"}), None, FakeHttp(), NOW, None)
        data["companies"]["NVDA"]["bps"]["url"] = "https://example.com/x"
        self.assertTrue(collect.validate(data))


if __name__ == "__main__":
    unittest.main()
