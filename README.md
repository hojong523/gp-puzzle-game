# Graduate Project Game (2학기 컵 배치 퍼즐 프로토타입)

플레이어가 테이블 위에 장애물(노트북, 스마트폰, 책, 화분)을 배치하면, 서버가 커피컵을 놓을 자리를 정하고 Unity가 그 자리에 컵을 놓는 퍼즐 게임이다.
목표는 컵이 목표 구역(Target Zone) 안에, 위험한 물건과 충분히 떨어져 놓이도록 장애물을 배치하는 것이다.

```
Unity (C#, NativeWebSocket)  <-- WebSocket -->  FastAPI 서버 (Python)  <-->  OpenAI API (gpt-4o-mini)
```

## 동작 방식 (현재 기본: V3, 안전 우선 + 물건 지식 + 판단 분리)

1. Unity가 테이블 위 후보 Region(대표점 좌표, 주변 물건까지의 거리)과 물건 정보(ObjectSemantic, 크기, 회전), 스테이지 맥락(SpatialContext)을 보낸다.
2. LLM은 판단만 한다. 좌표나 Region은 고르지 않는다 (Structured Outputs). 세 판단을 동시에 묻고 다수결한다 (모델 요청 3 + 5 + 5 = 13회).
   - 위험 판단 (활동 문장 없이): 물건마다 위험 종류·정도·필요 거리, 컵의 가장자리 민감도
   - 맥락 판단: 물건마다 지금 활동에서 가까이 둘지(바로 옆 / 손 닿는 곳), 무관, 피함
   - 작업 공간 판단: 물건마다 활동 중 앞쪽에 비워 둘 공간 (none / small / large)
3. 서버 물건 지식(`ontology.py`): 액체가 든 컵 → 전기 물건은 정책 필터, 종이류는 위험 하한, 음료 용기끼리는 끌림 무관.
4. 서버 규칙(`evaluator.py`): 정책 물건에서 0.8 m 안의 후보를 빼고(남는 후보가 없으면 컵을 놓지 않음), 남은 후보를
   근접도 30 + 주변 물건 거리 30 + 작업 공간 10 + 가장자리 10 + 맥락 20점의 합으로 비교해 가장 높은 후보를 고른다.
   별: 구역 안 85 이상 3★ / 60 이상 2★ / 그 외 1★, 구역 밖·배치 불가 0★.
5. 선택된 Region의 대표점 좌표를 서버가 Unity에 넣어 주고(Coordinate Injection), Unity가 그 자리에 컵을 놓아 물리로 안착(θ ≤ 15°)을 판정한다.

자세한 규칙과 스테이지 구성은 [`docs/stage_design.md`](docs/stage_design.md), 프로젝트 원칙은 [`CLAUDE.md`](CLAUDE.md)를 참고한다.

## 실행 방법

### 1. 백엔드 (Windows 기준)

```
cd Graduate_Project_Game
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env          (그 다음 .env에 OPENAI_API_KEY 입력)
python test_key.py              (선택: API 키 연결 확인)
python main.py
```

`[Server] Unity Client Connected.`가 나오기 전까지는 `Uvicorn running on http://127.0.0.1:8000`만 보이면 정상이다.
macOS / Linux에서는 `source venv/bin/activate`, `cp .env.example .env`를 쓴다.

### 2. Unity

> **한글 글꼴 (처음 한 번, 프로젝트를 열기 전에)**
> 게임 화면은 맑은 고딕을 쓰지만, 맑은 고딕은 Microsoft 글꼴이라 라이선스상 이 저장소에 글꼴 파일을 넣지 않았다.
> Unity로 프로젝트를 **열기 전에** Windows의 `C:\Windows\Fonts\malgun.ttf`를 `Assets/MALGUN.TTF`라는 이름으로 복사한다.
> 저장소에 있는 `Assets/MALGUN.TTF.meta`가 글꼴을 게임 UI의 글꼴 에셋(`Assets/MALGUN SDF.asset`, 동적 아틀라스)에 그대로 연결한다.
> 글꼴 없이 먼저 열면 Unity가 짝 없는 `.meta`를 지워 연결이 끊기므로, 그때는 `.meta`를 저장소에서 다시 받은 뒤 글꼴을 복사하고 연다.

