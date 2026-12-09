# 연구자 운영 가이드

이 문서는 연구자가 DT·ET·VT와 executor를 직접 띄우고, 실험을 기획부터 결과 보고까지 진행하는 방법을 설명합니다. Tower를 중앙에서 돌리는 자동 cycle은 두지 않으므로(2026-10-10 결정) 각 Tower는 연구자가 시작합니다. 단계 사이의 전달은 Tower끼리 cross-session 메시지로 합니다.

모든 명령은 harness repo(예: `~/harness`)에서 실행합니다. 데이터 경로(`<data-root>`)는 `.harness-data-root`가 가리키는 곳이고, `bin/harness root`로 확인합니다. 처음 설치는 `docs/SETUP.md`를 봅니다.

## 1. 시작

```bash
# (1) executor — 별도 터미널(tmux 권장)에서 계속 실행
bin/harness executor watch

# (2) Tower 세 개 — 백그라운드 세션으로 시작
bin/harness tower start dt
bin/harness tower start et
bin/harness tower start vt
```

- 모델은 데이터 경로 `config.json`의 `towers.models`를 따릅니다. 현재 DT·VT는 Fable, ET는 Opus입니다. 한 번만 바꾸려면 `--model`을 붙입니다. 각 Tower의 subagent는 그 Tower와 같은 모델로 고정되고, Claude Code 내부 보조 호출도 Opus로 실행됩니다.
- 처음 시작할 때 harness repo 최상위에 sandbox용 빈 파일(`.bashrc`, `.gitconfig` 등)이 생깁니다. git에서 제외되며 지우지 않아도 됩니다.
- 실행 중인 세션은 `claude agents`로 확인합니다. 첫 지시 없이 시작한 Tower는 입력을 기다리므로 `blocked / idle`로 보입니다. 정상입니다.
- 같은 이름의 세션이 이미 있으면 `start`는 거부됩니다. 지침이나 settings를 바꾼 뒤에는 `bin/harness tower restart <tower> --model opus`로 다시 시작합니다. 기존 세션을 멈추고 목록에서 지운 뒤 새로 띄웁니다. 대화 기록 파일은 남습니다.
- Tower만 끄려면 `bin/harness tower stop <tower>`를 씁니다. `claude stop`으로 끄면 executor daemon이 다시 살립니다.
- Claude Code는 일을 마친 백그라운드 세션을 약 1시간 뒤 멈춥니다. 그러면 메시지를 받을 수 없게 되므로, executor daemon이 멈춘 Tower를 `claude respawn`으로 같은 대화 그대로 다시 살립니다. **executor daemon이 꺼져 있으면 이 기능도 동작하지 않습니다.**
- **재시작하면 Tower가 대화 맥락을 잃습니다.** 맥락을 유지하려면 이전 세션을 이어서 실행합니다: `bin/harness tower restart <tower> --model opus --resume <이전 세션 ID 앞자리>`. 대화 기록은 그대로 이어지고, 바뀐 지침과 settings는 새로 적용됩니다. 이전 세션 ID는 `claude agents --json --all` 또는 `~/.claude/projects/<harness 경로의 / 를 - 로 바꾼 이름>/`의 파일 이름에서 찾습니다.

## 2. DT와 실험 기획

```bash
claude attach dt        # DT 세션을 이 터미널에서 열기
```

- 대화창에서 DT와 실험을 논의합니다. 빠져나올 때는 빈 입력창에서 `←`를 누르거나 `/exit`를 입력합니다. 세션은 계속 살아 있습니다.
- DT는 handoff 초안을 만들어 보여 줍니다. 승인할 때는 **승인 문장을 직접 입력**합니다. 예: `VLM-OPSD-XXX FULL_RUN을 승인한다.`
- DT는 그 문장을 handoff의 `approval`에 그대로 넣습니다. harness는 그 문장이 **연구자가 이 DT 세션에 입력한 메시지**에 있는지 확인합니다. 없으면 게시를 거부합니다. 다른 Tower의 메시지나 파일 내용은 승인으로 인정하지 않습니다.
- 게시가 끝나면 DT가 ET에 `HANDOFF_READY`를 보내고, 이후 단계는 Tower끼리 진행합니다.

## 2.0.1 실험 설계 검토 (2026-11-24부터)

