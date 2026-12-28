# Tizen 10.1 공개 소스에서 검증할 수 있는 것

**복귀 직후 무음이라면 먼저 해당 이미지에 어떤 오디오 요소가 들어 있고 그 실행에서 무엇이 선택됐는지 확인한다.** 공개 소스에는 `tizenaudiosink`가 있지만, 이 스냅샷에서는 TV 프로필이 해당 요소의 활성화 조건에서 빠진다. 소스 이름만으로 장치 쓰기 코드를 첫 계측 대상으로 정하면 다른 경로를 조사할 수 있다.

여기서는 GStreamer와 공개 Tizen 플러그인 모음 `gst-plugins-tizen`을 조사했다. 후자는 **TV Extension의 대응 여부가 미확인인 공개 비교 대상**이다. 이 문서의 관측 범위는 소스 패키지와 빌드 규칙이다. 제품 빌드·사내 저장소·사용자의 이전 실행 기록·TV 실기기 관측은 포함하지 않는다.

## 재현

저장소 루트에서 Linux 또는 WSL의 Python 3와 GNU patch로 실행한다. 입력 디렉터리는 저장소 밖에 둔다. 아래 명령은 최초 준비용이며 이미 두 소스 디렉터리가 있으면 그대로 사용한다.

```sh
python3 tools/fetch_tizen.py ../tizen-input
```

고정된 공개 URL 두 개에서 소스 RPM을 총 45,403,294바이트 받는다. 각 파일의 길이와 SHA-256을 확인한 뒤 임시 디렉터리에서 풀고 spec 버전과 패치 목록을 확인한다. GStreamer에는 `%patch0`부터 `%patch27`까지 순서대로 적용한다. `gst-plugins-tizen`에는 이 단계에 적용할 패치가 없다. RPM 스크립트 실행, 전체 빌드, C 파일 일괄 분석 및 모델 호출은 하지 않는다. 파일 권한과 빌드용 매니페스트 복사 등 전체 RPM 빌드 절차는 재현하지 않는다.

| 입력 디렉터리 아래 경로 | 내용 |
|---|---|
| `cache/` | 검증된 두 소스 RPM. 별도 보존하면 스냅샷이 만료돼도 같은 입력을 이용할 수 있다. |
| `gstreamer/` | 패치를 반영한 소스. 원본 spec과 패치는 하위 `srpm/`에 보존한다. |
| `gst-plugins-tizen/` | 공개 플러그인 소스와 `srpm/gst-plugins-tizen.spec` |

공개 비교용 작업공간을 따로 만든다. 초기화는 한 번만 실행한다. 아래의 근거들은 수동으로 확인한 조사 범위이고, 자동 수집 범위는 [공개 입력 설정](../examples/tizen10.1.json)의 허용 목록으로 제한된다. 서버가 출력하는 로컬 주소에서 수집 결과를 확인한다.

```sh
python3 -m tvkb --home .tvkb-public init --public-root ../tizen-input
python3 -m tvkb --home .tvkb-public serve
```

이미 소스가 있으면 덮어쓰지 않는다. 캐시만으로 새 작업 사본을 만들려면 다음과 같이 실행한다.

```sh
mkdir -p ../tizen-repeat/cache
cp ../tizen-input/cache/*.src.rpm ../tizen-repeat/cache/
python3 tools/fetch_tizen.py ../tizen-repeat --offline
```

스냅샷 URL이 사라지면 동일 해시의 보관본을 `cache/`에 넣는다. 다른 릴리스로 자동 대체하지 않는다. 새 버전을 도입할 때는 별도 입력 디렉터리와 새 출처를 등록하고, 아래 근거의 위치와 적용 조건을 재검토한다. 소스 준비 후 적재와 조회 방법은 [실행 안내](../README.md)를 따른다.

## 출처와 고정값

공개 [Tizen 10.1 Unified 소스 목록][base]의 스냅샷 ID는 `tizen-10.1-unified_20261224.062407`이다. [repomd.xml][repomd]이 가리키는 [primary.xml.gz][primary]의 패키지 크기와 SHA-256을 다운로드한 두 파일과 대조했다. VCS 값은 이 메타데이터와 각 spec의 기록이다. VCS 서버 또는 RPM 서명에 대한 별도 검증은 하지 않았다.

| 원본 | 크기(바이트) | SHA-256 |
|---|---:|---|
| [gstreamer-1.24.11-40.src.rpm][gst] | 44,725,705 | `3c467f313fa23f292a3ea016e4b5d9b1cc3da9d3a03facdfcc628ce41c08898d` |
| [gst-plugins-tizen-1.24.11-69.src.rpm][ext] | 677,589 | `5179e317830e4dbd606ab8835b59ff0e3014a362bdbc627af1b35432f6d3396a` |

