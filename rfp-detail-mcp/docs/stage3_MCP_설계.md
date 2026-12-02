# 3단계 설계 — 사업계획서 → 상세 RFP(요구사항 표) MCP (2026-11-09, 초안)

## 1. 한 줄 정의
5쪽 내외 사업계획서를 읽고, 별지6 양식의 **상세 요구사항 표(SFR·PER·…·CLD)** 초안과 **요구사항 총괄표**를 만들어 주며, 기존 RFP의 상세화 수준도 점검하는 MCP 서버(`rfp-detail-mcp`).

## 2. 설계 원칙 (ai-budget MCP와 같은 철학)
1. **LLM은 고르기만, 서버가 펼친다** — LLM은 계획서에서 ①기능 템플릿과 업무 대상 이름 ②사업 조건(트리거)만 뽑는다. 요구사항 ID·명칭·Level 4 활동·표준 비기능 요구사항은 서버가 결정론적으로 만든다. → 같은 계획서면 어느 LLM이든 같은 표가 나온다.
2. **예산과 1:1** — ai-budget의 기능 카탈로그(12종, v2026.1)를 그대로 쓴다. 템플릿의 FP 요소("EI3 {name} 등록·수정·삭제", "EQ1 {name} 조회")가 곧 SFR의 Level 4 활동이다. 같은 입력으로 예산 FP 목록과 RFP SFR이 함께 나오고, **FP↔요구사항 추적표**가 자동으로 생긴다(템플릿 PMR '기능점수 검증 및 제출' 항목과 연결).
3. **모르면 묻는다** — 계획서에 근거가 없는 값(대국민 여부, 고영향 해당, 데이터 보안등급, 대가 방식 FP/MM, 성능 목표값)은 추정하지 않고 `questions`로 돌려준다(ai-budget의 needs_confirmation 방식).
4. **수치는 '참고값+출처'로만** — PER·QUR 목표는 `ai_benchmarks.json` 실측값을 출처와 함께 제안하고, 담당자가 확정해야 `확정`으로 바뀐다.
5. **문장은 새로 쓴다** — 수집 RFP 원문은 구조·항목·수치 참고용. 출력 문장은 우리가 작성한 표준 문안 템플릿에서 나온다.

## 3. 도구(6개)
| 도구 | 하는 일 | 입력 → 출력 |
|---|---|---|
| `get_rfp_standards` | 법적 근거·분류체계·별지6 항목·사업유형 매칭표·RFP 필수 명시사항 조회 | topic → 1단계 데이터 |
| `list_requirement_patterns` | 분류별 패턴(빈도·흔한 산출물·참고 수치) 조회 | category, ai_only → patterns.json 요약(원문 미포함) |
| `draft_requirements` | **핵심.** 기능 선택 + 사업 조건 → 요구사항 표 초안 | features[], context → requirements[], summary_table, fp_trace, questions[] |
| `review_requirements` | 초안 또는 기존 RFP 텍스트를 점검 규칙 16개 + AI 항목으로 진단 | requirements[] 또는 text → 점수·항목별 지적·수정 제안 |
| `export_rfp` | 엑셀(기본) / HWPX(2차) 출력. 공개본(출처 열 제외)·내부본 구분 | requirements → 파일·다운로드 링크 |
| `search_examples` *(로컬 전용)* | 수집 RFP 2,677개 블록에서 유사 요구사항 검색 | query, category → 발췌·출처 링크 |

### `draft_requirements` 입력
```
features: [ {template: "rag_chatbot", name: "지방세 상담", evidence: "계획서 p.3 '대국민 상담 챗봇'"},
            {template: "work_records", name: "상담 지식문서", count: 1}, ... ]   ← ai-budget과 동일 스키마
context:  { project_type: 신규개발|고도화|유지관리|ISP,
            public_facing, high_impact, generative, rag, finetune, external_llm, gov_ai_base,
            data_grade: C|S|O|미정, pricing: FP|MM|SLA, cloud: 공통기반|민간|자체,
            budget, period_months, sources: [...] }
```

