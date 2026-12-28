# 1,920바이트가 0바이트로 바뀐 지점 찾기

**먼저 `gstaudiotp.c` 445행을 본다.** 역재생 입력은 1,920바이트인데 446행의 로그는 0바이트다. 입력의 시각과 플래그만 복사한 빈 버퍼에 원래 길이를 지정했다. 할당된 공간은 0바이트다. 코어가 길이 변경을 거절해도 플러그인의 체인 함수는 성공을 반환한다.

개발자가 내릴 결정은 전환 시 지켜야 할 사양에 따라 달라진다. 이전 구간을 폐기해야 한다면 플러시 순서를 확인한다. 이전 PTS를 유지한 무음 PCM이 필요하면 길이 보관 방식을 대조한다. **새 입력부터 피크가 0이면 이 수정으로 소리가 돌아오지 않는다.** 이때는 상류의 음소거 제어를 먼저 조사한다.

## 1. 플러그인에서 코어까지 네 줄을 따라간다

`gst-plugins-tizen/audiotp/src/gstaudiotp.c`의 `gst_audiotp_chain`은 346~348행에서 재생 속도가 음수이면 `send_reverse`로 들어간다. 다음은 서로 떨어진 행을 뽑은 원문이다. 행 번호는 공개 패키지 1.24.11-69 기준이다.

```c
436  MetaDataBuf = gst_buffer_new ();
444  gst_buffer_copy_into (MetaDataBuf, buf, GST_BUFFER_COPY_TIMESTAMPS | GST_BUFFER_COPY_FLAGS, 0, 0);
445  gst_buffer_set_size(MetaDataBuf, gst_buffer_get_size(buf));
449  g_queue_push_tail (audiotp->reverse, MetaDataBuf);
```

444행은 입력의 PCM 메모리를 복사하지 않는다. 445행에서 호출한 코어 함수의 반환형은 `void`다. 아래는 패치가 반영된 `gstreamer/subprojects/gstreamer/gst/gstbuffer.c` 1.24.11-40의 발췌다.

```c
1667  void
1668  gst_buffer_set_size (GstBuffer * buffer, gssize size)
1669  {
1670    gst_buffer_resize_range (buffer, 0, -1, 0, size);
1671  }
1703  bufsize = gst_buffer_get_sizes_range (buffer, idx, length, &bufoffs, &bufmax);
1717  g_return_val_if_fail (bufmax >= bufoffs + offset + size, FALSE);
```

이 실행에서 검사는 `0 >= 0 + 0 + 1920`이 된다. 내부 함수가 실패해도 1670행은 그 반환값을 전달하지 않는다. 플러그인은 446행에서 길이를 기록하고 449행에서 큐에 넣은 뒤 454행에서 `GST_FLOW_OK`를 반환한다. 따라서 성공 반환만 보면 실패를 놓친다.

## 2. 로그 한 건을 같은 빌드의 코드에 연결한다

[계측기](../showcase/probe/trace.c)가 `gst_debug_add_log_function`으로 받은 파일, 함수, 행, 범주, 수준, 객체, 메시지와 단조 시각을 저장했다. [실행 도구](../showcase/trace_probe.py)는 변형과 시험 조건별로 별도 프로세스를 실행한다. 다음은 **원본의 플러시 없는 복귀**인 `baseline / plain`만 고른 결과다. 번호는 이 실행에서 선별한 로그의 순번이다. 같은 시점의 입력과 새 메타버퍼 주소를 각각 A와 B로 줄였다.

| 순번 | 기록 위치 | 로그 발췌와 해석 |
|---:|---|---|
| 10 | gstaudiotp.c 244 | `rate: -1.000`으로 역방향 구간을 확인한다. |
| 22 | gstpad.c 4492 | `calling chainfunction &gst_audiotp_chain`. 대상은 `audiotp0:sink`, 입력 A의 PTS는 7,000ms, 크기는 1,920이다. |
| 23 | gstaudiotp.c 344 | `Input buffer : ts =0:00:07.000000000, dur=0:00:00.010000000, size=1920` |
| 24 | gstbuffer.c 865 | `new B`. 메타버퍼를 만든다. |
| 25 | gstbuffer.c 569 | `copy A to B, offset 0-0/1920`. A와 B의 역할을 확인한다. |
| 26 | gstbuffer.c 1707 | `trim B 0-1920 size:0 offs:0 max:0`. 길이 요청 1,920과 할당 한도 0이 한 줄에 있다. |
| 27 | GLib CRITICAL | `gst_buffer_resize_range: assertion 'bufmax >= bufoffs + offset + size' failed`. 원시 행 번호가 없는 검사 실패다. |
| 28 | gstaudiotp.c 446 | `Pushing into reverse queue data of size: 0`. 큐에 넣기 직전의 크기다. |
| 29 | gstpad.c 4498 | `called chainfunction &gst_audiotp_chain`과 `returned ok`가 함께 나온다. |