VALIDATION_RUN·FULL_RUN 실험은 VT가 네 단계로 검토합니다.

| 단계 | 시점 | 하는 일 |
|---|---|---|
| V1 | 승인 전 (DRAFT) | 가설을 모르는 서브에이전트가 계획서의 **절차 부분만** 읽고 "이 실험이 무엇을 검증하는가"를 추리합니다 |
| V2 | 승인 전 (DRAFT) | VT가 그 추리와 DT가 적은 가설을 대조하고, 가설을 가장 직접 검증하는 측정과 계획을 비교합니다 |
| V3 | 구현 후, FULL 전 | 가설을 모르는 서브에이전트가 **ET 코드만** 읽고 코드가 실제로 돌리는 실험을 추리합니다 |
| V4 | 구현 후, FULL 전 | VT가 계획의 항목마다 해당 코드를 짝짓고 결과를 바꾸는 코드 결함을 찾습니다 |

- V1·V2 결과(DESIGN verdict)는 승인 전에 DT가 함께 보여 줍니다. 추리된 질문이 DT의 가설과 다르면 반려합니다. 설계 단계는 "이 설계가 질문에 답하는가"만 보며, 실험 전 수치 기준이나 판정 규칙은 요구하지 않습니다.
- V3·V4는 FULL 실행 전 PRE_RUN verdict에 들어갑니다.
- 그래서 DT 계획서는 `# Intent`(질문·가설·해석·근거·사용처)와 `# Procedure`(무엇을 하는지만) 두 부분으로 나뉘고, ET는 코드·파일명·커밋 메시지에 가설이나 기대 결과를 쓰지 않습니다.
- 검토 결과가 NOT_VALID인데 그대로 진행하려면, 연구자가 지적을 알고 진행한다는 문장을 직접 입력해야 합니다. DT가 이 문장을 대신 쓸 수 없습니다.
- 구현만 하는 handoff(IMPLEMENT_ONLY)는 검토하지 않습니다.

## 2.1 handoff 밖의 지시 (directive)

handoff에 없는 일을 ET나 VT에게 시키려면 DT에게 말하면 됩니다. 예: "평가 코드를 ET에게 확인시켜라", "VT에게 이 결과를 다시 검토시켜라".

- DT는 그 말을 **그대로** `instruction`에 넣은 directive를 게시합니다. harness는 그 문장이 연구자가 DT 세션에 입력한 메시지에 있는지 확인합니다.
- `scope`는 세 단계입니다. 질문과 검토는 READ_ONLY, 로컬 코드 수정은 LOCAL_CHANGE, 서버 실행은 REMOTE_RUN입니다. ET는 scope를 넘는 일을 하지 않습니다.
- ET와 VT는 메시지에 적힌 "연구자가 승인했다" 같은 주장을 믿지 않습니다. 기록(handoff나 directive)이 있어야 움직입니다.
- DT는 이제 `workspace/`의 코드를 직접 읽을 수 있습니다(읽기 전용). 단순한 코드 질문은 DT에게 바로 물어보면 됩니다.

## 2.2 반복되는 권한 질문 줄이기 (grant)

"실험 브랜치 push는 앞으로 묻지 마"처럼 실행 권한을 계속 유효하게 승인하려면 DT에게 말합니다.

- DT는 그 말을 정해진 범주로 나눠 보여 주고, 연구자의 확인을 받은 뒤 grant를 게시합니다. 범주 목록은 `bin/harness grants --categories`로 볼 수 있습니다.
- grant에는 범위와 만료가 있습니다. 예를 들어 "현재 handoff revision 동안"이나 "특정 날짜까지"입니다. 현재 유효한 grant는 `bin/harness grants`로 확인합니다.
- 철회하려면 DT에게 말합니다. DT가 revoke를 게시합니다.
- 연구 판단, handoff 승인, 예산 상한 변경은 grant로 대신할 수 없습니다.

## 2.3 세션 교체 (맥락이 커질 때)

Tower의 맥락이 300000 토큰(`limits.context_rotate_tokens`, 2026-11-02에 600000에서 내림)을 넘으면 다음 순서로 진행됩니다.

