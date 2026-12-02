# 공공 AI 사업 기획 MCP 모음

공공 AI 구축사업의 사업계획서에서 **예산(대가산정)** 과 **상세 요구사항(상세 RFP)** 초안을 같은 기능 카탈로그로 만드는 MCP 서버 2종입니다.

| 폴더 | 서버 | 하는 일 |
|---|---|---|
| [`ai-budget-mcp/`](ai-budget-mcp/) | AI 예산 산정 | SW사업 대가산정 가이드 등 공표 기준으로 FP·AI 커스터마이징·클라우드/AI 이용료 산정, 엑셀 산정서 |
| [`rfp-detail-mcp/`](rfp-detail-mcp/) | 상세 RFP 작성 | 과기정통부 지침 별표2·별지6 기준 상세 요구사항 표 생성·점검, 엑셀/한글(HWPX) 출력 |

두 서버는 같은 기능 카탈로그를 써서, 같은 기능 선택을 넣으면 같은 `selection_id`가 나오고 FP 기능목록과 요구사항이 1:1로 맞습니다. 설치·실행·환경변수는 각 폴더의 README를 보세요.

## 설치 없이 쓰기
claude.ai·ChatGPT의 커스텀 커넥터에 아래 주소를 넣으면 됩니다(로그인 불필요, 공개 상한 적용).

| 서버 | 커넥터 주소 |
|---|---|
| AI 예산 산정 | `https://ai-budget-mcp.vercel.app/mcp` |
| 상세 RFP 작성 | `https://rfp-detail-mcp.vercel.app/mcp` |

## PC에서 실행
```bash
uvx --from "git+https://github.com/bumanee/mcp.git#subdirectory=ai-budget-mcp" ai-budget-mcp
uvx --from "git+https://github.com/bumanee/mcp.git#subdirectory=rfp-detail-mcp" rfp-detail-mcp
```

## 현재 공개 범위
서버 실행에 필요한 코드·데이터·문서는 모두 포함돼 있습니다. 테스트(`tests/`)와 분석 스크립트는 추후 추가합니다.

> 결과는 담당자 검토용 초안이며 공식 대가산정·과업심의 결과를 대체하지 않습니다.
