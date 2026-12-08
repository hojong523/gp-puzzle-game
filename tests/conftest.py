import os
import sys

# evaluator.py가 import 시점에 AsyncOpenAI 클라이언트를 만들기 때문에 테스트용 더미 키를 지정한다. (실제 API 호출 없음)
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(autouse=True)
def _candidate_mode_by_default(monkeypatch, request):
    import evaluator
    evaluator.reset_hint_state()            # 실패 힌트 단계는 테스트마다 처음부터
    """기존 테스트는 후보별 LLM 채점 방식(직전 기본값)을 검증한다. 물건별 판단 방식 테스트는 'object_mode' 마커로 표시한다."""
    if request.node.get_closest_marker("object_mode") is None:
        monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "per-candidate-scoring")
    # 기존 테스트는 hojong 기본(다요인 판단)을 검증한다. 이 브랜치의 기본(context-score)은 'branch_default' 마커 테스트에서만 쓴다.
    if request.node.get_closest_marker("branch_default") is None:
        monkeypatch.setattr(evaluator, "DEFAULT_PROMPT_VARIANTS", frozenset())


def pytest_configure(config):
    config.addinivalue_line("markers", "object_mode: 물건별 판단 방식(기본) 테스트. 프롬프트 변형 환경변수를 비워 둔다.")
    config.addinivalue_line("markers", "branch_default: 이 브랜치의 기본 평가(context-score)를 그대로 쓰는 테스트.")
