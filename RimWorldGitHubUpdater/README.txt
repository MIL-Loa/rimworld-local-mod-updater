림월드 로컬 모드 업데이터
============================

기본 언어는 한국어입니다. [설정]의 [언어 / Language]에서 English를 선택하고 [적용]을 누르세요.
For English, open [설정] (Settings), select English under [언어 / Language], and click [적용] (Apply).

빠른 사용법
-----------
• 기존 사용자는 새 폴더에 전체 압축을 풀고 이전 폴더의 UserData만 복사한 뒤 Run-Updater.cmd를 실행합니다.
• 주소 입력 후 Enter로 등록합니다. Ctrl+F로 검색하고 F5로 전체 새로고침합니다.
  [일괄 설치·업데이트]는 필터와 관계없이 연결된 Git 주소 전체에 적용합니다.
  현재 목록에서 원하는 모드만 처리하려면 [등록한 주소] 탭 오른쪽의 파란색 [선택 설치·업데이트]를 누릅니다.
  업데이트 가능한 모드가 먼저 표시됩니다. 최신 정보를 확인하려면 [상태 새로고침]을 누릅니다.
  [업데이트만 선택] 또는 [미설치만 선택]은 기존 선택을 해당 그룹으로 바꿉니다.
  행을 누르면 파란색 체크 표시가 켜지거나 꺼집니다. [선택한 모드만 보기]에서 대상을 검토한 뒤 [선택 실행]을 누르세요.
  고정한 주소, 수동 선택이 필요한 항목, 검사에서 변경이 확인된 설치본은 일괄 교체하지 않습니다.
• 검색창 오른쪽의 [조회 실패 재확인]과 [설치 실패 재시도]에는 실패 건수가 표시됩니다.
  검색이나 필터와 관계없이 등록한 주소 전체에서 해당 유형의 실패 항목을 다시 처리합니다.
  상단에서 [설치 파일 검사], [호환성·중복 검사], [백업 용량·정리], [작업 기록]을 바로 열 수 있습니다.
  일괄 진행률은 처리한 항목 수 기준입니다. 개별 다운로드는 받은 바이트를 기준으로 합니다.
  취소는 다음 진행 확인 시 적용됩니다. 파일 교체가 시작됐으면 현재 작업을 끝낸 뒤 중단합니다.
• 주소를 눌러 버전 고정, 한 곳만 새로고침, 원본 비교와 재설치를 할 수 있습니다.
  고정해도 새 버전이 표시되며 직접 업데이트할 수 있습니다.
  GitHub·GitLab·GitGud 커밋 기록이 있으면 [업데이트 내역]에서 변경된 파일과 커밋을 확인합니다.
  서버 제한에 따라 일부 기록만 표시될 수 있습니다.
• [배포 버전 일치]는 저장된 버전과 배포 기록을 비교한 결과입니다. [설치 파일 검사]는 따로 실행합니다.
  새로 설치한 파일은 SHA-256을 기록합니다. 변경, 추가, 누락이 있으면 표시하고 직접 복구할 수 있습니다.
  검사 결과는 이번 실행에만 유지됩니다. 검사 전에도 일괄 교체를 막으려면 버전을 고정하세요.
  예전 설치본에 검사 기록이 없으면 [원본 비교·재설치]를 사용하세요. 직접 수정한 파일은 백업으로 이동합니다.
  로컬 모드 비교 탭에서도 모드를 우클릭하여 압축파일과 비교하거나 재설치할 수 있습니다.
  Git 주소에 직접 적용한 ZIP과 현재 원격 배포본이 일치하면 일괄 실행에서 버전 기록을 다시 연결합니다.
• 호환성 검사는 Mods, Data, 같은 Steam 라이브러리의 Workshop 폴더를 확인합니다.
  활성 모드만 검사하는 기능은 아닙니다. About.xml의 선언과 실제 게임 동작은 다를 수 있습니다.
• [설정]의 [로컬 관리]에서 시작 시 자동 정리를 켤 수 있습니다. 기본은 꺼짐입니다.
  기본 보존 범위는 모드당 최근 3개 및 30일 이내입니다. 두 조건을 모두 벗어난 완료된 백업만 영구 삭제합니다.
  자동 정리는 마지막 백업, 별도 저장한 폴더, Google Drive에 적용되지 않습니다.