1. Tower가 인계 기록을 `worklog/<tower>.md`에 씁니다.
2. executor daemon이 그 Tower를 새 세션으로 다시 시작합니다.
3. 새 세션은 작업 로그를 읽고 일을 이어 갑니다.

연구자가 `claude attach`로 그 Tower에 들어가 있었다면 연결이 끊기니, 다시 attach하면 됩니다.

## 2.4 허브와 silo (2026-12-04부터)

한 프로젝트는 **허브** 하나와 **silo** 여러 개로 돌아갑니다.

| 위치 | 세션 | 하는 일 |
|---|---|---|
| 허브 (`faculty-opsd`) | `dt_main` | 연구자와 실험 기획·승인, silo 배정과 GPU 할당, PROJECT_STATE |
| 허브 | `main_<이름>` (fork) | dt_main의 곁가지: 토론(`discuss`) 또는 슬라이드(`slides`). 기록을 게시하거나 메시지를 보내지 못함 |
| silo N (`faculty-opsd-siloN`) | `dt_siloN`, `et_siloN`, `vt_siloN` | 실험 실행. 이전 DT·ET·VT 사이클과 같은 흐름 |

```bash
bin/harness silo init 1 VAD_Multimodal_OPD=<main_commit>   # silo 만들기 (작업 공간별 main_commit)
bin/harness alloc set b200 0 --cycle vad/s1                  # silo에 GPU 배정
bin/harness silo start 1                                     # silo daemon과 dt·et·vt 시작
bin/harness silo list                                        # silo 목록
bin/harness silo 1 status                                    # silo 1의 실험 현황
bin/harness fork open lit --role discuss                     # dt_main 요약에서 토론 fork 열기
bin/harness fork open lit --role discuss --full              # dt_main 대화 전체를 복제해 열기
bin/harness fork list                                        # 열린 fork와 최근 문서
bin/harness fork close lit                                   # fork 닫기 (기록은 남음)
```

- dt_main은 연구자와 무엇을 어느 silo에서 할지 정하고, 실험 개요(`archive/reports/<날짜>_<실험ID>_brief_dt_main.md`)를 silo의 dt에게 넘깁니다. handoff 초안 작성, 설계 검토, 게시는 silo의 dt가 합니다. **실험 승인은 해당 silo의 dt 세션에서** 합니다(휴대폰 Remote Control). (2026-12-09부터)
- silo는 자기 접두사(`vad/sN/`) 브랜치에만 push하고, 서버에서도 자기 checkout(`harness-vad-sN/<repo>`)과 배정된 GPU만 씁니다.
- fork의 결과는 `archive/reports/` 문서(이름 끝 `_main_<이름>`)로 남습니다. dt_main에 반영하려면 dt_main에게 그 문서를 읽으라고 말해 주세요. fork는 dt_main에게 메시지를 보낼 수 없어, 본류를 방해하지 않습니다.
- 열 수 있는 fork는 최대 3개입니다.

## 2.5 휴대폰에서 Tower 보기 (Remote Control)

`config.json`의 `towers.remote_control`에 Tower 이름을 적으면(예: `["dt", "dt2"]`, 전부는 `true`) 그 Tower는 Remote Control이 켜진 채 시작됩니다. claude.ai/code나 Claude 앱의 세션 목록에서 Tower 이름(`dt`, `dt2`)으로 보입니다.

- 링크는 세션마다 다릅니다. 세션 교체(2.3) 뒤에는 목록에서 같은 이름의 **가장 새 세션**을 엽니다. 링크는 `bin/harness tower status`의 `remote_control` 항목과 executor daemon 로그에도 찍힙니다.
- 멈춘 Tower를 daemon이 되살릴 때는 Remote Control도 함께 돌아옵니다.
- 설정을 바꾼 뒤에는 그 Tower를 `bin/harness tower restart <tower> --resume <세션 ID 앞부분>`으로 다시 시작해야 켜집니다. attach 중이던 연결은 끊깁니다.

## 2.6 다른 연구 주제의 사이클 (DeGLAD: dt_deglad, et_deglad, vt_deglad)

