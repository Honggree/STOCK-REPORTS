# 사이트 공통 자료

공개 페이지(`index.html`)가 직접 읽는 표시용 자료와 이를 갱신하는 GitHub Actions(`.github/workflows/site-data.yml`)를 설명한다. 자료 파일을 읽지 못하면 화면은 `index.html`에 내장된 마지막 자료(종가·정책·컨센서스 구조)로 표시한다.

| 파일 | 내용 | 갱신 |
| --- | --- | --- |
| `prices/data.json` | 각 거래소의 **직전 완료 정규장 종가**. 가격·통화·거래소·현지 거래일·마지막 수집 시각·상태·이용 조건. 수정주가(배당·분할 조정)는 `adjustedClose`로 별도 저장하며 목표가 비교에는 쓰지 않음 | `prices/collect.py` |
| `fundamentals/data.json` | 공시 확정 실적(TTM 희석 EPS, BPS)과 주주환원(배당·자사주 매입·소각·잔여 승인 한도). 미국 SEC EDGAR XBRL, 한국 OpenDART | `fundamentals/collect.py` |
| `us-equity/data.json` | 미국 매크로 상단과 '반등 점검'의 S&P 500 하루 종가·등락률·50일·200일선 위치, 그리고 `market` 블록의 금리선물(FedWatch) 확률·VIX·하이일드 OAS·S&P 500 선행 P/E(FactSet). 모두 라이선스 자료라 하루 값만 출처 링크와 함께 둔다. 지수사 저작물이라 시계열은 수집·재배포하지 않고, 공개 기사·시세 페이지에서 확인한 값만 출처와 함께 수기 입력한다. `us-equity/check.py`로 검증 후 커밋 | 로컬 예약 작업 '미국 S&P 500 수기 갱신'(Claude 데스크톱 앱, 화~토 08:00 KST) |
| `us-credit/data.json` | `#macro/us-credit`의 미 국채 2년·10년(재무부 일간, 약 3개월), 회사채 GZ 스프레드·초과 채권 프리미엄(연준 월간, 24개월), 기준금리(us-macro의 FOMC 성명값), WTI·브렌트 현물유가(미 EIA 일간 현물가격 표, 주 1회 갱신, 약 3개월), 비농업 고용·실업률(BLS API v1, 월간 24개월), 신규 실업수당 청구(노동부 ETA 539 주별 합계·계절조정 전, 60주), 10년 실질금리(재무부 실질금리 곡선, 일간), OFR 금융 스트레스 지수와 구성요소(일간), 광의 달러지수(연준 H.10, 일간), CPI 세부 품목 8종의 전월비 7개월·전년비(BLS 지수로 계산 · 전월비 계절조정, 전년비 비계절조정), ISM 제조업 월별 이력 12개월(PMI·신규 주문·자체 재고·고객 재고·가격 · ISM이 PR Newswire로 배포한 원문 표에서 새 달만 읽음). 미국 매크로 상단 핵심 코멘트·반등 조건·하락/상승 시나리오, CPI·ISM 차트·해설, 신용환경 핵심 코멘트(국채·GZ·하이일드·주택대출·Z.1)는 이 자료와 반등 점검표 판정으로 화면에서 규칙에 따라 만든다. 원천마다 실패 시 한 번 재시도하고, 그래도 실패하면 마지막 성공 자료를 유지한다. 미국 매크로의 '주식시장 영향 · 반등 점검' 표가 이 값과 us-macro의 CPI·ISM·FOMC로 규칙 판정한다. S&P 500은 지수사 저작물이라 자동 수집하지 않고 출처를 밝힌 수동 입력값을 쓴다. 30년 주택대출(Freddie Mac PMMS)은 사이트 약관이 서면 허가 없는 자동 수집을 금지해 화면에 수동 입력값으로 둔다. 핵심 코멘트도 수동 작성이며 작성 기준일을 표시 | `us-credit/collect.py` (매일 08:10 KST) |
| `us-regime/history.json` | 미국 매크로 '시장 국면'의 판정 이력. `us-regime/judge.py`가 화면과 같은 규칙(반등 점검표 임계값 · 2026-12-14 승인, 7개 축, 조건 A~D, 4단계 '하락 지속/바닥 형성 시도/반등 초기/추세 전환 확인')으로 us-credit·us-macro·us-equity 자료를 판정하고, 단계·조건·축 상태가 직전 기록과 다를 때만 한 줄을 추가(최대 500건). 가중치·점수 없음, 매수·매도 신호 아님. 규칙을 바꾸면 화면(`renderUsRegime`)과 `judge.py`를 함께 고친다(지표 임계값은 `us-engine/rules.json`에도 있으며, `us-engine` 테스트가 화면 규칙과의 일치를 확인) | `.github/workflows/us-regime.yml` (자동 수집 작업 완료 후, us-equity 등 자료 푸시 때, 매일 08:50 KST) |
| `us-engine/latest.json` · `index.json` · `history/날짜.json` | 미국 매크로 판단 엔진 결과. `us-engine/engine.py`(순수 판정 함수)가 `us-engine/rules.json`(지표 35개의 영역·그룹·대표/보조·자동/수동 구분, 승인 임계값, 교차 검증·국면 규칙)으로 개별 지표(현재값·보관 구간 내 위치·1주/1개월/3개월 또는 1/3/6개월 변화·영향·기준일·출처·근거와 현재 환경 긍정·중립·부정·최근 방향 개선·유지·악화·변화 속도, 미확인 이유), 8개 영역 환경·방향·속도, 하락 원인 8종과 해소 상태, 매크로 환경(A)·매크로 방향(B)·주가 추세(C)와 괴리, 교차 검증 6종, 국면 9종(판단 유보 포함 · 50·200일선은 필수 아님), 반등·추세 전환·반증 조건, 근거 지표·기준일이 달린 자동 코멘트, 데이터 충족률을 만든다. 규칙 버전별 차이는 `rules.json`의 `changelog`. 같은 그룹 지표는 한 번만 반영, 가중치·점수·확률 없음. `run.py`가 KST 날짜별로 당시 관측치와 입력 파일 해시까지 저장(내용이 바뀐 때만), `--backtest`로 보관 자료를 날짜별로 잘라 재판정 | `.github/workflows/us-regime.yml`(판정 이력과 같은 실행) |
| `consensus/data.json` | 컨센서스 스냅샷 구조. 공개 재게시가 확인된 공급원이 없어 `unconnected` | 수동(`consensus/consensus.py --add`) |
| `policy/buy-policy.json` | BUY 판정 기준. 임계값 승인 전(`proposed`)에는 어떤 종목도 BUY로 표시하지 않음 | 수동 |