주소 자동 탐색
--------------
• [로컬 모드 비교]의 [자동 탐색]은 AI 키 없이도 사용할 수 있습니다.
  기존 설치 정보와 About.xml을 살피고 GitHub·GitLab·GitGud에 이름과 식별자로 검색합니다.
  원격 About.xml의 packageId가 일치하는 후보가 한 곳으로 좁혀질 때만 등록합니다.
  탐색은 설치를 실행하지 않습니다. 식별자 일치만으로 게시자를 보증할 수 없으니 설치 전 주소를 확인하세요.
• [설정]의 [주소 자동 탐색]에서 시작 시 자동 등록과 AI 사용을 각각 켭니다. 기본은 둘 다 꺼짐입니다.
  시작 시 탐색 중에도 다른 작업을 할 수 있습니다. 로컬 탭에서 [탐색 중지]를 누를 수 있습니다.
  AI만 켜면 직접 탐색할 때만 호출합니다. 두 옵션을 켜면 시작할 때도 비용이 발생할 수 있습니다.
  [검색 실패 시 AI 사용]을 켜고 키를 붙여넣으세요. 제공사를 구분할 수 있으면 모델 목록을 가져옵니다.
  형식이 비슷한 키는 제공사를 직접 선택합니다. 여러 업체에 키를 돌려 보내지 않습니다.
  [모델] 목록에서 사용할 모델을 고르고 [적용]을 누르세요. 목록이 길면 [모델 검색]에 일부만 입력해 보세요.
  모델 조회는 생성 요청을 보내지 않습니다. 서버에 따라 전체 공개 목록을 반환할 수도 있습니다.
  텍스트 생성에 부적합한 모델은 가능한 범위에서 제외합니다. 계정별 권한과 한도는 실제 요청 시 달라질 수 있습니다.
  [모델 조회]로 목록을 다시 불러올 수 있습니다. 목록을 제공하지 않는 서버는 모델 ID 입력이 필요할 수 있습니다.
  키는 제공사와 기본 주소에 맞춰 별도로 저장합니다. [키 삭제]는 현재 선택한 연결에만 적용합니다.
  기존 OpenAI 키와 모델은 유지합니다. 다른 기기에서는 해당 기기에 사용할 키를 새로 등록하세요.
• OpenAI, Google Gemini, Anthropic Claude, OpenRouter, DeepSeek, xAI, Groq, Mistral, Cohere,
  Cerebras, Upstage, Z.ai, Qwen(싱가포르), Together, Fireworks, NVIDIA, Hugging Face를 선택할 수 있습니다.
  Ollama 또는 LM Studio는 로컬 서버를 먼저 시작합니다. 인증 설정에 따라 키를 생략할 수 있습니다.
  [직접 연결]에서 OpenAI Chat, Responses, Azure OpenAI v1, Anthropic Messages, Gemini 형식을 고를 수 있습니다.
  신뢰하는 서버의 API 기본 주소를 입력하세요. 예를 들어 https://example.com/v1 또는 http://127.0.0.1:1234/v1 형식입니다.
  /models 등 개별 요청 경로나 키를 기본 주소에 넣지 마세요. 외부 서버는 HTTPS 주소만 허용합니다.
  서버에 맞게 주소와 키를 입력한 뒤 [모델 조회]를 누르세요. 자체 인증·요청 규격은 별도 연동이 필요합니다.
• AI를 켰을 때만 검색어 요청을 보냅니다.
  미해결 항목의 이름과 packageId만 한 번에 최대 10건, 탐색당 최대 1회 요청합니다.
  모델은 검색어만 제안합니다. 반환된 주소로 직접 이동하거나 다운로드하지 않습니다.
  미해결 항목이 더 있으면 다음 탐색에서 처리합니다. 검색어는 7일간 재사용합니다.
  이미 전송된 요청은 취소해도 비용이 발생할 수 있습니다. 표시된 토큰은 응답으로 확인된 사용량입니다.
  키는 Windows 사용자 계정으로 보호하여 LocalAppData의 RimWorldGitHubUpdater/Discovery에 둡니다.
  탐색 설정과 키, 검색어 캐시는 UserData 및 Drive 백업에서 제외됩니다. 등록된 주소는 기존 백업에 포함됩니다.