**왜 344행을 341행부터 읽는가.** 23번의 실제 보고 위치는 344행이다. Clang의 추상 구문 트리(AST)에서 `GST_LOG_OBJECT`가 펼쳐진 로깅 호출은 341~344행이다. 시작 행만 대조하면 첫 입력을 놓친다. [연결 코드](../tvkb/codegraph.py)는 같은 빌드에서 파일과 함수가 맞고 보고 위치가 호출 범위 안에 있는지 확인한다. 비교 가능한 형식 문자열이 있으면 고정 문구의 순서도 대조한다.

**27번의 1717행은 역추적 후보로 남긴다.** 원시 기록은 파일과 함수 필드가 비고 행은 0이다. 본문의 함수명과 검사식을 AST의 `g_return_if_fail_warning` 호출 인자와 대조해 한 곳만 남았다. 26번과 28번이 해석을 뒷받침한다. 원문 위치가 있는 로그와 구분하고 후보가 여럿이면 연결을 보류한다.

## 3. 저장된 버퍼가 실제 출력으로 넘어갔는지 확인한다

`plain`에서 역방향 입력 세 개를 넣자 큐 길이가 3이 됐다. 53번에서 속도가 1.000으로 바뀌었다. 플러그인은 새 구간 이벤트를 하류에 보내는 264행보다 먼저 257행에서 이전 버퍼를 처리한다. 출력 함수의 핵심은 다음과 같다.

```c
495  out = gst_buffer_new_and_alloc(gst_buffer_get_size(MetaDataBuf));
503  memset(out_info.data, 0, out_info.maxsize);
508  gst_buffer_set_size(out, gst_buffer_get_size(MetaDataBuf));
509  GST_BUFFER_TIMESTAMP(out) = GST_BUFFER_TIMESTAMP(MetaDataBuf);
517  ret = gst_pad_push(audiotp->srcpad, out);
```

- **58~63번**에서 0바이트를 할당했다. 61번은 512~515행의 출력 로그다. `Out buffer ts =0:00:07.020000000, dur=99:99:99.999999999, size=0`이 남았다. 62번은 다음 패드에서 같은 PTS와 크기를, 63번은 성공 반환을 기록했다. 이 실행의 하류는 시험용 GstHarness다.
- **68번과 75번**에서도 7,010ms와 7,000ms의 이전 PTS가 나왔다. 78번에 새 구간 이벤트를 하류로 보냈고, 87번에 5,000ms의 새 입력이 들어왔다. 새 PCM은 입력과 출력이 바이트 단위로 같았고 피크는 1,200이었다.
- **0바이트에는 샘플이 없다.** 길이 1,920바이트에 모든 샘플이 0인 무음과 구별한다. 위 로그의 `99:99:99.999999999`는 유효한 지속 시간이 없을 때의 표시다. 세 버퍼를 사람이 들은 무음 30ms로 환산하지 않는다.

## 4. 한 함수의 수정에서 회귀 시험을 역으로 찾는다

[대조군 생성 함수](../showcase/compare.py)는 실험 사본의 **445행**에서 입력 바이트 수만 메타버퍼의 부가 데이터로 저장한다. **495행과 508행**에서 저장한 길이로 출력 크기를 정한다. 메타버퍼 자체는 계속 0바이트다. 446행의 값만 보면 수정 효과를 놓친다. 수정본 `size_only / plain`의 55·62·69번 출력 로그와 시험기가 읽은 PCM을 함께 확인한다.

