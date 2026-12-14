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
REFINED_HTML = eia_html([("2026 Dec- 7 to Dec-11", ["2.41", "2.45", "", "", ""])])
YEAR_END = eia_html([("2026 Dec-28 to Jan- 1", ["95.19", "101.36", "", "", "99.00"])])


REAL_CSV = 'Date,"5 YR","7 YR","10 YR","20 YR","30 YR"\n12/10/2026,2.64,2.71,2.80,3.04,3.18\n12/09/2026,2.64,2.71,2.81,3.04,3.18\n'
BLS_JSON = json.dumps({"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": [
    {"seriesID": "CES0000000001", "data": [{"year": "2026", "period": p, "value": v} for p, v in
                                           (("M11", "159209"), ("M10", "159215"), ("M09", "159071"), ("M08", "158990"), ("M13", "1"))]},
    {"seriesID": "LNS14000000", "data": [{"year": "2026", "period": p, "value": v} for p, v in
                                         (("M11", "4.0"), ("M10", "4.1"), ("M09", "4.2"), ("M08", "4.2"))]}]}})
def cpi_json(last_month=11):
    # 지수 100에서 매달 1%씩 오르고, 2025년 같은 달은 90 · 휘발유만 마지막 달 −10% · PPI 계열도 같은 응답에 포함
    series = []
    ids = ({row[2] for row in collect.CPI_DETAIL} | {row[2].replace("CUSR", "CUUR") for row in collect.CPI_DETAIL}
           | set(collect.PPI_SERIES.values()))
    for series_id in sorted(ids):
        data = [{"year": "2025", "period": f"M{last_month:02d}", "value": "90"}]
        level = 100.0
        for month in range(1, last_month + 1):
            if series_id.endswith("SETB01") and month == last_month:
                level *= 0.9
            elif month > 1:
                level *= 1.01
            data.append({"year": "2026", "period": f"M{month:02d}", "value": f"{level:.3f}"})
        data.append({"year": "2026", "period": "M13", "value": "1"})
        series.append({"seriesID": series_id, "data": data})
    return json.dumps({"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": series}})


CPI_JSON = cpi_json()


def ism_html(month):
    name = collect.MONTH_NAMES[month - 1].capitalize()
    base = 40 + month
    return (f"<p>MANUFACTURING AT A GLANCE {name} 2026</p><table><tr><td>Manufacturing PMI&#174;</td><td>{base}.4</td><td>50.0</td><td>+1.0</td></tr>"
            f"<tr><td>New Orders</td><td>{base}.9</td><td>50.0</td><td>+1.0</td></tr>"
            f"<tr><td>Production</td><td>50.0</td><td>50.0</td><td>0.0</td></tr>"
            f"<tr><td>Inventories</td><td>51.0</td><td>50.0</td><td>+1.0</td></tr>"
            f"<tr><td>Customers&#8217; Inventories</td><td>42.6</td><td>41.6</td><td>+1.0</td></tr>"
            f"<tr><td>Prices</td><td>70.2</td><td>75.2</td><td>-5.0</td></tr>"
            f"<tr><td>Backlog of Orders</td><td>47.5</td><td>45.0</td><td>+2.5</td></tr></table><p>OVERALL ECONOMY</p>")
