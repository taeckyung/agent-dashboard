# agent-dashboard

> TL;DR: 내 서버에서 도는 Claude Code 에이전트 팀에게 일을 맡기는 웹 화면. 명령 한 줄로 설치하고, 설정은 브라우저에서 끝내고, 휴대폰이나 노트북에서 접속한다.

[English](README.md)

메시지를 쓰면 진행 담당 에이전트(기본은 기획자)가 먼저 읽고 진행 방법을 제안한 뒤, 연구원, 개발자, 디자이너, 작가, 리뷰어에게 일을 나눠 넘긴다. 에이전트 하나는 서버의 Claude Code 세션 하나이고, 저마다 역할 설명과 허용 도구가 따로 있다. 사용자는 브라우저에서 진행을 지켜보고, 에이전트의 질문에 버튼으로 답하고, 계획을 승인하거나 거절한다.

```
 휴대폰 / 노트북 브라우저 (PWA)
            |
            |  HTTP: 127.0.0.1, Tailscale 주소, 또는 Cloudflare Tunnel
            v
 +-----------------------------+
 |  agent-dashboard serve      |      서버 1대 (Linux, macOS, Windows)
 |  주제 > 세션 > 대화         |
 +-----------------------------+
            |  에이전트 턴마다 프로세스 하나 실행
            v
   claude -p  (기획자)  --넘김-->  claude -p  (개발자)  --> ...
            |
            v
   ~/.agent-dashboard/   역할, 설정, 기록, 작업 폴더
```

## 필요한 것

| 항목 | 내용 |
|---|---|
| Python | 3.12 이상 |
| Claude Code CLI | `PATH`에 `claude`가 있고 로그인된 상태 |
| OS | Linux, macOS, Windows. CI가 세 OS 모두에서 테스트와 실제 설치를 실행함 (Ubuntu, macOS, Windows 러너). 일상적으로 써 본 것은 아직 Linux뿐 |
| Windows | 공식 설치 프로그램의 `claude.exe`를 쓸 것. npm의 `claude.cmd`는 여러 줄짜리 인자를 깨뜨림. npm 설치를 써야 하면 `config.yaml`의 `claude_bin`을 명령 목록으로 지정 (예시는 `config.example.yaml`) |
| 선택 | PDF 쪽을 이미지로 보려면 MuPDF(`mutool`). 없으면 PDF는 내려받기 링크로 표시 |

## 설치

```bash
git clone https://github.com/taeckyung/agent-dashboard.git
sudo sh agent-dashboard/install.sh
```

Python 3.12 이상만 있으면 나머지는 설치 스크립트가 준비한다. 환경에 맞는 방식을 고른다.

| 환경 | 명령 | 실행 계정 |
|---|---|---|
| Linux, macOS (권장) | `sudo sh install.sh` | 관리자 권한이 없는 새 계정, 시스템 서비스 |
| Linux, macOS, 내 계정 | `sh install.sh --user-install` | 나, 내 계정의 서비스 |
| Windows | `powershell -ExecutionPolicy Bypass -File install.ps1` | 나, 로그온할 때 작업 스케줄러가 시작 |

어느 쪽이든 끝나면 `agent-dashboard` 명령이 `PATH`에 있고 대시보드가 실행 중이다.

### `sudo sh install.sh`가 하는 일

1. 비밀번호와 관리자 권한이 없는 `agent-dashboard` 계정 생성
2. 프로그램을 root 소유인 `/opt/agent-dashboard`에 설치. 에이전트는 실행만 할 수 있고 바꾸지 못함
3. 그 계정에 Claude Code가 없으면 물어본 뒤 설치
4. 그 계정으로 실행되는 시스템 서비스 등록과 시작
5. `/login`을 입력할 수 있게 Claude Code를 한 번 실행
6. 대시보드 비밀번호 설정. 비밀번호를 정하기 전에는 이 컴퓨터의 모든 계정이 대시보드를 열 수 있음

| 옵션 | 뜻 |
|---|---|
| `--user NAME` | 다른 계정 이름 사용. 이미 있는 계정이 root가 될 수 있으면 거부 (관리자 그룹, sudoers 항목, uid 0) |
| `--port N` | 열 포트 (기본 8787) |
| `--host ADDR` | 열 주소, 여러 번 쓸 수 있음. 대시보드 비밀번호 필요 |
| `--yes` | 묻지 않고 Claude Code 설치 |
| `--no-login` | 마지막의 Claude Code 로그인과 비밀번호 설정 생략 |

`/opt`나 그 위 폴더를 다른 계정이 쓸 수 있으면 설치 스크립트는 아무것도 바꾸지 않고 멈춘다. 다른 계정이 프로그램을 바꿔치기할 수 있기 때문이다.

