# 👕 유니클로 가격인하 PWA

한국 유니클로 공홈의 **가격인하(세일) 상품** 중 **남성·공용**, 사이즈 **상의 L / 하의 82(32)·S·M·L 표기 하의는 M·L / 잡화 아무 사이즈** 재고가 있는 품번만 매일 **09:00 · 18:00(한국시간)** 자동으로 모아, 안드로이드 폰 홈 화면에 앱처럼 설치해 보는 웹앱(PWA)입니다.

- 상단 고정 헤더: 제목(누르면 **필터·정렬 초기화 + 맨 위로**), 최종 갱신 시각, **성별·카테고리 드롭박스 필터**, **`4910 더 싼 것만` 토글**, **정렬 토글**(`할인율 높은순 ↕` → `가격 낮은순 ↕` → `가격 높은순 ↕`, 기본 할인율 높은순, `sessionStorage` 저장)
- 맨 위 **`*특이사항`**: 전일 최종 스냅샷(`prev_day_snapshot.json`) 대비 **신규 가격인하 / 추가 인하 / 품절(내려감)** — 작은 썸네일(56px / 48px)과 함께 표시
- 각 카드는 사진·제목·가격 등 **카드 전체가 상품 링크**(`<a href>`). 별도 버튼 없음
  - 링크: `https://www.uniqlo.com/kr/ko/products/E{품번}-000/{가격그룹}?colorDisplayCode={컬러}&sizeDisplayCode={사이즈}` — 실제 재고 있는 컬러·사이즈 코드와 올바른 가격그룹(`/00`·`/01` …)
  - 표시 정보: 썸네일 · 할인율 배지 · 성별/카테고리 · 품번 · 상품명 · 인하 전(취소선) · 공홈 인하가 · 할인율 · 절약액
- **4910에서 같은 품번이 공홈 인하가보다 싸게(17% 쿠폰가 기준) 올라온 경우만** 품번 아래 작은 초록 링크 `4910 쿠폰가 ○○원` (상품명에 품번이 있는 리스팅만, 품절 제외, 최저 쿠폰가)
- **크로켓 제외 · 재고 수량 표기 없음**
- 라이트/다크 모드 자동 대응, 오프라인에서도 마지막 데이터 표시(Service Worker, `CACHE_NAME = 'uniqlo-pwa-v1'`)

## 파일 구성

| 파일 | 설명 |
|---|---|
| `index.html` | PWA 본체 (화면·필터·정렬·렌더링) |
| `manifest.json` | 앱 이름/아이콘/standalone 설정 |
| `sw.js` | Service Worker (`data.json` 네트워크 우선, 정적 파일 캐시) |
| `icon-192.png` · `icon-512.png` | 앱 아이콘 (UQ SALE) |
| `data.json` | 현재 목록 + `*특이사항` 데이터 |
| `prev_day_snapshot.json` | 전일 최종 기준 스냅샷 (18시 최종 실행에서만 갱신) |
| `price_ref.json` | 품번별 '인하 전' 가격 기준표 (2026-12-15·12-17·12-18·12-22 공홈 가격 기준으로 시드) |
| `thumbs/` | 상품 썸네일 (160×160 JPEG, 없으면 외부 이미지로 대체) |
| `scrape.py` · `requirements.txt` | 수집 스크립트와 의존성 |
| `.github/workflows/update.yml` | 09:00·18:00 KST 자동 수집 → 커밋 → GitHub Pages 배포 |

## GitHub Pages로 배포하기

1. 저장소의 **Settings → Pages → Build and deployment → Source**를 **GitHub Actions**로 선택합니다.
2. 저장소의 **Actions** 탭 → `유니클로 가격인하 자동 갱신` → **Run workflow**를 한 번 실행합니다. (1~10분)
   - 끝나면 `https://<GitHub아이디>.github.io/<저장소이름>/` 주소로 열립니다.
3. 만약 Actions 실행 중 `git push`가 권한 오류로 실패하면 **Settings → Actions → General → Workflow permissions**를 **Read and write permissions**로 바꿔 주세요.