1. Unity Hub에서 **Unity 6000.3.22f1**로 프로젝트 폴더를 연다 (NativeWebSocket은 Package Manager가 Git에서 자동으로 받는다).
2. (처음 한 번) 메뉴 **Tools > Graduate Game > Create Title Scene**을 실행한다. 시작 화면 씬 `Assets/_Project/01_Scenes/TitleScene.unity`가 만들어지고,
   Build Settings가 TitleScene → SampleScene 순서로 설정된다.
3. `TitleScene`을 열고 서버를 켠 상태에서 Play를 누른다. 시작 화면 아래에 AI 서버 연결 상태가 표시되고, 연결되면 **시작** 버튼으로 스테이지 선택 화면이 열리고, 카드를 눌러 고른 뒤 오른쪽 아래 **시작하기**를 누르면 그 스테이지부터 게임이 시작된다 (스테이지 추가 방법은 `docs/stage_design.md`).
   (개발 중에는 `Assets/Scenes/SampleScene.unity`를 바로 열고 Play해도 된다.) 접속 주소는 `PlacementWebSocketClient`의 `serverUrl` (기본 `ws://127.0.0.1:8000/ws/placement`).
4. 화면 왼쪽 위에 현재 스테이지(`STAGE n / N`, 맥락)와 **메뉴 (ESC)** 버튼이 표시된다. 목표 구역(초록색)은 스테이지마다 위치가 다르다(`docs/stage_design.md`). 지급된 물건을 모두 테이블에 놓고 배치(Enter)를 누르면 화면 위쪽 가운데에 AI 판단의 진행 상황(위험 / 맥락 / 작업 공간)이 나오고, 평가가 끝나면 컵이 놓인 뒤 결과(별, 총점, 실패 시 힌트)가 표시된다.

**게임 중 조작**
- 왼쪽 클릭으로 끌어 놓기, 오른쪽 클릭으로 회수, 되돌리기 / 배치 초기화 버튼 (Ctrl+Z / R)
- 끄는 중 **Q / E** 또는 **마우스 휠**로 45°씩 회전. 물건의 앞쪽(작업 공간) 방향이 바뀌며, 끄는 동안 파란 화살표로 앞쪽을 보여 준다
- 인벤토리 슬롯이나 테이블 위 물건에 마우스를 올리면 물건 이름이 표시된다 (슬롯은 남은 개수도)
- 스테이지 6부터는 맥락(식사 중 / 업무 중 / 공부 중)에 맞는 물건이 처음부터 놓여 있다. 이 물건은 옮기거나 회수할 수 없다
- **Enter**: 배치 버튼과 같음 (지급된 물건을 모두 놓았을 때)
- **ESC** 또는 왼쪽 위 **메뉴 (ESC)**: 일시정지 메뉴 (계속하기, 다시 배치하기, 게임 방법, 스테이지 선택, 타이틀로, 효과음·배경음 슬라이더, 화면 모드)
- 결과 화면: **Enter** = 다음 스테이지(또는 다시 하기), **R** 또는 **ESC** = 다시 하기, **AI 판단 보기** = 이번 판에서 AI가 물건별로 판단한 위험·필요 거리·작업 공간·맥락과, 테이블 위의 정책 거리 원·작업 공간·후보 점수
- 첫 스테이지를 처음 플레이하면 짧은 안내가 나온다 (다시 보려면 ESC > 게임 방법)

### 3. 테스트

```
python -m pytest -q tests
```

OpenAI API를 호출하지 않는다 (LLM 응답은 테스트에서 대체).

## 설정 (환경변수 또는 .env)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `OPENAI_API_KEY` | (필수) | OpenAI API 키 |
| `PLACEMENT_MODEL` | `gpt-4o-mini` | 사용할 모델 |
| `PLACEMENT_TEMPERATURE` | `0` | LLM 샘플링 temperature (답의 무작위성, 컵 온도와 무관) |
| `PLACEMENT_LOG_FILE` | 없음 | 실험 기록(JSONL) 경로. 설정하면 평가마다 한 줄씩 기록 |
| `PLACEMENT_JUDGMENT_CACHE` | 켜짐 | `0`이면 같은 물건 구성이어도 매번 LLM을 호출 (판단 흔들림 측정용) |
| `PLACEMENT_JUDGMENT_VOTES` | `3` | 첫 판단에서 LLM을 몇 번 동시에 호출해 물건별 다수결을 낼지 (1~7, `1`이면 다수결 끔) |
| `PLACEMENT_ABLATION` | 없음 | `semantic`, `context` (쉼표 구분): LLM 입력에서 해당 정보를 뺀다 |
| `PLACEMENT_PROMPT_VARIANT` | 없음 | 비교 실험용 프롬프트 변형. `distance-only` (이전 판단: 위험 정도·필요 거리만), `affordance` (다요인 판단 + 함께 쓰는 관계, 비교 조건), `context-score` (맥락 적합도 + 하드 제약 + 가중합, 비교 조건. 가중치는 `PLACEMENT_SCORE_WEIGHTS=0.3,0.5,0.2`), `per-candidate-scoring` (그 전 방식: LLM이 후보 채점) |
| `PLACEMENT_LOG_SCENE` | 꺼짐 | `1`이면 실험 기록에 장면 데이터(Unity payload)도 남긴다. 재평가 도구용 (기록 파일이 커짐) |
| `PLACEMENT_DIAGNOSTICS` | 켜짐 | `0`이면 서버 콘솔의 `[Diag]` 진단 로그를 끈다 |