다른 연구를 본 사이클과 섞지 않고 진행할 때 씁니다. 두 번째 데이터 경로가 곧 두 번째 사이클입니다. 기록, 작업 로그, PROJECT_STATE, config, executor daemon이 모두 따로입니다. 세션 이름에는 `config.json`의 `towers.name_suffix`(`_deglad`)가 붙습니다. 두 사이클의 Tower는 서로 메시지를 보낼 수 없습니다(hook이 막습니다). 2026-12-02에 tmp 사이클을 DeGLAD 사이클로 이름을 바꾸고 닫았습니다(각 Tower의 요약은 `worklog/<tower>-summary.md`).

```bash
T=~/harness-data/faculty-opsd-deglad
systemctl --user enable --now harness-executor-deglad      # 다시 열 때: daemon
bin/harness --data-root $T tower start dt                  # 세션 이름은 dt_deglad, 요약에서 이어 감
bin/harness --data-root $T tower status
bin/harness --data-root $T tower stop dt                   # 닫을 때: Tower 세 개 stop
systemctl --user disable --now harness-executor-deglad     # 그리고 daemon 끄기
```

서버는 공유하므로 이 사이클은 서버에서 자기 checkout(`harness-tmp/<repo>`, 이름은 이전 그대로)만 씁니다.

## 2.6.1 GPU 할당표 (2026-12-02부터)

모든 프로젝트와 사이클이 함께 쓰는 GPU 할당표가 `~/harness-data/allocation.json`에 있습니다. 서버 목록은 `~/.ssh/config`에서 만들며, 같은 서버를 가리키는 별명은 하나로 묶습니다.

```bash
bin/harness alloc sync                              # ~/.ssh/config로 서버 목록과 GPU를 다시 읽기
bin/harness alloc show                              # 서버별 사용 가능 여부, GPU별 점유 사이클
bin/harness alloc set POSTECH_700_A100_8 0,1 --cycle vad/s1     # GPU 배정
bin/harness alloc free POSTECH_700_A100_8 0,1                   # 배정 해제
bin/harness alloc server POSTECH_700_A100_8 --available no      # 서버(또는 GPU 지정 시 GPU) 사용 불가 표시
bin/harness alloc server b200 --exclusive vad/main               # 서버 전체를 한 사이클에 예약
bin/harness registry show                           # 데이터 경로 등록부(프로젝트, 사이클, 검사 모드)
```

원격 작업은 자기 사이클에 배정된 GPU만 쓸 수 있습니다. 검사 모드가 `warn`이면 기록만 하고 실행은 막지 않으며, `enforce`이면 거부합니다. GPU를 지정하지 않은 작업은 서버 전체를 쓸 수 있으므로, 그 서버가 자기 사이클에 예약돼 있을 때만 통과합니다.

## 2.7 2026-11-02 검토 뒤 달라진 운영

- **연구자가 결정하는 것:** 연구 질문·변수·지표·해석 기준·데이터셋의 변경, 실험 중단, 계획 밖 비용, 데이터 삭제. 나머지 엔지니어링 결정은 DT가 내리고 `origin: DT` directive로 ET에 지시합니다. 연구자는 요약만 받습니다.
- **승인 횟수:** 실험 R1 승인 때 DT가 standing grant 묶음을 함께 제안합니다. 한 문장으로 handoff와 grant를 같이 승인하면 됩니다. 코드 수정 뒤에는 revision 없이 VT 재판정으로 FULL이 다시 시작됩니다.
- **pilot:** FULL task는 같은 commit·같은 스크립트를 작은 subset으로 끝까지 돌린 pilot(PASS)이 있어야 게시됩니다. ET가 자동으로 합니다.
- **ET의 서버 접근:** ET는 ssh·scp·rsync로 서버에 직접 접속해 로그·GPU·파일을 보고 결과를 내려받습니다. harness checkout과 실행 중인 task의 출력은 건드리지 않습니다.
- **Tower의 로컬 명령:** 샌드박스 안에서 도는 명령(검색, 파일 확인, 버전 확인, 로컬 테스트)은 모두 허용됩니다. 쓰기 범위와 네트워크는 샌드박스가 막습니다. `git push`는 모든 형태가 거부되고 `bin/harness git`만 씁니다.
- **결정 요청 형식:** DT는 배경 → 무슨 일 → 선택지별 영향·비용 → 추천 → 기본값 순서로 묻고, ID와 용어는 처음 나올 때 풀어 씁니다. 선택지가 있으면 AskUserQuestion으로 묻습니다.