`gst_audiotp_push_silent_frame`을 기준으로 [호출 관계](../tvkb/codegraph.py)를 역방향으로 따라가면 호출자 두 곳에서 호출 지점 세 개가 나온다. [계측](../showcase/probe/trace.c)은 플러그인 오브젝트에만 `-finstrument-functions`를 사용한다. 진입 주소와 같은 실행 파일 안에 있는 호출자의 복귀 주소를 `addr2line`으로 해석한다. **함수 진입 횟수와 로그 줄 수는 각각 별도로 센다.**

| 시험 조건 | 실제 호출 지점과 횟수 | 원본 → 길이 보관 사본의 이전 PTS 출력 | CRITICAL | 추가 확인 |
|---|---|---|---:|---|
| `plain` 정방향 SEGMENT | `gst_audiotp_sink_event` 257행 3회 | 빈 버퍼 3개 → 무음 1,920바이트씩 3개 | 3 → 0 | 새 피크 1,200 유지 |
| `flush` 플러시 후 SEGMENT | 출력 함수 진입 0회 | 양쪽 모두 0개 | 3 → 0 | 새 구간 직전 큐 0개, 새 피크 1,200 |
| `muted` 플러시 후 새 입력 무음 | 출력 함수 진입 0회 | 양쪽 모두 0개 | 3 → 0 | 새 입출력 피크 모두 0 |
| `eos` 역방향 입력 직후 종료 | `gst_audiotp_sink_event` 278행 3회 | 빈 버퍼 3개 → 무음 1,920바이트씩 3개 | 3 → 0 | 큐 3개에서 0개, 하류 EOS 1건 |
| `discont` 네 번째 역방향 입력에 불연속 표시 | `gst_audiotp_chain` 408행 3회 | 빈 버퍼 3개 → 무음 1,920바이트씩 3개 | 4 → 0 | 큐 3개에서 새 입력 1개만 남음 |

두 함수를 함께 바꾼 시험이므로 길이를 저장하는 변경과 사용하는 변경의 효과를 따로 추정할 수 없다. `flush`와 `muted`에서는 출력 함수에 들어가지 않았지만 `gst_audiotp_chain`에는 각각 4회 들어갔다. 따라서 이 두 조건은 **입력 측 크기 오류와 새 PCM 보존을 검증하는 회귀 시험**으로 남긴다. 원본 `flush`의 65번은 FLUSH_STOP이고 66~68번은 큐를 비우는 분기의 로그다.

모든 조건에서 처음 세 입력은 48kHz 스테레오 S16LE 합성 PCM이다. 버퍼당 10ms, 1,920바이트다. `discont`는 6,000ms 입력 하나가 더 있어 원본의 검사 실패가 4회다. `eos`와 `discont`에는 새 정방향 입력이 없다. 피크는 미측정으로 기록했다. 두 빌드 모두 같은 세 지점에서 각각 3회 호출됐다.

**채택 보류.** 오류가 없어진 뒤에도 사양상 이전 PTS를 출력해야 하는지 판단해야 한다. 별도 [수명 대조 시험](../showcase/size-study.md)에서는 플러시가 없을 때 요소 해제까지 역방향 메타버퍼 세 개의 해제를 관측하지 못했다. 그 시험은 시스템 GStreamer 1.26.2에서 수행했다. 이번 TV 프로필 빌드에서 같은 수명 문제가 발생하는지, EOS와 DISCONT의 참조 반환이 올바른지 별도 확인한다.

### 동료에게 넘길 조사 순서

1. **입력과 출력의 길이**를 맡은 개발자는 변경 행이 속한 `gst_audiotp_chain`과 `gst_audiotp_push_silent_frame`부터 읽는다. 첫 함수에는 길이 저장, 두 번째 함수에는 할당과 크기 지정이 있다.
2. **이벤트 처리**를 맡은 개발자는 본문 변경이 없는 `gst_audiotp_sink_event`의 두 호출 지점을 확인한다. SEGMENT만 시험하면 EOS를 놓친다. DISCONT는 이벤트 함수가 아닌 체인 함수에서 발생한다.
3. **패키지 검토자**는 두 콜백을 등록한 `gst_audiotp_init`을 확인한다. 역방향 탐색은 최대 세 단계에서 멈춘다. 함수마다 대표 경로를 남기므로 같은 등록 함수로 모이는 다른 경로도 124~125행에서 직접 확인한다. 역할 설명과 시험 이름은 [사람이 작성한 설정](../examples/audiotp-code.json)에서 왔다. 코드가 바뀌면 두 사본의 차이와 시험 연결을 다시 계산한다.