## 종가 규칙

- 거래소 현지 시간대(`exchangeTimezoneName`)로 오늘을 판단한다. 오늘 봉은 정규장 종료 시각(`currentTradingPeriod.regular.end`, 조기 폐장 반영) + 20분이 지난 뒤에만 종가로 인정한다. 서머타임은 시간대 규칙으로 처리한다.
- 주말·휴장일에는 마지막 거래일 종가를 유지한다(`no-new`).
- 수집 실패 시 마지막 검증 종가와 거래일을 유지하고 `delayed`로 표시한다. 기존보다 오래된 거래일 자료는 저장하지 않는다(`stale`). 같은 거래일 값이 바뀌면 `corrected`와 수정 이력을 남긴다.
- `--validate --against 이전파일`은 거래일 역행·미래 거래일·통화·가격 형식을 검사한다. 실패하면 커밋하지 않는다.
- 한국 종목은 `DATA_GO_KR_KEY`가 있으면 공공데이터포털 금융위원회_주식시세정보(공공누리 제4유형: 출처표시·비상업·변경금지, 기준일 다음 영업일 13시 이후 갱신)를 쓴다. 없으면 Yahoo 차트 자료를 쓰고 `license.confirmed=false`로 표시한다. **Yahoo 자료의 공개 재게시 조건은 확인되지 않았다.**