Quick guide
-----------
Extract to a new folder, copy only UserData from the old version, and run Run-Updater.cmd.
Press Enter to register, Ctrl+F to search, and F5 to refresh. Batch covers all eligible Git entries.
Click Select & update next to Batch Install & Update to choose mods from the current view.
The retry buttons beside search show failure counts and cover all registered entries, including filtered-out mods.
Use the top bar for file verification, compatibility checks, backup cleanup and activity history.
Updates appear first. Click Refresh status to check the latest versions. Updates only and Missing only replace the selection.
Click a row to toggle its blue check. Use Show selected only to review your choices before clicking Run selected.
Click an address for pinning, change history and comparison. Right-click a local mod to compare with an archive.
Version matches compares version records. Run Verify files for actual file changes. Older installs need a baseline.
Changed items detected this session are protected in batch. Pin a mod for lasting protection.
Automatic cleanup is off by default. If enabled, it permanently removes backups outside both retention limits.
Find all uses public Git queries. Optional AI suggestions use titles and IDs of up to ten unresolved mods
in one call per scan. Startup discovery and AI are both off by default. Enabling both can incur charges at startup.
In Settings > Find sources, paste a key. Pick a provider if the prefix is ambiguous. Choose a text model and Apply.
List models refreshes the catalog without generating text. Some services show public models regardless of access.
Custom connections need a trusted API base URL. Only local servers may use HTTP. Keys are saved per connection.
Only a unique packageId match is registered. Check the publisher before installing.

실행
----
1. 새 빈 폴더에 ZIP 전체를 풀고 Run-Updater.cmd를 더블클릭합니다.
   Windows x64와 ARM64에서 별도 Python 설치 없이 실행됩니다.
   포함된 Python 3.14와 Tcl/Tk는 runtime 안에 있습니다.
   실행용 CMD는 CPU에 맞는 Python으로 updater.pyw를 엽니다.
   시작 시 SHA256SUMS.txt로 배포 파일을 비교합니다. UserData는 검사 대상에서 제외합니다.
   이 검사는 누락과 변경을 확인합니다. 게시자 인증이나 악성코드 검사를 대신하지 않습니다.
   파일이 변경되었다는 경고가 뜨면 기존 폴더에 덮어쓰지 말고 원본과 출처를 확인하세요.
   공유할 때는 사용 전 배포 ZIP을 사용하고, UserData나 계정 프로필을 넣지 마세요.
2. RAR 또는 7z를 사용할 때는
   7-Zip 또는 반디집 중 하나가 필요합니다. 기본 설치 위치와 Windows PATH에서
   7z.exe 또는 bz.exe를 찾습니다. 둘 다 설치돼 있으면 7-Zip을 먼저 사용합니다.
   7-Zip: https://www.7-zip.org/
   반디집: https://kr.bandisoft.com/bandizip/
3. 림월드 Mods 폴더를 확인합니다. Steam 설치 경로에서 찾아 표시합니다.
   다른 곳에 설치했다면 [폴더 선택]을 누르세요.
   예: D:\SteamLibrary\steamapps\common\RimWorld\Mods
4. Git 저장소, LoversLab, 구글 드라이브 또는 MEGA 파일 주소를 입력하고
   [주소 등록]을 누르세요.
   https://github.com/제작자/저장소
   https://gitgud.io/제작자/저장소
   https://gitlab.com/그룹/하위그룹/저장소
   https://codeberg.org/제작자/저장소
   https://www.loverslab.com/files/file/12345-mod-name/
   GitHub, GitGud, GitLab, Codeberg에서는 릴리스 페이지 링크도 등록할 수 있습니다.

로컬 압축파일 설치
------------------
1. 림월드 Mods 폴더를 지정한 뒤 [로컬 모드 비교] 탭을 엽니다.
2. [압축파일 설치]를 누르고 ZIP, RAR, 7Z 파일을 하나 이상 선택하세요.
   주소를 등록하지 않아도 Mods 폴더에 설치한 뒤 로컬 목록을 새로고침합니다.
   RAR과 7Z를 열려면 7-Zip 또는 반디집이 필요합니다.
3. 같은 packageId의 모드가 이미 설치되어 있으면 건너뜁니다. 원본 압축파일은 보관됩니다.