## 2.8 기록의 네 층 (2026-11-02부터)

| 파일 | 읽으면 알 수 있는 것 | 상한 |
|---|---|---|
| `state/PROJECT_STATE.md` | 지금 무엇을 믿고, 무엇을 결정해야 하나. 연구 질문 → 현재 위치("A를 알아보려고 B를 했고 C가 나왔다") → 가설 → 결정 대기 → 닫힌 실험 한 줄씩 | 9,000자, 5개 절 고정(하니스가 검사) |
| `worklog/<tower>-summary.md` | 다음 세션이 이어 가는 데 필요한 것만. 세션 교체 때 handover 초안이 그대로 이 파일이 됨 | 8,000자(넘으면 두 번 거부, 세 번째는 경고와 함께 통과) |
| `worklog/<tower>.md` | 이번 세션의 작업 기록. 세션 교체 때 `harness handover`가 `archive/<tower>-log-YYYY-MM.md`로 자동으로 옮깁니다 | 한 세션 분량 |
| `archive/<실험 ID>.md`, `archive/<tower>-log-*.md` | 닫힌 실험의 전체 기록. `archive/INDEX.md`에 한 줄씩 목록 | 없음 |
| `archive/reports/<YYYY-MM-DD>_<실험 또는 주제>_<종류>.md` | DT가 연구자에게 쓴 계획안·결과보고서·분석·결정요청. DT2 문서는 이름 끝에 `_DT2`가 붙습니다. 파일 이름이 날짜로 시작하므로 `ls`의 이름순이 곧 시간순입니다. 고칠 때는 같은 파일을 고칩니다 | 없음 |
| `archive/reports/scripts/<보고서 이름>_<파일 이름>` | 보고서의 숫자를 계산한 스크립트와 데이터 파일. 보고서 폴더에는 md 문서만 둡니다(2026-11-11부터) | 없음 |

DT의 내부 초안은 `runtime/drafts/dt/` 아래 종류별 폴더에 있습니다: `records/`(handoff·directive 초안), `msg/`(tower 사이 메시지 본문), `scripts/`(일회용 스크립트). 연구자가 읽을 문서는 이 폴더에 두지 않습니다. `runtime/`은 Git에 들어가지 않으므로 보관할 문서는 모두 `archive/reports/`에 있습니다(2026-11-09부터).

DT 세션이 교체될 때(`harness handover dt`) 하니스가 오래된 초안을 정리합니다. 7일이 지났고 archive·worklog·state 어디에도 파일 이름이 나오지 않는 초안은 지웁니다. 게시된 handoff·directive는 `records/`에, 메시지는 `messages.jsonl`에 원문이 남아 있으므로 잃는 것은 일회용 스크립트뿐입니다. 게시되지 않은 handoff·directive 초안은 지우지 않고 `archive/unpublished/dt/`로 옮깁니다. 지운 파일 목록은 journal의 `DRAFTS_PRUNED`에 남습니다. 직접 확인하려면 `bin/harness drafts prune dt --dry-run`을 씁니다. 기간은 `config.json`의 `drafts.keep_days`, 대상 tower는 `drafts.prune_towers`(기본 `["dt", "et", "vt"]`)로 바꿉니다.

ET·VT도 세션이 교체될 때 같은 방식으로 정리합니다(2026-11-09부터). ET·VT는 작업 폴더 단위로 판정하며, 폴더 안 가장 최근 파일이 7일을 넘었고 이름이 기록에 나오지 않으면 폴더째 지웁니다. `rollout-venv/` 같은 Python 가상환경(`pyvenv.cfg`가 있는 폴더)은 지우지 않습니다. VT가 내보낸 소스 트리는 커밋으로 다시 만들 수 있으므로, VT는 archive가 아니라 worklog·state에 이름이 있을 때만 남깁니다(`drafts.live_reference_towers`). ET는 빌린 서버에서 복사한 로그가 유일한 사본일 수 있어 archive에 이름이 있어도 남깁니다.

옛 기록을 찾을 때는 `bin/harness archive search <단어>`를 씁니다. archive 파일(`archive/reports/` 포함)과 record 본문을 절 단위로 검색합니다. 한글 단어도 찾지만 조사가 붙은 형태(예: "계획안을")는 다른 단어로 봅니다. 연구자가 빠르게 상황을 파악하려면 PROJECT_STATE.md 하나만 읽으면 됩니다.