## 일정 (`site-data.yml`)

| KST | cron (UTC) | 범위 |
| --- | --- | --- |
| 매일 08:10 | `10 23 * * *` | 종가 + 공시 실적·주주환원 + 미국 금리·신용스프레드. 미국 정규장 종료(서머타임 05:00 / 표준시 06:00 KST) 후 |
| 평일 13:35 | `35 4 * * 1-5` | 종가. 공공데이터포털 전 영업일 종가 반영 시각 |
| 평일 16:40 | `40 7 * * 1-5` | 종가. 한국·일본 정규장 15:30 종료 후 당일 종가 |

미국 매크로(`us-macro.yml`, 08:00 KST)와 분리했다. 종가 실패가 매크로 갱신을 막지 않고 커밋 목적이 섞이지 않게 하기 위해서다. 수동 실행은 Actions → *Site prices and filings* → `scope`(all/prices)와 `dry_run`.

## 필요한 GitHub Secrets

| 이름 | 필수 | 없을 때 |
| --- | --- | --- |
| `DART_API_KEY` | 한국 공시 실적·주주환원 | 한국 종목 '데이터 미연결 · DART_API_KEY 미설정' |
| `DATA_GO_KR_KEY` | 이용 조건이 확인된 한국 종가 | Yahoo 종가(이용 조건 미확인) 사용, 한국 PER·PBR 산출 보류 |
| `SEC_USER_AGENT` | 선택 | 일반 연락처 문자열 사용. SEC는 실제 연락처가 담긴 User-Agent를 요구하므로 운영용 주소 등록 권장 |

## BUY 정책 승인

1. `policy/buy-policy.json`의 `thresholds.*.approved`에 승인 값을 넣고 `status`를 `approved`, `approvedAt`·`approvedBy`를 기록한다.
2. 작업 원본에서 `python3 outputs/sync-site-seeds.py work/STOCK-REPORTS`로 내장 자료를 맞춘 뒤 `stock --deploy-ui`로 화면을 게시한다.

판정: 정책 미승인·필수 자료 누락·자료가 기준보다 오래됨 → **판단 보류**, 기대수익률 미달·무효화 조건 해당 → **BUY 조건 미충족**, 모든 조건 충족 → **BUY 조건 충족**. 기대수익률은 `(목표가 ÷ 적용 종가) − 1`이며 종가나 목표가가 바뀌면 화면에서 다시 계산한다. 보고서 이력의 과거 의견은 발행 당시 그대로 둔다.

## 컨센서스

- 실적 표의 '발표 직전 시장 컨센서스'는 발표 시각 이전에 저장된 같은 기간·범위(연결/별도)·회계 기준 스냅샷만 쓰며, 없으면 '미확인'이다.
- 공급원은 공개 재게시 조건과 계약이 확인된 뒤에만 `providers.*.status`를 `connected`로 바꾼다. 무료 열람 페이지를 자동 수집해 공개 배포하지 않는다.
- 회사 메일 리포트는 공개 자동화 연결 권한이 별도로 확인되기 전까지 접근·수집하지 않는다. 이후 자체 집계를 하면 증권사별 최신 추정치만, 기간·회계 기준·단위가 같은 값으로 평균·중앙값·증권사 수·기준일을 함께 표시하고 '수집 리포트 표본 평균'으로 명시한다(`consensus.py aggregate_collected`).

## 로컬 확인

```bash
python3 -m unittest discover -s prices
python3 -m unittest discover -s fundamentals
python3 -m unittest discover -s consensus
python3 -m unittest discover -s us-regime
python3 us-regime/judge.py --dry-run && python3 us-regime/judge.py --validate
python3 -m unittest discover -s us-engine
python3 us-engine/run.py --dry-run && python3 us-engine/run.py --validate
python3 us-engine/run.py --backtest 2026-12-01 2026-12-11
python3 prices/collect.py --dry-run --output /tmp/prices.json && python3 prices/collect.py --validate --data /tmp/prices.json --against prices/data.json
```
