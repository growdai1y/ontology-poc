# 한 명령으로 초기 수집부터 개발 활동 갱신까지

[실행 도구](../tools/operate.py) · [실제 수집 범위](13-discover.md) · [승인 및 철회 실습](12-run.md)

## 지금 실행하기

[공개 소스와 명세](tizen-sources.md)를 준비한 뒤 저장소 루트에서 실행한다. 첫 실행은 빈 홈에서 시작한다. 같은 명령으로 재시작하면 기존 홈에서 변경분만 수집한다.

```bash
python3 tools/operate.py --public-root ../tizen-input --home ../live-seed --port 0
```

출력 JSON의 `url`을 같은 컴퓨터에서 연다. 별도 터미널에서 `python3 -m tvkb --home ../live-seed --user me token`을 실행해 해당 계정으로 접속한다. 토큰은 운영 로그에 남기지 않는다. 기본 갱신 주기는 5초다. `--interval 2`로 바꾸거나 `--once`를 붙여 서버 없이 한 번만 수집할 수 있다. 종료는 Ctrl+C다.

최초 탐색은 `audiotp`, `GstBaseSink`와 `TV`, `FLUSH_STOP`, `SEGMENT`를 사용한다. 이 공개 스냅샷의 소스 패키지 명세 1,100개 중 두 패키지에서 16개 파일을 열어 12개를 색인했다. **후보 264건은 me의 검토 전 자료**다. 자동 승인과 팀 공유는 없다. `discovery.json`에는 범위와 제외 이유가 남는다.

이미 담당자가 줄 범위와 해시를 검토했다면 별도 홈으로 시작한다.

```bash
python3 tools/operate.py --public-root ../tizen-input --home ../live-reviewed \
  --scope examples/tizen10.1.json --once
```

검토 설정에서는 고정 파일 9개에서 85건을 수집했다. 설정 제공자는 신뢰하는 운영자다. `--scope`는 입력 범위를 지정하며 개별 기록을 팀에 공유할 권한은 부여하지 않는다. 규칙이 살아 있는지는 조회 때마다 근거 상태로 판정한다.

## 운영자가 패키지와 활동 폴더 등록하기

아래 JSON을 저장소 밖 `../pilot.json`에 둔다. 예시의 두 활동 폴더도 미리 준비한다. 상대 경로는 프로필 기준이다. `--scope`는 명령의 현재 경로 기준이며 프로필 내 `scope`와 동시에 쓸 수 없다. 범위 설정 내부 소스 경로는 `root` 기준이다.

```json
{
  "root": "tizen-input",
  "packages": ["gstreamer", "gst-plugins-tizen"],
  "symbols": ["audiotp", "GstBaseSink"],
  "terms": ["TV", "FLUSH_STOP", "SEGMENT"],
  "feeds": [
    {"package":"gstreamer","id":"debug","owner":"me","root":"player-export","include":["*.log","*.jsonl"]},
    {"package":"gst-plugins-tizen","id":"trials","owner":"qa","root":"qa-export","include":["*.json","*.tap"]}
  ]
}
```

```bash
mkdir -p ../player-export ../qa-export
python3 tools/operate.py --profile ../pilot.json --home ../live-team --port 0
```

- 첫 실행에서 프로필의 소유자 계정을 만든다. QA 도구가 `../qa-export`에 새 시험 JSON을 내보내면 qa의 개인 지식에 반영된다. me에서 원문을 검색할 수 없다. 팀에는 소유자가 직접 승인한 문구만 전달된다. 미검토 정적 후보는 이 서버에서 공유를 차단한다.
- 허용된 Git 작업 사본을 추가하려면 처음부터 feeds에 `{"package":"gstreamer","id":"history","owner":"me","root":"player-checkout","git":true,"commits":20,"include":["src/player.c"],"windows":{"src/player.c":[[10,45]]}}`와 같은 항목을 넣는다. 해당 파일의 행 범위와 최근 HEAD 이력을 감시한다. C 파일은 명시적으로 지정해야 한다. 범위 밖 파일이 섞인 커밋은 제외한다. 원격 조회는 없다.
- 전원 관리 등 다음 패키지에는 같은 명세 형식과 패키지별 폴더, 고유한 자료원 ID, 심벌과 조건만 새로 지정한다. `root/inventory.json`은 공통 정보다. 소스, 홈, 소유자별 내보내기 폴더는 서로 겹치지 않게 둔다. 와일드카드는 하위 경로까지 일치한다. 허용한 자료만 별도 폴더에 내보내고 평가·정답·민감 자료는 분리한다.

## 운영 판단

표준 출력은 시작 때와 갱신 번호가 바뀔 때 JSON 한 줄씩 기록한다. `initial_discovery`는 첫 탐색량, `scan`은 이번 색인량이다. 재시작에서 `scan.bytes=0`이어도 명세와 운영 설정을 검증한다.

| 상태와 종료 코드 | 다음 조치 |
|---|---|
| active · 0 | `review_candidates`면 원문 후보를 검토한다. `check_symbols`면 단서, `check_discovery_budget`이면 미열거 범위를 점검한다. |
| degraded · 1 | 일부 활동 파일이 보류됐다. `check_owners`의 담당자가 개인 수집 현황에서 원천 오류를 고친다. 서버는 다음 주기에 재시도한다. |
| blocked · 2 | `code`와 `action`을 확인한다. 고정 원문 변경, 범위·명세 불일치, 소유자 차단은 운영을 멈춘다. 이전 홈과 승인을 보존하고 새 범위를 검토한 뒤 별도 홈으로 시작한다. |

**활동 폴더가 가득 찼을 때** 각 원천은 기본 1,000개 파일까지 읽는다. 허용되지 않은 확장자 등은 `scan.skipped`에만 센다. 이 중 허용 조건을 충족하고도 한도를 초과한 파일 수는 `scan.over_limit`으로 따로 보고한다. 1개라도 있으면 `degraded`, `adjust_file_limit`을 출력하고 `--once`는 1로 종료한다. 서버는 계속 감시하며, 원천별 `file_limits`의 `source`, `limit`, `eligible`, `unread`로 누락 범위를 확인할 수 있다. 초과한 상태의 결과를 전체 자료로 해석하지 않는다.

새 파일이 정렬상 앞서도 이미 색인되어 지금도 허용되는 파일을 우선한다. 기존 승인에 영향을 주지 않도록, 내보내기 대상과 보존 정책을 확인한 뒤 불필요한 자료를 다른 보관소로 옮긴다. 빈자리가 생기면 다음 주기에 누락분을 읽는다. 원천을 제거하면 해당 파일의 승인도 회수된다. 모든 파일이 필요하면 폴더를 분리하거나 자원 한도를 검토해 해당 feed에 `"max_files": 1500`처럼 설정하고 새 홈을 사용한다. 새 홈은 이전 승인을 승계하지 않는다.

운영자와 로컬 파일 시스템을 신뢰하는 단일 컴퓨터용 도구다. 사용자에게 CLI, 계정 파일, DB 접근을 부여하지 않는다. 같은 홈을 일반 서버로 병행 실행하면 운영 전용 검사가 적용되지 않는다. [회귀 검사](../tests/test_operate.py)는 `python3 -m unittest tests.test_operate`로 실행한다.