경로가 긴 모드
--------------
압축 해제, 설치용 복사, 백업 복원 및 임시 파일 정리에 Windows 긴 경로를 사용합니다.
새로 설치하는 모드의 파일 경로가 260자 이상이면 가능한 범위에서 Mods 바로 아래의
폴더 이름을 줄입니다. 모드 내부 파일명과 폴더 구조, packageId는 그대로 유지합니다.
기존 모드를 업데이트할 때는 현재 설치 폴더 이름을 유지합니다.
내부 경로 자체가 너무 길면 게임이나 탐색기에서 일부 파일을 열지 못할 수 있습니다.
이 경우 Steam의 저장 공간 설정에서 더 짧은 라이브러리 경로로 게임을 옮겨 보세요.

새 버전으로 설정 옮기기
----------------------
프로그램 폴더의 UserData 폴더에 등록 주소, Mods 경로, 연결된 packageId 및
마지막 다운로드 기록이 저장됩니다. [설정] → [설정 폴더 열기]로 위치를 확인할 수 있습니다.
1. 기존 프로그램을 닫습니다.
2. 기존 프로그램 폴더의 UserData만 새 버전의 Run-Updater.cmd 옆에 복사합니다.
3. 새 버전의 Run-Updater.cmd를 실행합니다.

UserData가 없던 이전 버전은 같은 PC에서 처음 실행할 때
%LOCALAPPDATA%\RimWorldGitHubUpdater\settings.json을 자동으로 가져옵니다.
PC를 옮기는 경우에는 그 파일을 새 폴더의 UserData\settings.json에 넣어도 됩니다.
이미 옮긴 UserData\settings.json이 있으면 그 설정을 우선 읽습니다.

등록한 주소
-----------
• [등록 모드 검색]에 모드 이름, 주소 또는 packageId 일부를 입력하면 목록이 바로 좁혀집니다.
  [검색 초기화]를 누르면 전체 목록이 다시 표시됩니다.
• 목록의 파란색 주소를 눌러 [브라우저로 이동하기]를 선택하면 기본 브라우저에서
  해당 저장소나 파일 페이지가 열립니다. Git 저장소의 연결을 다시 검사하려면
  같은 메뉴에서 [모드 연결 다시 확인]을 선택하세요.
• Git 주소는 도메인과 전체 그룹/프로젝트 경로로 구분합니다. 같은 프로젝트의
  브랜치나 릴리스 페이지는 같은 주소로 처리합니다. 연결을 확인하지 못했던
  주소를 다시 등록하면 압축 파일 확인을 재시도합니다.
• 앱을 열면 등록된 GitGud 공개 저장소의 최신 커밋을 백그라운드에서 확인합니다.
  모드 파일을 내려받거나 계정에 로그인하지 않습니다. 다른 서비스는 [최신 날짜 확인]으로 갱신합니다.
  GitGud 브랜치와 커밋 조회 결과가 다르면 이력의 첫 커밋으로 대조합니다.
  확인할 수 없는 경우 이전 기록과 조회 실패를 표시합니다. 잠시 후 [최신 날짜 확인]으로 재시도하세요.
  [업데이트 가능]이 목록 위에, [배포 버전 일치]가 아래에 표시됩니다.
• 마지막 다운로드는 이 앱에서 압축 파일 설치나 설치본 교체가 성공한 시각입니다.
  Git에서는 master 브랜치의 최신 커밋을 우선 사용합니다. master가 없으면
  main 등 저장소에 설정된 기본 브랜치를 확인합니다. 두 브랜치 모두 찾지
  못한 경우 정식 릴리스를 확인하며, GitGud와 GitLab에서는 태그도 확인합니다.
  최근 업데이트 열에 출처와 날짜가 표시됩니다. 표시는 PC 시간대 기준입니다.
• 림월드를 종료한 뒤 각 행 오른쪽의 버튼을 누르세요. 설치본이 없으면
  [다운로드 및 설치]로 로컬 Mods에 추가하고, 설치본이 있으면
  [다운로드 및 업데이트]로 백업한 뒤 교체합니다. Git 저장소는 버튼을 누를 때
  브랜치를 다시 확인합니다. 같은 커밋이 이미 설치되어 있으면 다시 받지 않습니다.