이후 에이전트는 그 계정으로, 그 계정의 홈 폴더 안에서 일한다. 내 파일은 바꾸지 못하고, 내 홈 폴더가 다른 계정에 열려 있을 때만 읽을 수 있다. 에이전트가 작업할 프로젝트는 그 계정이 접근할 수 있는 곳에 둔다. 이 방식을 권장하는 이유는 [SECURITY.md](SECURITY.md)에 있다.

### 내 계정에 설치

`sh install.sh --user-install`(sudo 없이)과 `install.ps1`은 프로그램을 내 홈 폴더 아래에 두고 내 계정으로 실행한다. 이 경우 에이전트는 내 파일에서 바로 일하고 내 계정의 권한을 전부 가진다. `--port N`과 `--host ADDR`도 쓸 수 있다 (Windows는 `-Port N`).

### 업데이트와 제거

| 명령 | 동작 |
|---|---|
| `agent-dashboard update` | 내 계정 설치: 설치할 때 쓴 체크아웃에서 다시 설치하고 서비스 재시작 |
| `git pull` 뒤 `sudo sh install.sh` | 전용 계정 설치: 새 코드를 설치. 설치 스크립트가 체크아웃을 root 소유인 `/opt/agent-dashboard/src`로 복사하고, root는 그곳에서만 설치함 |
| `agent-dashboard uninstall` | 서비스, 명령, 프로그램 제거. 데이터 폴더와 전용 계정은 남음 |

전용 계정 설치는 `sudo agent-dashboard uninstall`로 제거한다. `sh install.sh --uninstall`로도 제거할 수 있다 (설치할 때와 같이 `sudo` 또는 `--user-install`을 붙임).

## 첫 실행

브라우저에서 `http://127.0.0.1:8787`을 연다. 첫 방문은 `/setup`으로 이동하고, 이 화면에서 다음을 한다.

1. 찾은 `claude`의 경로, 버전, 로그인 여부 확인
2. 기본 작업 폴더 지정
3. 비밀번호 지정 (혼자 쓰는 컴퓨터에서는 선택, 원격 접속에는 필수)
4. 언어 선택 (영어 또는 한국어)
5. 그 언어의 역할 묶음 설치

손으로 고칠 파일은 없다. 푸시 알림 키는 첫 시작 때 만들어진다. 설정 화면의 항목은 나중에 `/settings`에서 바꿀 수 있고, 에이전트는 `/roles`에서 추가, 수정, 삭제한다.

## 명령

| 명령 | 동작 |
|---|---|
| `agent-dashboard serve [--port 8787] [--host ADDR]` | 웹 서버 시작. `--host`는 여러 번 쓸 수 있음 |
| `agent-dashboard password` | 로그인 비밀번호 지정 또는 변경 |
| `agent-dashboard update` | 같은 원본에서 다시 설치하고 재시작 (업데이트와 제거 참고) |
| `agent-dashboard uninstall` | 서비스와 프로그램 제거, 데이터는 남김 |
| `agent-dashboard slack` | 선택 기능인 Slack 프런트 시작 (아래 참고) |

## 사용법

주제는 에이전트와 작업 폴더를 함께 쓰는 세션의 묶음이고, 세션은 대화 한 건이다. 세션 아래쪽 입력 칸에 쓴다.

| 입력 | 동작 |
|---|---|
| 일반 메시지 | 진행 담당이 먼저 답하고 다른 에이전트에게 넘김 |
| `@개발자 실패하는 테스트 고쳐줘` | 그 에이전트에게 바로 전달 |
| `@모두 ...` 또는 `@이름` 여러 개 | 해당 에이전트들이 동시에 작업 |
| `@연구원#1 ... @연구원#2 ...` | 같은 에이전트 두 명이 각자 따로 작업 |
| `/plan 메시지` | 에이전트가 계획을 쓰고 승인 또는 거절을 기다림 |
| `/btw 질문` | 곁가지 질문. 실행 중인 작업을 멈추거나 대기열에 넣지 않고 바로 답함. 답은 파일을 읽을 수만 있고 아무것도 바꾸지 못하며, 에이전트가 읽는 대화에는 들어가지 않음 |
| `/stop` | 실행 중인 작업 중단 |
| `/skill-이름 인자` | Claude Code skill 또는 slash command 실행 |
| `/help` | `/model`, `/effort`, `/cwd`, `/compact`, `/clear`, `/usage`를 포함한 전체 명령 표시 |

입력 칸은 `/` 뒤에서 명령을, `@` 뒤에서 에이전트 이름을 자동완성한다.

## 원격 접속

비밀번호가 없으면 서버는 `127.0.0.1`에서만 열리고 다른 `--host`는 거부한다. 설정 화면이나 `agent-dashboard password`로 비밀번호를 정하고 (전용 계정이라면 `sudo -u agent-dashboard -H agent-dashboard password`) 서비스를 재시작하면:

