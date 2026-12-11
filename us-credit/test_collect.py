"""us-credit/collect.py 오프라인 테스트."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect  # noqa: E402

NOW = datetime(2026, 12, 11, 0, 10, tzinfo=timezone.utc)
HEAD = 'Date,"1 Mo","2 Yr","10 Yr","30 Yr"\n'


def treasury_csv(rows):
    return HEAD + "".join(f"{d},4.3,{two},{ten},5.3\n" for d, two, ten in rows)


EBP_CSV = ("date,gz_spread,ebp,est_prob\n2026-08-01,0.8793778,-0.2245320,0.12\n"
           "2026-09-01,0.9268840,-0.3833567,0.09\n2026-10-01,1.0045612,-0.2653311,0.11\n")


def eia_html(rows):
    body = "".join(f"<tr>\n <td class='B6'>&nbsp;&nbsp;{label}</td>\n" + "".join(f" <td class='B3'>{v}</td>\n" for v in values) + " </tr>\n"
                   for label, values in rows)
    return f"<table>{body}<tr><td height='3'></td></tr></table>"


OIL = {"RWTCD": eia_html([("2026 Nov-30 to Dec- 4", ["82.77", "86.72", "87.39", "84.71", "85.15"]),
                          ("2026 Dec- 7 to Dec-11", ["83.58", "84.21", "", "", ""])]),
       "RBRTED": eia_html([("2026 Dec- 7 to Dec-11", ["95.19", "101.36", "", "", ""])])}
YEAR_END = eia_html([("2026 Dec-28 to Jan- 1", ["95.19", "101.36", "", "", "99.00"])])


REAL_CSV = 'Date,"5 YR","7 YR","10 YR","20 YR","30 YR"\n12/10/2026,2.64,2.71,2.80,3.04,3.18\n12/09/2026,2.64,2.71,2.81,3.04,3.18\n'
BLS_JSON = json.dumps({"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": [
    {"seriesID": "CES0000000001", "data": [{"year": "2026", "period": p, "value": v} for p, v in
                                           (("M11", "159209"), ("M10", "159215"), ("M09", "159071"), ("M08", "158990"), ("M13", "1"))]},
    {"seriesID": "LNS14000000", "data": [{"year": "2026", "period": p, "value": v} for p, v in
                                         (("M11", "4.0"), ("M10", "4.1"), ("M09", "4.2"), ("M08", "4.2"))]}]}})
STATES = [f"S{i:02d}" for i in range(52)]
CLAIMS_CSV = ('"st","rptdate","c1","c2","c3"\n'
              + "".join(f'"{s}","2026-11-28",47,2026-11-21,4000\n' for s in STATES)
              + "".join(f'"{s}","2026-12-05",48,2026-11-28,5000\n' for s in STATES)
              + "".join(f'"{s}","2026-12-12",49,2026-12-05,9\n' for s in STATES[:10])  # 일부 주만 보고 · 제외
              + "".join(f'"{s}","2026-{m:02d}-{d:02d}",1,x,3000\n' for s in STATES for m in (9, 10) for d in (5, 12, 19, 26))
              + "".join(f'"{s}","2026-11-{d:02d}",1,x,3000\n' for s in STATES for d in (7, 14, 21)))
FSI_CSV = ("Date,OFR FSI,Credit,Equity valuation,Safe assets,Funding,Volatility\n"
           "2026-12-04,-1.864,-0.791,-0.386,-0.301,-0.183,-0.203\n2026-12-08,-1.558,-0.786,-0.36,-0.303,-0.148,0.038\n")
DOLLAR_CSV = ('"Series Description","Broad Dollar Index -- Nominal, Daily","Major"\n"Unique Identifier: ","H10/H10/JRXWTFB_N.B","x"\n'
              '"Time Period","JRXWTFB_N.B","JRXWTFN_N.B"\n2026-12-03,124.6154,117.7\n2026-12-04,124.5892,117.4\n2026-12-05,ND,ND\n')


class FakeHttp(collect.Http):
    def __init__(self, years=None, ebp=EBP_CSV, fail=(), oil=None, bls=BLS_JSON, claims=CLAIMS_CSV):
        self.years = years or {2026: treasury_csv([("12/10/2026", 4.78, 4.93), ("12/09/2026", 4.78, 4.92), ("12/08/2026", 4.83, 5.01)])}
        self.ebp, self.fail, self.calls = ebp, set(fail), []
        self.oil = oil or OIL
        self.bls, self.claims = bls, claims

    def post_json(self, url, body):
        self.calls.append(url)
        if "bls" in self.fail:
            raise collect.SourceError("HTTP Error 429")
        return self.bls

    def get_text(self, url):
        self.calls.append(url)
        if "real_yield" in url:
            return REAL_CSV
        if "ar539" in url:
            return self.claims
        if "financialresearch" in url:
            return FSI_CSV
        if "datadownload" in url:
            return DOLLAR_CSV
        if "eia.gov" in url:
            if "oil" in self.fail:
                raise collect.SourceError("timed out")
            return self.oil[url.rsplit("/", 1)[1].split(".")[0]]
        if "treasury" in url:
            if "treasury" in self.fail:
                raise collect.SourceError("HTTP Error 503")
            year = int(url.split("daily-treasury-rates.csv/")[1][:4])
            return self.years.get(year, HEAD)
        if "ebp" in self.fail:
            raise collect.SourceError("HTTP Error 500")
        return self.ebp


def macro_file(tmp):
    path = Path(tmp) / "macro.json"
    path.write_text(json.dumps({"current": {"fomc": "fomc:2026-12-09"}, "releases": [
        {"id": "fomc:2026-12-09", "kind": "fomc", "releasedAt": "2026-12-09T14:00:00-05:00", "url": "https://www.federalreserve.gov/x",
         "values": {"action": "raise", "changeBp": 25, "range": [4.0, 4.25]}}]}), encoding="utf-8")
    return path


class CreditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.macro = macro_file(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_collect(self, previous=None, http=None, now=NOW):
        return collect.collect(previous, http or FakeHttp(), now, self.macro)

    def test_treasury_ebp_and_policy(self):
        data = self.run_collect()
        s = data["series"]
        self.assertEqual(s["ust2y"]["points"][-1], ["2026-12-10", 4.78])
        self.assertEqual(s["ust10y"]["points"], [["2026-12-08", 5.01], ["2026-12-09", 4.92], ["2026-12-10", 4.93]])
        self.assertEqual(s["gz"]["points"][-1], ["2026-10-01", 1.0046])
        self.assertEqual(s["ebp"]["points"][-1], ["2026-10-01", -0.2653])
        self.assertEqual(data["policy"]["range"], [4.0, 4.25])
        self.assertEqual(data["policy"]["changeBp"], 25)
        self.assertEqual(data["mortgage"]["status"], "manual")
        self.assertEqual(collect.validate(data, now=NOW), [])

    def test_january_also_reads_previous_year(self):
        http = FakeHttp(years={2027: treasury_csv([("01/02/2027", 4.7, 4.9)]),
                               2026: treasury_csv([("12/31/2026", 4.75, 4.95), ("12/30/2026", 4.76, 4.96)])})
        data = self.run_collect(http=http, now=datetime(2027, 1, 3, tzinfo=timezone.utc))
        self.assertEqual([p[0] for p in data["series"]["ust2y"]["points"]], ["2026-12-30", "2026-12-31", "2027-01-02"])
        self.assertEqual(len([c for c in http.calls if "daily_treasury_yield_curve" in c]), 2)

    def test_failure_keeps_last_success(self):
        first = self.run_collect()
        failed = self.run_collect(first, FakeHttp(fail={"treasury"}))
        row = failed["series"]["ust10y"]
        self.assertEqual(row["status"], "delayed")
        self.assertEqual(row["points"], first["series"]["ust10y"]["points"])
        self.assertEqual(row["lastSuccessAt"], first["series"]["ust10y"]["lastSuccessAt"])
        self.assertIn("503", row["error"])
        self.assertEqual(failed["series"]["gz"]["status"], "no-new")

    def test_failure_without_history(self):
        data = self.run_collect(http=FakeHttp(fail={"ebp"}))
        self.assertEqual(data["series"]["gz"]["status"], "delayed")
        self.assertEqual(data["series"]["gz"]["points"], [])
        # 자료가 없는 실패 상태도 저장 가능(화면은 내장 자료로 표시) · 다른 항목 커밋을 막지 않음
        self.assertEqual(collect.validate(data, now=NOW), [])

    def test_older_response_does_not_overwrite(self):
        first = self.run_collect()
        older = FakeHttp(years={2026: treasury_csv([("12/09/2026", 4.78, 4.92), ("12/08/2026", 4.83, 5.01)])})
        data = self.run_collect(first, older)
        self.assertEqual(data["series"]["ust2y"]["status"], "stale")
        self.assertEqual(data["series"]["ust2y"]["points"][-1][0], "2026-12-10")

    def test_revision_is_recorded(self):
        first = self.run_collect()
        revised = FakeHttp(ebp=EBP_CSV.replace("1.0045612", "1.0101"))
        data = self.run_collect(first, revised)
        self.assertEqual(data["series"]["gz"]["status"], "revised")
        self.assertEqual(data["series"]["gz"]["points"][-1][1], 1.0101)

    def test_bad_format_is_source_error(self):
        data = self.run_collect(http=FakeHttp(ebp="date,foo\n2026-10-01,1\n"))
        self.assertEqual(data["series"]["ebp"]["status"], "delayed")
        self.assertIn("형식", data["series"]["ebp"]["error"])

    def test_validate_rejects_regression_future_and_range(self):
        first = self.run_collect()
        data = json.loads(json.dumps(first))
        data["series"]["ust2y"]["points"] = data["series"]["ust2y"]["points"][:-1]
        data["series"]["ust10y"]["points"].append(["2027-01-01", 4.9])
        data["series"]["gz"]["points"][-1][1] = 99
        problems = " ".join(collect.validate(data, first, NOW))
        self.assertIn("역행", problems)
        self.assertIn("미래", problems)
        self.assertIn("범위", problems)

    def test_missing_macro_keeps_previous_policy(self):
        first = self.run_collect()
        data = collect.collect(first, FakeHttp(), NOW, Path(self.tmp.name) / "none.json")
        self.assertEqual(data["policy"]["range"], [4.0, 4.25])

    def test_oil_skips_blank_days_and_validates(self):
        data = self.run_collect()
        wti = data["series"]["wti"]
        self.assertEqual(wti["points"][-3:], [["2026-12-04", 85.15], ["2026-12-07", 83.58], ["2026-12-08", 84.21]])
        self.assertEqual(len(wti["points"]), 7)
        self.assertTrue(wti["sourceUrl"].startswith("https://www.eia.gov/"))
        self.assertEqual(collect.validate(data, now=NOW), [])
        # 연말 주: 시작 연도 기준으로 날짜를 더해 1월 1일까지 이어진다
        later = datetime(2027, 1, 5, tzinfo=timezone.utc)
        brent = collect.collect(None, FakeHttp(oil={"RWTCD": OIL["RWTCD"], "RBRTED": YEAR_END}), later, self.macro)["series"]["brent"]["points"]
        self.assertEqual(brent, [["2026-12-28", 95.19], ["2026-12-29", 101.36], ["2027-01-01", 99.0]])

    def test_oil_failure_keeps_other_series(self):
        first = self.run_collect()
        data = self.run_collect(first, FakeHttp(fail={"oil"}))
        self.assertEqual(data["series"]["wti"]["status"], "delayed")
        self.assertEqual(data["series"]["wti"]["points"], first["series"]["wti"]["points"])
        self.assertEqual(data["series"]["ust2y"]["status"], "no-new")
        bad = self.run_collect(http=FakeHttp(oil={"RWTCD": "<html>maintenance</html>", "RBRTED": OIL["RBRTED"]}))
        self.assertIn("형식", bad["series"]["brent"]["error"])

    def test_jobs_claims_real_fsi_dollar(self):
        data = self.run_collect()
        s = data["series"]
        self.assertEqual(s["payrolls"]["points"][-1], ["2026-11-01", 159209.0])
        self.assertEqual(len(s["payrolls"]["points"]), 4)  # M13(연평균) 제외
        self.assertEqual(s["unrate"]["points"][-2:], [["2026-10-01", 4.1], ["2026-11-01", 4.0]])
        self.assertEqual(s["claims"]["points"][-1], ["2026-12-05", 260000])  # 10개 주만 보고한 주는 제외
        self.assertEqual(s["real10y"]["points"], [["2026-12-09", 2.81], ["2026-12-10", 2.8]])
        self.assertEqual(s["fsi"]["points"][-1], ["2026-12-08", -1.558])
        self.assertEqual(data["fsiParts"]["Credit"], -0.786)
        self.assertEqual(s["dollar"]["points"], [["2026-12-03", 124.6154], ["2026-12-04", 124.5892]])
        self.assertEqual(collect.validate(data, now=NOW), [])

    def test_bls_failure_is_isolated(self):
        first = self.run_collect()
        data = self.run_collect(first, FakeHttp(fail={"bls"}))
        self.assertEqual(data["series"]["payrolls"]["status"], "delayed")
        self.assertEqual(data["series"]["payrolls"]["points"], first["series"]["payrolls"]["points"])
        self.assertIn("429", data["series"]["unrate"]["error"])
        self.assertEqual(data["series"]["claims"]["status"], "no-new")
        self.assertEqual(data["fsiParts"]["date"], "2026-12-08")
        bad = self.run_collect(http=FakeHttp(claims='"a","b"\n1,2\n'))
        self.assertIn("형식", bad["series"]["claims"]["error"])

    def test_main_dry_run_and_validate(self):
        out = Path(self.tmp.name) / "out.json"
        data = self.run_collect()
        out.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(collect.main(["--validate", "--data", str(out)]), 0)


if __name__ == "__main__":
    unittest.main()