## 5. 원문과 실행이 연결된 범위를 검증한다

[공개 입력](tizen-sources.md)의 루트를 기준으로 다음 세 원문을 선택했다. 아래 SHA-256은 파일 내용에 대한 값이다. 빌드 디렉터리나 도구가 달라지면 실행 파일과 AST의 해시는 달라질 수 있다.

| 패키지와 파일 | SHA-256 |
|---|---|
| gst-plugins-tizen 1.24.11-69 · `audiotp/src/gstaudiotp.c` | `278145b72177db0eb87ef321abbdb78807da2ca9700317c3d1757696e047e95e` |
| 같은 파일의 길이 보관 사본 | `f76c0fc3602dfd67f0f63a98989ae31f47f9e2fad137c0fc28e0b6034e172dfb` |
| gstreamer 1.24.11-40 · `subprojects/gstreamer/gst/gstpad.c` | `8f55fdc1211ce18bb6fe3b3df92b8af6a4ff0133b840a75bd0dd4f179828e460` |
| gstreamer 1.24.11-40 · `subprojects/gstreamer/gst/gstbuffer.c` | `3a4445940fb002a64dacd20918a9c87a3182272f99e74af5551e4f1deb78f7f1` |

- **코어 빌드**  [Linux 빌드 도구](../tools/build_lab_core.sh)는 Clang 19와 Meson으로 공개 코어와 Check를 빌드한다. `tv-profile=true`, `dlog=false`, `gst_parse=false`다. 코어의 `meson.build` 667~668행이 `TIZEN_PROFILE_TV`를 정의하고 `gstpad.c` 6305~6309행에서 작업 이름 형식을 선택한다. 4494행의 체인 호출과 1717행의 크기 검사가 TV 한정이라는 근거는 없다.
- **플러그인 빌드**  `configure.ac` 225~234행과 `Makefile.am` 12~14행에서 audiotp의 기본 포함 조건을 확인할 수 있다. 이번에는 시험기에 직접 링크해 인스턴스를 만들었다. 플러그인 사본에서 `HAVE_CONFIG_H`는 정의하지 않았고 457~474행의 `#if 0` 블록은 컴파일에서 제외됐다. 제품 이미지 설치나 동적 팩터리 선택을 시험하지 않았다.
- **실행 연결**  [선택 AST 생성기](../tools/emit_selected_ast.py)는 컴파일 명령과 오브젝트를 확인한다. [근거 결합기](../tools/code_evidence.py)는 `manifest.json`의 코어 해시와 실행 중 확인한 라이브러리 해시, 변형별 소스·헤더·오브젝트·실행 파일·AST를 검증한다. `events.json`의 순번과 시각, `hits.json`의 진입 횟수, `results.json`의 출력 측정값은 동일 변형과 모드 안에서만 대조한다.
- **동적 경계**  플러그인 124~125행은 처리기 등록이다. 코어 `gstpad.c` 4494행의 `ret = chainfunc (pad, parent, GST_BUFFER_CAST (data));`는 함수 포인터 호출이다. 22·23·29번으로 이 실행의 처리기를 좁힐 수 있지만 모든 패드에 같은 함수가 연결된다고 볼 수 없다. 다음 패드의 함수명이 주소로만 보이면 미확인으로 둔다. 주소는 한 프로세스 안에서도 재사용된다.
- **기존 탐색의 공백**  [파일명과 행 범위 탐색](13-discover.md)은 큐를 비우는 분기를 찾았지만 443~454행과 488~517행의 핵심 흐름을 놓쳤다. 이번에는 실행에서 필요했던 코어 두 파일과 플러그인 한 파일의 빌드 결과로 범위를 넓혔다. 10회 실행에서 선별한 852건 중 836건은 위치가 맞고 16건은 검사식 기반 후보다. 이 수치는 로그 연결의 내역이다. 실행 커버리지, 전체 프로젝트의 누락률이나 진단 정확도는 측정하지 않았다.