• [일괄 설치·업데이트]를 누르면 등록한 주소의 최신 배포를 확인하고, 설치본이
  없는 모드와 업데이터가 구버전으로 확인한 모드를 순서대로 처리합니다.
  업데이트 전에는 기존 설치본을 백업합니다. 파일을 직접 골라야 하거나 설치본의
  버전을 확인할 수 없는 항목은 요약에서 확인할 수 있습니다.
• 브랜치에서 확인한 커밋의 저장소 ZIP을 받습니다. 정식 릴리스를 사용하는 경우
  ZIP, RAR, 7z 배포 파일을 고를 수 있습니다. 해당 릴리스에 지원하는 배포 파일이
  없으면 릴리스 또는 태그의 저장소 ZIP을 받습니다.

GitGud API 조회 또는 다운로드가 막힌 경우
--------------------------------------------
GitGud 조회 오류는 [조회 실패 재확인]으로 재시도할 수 있습니다. 다운로드를 거부하면
주소 메뉴의 [브라우저 / 파일 적용]에서 [브라우저에서 열기]로
저장소를 연 뒤, master 또는 기본 브랜치를 고르고 Code 메뉴에서 ZIP을
받으세요. 릴리스 파일이 필요한 모드는 해당 릴리스에서 받을 수 있습니다.
다운로드가 끝나면 [받은 파일 선택]을 누르세요. 웹페이지에 로그인이나
다운로드 권한이 필요하면 해당 사이트에서 정상적으로 확인해야 합니다.

압축 파일의 packageId를 검사한 다음 신규 설치 또는 백업 후 업데이트를 진행합니다.
API 조회가 다시 되면 [최신 날짜 확인]으로 배포 날짜와 자동 다운로드 경로를
새로 확인할 수 있습니다.

다운로드 요청에서 HTTP 406 또는 415가 나올 경우
----------------------------------------------
받을 수 있는 형식을 넓혀 한 번 더 요청합니다. 그래도 서버가 요청을 거부하면
해당 행에서 [브라우저 / 파일 적용]을 이용할 수 있습니다. 일괄 작업에서
실패한 항목도 결과를 닫고 해당 행에서 개별 적용할 수 있습니다.

Google Drive의 UserData 백업
----------------------------
1. https://console.cloud.google.com/ 에서 프로젝트를 만들고 Google Drive API를 사용 설정합니다.
2. Google Auth Platform에서 동의 화면을 설정하고, OAuth 클라이언트의 앱 유형을
   [데스크톱 앱]으로 선택해 JSON을 다운로드합니다. 외부 앱이 테스트 상태라면
   연결할 계정을 테스트 사용자에 추가하세요. 테스트 상태의 Google Drive 로그인은
   7일 뒤 만료될 수 있으므로 계속 사용할 경우 게시 상태를 확인하세요.
3. 업데이터의 [설정] → [Google 계정 연결]에서 그 JSON을 고릅니다.
   브라우저에서 사용할 Google 계정으로 로그인하고 백업 파일 접근을 승인합니다.
4. [지금 UserData 백업]을 누르면 내 Drive의 RimWorldGitHubUpdater UserData 폴더에 설정 ZIP을
   날짜별로 보관합니다. [새 주소를 등록할 때 UserData 자동 백업]은 설정에서
   켜거나 끌 수 있습니다. 기본값은 꺼짐입니다.
5. 다른 PC에서도 같은 OAuth 클라이언트 JSON과 같은 Google 계정으로 연결한 뒤
   [UserData 백업 ZIP 내려받기] 또는 [UserData 복원]에서 날짜를 고릅니다. 복원 전에 현재
   settings.json을 로컬 RestoreBackups 폴더에 복사하고 현재 PC의 유효한 Mods 경로를 우선 사용합니다.

백업 ZIP에는 업데이터의 UserData/settings.json이 들어 있습니다. 모드 파일이나 세이브는
포함되지 않습니다. Google 연동 정보와 자동 백업 설정은 이 PC의 Windows 사용자 폴더에
암호화해 보관하고, ZIP에는 넣지 않습니다. 공유 URL에 포함된 MEGA 키는 URL과 함께 백업됩니다.