- GStreamer의 VCS 기록은 `platform/upstream/gstreamer#2409f633a40855b3bbcb82d517e2fc200106c1a9`이다.
- Tizen 플러그인의 VCS 기록은 `platform/upstream/gst-plugins-tizen#b7022134c9d6bda9899877c602eee5b324c600ac`이다.

## 근거를 좁히는 순서

아래 위치는 위 버전의 압축 해제와 패치 적용 후 줄 번호다. 각 카드의 적용 범위를 검토할 때 **소스 존재 → 빌드 옵션 → 패키지 포함 → 설치 → 등록 → 실제 선택 → 해당 실행에서 관측**을 독립적으로 확인한다. 앞 단계의 근거만 확보했으면 뒤 단계는 미확인으로 남긴다.

### 1. TV 프로필에 포함되는가

| 근거 위치 | 확인한 내용과 보류할 결론 |
|---|---|
| `gst-plugins-tizen/srpm/gst-plugins-tizen.spec` 112–117, 154–185 | 프로필이 `tv`가 아니고 `mv_prj`가 `1`이 아닌 조건 안에 `--enable-tizenaudiosink`와 `%files audio`가 있다. `%package audio` 선언만으로는 파일 편입을 입증할 수 없다. |
| `gst-plugins-tizen/configure.ac` 500–509, `Makefile.am` 80–82 | 해당 옵션의 기본값은 `no`이며 조건이 참이어야 `tizenaudiosink`를 빌드 대상에 추가한다. 별도 제품 패치나 다른 구현의 존재 여부는 미확인이다. |
| `gstreamer/srpm/gstreamer.spec` 618–625, `subprojects/gstreamer/meson.build` 667–668 | 코어 빌드에서 TV 프로필이면 `tv-profile=true`를 넘기고 `TIZEN_PROFILE_TV`를 정의한다. |
| `gstreamer/subprojects/gstreamer/gst/gstelementfactory.c` 1255, 1284–1295, 1336–1357 | TV 조건부 API `gst_element_factory_get`은 팩터리가 같고 부모가 없으며 참조 수가 1이고 상태가 NULL 또는 VOID_PENDING인 요소를 재사용할 수 있다. 실제 호출이 확인되면 객체 주소 외에 세션·요청·생성 순번을 함께 기록한다. |

### 2. 실제로 이 요소를 사용한 빌드라면 무엇이 다른가

이 단계는 **조건부**다. GStreamer 근거는 `gstreamer/subprojects/gstreamer/libs/gst/base/gstbasesink.c`, 플러그인 근거는 `gst-plugins-tizen/tizenaudiosink/src/gsttizenaudiosink.c`에 있다.

| 경계 | 확인한 동작 | 첫 대조 |
|---|---|---|
| 선택과 콜백 | 플러그인 95, 235–251, 1664–1670에서 `GstBaseSink`를 직접 상속하고 render·event·change_state를 등록한다. 등록 순위는 `GST_RANK_NONE`이다. | 설치된 라이브러리와 런타임 팩터리를 대조한다. 이름이 비슷한 `GstAudioSink`의 링 버퍼 콜백을 자동 연결하지 않는다. |
| 전달 | GStreamer 3926–3964에서 동기 실패나 지각 판정에 따라 render 전에 분기한다. 단일 버퍼의 render 결과가 `GST_BASE_SINK_FLOW_DROPPED`이면 `GST_FLOW_OK`로 바꿔 폐기한다. | 동일 버퍼의 입력, 동기 결과와 render 진입을 맞춘다. |
| 복귀 | GStreamer 5739–5768에서 프리롤 대기와 비동기 전환 가능성이 있다. 플러그인 1437–1463, 1478, 1504에서 장치가 있으면 HAL START를 요청하고 실패 시 경고를 남긴다. 함수의 반환값은 부모의 상태 전환 결과다. | PLAYING 통지와 HAL 제어 응답을 따로 기록한다. |
| 초기화 | 플러그인 1333–1362, 1418에서 FLUSH_STOP 시 시작 플래그와 누적 쓰기량 등을 초기화한 뒤 부모로 전달한다. GStreamer 3335–3349, 3257–3279에서 PUSH 모드의 새 세그먼트 상태를 초기화한다. | FLUSH_STOP과 후속 SEGMENT, 첫 render의 순서를 확인한다. |
| 쓰기 | 플러그인 968–976에서 PCM 쓰기 0바이트는 오류다. 1006–1054에서 오프로드의 HAL 성공·0바이트는 대기 분기로 들어가며, 일시정지 시 쓰기를 보류하면서도 성공을 반환할 수 있다. | 협상된 모드와 요청량·반환량·장치 소비량을 따로 비교한다. |