## 다시 실행하기

[고정 공개 소스](tizen-sources.md)를 준비하고 저장소 루트에서 사용하지 않은 출력 경로로 실행한다. Linux의 Clang 19와 대응하는 libclang 및 Python 바인딩, `addr2line`이 필요하다. 도구는 공개 입력과 선별한 빌드 자료를 신뢰하는 로컬 환경을 전제로 한다.

```sh
bash showcase/code_run.sh ../tizen-input ../code-lab
```

`../code-lab/evidence/report.html`에서 `baseline / plain`의 26~28번과 61번을 확인한 뒤 길이 보관 사본의 출력과 비교한다. 다른 빌드에서는 순번이 달라질 수 있으니 함수·원문 범위와 PTS도 대조한다. [시나리오 정의](../examples/audiotp-code.json)와 [계측 회귀 검사](../tests/test_trace_probe.py)를 함께 확인한다. 원시 로그의 주소와 컴파일 명령의 절대 경로는 로컬에 둔다.

## 6. 코드를 어느 수준까지 읽고 어떤 관계를 저장했나

기존 [탐색기](../tools/seed_discover.py)는 파일과 행 범위를 고르는 데 쓴다. 이 결과에는 컴파일러의 호출 정보가 없다. 새 [빌드 분석기](../tvkb/codegraph.py)는 선택한 번역 단위의 컴파일러 AST를 읽는다. 빌드에 따라 같은 파일에서도 활성화되는 분기가 달라지므로 분석 단위는 **패키지 버전, 빌드 이미지, 번역 단위, 컴파일 조건**의 조합이다. 이번에 사용한 공개 소스에는 저장된 AST가 없었다.

| 단계 | 이번에 자동으로 한 일 | 판단이 필요하거나 아직 모르는 부분 |
|---|---|---|
| 조사 범위 | 허용된 빌드에서 코어 컴파일 명령 154개 중 지정한 두 파일의 조건과 오브젝트를 대조했다. 계측기와 연결한 플러그인 원본·사본의 컴파일 명령도 기록했다. | 담당자가 재생 경계와 허용 파일, 로그 범주를 지정했다. 전 패키지에서 자동으로 문제 파일을 발굴하는 단계는 검증하지 않았다. |
| AST 생성 | 코어는 Meson의 컴파일 조건을 확인해 같은 Clang으로 별도 `-emit-ast`를 실행했다. 플러그인은 빌드 중 오브젝트와 같은 옵션으로 AST를 별도 생성했다. | 컴파일 DB 자체는 AST가 아니다. 다른 SDK, 생성 헤더, 링크 대상이나 매크로 조건이 바뀌면 해당 빌드에서 다시 생성한다. |
| 함수 정의 | 원본 파일 3개 10,280행에서 주 파일에 정의된 함수 234개를 얻었다. `gstpad.c` 128개, `gstbuffer.c` 92개, `gstaudiotp.c` 14개다. 매크로가 만든 함수도 포함한다. | 헤더에만 있는 본문이나 선택 밖 번역 단위의 정의는 제외했다. 원본 3개와 실험 사본 한 개에만 AST를 열었다. 코어 자체를 빌드한 범위는 더 크다. |
| 코드 연결 | 패키지, 파일, 컴파일러 심볼 식별자(USR)로 함수를 구분했다. 직접 호출과 지정된 API의 콜백 등록을 구별해 원본에서 358개 지점을 연결했다. | 선택 범위 밖이거나 정의가 유일하지 않은 1,445개 항목과 간접 호출 103개는 별도 보존했다. 호출 횟수나 실패율로 읽지 않는다. |
| 주요 함수 | 변경이 걸린 함수, 등록된 처리기, 역방향 경로, 공유 상태, 역할 명세, 계측 또는 위치 일치 로그에 근거가 있는 함수 19개를 골랐다. 화면에는 이들 사이의 연결 21개가 나온다. | [기능명·역할 및 API 인자 규칙](../examples/audiotp-code.json)은 사람이 지정했다. 우선순위는 변경, 콜백, 호출자, 명세, 관측된 시험 종류 순이다. 단순 반복 횟수로 기능 중요도를 정하지 않는다. |
| 변경 영향 | 변경 전후의 행을 각각 해당 버전의 함수 범위에 귀속한다. 직접 호출과 등록을 최대 3단계 역탐색하고 공유 필드는 별도로 표시한다. 시험에서 실행된 경로, 출력 지표, 보호 시험을 함께 반환한다. | 같은 구조체 필드가 반드시 같은 객체를 가리키지는 않는다. 정적 후보, 계측된 실행, 두 함수를 함께 바꾼 실험의 결과를 구분한다. 삭제·신설·함수 밖 변경은 이전 함수에 임의로 붙이지 않는다. |