Google Drive의 모드 원본 파일 백업
----------------------------------
[Git 출처가 아닌 모드의 원본 파일 자동 백업]을 켜면 LoversLab, Google Drive, MEGA,
커뮤니티 게시글(전통 이미지 포함)의 모드 원본을 설치·업데이트 후
RimWorldGitHubUpdater Mod Backups 폴더에 저장합니다. Git 저장소 출처는 제외합니다.
UserData 백업은 이 옵션과 별개이며 Git 주소를 포함한 등록 주소도 보관합니다.

MEGA 공유 모드 파일
-------------------
1. 복호화 키가 포함된 개별 파일 공유 링크를 등록합니다.
   예: https://mega.nz/file/파일ID#복호화키
2. 주소 행에서 [다운로드 및 적용]을 누릅니다. 공식 MEGAcmd가 설치돼 있으면
   자동으로 받습니다. 설치 위치는 보통 %LOCALAPPDATA%\MEGAcmd입니다.
   전용 MEGA 창을 열었다면 그 창에서 브라우저 다운로드를 누르세요. 받은 파일은
   모드로 검증한 뒤 설치하거나 백업 후 업데이트합니다.
   이미 받은 파일은 [받은 파일 선택]으로 적용할 수 있습니다.

MEGA 공유 링크의 복호화 키는 주소의 일부로 UserData에 저장됩니다. 공유하기 전에
해당 주소와 키를 함께 전달해도 되는지 확인하세요.

구글 드라이브 모드 파일
------------------------
1. 개별 ZIP, 7z, RAR 또는 모드 압축 데이터가 들어 있는 파일의 공유 링크를 등록합니다.
2. 주소 행의 작업 버튼을 누른 뒤 [다운로드 및 적용]을 누릅니다. 공개 파일은
   로그인 없이 받을 수 있습니다. 권한이 필요한 파일은 [Google 계정 연결 후 다시 받기]에서
   열린 브라우저에서 직접 로그인한 다음 그 창을 닫으면 다시 시도합니다.
3. 구글 드라이브가 다운로드 확인 화면을 표시하면 [전용 브라우저에서 다운로드 확인하기]를
   선택하세요. 내려받은 파일은 검사 후 설치하거나 백업 후 업데이트합니다.

다운로드 권한이 있어야 하며, Drive는 개별 파일 링크를 지원합니다. 주소 행에서 새 파일을
다시 받으면 내용으로 기존 설치본과 비교합니다. 계정 세션은 Windows 사용자별 전용 프로필
(%LOCALAPPDATA%\RimWorldGitHubUpdater\GoogleDrive)에 저장됩니다.

LoversLab 계정 다운로드
-----------------------
1. 설정의 [다운로드 계정]에서 [로그인 / 계정 열기]를 눌러 LoversLab 사이트에 로그인하세요.
   Edge 또는 Chrome의 전용 프로필을 사용합니다. 일반 브라우저 창의 로그인은 공유되지 않습니다.
   로그인 유지(Remember me)를 선택한 다음 로그인하고, 전용 창을 닫으면 상태를 자동으로 확인합니다.
   이전 WebView2에서만 로그인한 경우에는 전용 창에서 처음 한 번 다시 로그인하세요.
   이미 전용 창에서 로그인했다면 [상태 확인]을 먼저 누르세요.
   추가 확인 창이 뜨면 사이트에서 요청하는 확인을 마치고 자동으로 닫힐 때까지 기다리세요.
   로그아웃 메뉴가 확인되면 이름을 읽지 못해도 [로그인됨 · 계정명 미표시]로 표시됩니다.
2. LoversLab 모드 주소를 등록하고 목록에서 [자동 다운로드 및 적용]을 누르세요.
   내려받을 파일이 하나이거나 이전에 받은 파일 이름이 후보 하나와 정확히 일치하면 자동으로 다운로드합니다.
   로그인, 약관 동의, 여러 파일 중 선택이 필요한 경우에는 열리는 창에서 직접 진행하세요.
3. 받은 압축 파일을 확인한 다음 모드를 새로 설치하거나 기존 설치본을 백업하고 업데이트합니다.
   직접 받은 파일은 주소를 누른 뒤 [브라우저 / 파일 적용] → [받은 파일 선택]으로 적용할 수 있습니다.