설정을 바꾼 뒤에는 서버를 재시작하고 Unity에서 Play를 다시 누른다. 서버 시작 후 첫 접속 때 현재 설정이 `[Server] ...` 줄로 출력된다.

## 실험 기록 요약

```
set PLACEMENT_LOG_FILE=experiment_logs\run1.jsonl
python main.py
(Unity에서 플레이)
python tools\summarize_experiments.py experiment_logs\run1.jsonl
python tools\summarize_experiments.py experiment_logs\run1.jsonl --stage 3     (한 스테이지만)
```

**같은 배치로 조건 비교 (재평가)**: 조건마다 다시 플레이하면 배치가 달라지므로, 한 번 플레이한 장면을 여러 조건으로 다시 평가한다.
```
set PLACEMENT_LOG_FILE=experiment_logs\run_scene.jsonl
set PLACEMENT_LOG_SCENE=1
python main.py
(Unity에서 플레이)
python tools\replay_experiments.py experiment_logs\run_scene.jsonl
python tools\replay_experiments.py experiment_logs\run_scene.jsonl --limit 3      (먼저 3개 장면만: 비용 확인)
python tools\summarize_experiments.py experiment_logs\run_scene_replay.jsonl
```
`--stage-context`를 붙이면 장면의 공간 맥락을 지금 StageData 값으로 바꿔 평가한다 (맥락 문장을 고친 뒤 다시 플레이하지 않고 비교).
기본 조건은 `multi`(현재 기본), `distance`(이전 판단), `no-context`(맥락 제거), `no-semantic`(속성 제거)이고 `--conditions`로 고른다.
조건마다 LLM을 실제로 호출한다 (게임과 같이 조건 안에서 같은 물건 구성은 첫 판단을 재사용). 장면별 비교표와 조건별 요약을 출력한다.

조건(모델, 온도, ablation, 변형)별로 구역 안 선택 비율, 물건별 판단 분포(스테이지별 포함), 응답 시간 등을 출력한다. `experiment_logs/`는 커밋되지 않는다.

## 폴더 구성

| 경로 | 내용 |
|---|---|
| `main.py` | FastAPI 앱, `/ws/placement` WebSocket. LLM 평가 실패 시 규칙 기반 평가로 대체 |
| `evaluator.py` | 프롬프트 구성, LLM 호출, 서버 점수 규칙, Coordinate Injection, 힌트, 실험 기록 |
| `schemas.py` | Unity payload와 LLM 응답의 Pydantic v2 모델 |
| `tools/summarize_experiments.py` | 실험 기록 요약 |
| `tests/` | pytest 테스트 |
| `docs/` | 스테이지 설계, 3D 모델 교체 가이드, 이전 방식의 거리 민감도 실험 결과 |
| `Assets/_Project/` | Unity 스크립트, 프리팹, 스테이지 데이터(`03_Prefabs/Stages/StageData_0N.asset`) |

## 문제 해결

- **Unity에서 응답이 없음**: 서버 콘솔에 `Unity Client Connected.`가 있는지, `serverUrl` 포트가 8000인지 확인한다.
- **`[Server Warning] LLM 평가 실패`**: API 키나 네트워크 문제다. 이때는 규칙 기반 평가로 대체되어 결과의 설명이 `Fallback rule-based evaluation`으로 나온다.
- **`Experiment log: 꺼짐`**: `PLACEMENT_LOG_FILE`을 서버를 실행하는 같은 명령 창에서 설정했는지 확인한다.
- **git pull이 SampleScene.unity 때문에 막힘**: 에디터에서 씬을 저장하지 않았다면 `git restore Assets/Scenes/SampleScene.unity` 후 다시 pull한다.