### 함수에서 기능으로 가는 근거

`gst_audiotp_sink_event` 하나만 보면 어느 전환이 문제인지 알 수 없다. 시험 단계와 호출 행을 결합하면 같은 함수 안의 두 경로가 분리된다.

| 의미 | 정적 연결 | 이 실행에서 확인한 연결 |
|---|---|---|
| 입력 전송 | `gst_audiotp_init:124`가 체인 처리기를 등록 | `gstpad.c:4492` → 입력 344행 → 큐 기록 446행 → 패드 반환 4498행 |
| 역재생 종료 후 복귀 | `gst_audiotp_sink_event:257` → 무음 출력 | `plain`에서 1배속 전환 후 61·68·75번 로그와 이전 PTS 3개 |
| 스트림 종료 | 같은 함수의 278행 → 무음 출력 | `eos`에서 56·63·70번과 하류 EOS 1건 |
| 불연속 처리 | `gst_audiotp_chain:408` → 무음 출력 | `discont`에서 60·67·74번과 새 입력 1개 잔류 |
| 플러시 | 이벤트 처리기의 297~301행에서 `reverse` 큐 정리 | `flush`에서 직전 3개가 0개로 줄었고 무음 출력 함수 진입이 없었다. |
| 객체 정리 | `gst_audiotp_finalize:154`도 같은 `reverse` 필드에 접근 | 이 함수에 대한 실행 증거는 없다. 수명 시험 후보로만 둔다. |

[계측기](../showcase/probe/trace.c)는 현재 실험의 동기식 경로에서 선택한 범주와 함수만 수집한다. 시각을 정렬한 전체 시스템 로그가 아니다. [결합기](../tools/code_evidence.py)는 실행 파일과 코어 해시, 시험 조건, 순번, 시각을 확인한 뒤 같은 실행의 단계 안에서만 여러 로그를 묶는다. 예를 들어 `reverse_input`의 체인 호출과 입력을 확인하고, 같은 단계의 크기 조정·검사식·큐 기록에 시험기가 별도로 측정한 큐 길이를 붙인다. 단계를 설명하는 문구와 계측 지점은 이 시험의 규칙이다. 다른 기능은 [공통 가져오기 절차](code-index.md)를 쓰고 시험의 의미와 판정 조건을 추가해야 한다. 비동기 제품에서는 재생 세션, 스트림, 패드, 객체 세대, 버퍼 식별자 등 인과관계를 확인할 자료가 없으면 흐름을 합치지 않는다.

### 재빌드 없이 근거 검색

```bash
e=../code-lab/evidence
python3 tools/code_lookup.py "$e" flow baseline-plain
python3 tools/code_lookup.py "$e" flow baseline-plain --seq 27
python3 tools/code_lookup.py "$e" impact gst_audiotp_push_silent_frame
python3 tools/code_lookup.py "$e" impact gst_buffer_resize_range --package gstreamer --depth 2
python3 tools/code_lookup.py "$e" impact gst_audiotp_chain --variant size_only
```

화면에 없는 함수도 빌드별 `*-graph.json`에서 조회할 수 있다. 명칭이 모호하면 패키지와 파일로 좁힌다. 근거 보고서와 그래프의 해시가 다르면 중단한다. 한 빌드 안에서 함수명이 같다는 이유로 중복 후보를 선택하지 않는다.

### 개인 지식에 들어가는 시점과 권한