### 3. 다른 후보도 같은 결론을 내는가

`gst-plugins-tizen/configure.ac` 225–234와 `Makefile.am` 12–14에서 `audiotp`는 기본 활성화다. 위 spec 105–126에서 TV 제외 옵션 목록에 이 요소는 없다. `audiotp/src/gstaudiotp.c` 346–353, 443–454는 역방향 재생에서 메타데이터를 큐에 보관한 뒤 성공을 반환할 수 있다. 249–264, 488–517은 TIME 세그먼트 처리 시 남은 큐의 프레임을 무음으로 내보내는 경로이고, 296–305는 FLUSH_STOP 시 큐를 비운다.

따라서 이 요소가 선택됐고 역방향 탐색 직후라면 세그먼트 속도, FLUSH_STOP, 새 세그먼트 전후의 실제 샘플을 대조한다. 단순 앱 복귀 사례에는 역방향 탐색이나 이 요소의 관여를 가정하지 않는다. 어느 후보든 실제 사용을 입증하려면 대상 이미지의 패키지·파일 목록, 빌드 옵션, 해당 실행의 등록 정보와 파이프라인 기록을 추가해야 한다.

[base]: https://download.tizen.org/snapshots/TIZEN/Tizen-10.1/Tizen-10.1-Unified/tizen-10.1-unified_20261224.062407/repos/standard/source/
[repomd]: https://download.tizen.org/snapshots/TIZEN/Tizen-10.1/Tizen-10.1-Unified/tizen-10.1-unified_20261224.062407/repos/standard/source/repodata/repomd.xml
[primary]: https://download.tizen.org/snapshots/TIZEN/Tizen-10.1/Tizen-10.1-Unified/tizen-10.1-unified_20261224.062407/repos/standard/source/repodata/9e101890a36d700fd4cc2cc82c97bc3fb8d718e3430f7150531189a0ac9e5f2f-primary.xml.gz
[gst]: https://download.tizen.org/snapshots/TIZEN/Tizen-10.1/Tizen-10.1-Unified/tizen-10.1-unified_20261224.062407/repos/standard/source/gstreamer-1.24.11-40.src.rpm
[ext]: https://download.tizen.org/snapshots/TIZEN/Tizen-10.1/Tizen-10.1-Unified/tizen-10.1-unified_20261224.062407/repos/standard/source/gst-plugins-tizen-1.24.11-69.src.rpm

## 선택 단계 · 전체 소스 패키지 목록으로 조사 범위 확인하기

**이 목록은 Tizen 10.1 Unified의 위 스냅샷에서 `standard/source` 저장소가 제공하는 전체 소스 패키지 목록이다.** 특정 TV 이미지에 무엇이 설치됐는지는 제품 이미지의 파일 목록이나 SBOM으로 따로 확인해야 한다.

두 소스 디렉터리를 준비한 다음 처음으로 `init --public-root`를 실행하기 전에 아래 명령을 추가한다. 기존 `inventory.json`은 덮어쓰지 않는다.

```sh
python3 tools/tizen_inventory.py ../tizen-input
```

[수집 도구](../tools/tizen_inventory.py)는 [공개 메타데이터][primary] 한 파일(266,133바이트)의 길이와 SHA-256을 검증하고 `../tizen-input/inventory.json`을 만든다. 캐시가 있으면 재사용한다. `--offline`을 붙이면 캐시만 사용한다. 나머지 소스 RPM은 내려받지 않는다.

이 스냅샷에서 `read_inventory`로 읽은 결과는 1,100행으로 이름 중복이 없었다. 버전에는 릴리스를 포함하며 epoch가 0이 아닐 때만 앞에 표시한다. 두 분석 대상은 메타데이터의 버전과 SRPM 해시를 고정값과 대조했다.

| 소스 패키지 | 버전 | 중복을 뺀 요구사항 이름 수 |
|---|---|---:|
| gstreamer | 1.24.11-40 | 60 |
| gst-plugins-tizen | 1.24.11-69 | 25 |

`depends`에는 RPM 메타데이터의 `rpm:requires`에 명시된 이름만 담는다. 예를 들어 `pkgconfig(gstreamer-1.0)`은 빌드에 필요한 기능 이름이다. 이를 특정 소스 패키지로 자동 연결하거나 제품의 런타임 호출로 해석하지 않는다. 요구사항의 버전 조건은 원본 메타데이터에 남는다. 요구사항 이름이 없는 58개 행에는 빈 배열을 기록한다. 이 값만으로 의존성이 전혀 없다고 결론 내릴 수 없다.