전용 프로필은 %LOCALAPPDATA%\RimWorldGitHubUpdater\LoversLab 아래에 있습니다.
[로그인 / 계정 열기]로 여는 로그인 창에는 브라우저 제어 연결이 없습니다.
상태 확인과 다운로드는 전용 프로필로 로컬 브라우저에 연결합니다. 사용 후 창을 닫으세요.
프로필은 UserData에 포함하지 않습니다. [로그아웃]으로 기존 전용 프로필도 삭제할 수 있습니다.

LoversLab에서 받은 파일 적용하기
-------------------------------
1. /files/file/로 시작하는 모드 파일 페이지를 주소 목록에 등록합니다.
2. 목록에서 해당 주소를 누르고 [브라우저 / 파일 적용] → [브라우저에서 열기]를 선택합니다.
3. 필요한 로그인과 다운로드를 브라우저에서 마친 뒤 [받은 파일 선택]을 누릅니다.
   JPG, PNG 등 이미지 확장자로 저장된 ZIP, RAR, 7z 파일도 선택할 수 있습니다.
   이미지 뒤에 ZIP, RAR 또는 7z 데이터가 붙은 파일도 읽을 수 있습니다.
   프로그램이 파일 내용을 읽어 형식을 판별하므로 원본 이름을 바꿀 필요가 없습니다.
4. 압축 파일의 About/About.xml에서 packageId를 확인합니다. 설치본이 없으면 새로
   설치하고, 있으면 백업한 뒤 교체합니다. 적용하려면 RimWorld를 먼저 종료하세요.
5. 신규 설치나 업데이트가 완료되면 선택한 압축 파일을 자동으로 삭제합니다.
   연결만 확인했거나 이미 같은 파일을 적용한 경우에는 압축 파일을 보관합니다.

최근 업데이트 날짜는 LoversLab 파일 페이지에서 공개 날짜를 읽을 수 있을 때
표시됩니다. 로그인이나 브라우저 확인으로 날짜 조회가 막혀도 주소 등록과
압축 파일 적용은 사용할 수 있습니다. 사이트 날짜는 파일 페이지의 갱신 시각입니다.

커뮤니티 게시글에서 여러 파일 받기
---------------------------------
1. 디시인사이드 또는 아카라이브 게시글 주소를 등록하고 [게시글 파일 찾기]를 누릅니다.
   본문에 Base64로 적힌 Google Drive·MEGA 개별 파일 링크나 원본 이미지 주소도 찾습니다.
2. 후보가 여러 개면 원하는 항목을 누른 뒤 [선택 파일 설치]를 누르거나 [전체 설치]를 누릅니다.
3. 확인창에서 목록을 확인하면 Google Drive·MEGA 파일과 전통 이미지를 순서대로 받아 적용합니다.
   같은 packageId의 파일은 한 번만 적용하며, 각 파일의 실패나 건너뛴 이유는 결과 창에서 확인할 수 있습니다.

로컬 모드 비교
--------------
• [로컬 모드 비교]에서 등록 주소가 없는 모드를 골라 [주소 탐색]을 누릅니다.
  기존 설치 기록과 모드 About.xml의 주소를 먼저 읽습니다. 주소가 없으면 GitHub,
  GitLab, GitGud의 공개 저장소를 찾아 가능한 경우 About.xml의 packageId와
  설치본을 비교합니다. 후보를 직접 선택해야 등록됩니다.
  [packageId 미확인]은 이름으로 찾았지만 모드 식별자를 확인하지 못한 후보입니다.
• 선택한 로컬 Mods 폴더의 About/About.xml을 읽습니다. 현재 게임에서 비활성인
  모드도 이 폴더에 설치되어 있으면 표시됩니다.
• Git 주소는 등록할 때, LoversLab 주소는 받은 압축 파일을 선택할 때 packageId를
  읽어 설치본과 연결합니다. 연결 확인만으로는 마지막 다운로드 날짜가 바뀌지
  않습니다. 압축 파일에 모드가 여러 개면 등록할 모드를 선택할 수 있습니다.
• 설치본 없음은 주소의 packageId를 확인했지만 일치하는 로컬 모드가 없다는
  뜻입니다. 이 경우 [다운로드 및 설치]를 누르면 로컬 Mods에 추가됩니다.
• 연결 확인 필요는 packageId를 아직 확인하지 못했다는 뜻입니다. 행의
  [연결 확인]으로 다시 시도할 수 있습니다.
