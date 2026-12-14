# us-regime · 보관 자료

`history.json`은 2026-12-14 판단 일원화 이전에 쓰던 '시장 국면 · 축별 여건' 4단계 규칙(하락 지속 / 바닥 형성 시도 / 반등 초기 / 추세 전환 확인, 조건 A~D)의 판정 이력이다. 기록은 지우지 않고 그대로 보관하며, 화면의 '시장 국면 변화 이력'에서 '이전 4단계 규칙 기록'으로 함께 보여 준다.

- 판정기 `judge.py`와 그 테스트는 통합 엔진 `us-engine/`으로 대체되어 삭제했다(git 기록에 남아 있음).
- 같은 임계값 판정은 `us-engine/rules.json`·`engine.py`가 유일한 구현이다. 통합 전 결과는 `us-engine/test_engine.py`의 고정 기대값으로 대조한다.
- 이전 규칙과 통합 엔진의 차이는 저장소 밖 작업 문서 `US-MACRO-ENGINE-SURVEY.md` 14장과 `us-engine/rules.json`의 `changelog`에 있다.
- 이 파일은 더 이상 자동으로 갱신되지 않는다.