빌드 시연은 근거를 생성한 뒤 기존 수집기에 `activities.json`을 넘긴다. 패키지별 로그 852건, 기능 흐름 10건, 주요 함수 19건, 변경 대조 2건이 개인 기록 883건으로 들어갔다. 한 입력 파일의 한도인 64건을 넘지 않도록 분할한다. 일부 카드의 본문은 720자로 요약되므로 전체 차이와 원문은 같은 실행의 보고서에서 확인한다. 최초 수집이 오류나 누락 없이 완료되고 공유가 0건인지 검사한다.

```bash
python3 -m tvkb --home ../code-lab/private query gst_audiotp_push_silent_frame --kind change
python3 -m tvkb --home ../code-lab/private query gst_audiotp_push_silent_frame --scope team
python3 -m tvkb --home ../code-lab/private serve --port 0
```

실험용 개인 검색에서는 같은 함수명에 22건, 팀 검색에서는 0건이 나왔다. 보고서와 분석용 JSON은 권한이 있는 사용자가 로컬에서 여는 정적 사본이다. 원천 접근권 철회가 이미 내보낸 파일까지 회수할 수 없다. 원본과 AST, 로그, 보고서를 팀에 자동 배포하지 않는다. [기존 운영 절차](14-operate.md)는 허용된 활동 자료가 갱신되면 증분 수집하고 공유 승인을 받은 문구만 합성한다. 이 실험은 새 빌드를 실행할 때 새 근거 묶음과 개인 공간을 만든다. 실제 빌드 시스템의 완료 이벤트, 이력 보관 주기, 팀의 권한 서비스와는 아직 연결하지 않았다.

### A의 조사 결과를 B가 재사용할 때

[인계 회귀 시험](../tests/test_codegraph.py)의 `test_one_approved_conclusion_then_correction_removes_it`은 빌드 근거를 임시 개인 공간에 다시 넣고 두 사용자를 만든다. 아래 승인은 시험용 명시적 동작이다.

1. A가 `gst_audiotp_push_silent_frame`의 변경 대조를 읽는다. B의 원본 검색과 팀 검색에는 모두 결과가 없다.
2. A가 “gst_audiotp_push_silent_frame 변경 시 SEGMENT, EOS, DISCONT를 따로 시험한다. Linux 실험이며 실기기 미확인.” 문장만 승인한다.
3. B는 불연속 입력 문제를 조사하며 팀에서 `DISCONT`를 검색한다. 승인 문장 한 건만 보인다. 원문, 경로와 소스 발췌는 전달되지 않는다. 자신의 빌드에서 `gst_audiotp_chain`의 불연속 분기와 큐 잔량을 먼저 확인할 수 있다.
4. 시험용 사본에서 A의 변경 근거를 정정하고 다시 수집한다. 팀 검색은 0건으로 돌아가고 이전 버전의 승인은 거절된다. 기존 제품의 수정이나 실사용자의 진단 시간 단축을 입증하는 시험은 아니다.

### 회귀 시험까지 재현

Debian 13 amd64에서 도구가 없으면 [Clang 환경 스크립트](../tools/clang_lab_env.sh)와 [빌드 스크립트](../tools/build_lab_core.sh)가 지원하는 고정 버전 도구와 헤더를 검증 후 실험 폴더에 푼다. 대응하는 시스템 런타임과 기본 개발 도구가 필요하다. 웹 검사를 하려면 Playwright와 Chromium이 필요하다.

```bash
source tools/clang_lab_env.sh ../code-test-toolchain
lab=$(realpath ../code-lab)
export CC=clang-19 TVKB_EVIDENCE="$lab/evidence"
export TVKB_TIZEN_ROOT=$(realpath ../tizen-input)
export TVKB_TRACE_SOURCE="$TVKB_TIZEN_ROOT/gst-plugins-tizen/audiotp/src"
export TVKB_TRACE_CORE_BUILD="$lab/core/build"
if [ -d "$lab/core/deps" ]; then
    export PKG_CONFIG_PATH="$lab/core/deps/usr/lib/x86_64-linux-gnu/pkgconfig"
fi
python3 -m unittest discover -v
python3 tools/check_rollout.py --public-root "$TVKB_TIZEN_ROOT" --ui --out ../rollout-code
```

1,000만 행 검사는 합성 파일 집합의 선택과 변경 수집 시험이다. 실제 1,000만 행 TV 코드 전체의 AST 생성 비용, 누락률, 장애 해결 시간 단축은 측정하지 않았다.
