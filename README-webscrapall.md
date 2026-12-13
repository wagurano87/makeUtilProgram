# WEBSCRAPALL

네이버 카페 **게시판(메뉴) 주소** 또는 **네이버 프리미엄콘텐츠 채널 주소** 하나를 넣으면 그 안의 글을 **처음부터 끝까지 모두** 찾아,
글마다 A4 PDF 파일 하나씩 만들어 저장하는 도구입니다. (카페 공지 글 및 미구독 유료 잠금 글은 제외합니다.)

- 저장 위치는 `WEBSCRAP` 과 똑같이 `webscrap.py` 의 `output_folder()` 를 그대로 씁니다 — 둘 다 **구글 드라이브 `내 드라이브\WEBSCRAP`** 에 저장하고, 게시판(채널)별 하위 폴더를 만듭니다. 구글 드라이브를 찾지 못할 때만 다운로드 폴더 아래 `WEBSCRAP` 을 씁니다.
- `WEBSCRAP` 과 똑같이 **원격 디버깅이 켜진 Chrome**(`open-chrome.ps1`)의 네이버 로그인 상태를 사용합니다.
- 이미 만든 글은 건너뛰므로, 중간에 멈추거나 다시 실행해도 이어서 받습니다.
- headed Chrome 에서 PDF 가 만들어지도록 CDP `Page.printToPDF` 로 인쇄합니다. (`page.pdf()` 는 headless 전용)

## 준비

`WEBSCRAP` 을 이미 설치했다면 `.venv` 를 그대로 쓰므로 아래 설치 스크립트를 한 번 실행해 `WEBSCRAPALL` 명령만
등록하면 됩니다.

```powershell
.\install-webscrapall.ps1
```

스크립트 실행 정책으로 막히면 현재 창에만 허용한 뒤 다시 실행하세요.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\install-webscrapall.ps1
```

`install-webscrapall.ps1` 는 `.venv` 가 없을 때만 만들고, `requirements.txt` 설치와 Chromium 설치를 확인한 뒤
현재 PowerShell `$PROFILE` 에 `WEBSCRAPALL` 함수를 추가합니다. Windows PowerShell 과 PowerShell 7 의 프로필은
따로이므로 쓰는 쪽에서 각각 실행하세요.

## 사용

1. Chrome 을 먼저 연다 (WEBSCRAP 과 같은 전용 프로필).

    ```powershell
    .\open-chrome.ps1
    ```

2. 열린 Chrome 에서 네이버에 로그인하고 **Chrome 을 열어 둔 채** 게시판 주소를 넣는다.

    ```powershell
    WEBSCRAPALL "https://cafe.naver.com/f-e/cafes/12345678/menus/98765"
    ```

3. 진행 상황이 글마다 출력되고, 끝나면 `완료: 저장 24개, 건너뜀 0개, 실패 0개` 처럼 요약됩니다.
   만들어진 파일 경로도 각 줄에 찍히고, 시작할 때 `저장 위치: ... [구글 드라이브(...)]` 처럼 어느 폴더에 쓰는지 함께 보여 줍니다.

프로필을 바꾸지 않고 실행하려면:

```powershell
.\.venv\Scripts\python.exe .\webscrapall.py "https://cafe.naver.com/f-e/cafes/12345678/menus/98765"
```

### 어떤 주소를 넣어도 된다

| 넣는 주소 | 동작 |
| --- | --- |
| `https://cafe.naver.com/f-e/cafes/{카페번호}/menus/{메뉴번호}` | 그 게시판 전체 (신버전) |
| `https://cafe.naver.com/ArticleList.nhn?search.clubid=…&search.menuid=…` | 그 게시판 전체 (구버전 주소) |
| `https://cafe.naver.com/{카페주소}` | 카페의 전체글 게시판 |
| 브라우저 주소창의 `?page=2` 같은 꼬리표 | 무시하고 1페이지부터 |
| `https://contents.premium.naver.com/{cp}/{채널}/contents` | 네이버 프리미엄콘텐츠 채널 전체 글 |
| `https://contents.premium.naver.com/{cp}/{채널}/contents?categoryId=…` | 프리미엄콘텐츠 특정 카테고리 전체 글 |

구버전 카페(`iframe#cafe_main`), 신버전 카페, 그리고 네이버 프리미엄콘텐츠(무한 스크롤 목록)를 모두 처리합니다.
프리미엄콘텐츠의 경우 Chrome 에 로그인된 계정이 구독 중인 유료/무료 글은 PDF 로 저장하고, 미구독 잠금 글은 건너뜁니다.

## 저장 규칙

```
내 드라이브\WEBSCRAP\중고나라_자유 주제 커뮤니티\20261208_1132917814_글 제목.pdf
```

- root: `webscrap.py` 와 같은 `output_folder()` 결과 — 구글 드라이브 `내 드라이브\WEBSCRAP`
  (`WEBSCRAP_OUTPUT_DIR`, `WEBSCRAP_DRIVE_DIR` 환경 변수로 위치를 바꿀 수 있고, `--output-dir` 이 가장 우선합니다.)
