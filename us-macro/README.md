# 미국 매크로 자동 추적

공개 화면: `https://vogohedge.github.io/STOCK-REPORTS/#macro/us` (상단 `매크로` → `미국`). 예전 주소 `#macro/us-credit`는 같은 화면의 신용환경 영역으로 이동한다.

## 구성

| 파일 | 역할 |
| --- | --- |
| `us-macro/criteria.json` | 판단 기준 설정. 초기 판단, 확인 조건(`check`)·재검토 조건(`trigger`), 판단 변경 규칙, CPI·ISM 발표 일정, FOMC 대체 일정 |
| `us-macro/data.json` | 화면이 읽는 자료와 이력. GitHub Actions가 갱신·커밋 |
| `us-macro/collect.py` | 수집·병합·조건 판정·검증 (Python 표준 라이브러리만 사용) |
| `us-macro/test_collect.py` | 오프라인 테스트. 새 발표·발표 없음·출처 실패·중복 실행·정정·과거 응답·서머타임 |
| `.github/workflows/us-macro.yml` | 예약·수동 실행, 검증 후 `main` 푸시 → 기존 GitHub Pages(legacy, `main` 루트) 배포 |

화면 코드는 작업 원본 `outputs/report.html`에 있고 `stock --deploy-ui`로 `index.html`에 게시된다. 화면은 `us-macro/data.json`을 같은 경로에서 읽고, 읽지 못하면(로컬 파일 대시보드 등) `report.html`에 내장된 초기 자료를 표시한다. 내장 자료는 `python3 outputs/sync-us-macro-seed.py work/STOCK-REPORTS/us-macro/data.json`으로 다시 복사할 수 있다.

## 실행 시각

- 매일 한국시간 08:00 (`cron: 0 23 * * *`, UTC) · `--mode full`: 모든 출처 확인. 새 발표가 없으면 `마지막 자동 확인`만 갱신하고 출처별로 `새 발표 없음` 표시.
- 평일 12:05~20:35 UTC 30분 간격 (`cron: 5,35 12-20 * * 1-5`) · `--mode auto`: `criteria.json` 일정의 발표 시각(미국 동부시간, `America/New_York`으로 서머타임 반영)부터 48시간 안이고 아직 자료가 없을 때만 수집한다. 첫 확인에 새 자료가 없으면 다음 실행에서 다시 확인한다. 대상이 없으면 아무것도 쓰지 않고 끝난다.
- GitHub 예약 실행은 수 분~수십 분 늦게 시작될 수 있다.

## 수동 실행

- GitHub: 저장소 `Actions` → `US macro tracker` → `Run workflow`. `mode`(full/auto), `dry_run`(저장·배포 없이 수집과 검증만, 결과는 실행 화면의 `us-macro-dry-run` 아티팩트).
- 로컬(배포 없음):

```bash
python3 -m unittest discover -s us-macro -v
python3 us-macro/collect.py --mode full --dry-run --output /tmp/us-macro.json
python3 us-macro/collect.py --validate --data /tmp/us-macro.json
```

## 출처와 처리 규칙

| 항목 | 자동 수집 출처 | 비고 |
| --- | --- | --- |
| CPI | BLS 공개 API (`CUSR0000SA0`, `CUUR0000SA0`, `CUSR0000SA0L1E`, `CUUR0000SA0L1E`, `CUSR0000SAH1`, `CUSR0000SA0E`) | 전월비는 계절조정 지수, 전년비는 원계열 지수로 계산 후 소수 첫째 자리 반올림. BLS 웹페이지는 자동 접근을 차단하므로 원문 링크는 발표일로 만든 BLS 보도자료 주소를 쓴다. |
| ISM 제조업 | ISM이 PR Newswire로 배포한 보고서 원문 | `ismworld.org`는 자동 접근 시 보안 확인이 걸린다. 보고서의 `MANUFACTURING AT A GLANCE <월> <연도>`와 발표일(기준월 다음 달)을 검증하고, 맞지 않으면 `갱신 지연`. |
| FOMC | 연준 보도자료 RSS → 성명 원문, 기자회견·경제전망 페이지 | 성명의 금리 결정 문장만 자동 반영. 기자회견·연설 해석은 `검토 필요`로 분리. |
| 연준 연설 | 연준 연설 RSS | 최신 FOMC 이후 연설을 `검토 필요`로 기록. 정책 시사점은 자동 분류하지 않음. |
| FOMC 일정 | 연준 FOMC 일정표 | 읽지 못하면 `criteria.json`의 `schedule.fomc.meetings` 사용. 성명 발표 시각은 일정표에 없으므로 화면에는 날짜와 시간대만 표시. |
| 지수 종가 | Yahoo 차트(`^IXIC`, `^SOX`) | 기존 사이트 `stock_quotes.py`와 같은 출처·확정 종가 규칙. 장중 값은 버리고 휴장일에는 마지막 거래일 값을 유지. |