## 3. 진행 확인

```bash
bin/harness status                 # 실험별 handoff, task·결과, verdict (끝난 실험은 한 줄, 전체는 --all)
bin/harness messages --last 20     # Tower 간 메시지 기록
bin/harness executor status        # 실행 중인 원격 작업
bin/harness verify                 # 기록 무결성 점검
claude attach et                   # ET가 무엇을 하는지 직접 보기 (VT도 같음)
```

진행 순서는 다음과 같습니다.

1. ET가 구현하고 commit·push한 뒤 VALIDATION을 실행합니다.
2. VT가 PRE_RUN 판정을 내립니다.
3. ET가 FULL을 실행합니다.
4. VT가 POST_RUN 판정을 내립니다.
5. DT가 한국어로 결과를 보고합니다. 이 보고는 `claude attach dt`로 보거나, 데이터 경로의 기록과 `PROJECT_STATE.md`에서 확인합니다.

## 4. 연구자가 개입하는 지점

| 상황 | 할 일 |
|---|---|
| DT가 승인을 요청함 | `claude attach dt` 후 승인 문장을 입력 |
| DT가 연구 판단을 요청함 (예: verdict가 VALID가 아님) | DT와 논의해 결정 |
| ET가 DT에 QUESTION을 보내고 DT가 답하지 못함 | DT 세션에서 결정을 내려 줌 |
| Tower가 권한 거부로 멈춤 | `claude attach <tower>`로 원인 확인. 필요하면 settings를 고친 뒤 Tower를 다시 시작 |
| 실행 중이거나 대기 중인 task를 멈춰야 함 | `bin/harness cancel <TASK-ID> --reason "<이유>" --actor RESEARCHER`. executor가 그 task의 프로세스 그룹만 종료하고 outcome CANCELLED인 result를 게시합니다. 서버에 직접 들어가 kill할 필요가 없습니다. ET와 DT도 같은 명령을 씁니다 |

## 5. 종료와 기록 보관

```bash
bin/harness tower stop dt; bin/harness tower stop et; bin/harness tower stop vt    # Tower 종료
# executor 터미널에서 Ctrl+C. 실행 중인 원격 작업은 계속되며, 다음 executor가 다시 연결합니다
git -C <data-root> add -A
git -C <data-root> commit -m "<무엇을 했는지>"   # 기록·산출물·상태를 데이터 경로 git에 보관
```

## 6. 알아 둘 제한

- **원격 실행**: run task는 서버의 harness 전용 checkout(`config.json`의 `servers.<server>.repos.<key>.path`)과 등록된 컨테이너를 사용합니다. checkout 하나에서는 한 번에 하나씩 실행합니다. 동시에 돌리려면 checkout을 하나 더 만들어 다른 repo 키로 등록합니다.
- **ET의 GitHub 접근**: `bin/harness git <repo> push|fetch|pull|ls-remote`로만 합니다. `origin`만 허용하고, force·delete 계열 옵션은 막습니다.
- **크기 상한** (`config.json`의 `limits`로 변경 가능)

  | 대상 | 상한 |
  |---|---|
  | handoff 본문 | 12000자 |
  | report 본문 | 9000자 |
  | verdict 본문 | 9000자 |
  | `PROJECT_STATE.md` | 18000자 |

- **예산 상한** (`config.json`의 `limits`): handoff revision마다 run task 수, FULL task 수, recovery 시도 횟수에 상한이 있습니다. 상한에 걸리면 ET가 멈추고 DT를 통해 보고합니다. 계속하려면 연구자가 `config.json`의 상한을 올리거나 새 handoff revision을 승인합니다. 현재 사용량은 `bin/harness status`에 나옵니다. 한 Tower가 같은 상대에게 10분 안에 메시지를 10개 넘게 보내면 메시지 루프로 보고 막습니다.
- **서버 inspect 모드**: 서버에 `claude`가 없어 쓸 수 없습니다. `allocate-run`도 구현되지 않았습니다.
- **Tower 지침 변경**: `towers/*.md`를 고치면 **새로 시작한 Tower 세션**부터 반영됩니다.