- 하위 폴더: `{카페명}_{게시판명}` (`--no-subfolder` 로 끄면 `WEBSCRAP` 바로 아래에 저장)
- 확인: `WEBSCRAPALL --where` 로 이 PC 에서 어디에 쓰는지 먼저 볼 수 있습니다.
- 파일명: `{작성일 8자리}_{글번호}_{제목}.pdf` — 제목은 80자로 줄이고 `\ / : * ? " < > |` 같은 문자를 `_` 로 바꿉니다.
- 이미 같은 글번호의 PDF 가 폴더에 있으면 건너뜁니다(`--force` 로 다시 만듦).
- PDF 에는 글 제목·작성자·본문이 들어가고, 광고·관련 글·댓글 영역은 기본으로 뺍니다(`--with-comments` 로 댓글 포함,
  `--no-clean` 으로 사이트 화면 그대로).

## 옵션

| 옵션 | 설명 |
| --- | --- |
| `--output-dir PATH` | 저장 폴더 변경 (기본 `구글 드라이브\내 드라이브\WEBSCRAP`) |
| `--where` | 저장 폴더만 확인하고 끝낸다 (`WEBSCRAP` 과 같은 결과인지 확인용) |
| `--cdp-port N` | Chrome 디버깅 포트 (기본 9222) |
| `--login` | 연결된 Chrome 에 네이버 로그인 탭을 열고, Enter 를 누르면 이어서 진행 |
| `--limit N` | 최대 N개 글만 저장 |
| `--start-page N`, `--end-page N` | 목록 페이지 범위 지정 |
| `--sort TIME` | 목록 정렬 (기본 최신순) |
| `--no-subfolder` | 게시판 하위 폴더를 만들지 않음 |
| `--force` | 이미 만든 PDF 도 다시 만듦 |
| `--dry-run` | PDF 없이 글 목록만 확인 |
| `--delay 초` | 글 사이 대기 (기본 1초) |
| `--scroll-seconds 초` | 글마다 지연 로딩 이미지를 불러오는 최대 시간 (기본 25초) |
| `--yes` | 글이 500개를 넘어도 묻지 않고 진행 |

처음 쓸 때는 목록만 먼저 확인하는 것이 좋습니다.

```powershell
WEBSCRAPALL "https://cafe.naver.com/f-e/cafes/12345678/menus/98765" --dry-run
WEBSCRAPALL "https://cafe.naver.com/f-e/cafes/12345678/menus/98765" --limit 3
```

## 문제 해결

- **"연결 가능한 Chrome이 없습니다"** — `open-chrome.ps1` 로 Chrome 을 열고 로그인한 뒤 다시 실행하세요. 평소 쓰던
  Chrome 창에는 자동으로 붙지 않습니다(Chrome 136 이상은 기본 프로필의 원격 디버깅을 막습니다).
- **"네이버 로그인이 필요합니다"** — 멤버만 볼 수 있는 카페입니다. Chrome 에서 로그인하고 다시 실행하세요.
- **"본문이 나타나지 않았습니다"** — 삭제·비공개·등업 필요 글입니다. 그 글만 실패로 세고 다음 글로 넘어갑니다.
- **PDF 가 하얗게 나온다** — `--scroll-seconds 40` 처럼 늘려 이미지 로딩 시간을 주고, `--no-clean` 으로 한 번 비교해 보세요.
- **글이 너무 많다** — `--limit`, `--start-page`, `--end-page` 로 나눠 받으세요. 이미 받은 글은 건너뜁니다.
- **`WEBSCRAPALL` 은 로컬(다운로드)에, `WEBSCRAP` 은 드라이브에 저장된다면** — `WEBSCRAP --where` 와 `WEBSCRAPALL --where` 를 실행해 두 결과를 비교하세요. 두 명령 모두 `output_folder()` 하나로 위치를 정하므로 **같은 경로가 나와야 합니다.** 구글 드라이브 데스크톱이 꺼져 있거나 경로를 찾지 못해 "다운로드 폴더 (구글 드라이브를 찾지 못함)" 로 나오면,
  `$env:WEBSCRAP_DRIVE_DIR = 'C:\Users\<이름>\Google Drive\내 드라이브'` 처럼 위치를 지정한 뒤 다시 실행하세요. (PowerShell 창을 새로 열면 이 값은 사라집니다.)
  예전에 다운로드 폴더에 받아 둔 PDF 는 드라이브의 `WEBSCRAP` 으로 옮겨 두면 이어집니다 — 이미 받은 글은 글번호로 찾아 건너뜁니다.

## Linux 에서 검증

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
PLAYWRIGHT_BROWSERS_PATH=0 .venv/bin/python -m playwright install chromium
.venv/bin/python -m unittest test_webscrapall -v          # 목록 파싱·파일명·건너뛰기 단위 테스트
.venv/bin/python webscrapall.py "https://cafe.naver.com/f-e/cafes/12345678/menus/98765" \
    --output-dir /tmp/webscrapall
```

Linux 에서는 원격 디버깅 Chrome 이 없으므로 멤버 전용 카페는 열리지 않을 수 있습니다. 공개 카페로 동작을 확인하세요.

## 보안 및 공유

- PDF 에는 카페 글 내용과 작성자 정보가 들어 있습니다. 본인 보관용으로만 쓰고 함부로 공유하지 마세요.
- Chrome 프로필(로그인 쿠키)과 `.env` 는 저장소에 올리지 마세요. `.gitignore` 에 들어 있습니다.
- 글 내용의 저작권과 카페 이용 약관을 확인하고, 개인 보관 범위에서 사용하세요.
- 원격 디버깅 포트(9222)는 `127.0.0.1` 에서만 쓰고 외부에 열지 마세요.
