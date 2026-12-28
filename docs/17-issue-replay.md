# GStreamer #4458을 수정하기 전이라면 어디를 볼까

**첫 실험은 같은 두 형식의 순서만 바꾸는 것이다.** 수정 전 `gstwebrtcbin.c:4782` 직전의 `answer_caps`와 호출 직후 SDP의 형식 목록을 함께 남긴다. 호출 전에 하나뿐이면 상류의 코덱 선호와 교집합을 조사한다. 두 개를 넘겼는데 첫 번째만 남으면 호출 방식을 먼저 조사한다.

이슈의 근거는 Tizen 10.1 공개 GStreamer 1.24.11-40에 포함된 `0023-webrtcbin-Include-all-accepted-media-formats-in-SDP-.patch` 3~10행이다. `Fixes #4458`, [머지 요청 !9117](https://gitlab.freedesktop.org/gstreamer/gstreamer/-/merge_requests/9117)과 원 커밋 `189d33015da7851108905dc869009e1393452918`이 적혀 있다. 원 제보 본문은 확보하지 못했다. 질문은 그 설명을 바탕으로 재구성했다. 패치가 반영된 Tizen 제품에서 새 결함이 발견됐다고 해석하지 않는다.

## 같은 자료에서 추론 규칙만 제거한 비교

세 파일, 코드 발췌, 직접 관계 13개와 조사 목표가 두 조건에 동일하게 들어간다. OFF는 직접 관계를 조회한다. ON은 [네 가지 규칙](../examples/collection-rules.json)을 추가로 적용한다. 외부 검색이나 모델 호출은 없다.

| 질문 | 규칙 OFF에서 직접 보이는 근거 | 규칙 ON이 추가로 제안한 조사 |
|---|---|---|
| 두 번째 형식이 어디서 빠질 수 있나? | 응답 작성 함수는 4774~4780행에서 항목을 손질하고 루프가 끝난 4782행에서 전체를 한 번 전달한다. 변환 함수는 3851행에서 0번을 읽는다. | 4782행 직전의 항목 개수가 여러 개인 경우에만 단일 변환을 누락 후보로 남긴다. |
| 공통 API를 고칠까? | 같은 API를 호출하는 3632행은 구조체를 매번 새로 묶어 루프 안에서 하나씩 보낸다. 바로 위 주석에도 이유가 있다. | 이 호출부를 대조 경로로 선택한다. 공통 API의 동작을 바꾸기 전에 입력을 나눠 주는 시험을 한다. |
| 특정 형식이 거부되는 걸까? | 4680·4745행에 코덱 교집합 연산이 있다. 실제 입력의 개수는 소스만으로 알 수 없다. | 순서를 바꿔도 같은 형식만 남으면 형식별 필터를 확인한다. 첫 위치를 따라 남는 형식이 바뀌면 순서 의존 가설을 지지한다. |

수정 전 `gstsdpmessage.c`의 Clang AST에서 `gst_sdp_media_set_media_from_caps` 함수의 범위와 호출 지점을 읽고, 3851행의 구조체에서 3865행의 payload와 3869~3870행의 형식 추가로 이어지는 표현을 소스와 대조했다. 호출자 `gstwebrtcbin.c`는 두 호출부와 반복문을 원문 패턴으로 확인했다. 전체 WebRTC 모듈의 AST나 동적 실행을 추정하지 않았다. 다중 형식을 유지하려는 목표, 조사 대상 API, 소스 패턴과 설명 문구는 사람이 설정했다.

**이 사례에서는 규칙이 없어도 기존 주석으로 단서를 찾을 수 있다.** 측정한 차이는 조사 후보·비교 경로·실험을 관계와 적용 조건에서 자동으로 도출하는지다. 일반 검색이나 개발자보다 빠르거나 정확하다는 비교 결과는 없다. 해결 기록을 보고 설계한 회고 실험이다.

## 사후 대조

동일한 Linux GStreamer 1.24.11 코어와 복원한 SDP 구현을 사용했다. 합성한 OPUS(103)와 TELEPHONE-EVENT(117)의 입력 순서만 바꿨다. 다른 조건으로는 같은 구버전 API를 한 구조체씩 호출했다. 두 호출 방식 모두 성공을 반환했다.

| 입력 | 구버전 묶음 한 번 | 구버전 단건 반복 | 패치 적용본의 기존 API 한 번 | 패치 적용본의 새 API 반복 |
|---|---|---|---|---|
| 103, 117 | 103 | 103, 117 | 103 | 103, 117 |
| 117, 103 | 117 | 117, 103 | 117 | 117, 103 |

단건 반복은 `gst_caps_copy_nth`로 호출부의 핵심 방식만 재현했다. 실제 수정은 Patch21에서 API를 추가하고 Patch22에서 허용 형식을 순회한다. RTX·RED·ULPFEC에는 별도 처리가 있고 encoding-name 누락을 건너뛰는 변경은 이후 Patch25에 속한다. 이 실험은 SDP 함수만 검증했다. 장치와 상대 피어, 실제 WebRTC 연결, 다른 형식의 정책은 미검증이다.

## 실행 및 검증

Linux, Python 3.11 이상, Clang 19와 같은 버전의 libclang 및 Python 바인딩, GNU patch와 GLib 개발 환경을 사용한다. [공개 입력 안내](tizen-sources.md)를 참고한다. 입력과 출력은 저장소 밖에 둔다.

```bash
# 공개 입력이 없을 때 한 번 실행
python3 tools/fetch_tizen.py ../tizen-input
# 새 출력 폴더에 코어부터 빌드
bash showcase/issue_run.sh ../tizen-input ../issue-lab
# 기존 코드 분석 실험의 코어를 쓰는 경우 위 줄 대신 아래 명령 사용
# bash showcase/issue_run.sh ../tizen-input ../issue-lab ../code-lab/core/build
TVKB_ISSUE_DIR=../issue-lab python3 -m unittest tests.test_issue_advice -v
```

1. [복원기](../tools/issue_snapshot.py)가 SRPM과 spec을 확인하고 세 대상 파일에 한해 Patch27에서 Patch21까지 역적용한다. 정방향 재적용 후 원본 해시와 일치해야 한다. 같은 머지 요청의 선행 API도 빠진 Patch20 직후다. 패치 순서를 이용해 세 파일만 복원했으므로 과거 전체 SDK와 동일하다는 보장은 없다.
2. [조사 도구](../tools/issue_advice.py)는 복원한 파일, 선택한 SDP AST, 명시된 규칙만 읽는다. `investigation.md`에 조사 순서, `investigation.json`에 두 입력 해시와 단계별 추론 근거를 기록한다. 운영체제 수준에서 격리한 환경은 아니다.
3. [실행 도구](../tools/sdp_probe.py)가 [작은 C 프로그램](../showcase/probe/sdp.c)을 두 버전으로 컴파일한다. PButils에서는 필요한 codec-utils 헤더만 가져오고 미사용 코드를 링크에서 제외한다. `test.json`에 순서별 출력과 상태를 남긴다.
4. 조사 결과의 해시를 다시 확인하고 [사후 검증기](../tools/issue_4458.py)가 해결 패치를 열어 `patch-review.json`을 만든다. `comparison.html`에서 두 열과 검증 결과를 함께 본다. 평가 자료는 조사 입력에 넣지 않는다.