| 경로 | 방법 |
|---|---|
| Tailscale | 설정할 것 없음. `tailscale`이 설치돼 있으면 이 컴퓨터의 Tailscale 주소에서도 열림 |
| 특정 주소 | `agent-dashboard serve --host 192.168.0.20` (또는 `0.0.0.0`) |
| 공개 인터넷 | Cloudflare Tunnel과 Cloudflare Access. `config.yaml`의 `public` 항목으로 설정 |

경로별 절차는 [docs/remote-access.md](docs/remote-access.md)에 있다. 내 컴퓨터 밖으로 열기 전에 [SECURITY.md](SECURITY.md)를 읽을 것.

## 저장 위치

전부 `~/.agent-dashboard`에 둔다. 전용 계정이라면 Linux는 `/home/agent-dashboard/.agent-dashboard`, macOS는 `/Users/agent-dashboard/.agent-dashboard`. 다른 폴더를 쓰려면 `AGENT_DASHBOARD_HOME`을 지정한다.

| 경로 | 내용 |
|---|---|
| `settings.json` | `/setup`과 `/settings`에서 저장한 값 |
| `auth.json` | 비밀번호 해시와 세션 서명 키 |
| `agents.json`, `agents/*.md` | 에이전트: 도구, 모델, 역할 설명 |
| `logs/` | 세션마다 Markdown 파일 하나 |
| `work/` | 기본 작업 폴더와 올린 파일 |
| `config.yaml` | 선택. 아래 참고 |

<details>
<summary>config.yaml (선택)</summary>

대부분의 설치는 설정 화면으로 충분하다. 나머지는 `config.yaml`에 적는다: 넘김 횟수 제한, 라우터와 요약 모델, 에이전트 턴당 비용 한도, 에이전트가 파일을 보여 줄 수 있는 추가 폴더, Cloudflare Access용 `public` 항목. [config.example.yaml](config.example.yaml)을 `~/.agent-dashboard/config.yaml`로 복사해 고친다. 모든 키에 기본값이 있다.

같은 키는 웹 화면에서 저장한 값이 `config.yaml`보다 우선한다. `/settings`에서 칸을 비워 두면 `config.yaml` 값을 쓴다.

</details>

<details>
<summary>Slack 프런트 (선택)</summary>

같은 에이전트가 Slack 채널에서도 답하게 할 수 있다. v0.1에서 이 부분은 한국어만 지원한다.

```bash
export SLACK_BOT_TOKEN=xoxb-...
export SLACK_APP_TOKEN=xapp-...
agent-dashboard slack
```

Slack 프런트에는 패키지 두 개(`slack-bolt`, `aiohttp`)가 더 필요하다. 없으면 `agent-dashboard slack`이 프로그램의 venv에 추가하는 명령을 출력한다.

Slack 앱은 `deploy/slack-manifest.yaml`로 만들고, 지시할 수 있는 사람의 멤버 ID를 `config.yaml`의 `allowed_users`에 적는다. 둘 중 하나가 없으면 명령은 안내 메시지를 내고 끝난다.

</details>

<details>
<summary>테스트 실행</summary>

```bash
python -m pip install -e .
for t in install auth setup service i18n bot web; do python tests/test_$t.py; done
```

`tests/test_app_browser.py`는 실제 브라우저를 띄우므로 `playwright`와 Chromium이 필요하다. 테스트는 가짜 `claude`를 쓰기 때문에 모델을 호출하지 않는다.

</details>

## 이렇게 만든 이유

| 결정 | 이유 |
|---|---|
| API 대신 `claude` CLI 실행 | 에이전트가 내 Claude Code에 이미 있는 것(로그인, skill, plugin, MCP 서버)을 그대로 쓰고, 대시보드는 API 키를 저장하지 않음 |
| 표준 라이브러리 HTTP 서버, 서버 렌더 화면, 빌드 없는 `app.js` 하나 | 빌드 단계가 없고 Python 의존 패키지가 3개뿐이라 설치 스크립트에 Python만 있으면 됨 |
| 상태를 한 폴더의 파일로 저장 | 평범한 도구로 읽고, 백업하고, 옮길 수 있음. 세션 기록은 Markdown |
| PyPI가 아니라 스크립트로 설치 | 명령 하나로 계정과 서비스까지 만들 수 있고, 패키지 관리자는 그렇게 하지 못함 |
| `install.sh`가 별도 계정을 만듦 | `Bash` 권한이 있는 에이전트는 자기 계정이 할 수 있는 일을 전부 할 수 있음. 관리자 권한도 내 파일도 없는 계정이면 잘못된 명령의 피해가 줄어듦 |
| 비밀번호가 없으면 `127.0.0.1`만 | 에이전트는 셸 명령을 실행할 수 있어서, 로그인 없는 포트를 열면 그 권한이 네트워크 전체에 넘어감 |
| v0.1은 서버 1대 | 여러 서버의 에이전트 연결은 다음 버전 계획. 프로세스 시작, 스트림 읽기, 종료를 이미 한 모듈(`runner.py`)에 모아 둠 |

## 라이선스

MIT. [LICENSE](LICENSE) 참고.