### 생성 규칙
| 분류 | 생성 방식 |
|---|---|
| SFR | 기능 템플릿마다 Level 3 요구사항 1개(`SFR-00n {name} 관리/서비스`) + 세부내용에 FP 요소를 Level 4 활동으로 나열 + 입력·출력 정보 + 관련 DAR/INR 자동 연결. 템플릿 공통 SFR(개발 공통사항·모니터링) 추가 |
| AI 공통 SFR | 트리거별로 켬: 공통기반 연계·Fallback(gov_ai_base), 근거 제시·목적 외 질문 처리(rag/generative), 고지·표시(public_facing+generative), 설명·사람 감독(high_impact) |
| PER·QUR | 패턴 기본세트(응답시간·동시접속·가용성 + AI 정확도·환각·TTFT) + `ai_benchmarks` 참고값과 측정방법 문구. 목표값은 `확인필요` 상태로 시작 |
| ECR·CLD | cloud 조건에 따라 클라우드(CSR 계열) 또는 HW·GPU 세트 |
| DAR·TER·SER·COR·PMR·PSR | 사업유형 매칭표의 필수 분류를 채우는 표준 문안 + AI 항목(가드레일·인젝션·DLP·모델 변경관리·토큰 관리) |
| 법제도 | 행안부 지침 제16조② 명시사항을 COR·PMR에 배치, pricing=FP면 투입인력 요구 문구를 넣지 않음 |

### 출력 1행 예시 (rag_chatbot "지방세 상담")
| 항목 | 값 |
|---|---|
| 고유번호 / 명칭 | SFR-004 / 지방세 상담 AI 질의응답 서비스 |
| 정의 | 지식 문서를 검색해 근거와 함께 답하는 대국민 대화형 상담 기능 |
| 세부내용(Level 4) | 지식 문서 등록·수정·삭제 / 질의 입력 / 답변 생성(근거 문서·출처 링크 포함) / 대화 이력 조회 / 목적 외·저신뢰 질문 예외 응답 → AI-SFR-05 |
| 입력·출력 | 질의문 → 답변·근거 목록 |
| 산출정보 | 요구사항 정의서, 화면 설계서, RAG 구성 설계서, 시험 결과서 |
| 관련 요구사항 | DAR-00x(지식베이스), PER-00x(TTFT·정확도), TER-00x(테스트케이스 정답률), SER-00x(가드레일) |
| 검증기준 | 발주기관 테스트케이스 50문항 이상 정답률 ○○% (참고: 90% — 공공AI지원 템플릿) `확인필요` |
| 출처(내부본만) | 계획서 p.3 |
| FP 추적 | ILF 2, EI 4, EO 1, EQ 1 (ai-budget draft_id 동일) |

## 4. 데이터 (이미 확보 / 새로 작성)
| 구분 | 파일 | 상태 |
|---|---|---|
| 표준·법제도 | rfp_standards.json, legal_basis.json | 완료(1단계) |
| AI 항목 | ai_extensions.json(25개) | 완료 |
| 패턴·참고 수치 | patterns.json(163), ai_benchmarks.json(27) | 완료 — 사용할 패턴만 확정 필요 |
| 기능 카탈로그 | ai-budget feature_templates.json v2026.1 | 복사본 + 버전 일치 테스트 |
| **표준 문안 템플릿** | requirement_templates.json | **새로 작성** — 비기능 기본세트 약 60개 문안(우리 문장, 패턴 ID·근거 조문 연결) |

## 5. 작업 순서(MVP → 확장)
1. **MVP**(우선): 패턴 확정 → 표준 문안 60개 작성 → `draft_requirements`·`review_requirements`·`export_rfp(xlsx)`·`get_rfp_standards` 구현 → 테스트
2. **검증**: ①ai-budget의 실제 계획서 사례(case_v1_2)로 예산·RFP 동시 생성, FP 추적 일치 확인 ②수집 RFP 45건에 `review_requirements`를 돌려 2단계 채점과 순위가 맞는지 확인 ③생성 초안을 2단계 채점기에 넣어 우수 등급(75점+) 나오는지 확인
3. **확장**: HWPX 출력(기관 RFP 양식), `search_examples`, 나라장터 2·3순위 기관 수집 반영, 원격 배포

## 6. 결정이 필요한 것
| 항목 | 선택지 | 제안 |
|---|---|---|
| 출력 형식 우선순위 | 엑셀 먼저 / HWPX 먼저 | 엑셀 먼저(검토·수정 쉬움), HWPX는 기관 양식 받은 뒤 |
| 공개 범위 | ai-budget처럼 기관 명의 공개 / 로컬 전용 | MVP는 로컬, 안정화 후 공개. `search_examples`(수집 원문)는 계속 로컬 전용 |
| 예산 MCP와 관계 | 별도 서버(카탈로그 공유) / ai-budget에 도구 추가 | 별도 서버 — 책임이 다르고 배포 주기도 다름. 카탈로그는 버전 고정 사본 |
