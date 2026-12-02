# 3단계 MVP 결과 (2026-11-09, v0.1.0, 로컬 전용)

## 구성
- 패키지 `src/rfp_detail_mcp` (FastMCP stdio, `mcp<2`), Claude Code user 범위에 `rfp-detail`로 등록(✔ Connected)
- 도구 6개: `list_feature_templates` · `get_rfp_standards` · `list_requirement_patterns` · `draft_requirements` · `review_requirements` · `export_rfp`
- 데이터: 표준 문안 88개(`requirement_templates.json`, 새로 작성), 참고 목표값 16종, 기능 카탈로그(ai-budget v2026.1 사본 — 테스트로 일치 확인), 패턴 요약(수집 원문 미포함)

## 검증 결과
| 항목 | 결과 |
|---|---|
| 테스트 | 21개 통과(결정론, 카탈로그 일치, FP 1:1, 사업유형 4종 필수 분류, 트리거, overrides, 엑셀 공개본·수식 방어, stdio 서버) |
| 점검기 신뢰도 | NIA RFP 45건에 대해 2단계 채점과 상관계수 0.991 |
| 생성 초안 품질(자체 점검) | 신규개발 96.5 · 고도화 96.5 · 유지관리 84.9 · ISP 77.2 (NIA 우수 기준 75점, 수집 RFP 최고 85.4) |
| 실제 계획서 사례(내부 계획서, 비공개) | 예산 FP 117건(ILF22·EI47·EO26·EQ13·EIF9)이 요구사항으로 **1:1 추적**, SFR 22개(Level 3 분할), 비기능 포함 89개, 점수 90.5 |
| 질문 | 계획서 정보 없이 부르면 8개 조건(사업유형·대국민·고영향·개인정보·비공개정보·외부 LLM·인프라·대가방식)을 질문으로 돌려줌 |

## 사용 흐름
1. 계획서 → 기능 템플릿 선택(또는 ai-budget 예산 프로젝트 그대로) → `draft_requirements`
2. `questions` 답하고 다시 호출 → `to_confirm` 목표값을 담당자가 정해 `overrides`로 확정
3. `export_rfp`(내부본/공개본 엑셀: 총괄표·목록·별지6 상세작성표·FP 추적표·확인필요)

## 알려진 한계(공개 전 손볼 것)
- 예산 경로의 Level 3 분할은 기능 이름의 글자 겹침으로 묶는다 — 묶음이 어색하면 overrides로 고치거나 예산 sub를 나눠 다시 넣어야 함
- 자체 점검 점수는 우리가 만든 채점기 기준이라 생성 초안에 유리할 수 있음 → 실제 담당자·감리 관점 검토 필요
- HWPX 출력, 나라장터 2·3순위 기관 비교, 인공지능 기본법 시행령·N2SF 확정본 대조는 미완
- 표준 문안 88개는 사람(발주 담당자) 검수를 아직 거치지 않음