G17_HTML = ("<p>Release Date: November 17, 2026</p><p>Industrial production (IP) decreased 0.4 percent in October after increasing "
            "0.7 percent in September. Manufacturing output rose 0.3 percent.</p>")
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
    def __init__(self, years=None, ebp=EBP_CSV, fail=(), oil=None, bls=BLS_JSON, claims=CLAIMS_CSV, cpi=None):
        cpi = cpi or CPI_JSON
        self.years = years or {2026: treasury_csv([("12/10/2026", 4.78, 4.93), ("12/09/2026", 4.78, 4.92), ("12/08/2026", 4.83, 5.01)])}
        self.ebp, self.fail, self.calls = ebp, set(fail), []
        self.oil = oil or OIL
        self.bls, self.claims, self.cpi = bls, claims, cpi
        self.ism_months = [(10, "october"), (11, "november")]
        self.ism_pages = {}
        self.g17 = G17_HTML

    def post_json(self, url, body):
        self.calls.append(url)
        if "bls" in self.fail:
            raise collect.SourceError("HTTP Error 429")
        if "CUUR0000SA0" in body["seriesid"]:
            return self.cpi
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
        if "g17" in url:
            if "g17" in self.fail:
                raise collect.SourceError("HTTP Error 503")
            return self.g17
        if "prnewswire" in url:
            if "ism" in self.fail:
                raise collect.SourceError("HTTP Error 403")
            if url == collect.ISM_LIST:
                return "".join(f'<a href="/news-releases/manufacturing-pmi-at-5{m}-{name}-2026-ism-manufacturing-pmi-report-{900 + m}.html">x</a>'
                               for m, name in self.ism_months)
            if url.startswith(collect.ISM_LIST + "?page="):
                return self.ism_pages.get(int(url.split("page=")[1].split("&")[0]), "")
            month = int(url.rsplit("-", 1)[1].split(".")[0]) - 900
            return ism_html(month)
        if "eia.gov" in url:
            if "oil" in self.fail:
                raise collect.SourceError("timed out")
            code = url.rsplit("/", 1)[1].split(".")[0]
            if code in collect.REFINED_CODES.values():
                if "refined" in self.fail:
                    raise collect.SourceError("timed out")
                return REFINED_HTML
            return self.oil[code]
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

    def test_old_points_are_kept_and_accumulated(self):
        """응답 범위 밖의 과거 관측치는 지우지 않고, 같은 날짜는 수정치로 바꾼다."""
        first = self.run_collect()
        first["series"]["ust10y"]["points"] = [["2025-01-02", 4.5], ["2026-12-08", 4.99]] + first["series"]["ust10y"]["points"][1:]
        again = self.run_collect(first)
        points = again["series"]["ust10y"]["points"]
        self.assertEqual(points[0], ["2025-01-02", 4.5])
        self.assertIn(["2026-12-08", 5.01], points)
        self.assertEqual(again["series"]["ust10y"]["status"], "revised")
        self.assertEqual(collect.accumulate([["a", 1]], [["b", 2], ["a", 3]]), [["a", 3], ["b", 2]])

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

    def test_cpi_detail_mom_yoy(self):
        data = self.run_collect()
        cpi = data["cpiDetail"]
        self.assertEqual(cpi["asOf"], "2026-11")
        head = next(row for row in cpi["series"] if row["key"] == "headline")
        self.assertEqual(len(head["mom"]), 7)
        self.assertEqual(head["mom"][-1], ["2026-11", 1.0])
        gas = next(row for row in cpi["series"] if row["key"] == "gasoline")
        self.assertEqual(gas["mom"][-1], ["2026-11", -10.0])
        self.assertIsNotNone(head["yoy"])
        self.assertFalse(next(r for r in cpi["series"] if r["key"] == "computers")["seasonallyAdjusted"])
        # 이전 기준월 응답은 최신 자료를 덮어쓰지 않는다
        older = self.run_collect(data, FakeHttp(cpi=cpi_json(10)))
        self.assertEqual(older["cpiDetail"]["asOf"], "2026-11")
        self.assertEqual(older["cpiDetail"]["status"], "stale")
        failed = self.run_collect(data, FakeHttp(fail={"bls"}))
        self.assertEqual(failed["cpiDetail"]["status"], "delayed")
        self.assertEqual(collect.validate(data, now=NOW), [])

    def test_ism_history_reads_only_new_reports(self):
        data = self.run_collect()
        months = data["ismHistory"]["months"]
        self.assertEqual(list(months), ["2026-10", "2026-11"])
        self.assertEqual(months["2026-11"]["pmi"], 51.4)
        self.assertEqual(months["2026-11"]["customersInventories"], 42.6)
        self.assertEqual(collect.validate(data, now=NOW), [])
        http = FakeHttp()
        self.run_collect(data, http)
        self.assertEqual([url for url in http.calls if "prnewswire" in url], [collect.ISM_LIST])  # 이미 있는 달은 다시 받지 않음
        failed = self.run_collect(data, FakeHttp(fail={"ism"}))
        self.assertEqual(failed["ismHistory"]["status"], "delayed")
        self.assertEqual(failed["ismHistory"]["months"], months)

    def test_cpi_index_weights_ppi_and_first_print(self):
        data = self.run_collect()
        cpi = data["cpiDetail"]
        head = next(row for row in cpi["series"] if row["key"] == "headline")
        self.assertEqual(head["index"][-1], ["2026-11", round(100 * 1.01 ** 10, 3)])
        self.assertEqual(head["indexNsa"][0], ["2025-11", 90.0])
        self.assertEqual(head["weight"]["value"], 100.0)
        self.assertIsNone(next(r for r in cpi["series"] if r["key"] == "itGoods")["weight"])  # 상대 중요도 표에 없는 집계 · 미확인
        self.assertEqual(head["firstIndex"]["2026-11"], head["index"][-1][1])
        self.assertEqual(data["series"]["ppi"]["points"][-1][0], "2026-11-01")
        self.assertIn("2026-11-01", data["series"]["ppi"]["first"])
        # 같은 달 지수가 수정돼도 처음 확인한 값은 그대로
        revised = json.loads(CPI_JSON)
        for series in revised["Results"]["series"]:
            for row in series["data"]:
                if row["year"] == "2026" and row["period"] == "M11":
                    row["value"] = "111"
        again = self.run_collect(data, FakeHttp(cpi=json.dumps(revised)))
        head2 = next(row for row in again["cpiDetail"]["series"] if row["key"] == "headline")
        self.assertEqual(head2["index"][-1], ["2026-11", 111.0])
        self.assertEqual(head2["firstIndex"]["2026-11"], head["index"][-1][1])
        self.assertEqual(again["series"]["ppi"]["first"]["2026-11-01"], data["series"]["ppi"]["points"][-1][1])
        self.assertEqual(again["series"]["ppi"]["revisedCount"], 1)
        self.assertEqual(collect.validate(again, now=NOW), [])

    def test_refined_products_and_industrial_production(self):
        data = self.run_collect()
        self.assertEqual(data["series"]["ulsd"]["points"], [["2026-12-07", 2.41], ["2026-12-08", 2.45]])
        ip = data["industrialProduction"]
        self.assertEqual(ip["months"]["2026-10"]["mom"], -0.4)
        self.assertEqual(ip["months"]["2026-09"]["mom"], 0.7)
        self.assertEqual(ip["status"], "updated")
        failed = self.run_collect(data, FakeHttp(fail={"g17", "refined"}))
        self.assertEqual(failed["industrialProduction"]["status"], "delayed")
        self.assertEqual(failed["industrialProduction"]["months"], ip["months"])
        self.assertEqual(failed["series"]["ulsd"]["status"], "delayed")
        self.assertEqual(failed["series"]["ulsd"]["points"], data["series"]["ulsd"]["points"])
        self.assertEqual(failed["series"]["wti"]["status"], "no-new")  # 정제유 실패가 원유에 번지지 않음
        jan = FakeHttp()
        jan.g17 = ("<p>Release Date: January 16, 2027</p><p>Industrial production was unchanged in December after edging down "
                   "0.1 percent in November.</p>")
        later = self.run_collect(data, jan)["industrialProduction"]["months"]
        self.assertEqual(later["2026-12"]["mom"], 0.0)
        self.assertEqual(later["2026-11"]["mom"], -0.1)
        self.assertEqual(collect.validate(data, now=NOW), [])

    def test_ism_backfill_pages_and_extra_rows(self):
        http = FakeHttp()
        # 2025년 봄 이전 보고서는 주소 끝이 'manufacturing-ism-report-on-business'
        http.ism_pages = {2: '<a href="/news-releases/manufacturing-pmi-at-50-september-2026-manufacturing-ism-report-on-business-909.html">x</a>'
                             '<a href="/news-releases/services-pmi-at-50-august-2026-services-ism-report-on-business-908.html">x</a>'}
        data = self.run_collect(http=http)
        months = data["ismHistory"]["months"]
        self.assertEqual(list(months), ["2026-09", "2026-10", "2026-11"])
        self.assertEqual(months["2026-11"]["production"], 50.0)
        self.assertEqual(months["2026-11"]["backlog"], 47.5)
        self.assertTrue(data["ismHistory"]["backfill"]["done"])
        # 생산·수주잔고가 없던 기존 달은 원문을 한 번 다시 읽어 두 항목만 보탠다
        old = json.loads(json.dumps(data))
        for row in old["ismHistory"]["months"].values():
            row.pop("production"), row.pop("backlog")
            row["pmi"] = 10.0
        again = self.run_collect(old, FakeHttp())["ismHistory"]["months"]
        self.assertEqual(again["2026-11"]["backlog"], 47.5)
        self.assertEqual(again["2026-11"]["pmi"], 10.0)  # 처음 읽은 값은 바꾸지 않음
        self.assertEqual(collect.validate(data, now=NOW), [])

    def test_main_dry_run_and_validate(self):
        out = Path(self.tmp.name) / "out.json"
        data = self.run_collect()
        out.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(collect.main(["--validate", "--data", str(out)]), 0)


if __name__ == "__main__":
    unittest.main()
