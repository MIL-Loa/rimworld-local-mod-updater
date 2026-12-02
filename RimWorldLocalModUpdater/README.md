# 림월드 로컬 모드 업데이터

RimWorld의 로컬 `Mods` 폴더에 모드를 설치하고 등록한 주소의 새 배포본을 확인하는 Windows 프로그램입니다.

## 다운로드 및 실행

1. 이 저장소의 **Releases**에서 `RimWorldGitHubUpdater.zip`을 다운로드합니다.
2. ZIP 전체의 압축을 풀고 `Run-Updater.exe`를 실행합니다. Windows용 Python과 Tcl/Tk가 배포 ZIP에 포함되어 있습니다.
3. 게임 설치 폴더의 `Mods` 경로를 확인합니다. **로컬 모드 비교 → 압축파일 설치**에서 이미 받아 둔 ZIP, RAR, 7Z를 여러 개 골라 설치할 수 있습니다. RAR과 7Z를 열려면 7-Zip 또는 반디집이 필요합니다.

[자세한 사용법](README.txt)에서 다운로드 계정 연결, Google Drive 백업, 모드 복원 방법을 확인할 수 있습니다.

## 주요 기능

- GitHub, GitGud, GitLab, Codeberg 등에서 모드 배포 확인 및 일괄 설치·업데이트
- LoversLab, Google Drive, MEGA 및 지원되는 커뮤니티 게시글의 공유 파일 설치
- 등록한 모드 검색, 로컬 ZIP·RAR·7Z 설치, 설치본 백업 및 복원
- 한국어와 영어 UI 지원

## 소스 구성

- `updater.pyw`는 Python 3.14와 Tkinter를 사용하는 앱의 시작 파일입니다. Python 3.14와 Tkinter가 설치된 Windows에서는 저장소 디렉터리에서 `py -3.14 updater.pyw`로 앱을 열 수 있습니다.
- `launcher/main_windows.go`는 배포 ZIP에 포함되는 Windows 실행기의 소스입니다.
- `webview2/LoversLabWindow.cs`는 웹 로그인과 다운로드에 사용하는 WebView2 도우미의 소스입니다. 이 기능을 실행하려면 배포 ZIP에 포함된 도우미 실행 파일과 WebView2 라이브러리, 시스템의 WebView2 Runtime이 필요합니다.

Windows 실행 파일과 내장 런타임은 배포 ZIP에 들어 있습니다. 포함된 외부 구성 요소의 라이선스 고지는 각 배포본과 소스의 해당 파일에서 확인할 수 있습니다.