- 출처 오류·파싱 실패는 해당 출처만 `갱신 지연`으로 표시하고 마지막 정상값과 마지막 성공 시각을 보존한다. 다른 출처는 계속 반영한다.
- 같은 발표(`cpi:2026-12`, `ism:2026-12`, `fomc:2027-01-27`)의 값이 바뀌면 정정으로 기록하고 이전 값은 `revisions`에 남긴다. 더 오래된 기준월 응답은 최신 값을 덮어쓰지 않는다.
- 동시 실행은 워크플로 `concurrency`로 순서대로 처리한다. 푸시가 거절되면 최신 `main`에서 다시 수집한 뒤 최대 3회 재시도한다. 같은 이력 키는 한 번만 기록된다.
- 가격 추세는 합의된 판정식이 없어 `전환 미확인`으로 유지한다. 거시 지표만으로 매수·매도 신호를 만들지 않는다.

## 운영자가 직접 관리하는 항목

- **CPI 일정**: BLS 일정표(`https://www.bls.gov/schedule/news_release/cpi.htm`)를 보고 `schedule.cpi.releases`에 기준월과 발표일을 추가한다. 일정에 없는 월이 수집되면 `발표 시각 미확인 · 검토 필요`로 표시된다.
- **ISM 일정**: ISM 일정표(`https://www.ismworld.org/supply-management-news-and-reports/reports/rob-report-calendar/`)와 대조한 뒤 `verified`를 `true`로 바꾼다. 2026년 12월분(2027-01-05 10:00 ET)과 2027년 1월분은 아직 자동 대조하지 못했다.
- **다음 조건**: 조건은 기준월·회의일에 묶여 있다. 발표가 지나면 다음 기준월 조건을 `conditions`에 추가하고 필요하면 `rules`를 바꾼다. 규칙은 위에서부터 처음 충족된 것 하나가 매크로 판단을 바꾸며, 바뀔 때 판단 이력에 날짜와 근거가 남는다.
- **해석 기록**: FOMC 기자회견·연설의 해석은 원문을 확인한 뒤 `data.json`의 해당 발표 `interpretation` 또는 판단 이력에 기록한다. 이 파일을 직접 고칠 때는 `python3 us-macro/collect.py --validate`를 통과시킨 뒤 커밋한다.

## 권한과 Secrets

- 워크플로 권한: `contents: write`(data.json 커밋). 봇의 `main` 푸시가 기존 `pages-build-deployment`를 실행한다(2026-12-11 첫 실행에서 확인). 저장소 기본 워크플로 권한이 `read`여도 워크플로 파일의 `permissions`가 적용된다. 조직 정책으로 막혀 있으면 `Settings → Actions → General → Workflow permissions`에서 읽기·쓰기를 허용한다.
- `BLS_API_KEY`(선택): BLS API v2 등록 키. 없으면 v1(일일 호출 제한이 낮음)을 쓴다. 호출 제한에 걸리면 CPI가 `갱신 지연`으로 표시되므로, 지연이 반복되면 `Settings → Secrets and variables → Actions`에 등록한다.
- 공개 저장소의 예약 워크플로는 60일 동안 저장소 활동이 없으면 GitHub가 비활성화할 수 있다. 이 워크플로는 자료를 커밋하므로 보통 유지되지만, `Actions` 화면에서 비활성화 안내가 보이면 다시 켠다.