• [로컬 모드 비교]에서 등록 주소 없음으로 표시된 모드를 골라 직접 주소를
  등록할 수 있습니다. 입력한 주소의 압축 파일에도 일치하는 packageId가 있어야
  연결됩니다.
• 같은 packageId의 폴더가 여러 개면 교체를 진행하지 않습니다. 중복 설치본을
  정리하고 [로컬 목록 다시 읽기]를 누르세요. 이전 버전에서 등록했던 단일
  GitHub 주소와 이 앱이 설치본에 남긴 연결 기록도 가져옵니다. 이전 버전이
  다운로드 시각을 기록하지 않았다면 마지막 다운로드에는 빈칸이 표시됩니다.

삭제
----
등록한 주소 탭에서 모드 행 오른쪽의 [삭제]를 누르고 삭제할 항목을 고르세요.
• 주소 삭제는 해당 모드의 등록 주소를 목록에서 지웁니다.
• 백업된 버전 삭제는 날짜와 배포 기록을 보고 선택한 백업 하나의 파일을
  영구적으로 지웁니다.
• 현재 버전 삭제는 로컬 Mods에 설치된 폴더를 영구적으로 지웁니다. RimWorld를
  먼저 종료하세요. 등록 주소와 기존 백업은 유지됩니다.

백업과 복원
-----------
업데이트 전 모드 폴더 전체를 RimWorldGitHubUpdaterBackups 아래에 백업합니다.
이 폴더는 Mods와 같은 위치에 있습니다. [백업 폴더 열기]를 누르면 전체 백업을
볼 수 있습니다. 새 백업 이름에는 PC의 날짜, 시간, 백업한 모드 이름이 들어갑니다.
예: 2026-11-23 - 23-10-05 - RJW Menstruation Cycle
같은 이름이 이미 있으면 뒤에 (2), (3)처럼 번호를 붙입니다.

1. RimWorld를 종료하고 [백업된 모드 불러오기]를 누릅니다.
2. 모드 이름, 백업 시각 또는 배포 기록을 보고 복원할 백업을 선택합니다.
3. [선택한 백업 복원]을 누르고 확인합니다.

같은 packageId의 모드가 설치되어 있으면 현재 폴더를 별도로 백업한 뒤
선택한 버전으로 교체합니다. 설치본이 없으면 로컬 Mods에 다시 설치합니다.
선택한 백업은 계속 목록에 남습니다. 이전 프로그램이 만든 백업도 읽을 수
있습니다. 이전 백업에 원래 폴더 이름 기록이 없고 설치본도 없으면 packageId를
기준으로 폴더 이름을 정합니다.

도중에 중단해서 모드 폴더가 사라진 경우, 게임을 종료한 상태에서
[로컬 목록 다시 읽기]를 누르면 확인 가능한 원본을 복구합니다.

설치 폴더의 Windows 권한
------------------------
압축을 푼 모드 또는 백업은 Mods 바로 아래 새 폴더에 복사합니다. Windows의 일반 폴더
복사와 같이, 새 폴더와 파일에는 Mods 폴더의 상속 권한이 적용됩니다.
기존 모드가 탐색기에서 열리지 않으면 [로컬 모드 비교] → [폴더 권한 복구]를 누릅니다.
문제가 있는 폴더를 하나 이상 선택한 뒤 [선택 폴더 복구]를 누르세요. 복구 작업에
필요한 권한이 거부되면 Windows에서 해당 모드 폴더의 권한을 확인하세요.

지원 범위
---------
GitHub, GitGud, GitLab, Codeberg 및 Gitea·Forgejo 계열의 공개 HTTPS 저장소와
LoversLab 모드 파일 페이지를 지원합니다. 자체 Git 서버는 공개 GitLab API v4
또는 Gitea·Forgejo API v1을 도메인 루트에서 제공해야 합니다. ZIP, RAR, 7z 형식의 RimWorld 모드를 받습니다.
암호가 걸렸거나 여러 파일로 나뉜 압축 파일은 지원하지 않습니다.
비공개 저장소와 Steam 창작마당 구독 폴더는 지원하지 않습니다.
압축 파일에 기존 코드 모드의 DLL이 빠져 있으면 교체를 중단합니다.