> `.github/workflows/update.yml`은 Pickle의 GitHub 연결 권한에 `workflows` 권한이 없어 푸시가 거절될 수 있습니다. 그 경우 저장소 웹 UI에서 **Add file → Create new file**로 `.github/workflows/update.yml`을 만들고 같은 내용을 붙여넣으면 됩니다.

이후 매일 **09:00 · 18:00 KST**에 자동으로 돌아갑니다. (GitHub Actions 스케줄은 몇 분 늦게 시작될 수 있습니다)
- 09:00 실행: `data.json`만 갱신 (전일 최종 스냅샷은 어제 18:00 기준 유지)
- 18:00 실행: `data.json` 갱신 + `--finalize-day`로 `prev_day_snapshot.json`을 오늘 18:00 수집본으로 갱신
- 수동 실행 시 `finalize_day`를 켜면 18시 최종 실행처럼 스냅샷까지 갱신합니다.

## 안드로이드 '홈 화면에 추가' (3줄)

1. 크롬에서 배포 주소를 엽니다.
2. 오른쪽 위 **⋮ 메뉴 → 홈 화면에 추가**(또는 **앱 설치**) → **설치**를 누릅니다.
3. 홈 화면의 **UQ SALE** 아이콘을 눌러 앱처럼 엽니다.

## 로컬에서 테스트하기

```bash
cd uniqlo-pwa
python3 -m http.server 8000
# 브라우저에서 http://localhost:8000 열기
```

> `index.html`을 파일로 직접 열면(`file://`) 브라우저 보안 때문에 `data.json`을 못 읽습니다. 위처럼 간단한 정적 서버로 열어 주세요.

## 수동으로 수집하기

```bash
pip install -r requirements.txt
python3 scrape.py                # 09:00용: data.json만 갱신
python3 scrape.py --finalize-day # 18:00 최종용: data.json + prev_day_snapshot.json 갱신
```

- 유니클로 KR 커머스 API v5의 세일 피드(`flagCodes=discount,limitedOffer`)를 전 페이지 순회하고, 남성·공용(GU 제외) 품번의 가격그룹별 재고(`l2s?withStocks=true`)를 확인합니다.
- 상의는 `L`, 하의는 `32`·`82`(S·M·L 표기 하의는 `L`→`M`), 잡화는 재고 있는 아무 사이즈를 고르고, **실제 재고 있는 컬러·사이즈 코드 + 해당 가격그룹**으로 링크를 만듭니다.
- 4910은 브랜드관 검색 API(`query={품번}`)로 같은 품번 리스팅을 찾고, 상품 페이지의 **17% 쿠폰가**가 공홈 인하가보다 싼 경우만 `o4910`에 넣습니다.
- 유니클로 API는 짧은 시간에 몰아 부르면 403 차단을 받으므로 호출 간격(0.35초)·워커 2개로 제한합니다. `.cache/`는 로컬 재실행용 응답 캐시(30분)이며 저장소에는 올리지 않습니다.

### '인하 전' 가격에 대해

유니클로 API는 현재 세일 상품의 인하 전 가격을 제공하지 않습니다. 그래서 `price_ref.json`(품번별 기준가)과 전일 스냅샷을 함께 써서 인하 전 가격을 계산합니다.
- 전일 스냅샷에 있고 오늘 가격이 더 낮으면 → 직전 가격이 '인하 전'
- 전일과 같은 가격이면 → 전일의 '인하 전' 유지
- 새로 목록에 들어온 품번은 → `price_ref.json`의 기준가(더 비쌀 때만)
- 어느 쪽에도 없으면 '인하 전' 없이 `가격인하` 배지로만 표시하고 정렬에서는 뒤로 보냅니다.

## GitHub 없이 쓰기

이 폴더를 그대로 정적 호스팅(또는 로컬 서버)에 올려도 앱은 똑같이 동작합니다. 다만 자동 갱신은 GitHub Actions가 하므로, GitHub에 올리지 않으면 데이터 갱신은 `python3 scrape.py`를 직접 실행해야 합니다.
