"""
Production-boundary guard: scripts/check_production_boundaries.py (roadmap P0 criterion 3).
"""
import importlib.util
from pathlib import Path

import pytest

# Unit tier: no Postgres needed (Phase 1 Stage 1.0a test tiers, see conftest.py).
pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]


def _guard():
    spec = importlib.util.spec_from_file_location(
        "check_production_boundaries", REPO_ROOT / "scripts" / "check_production_boundaries.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, content in {"frontend/lib/ok.ts": "export const x = 1;\n", **files}.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return tmp_path


def test_boundary_guard_passes_on_repository():
    assert _guard().main(["guard", str(REPO_ROOT)]) == 0


def test_boundary_guard_passes_on_clean_tree(tmp_path):
    root = _tree(tmp_path, {
        "backend/main.py": "from services.llm import get\n",
        "backend/services/__init__.py": "",
        "backend/services/llm.py": "def get():\n    return 1\n",
    })
    assert _guard().main(["guard", str(root)]) == 0


@pytest.mark.parametrize("files,expected", [
    # test double reachable through a function-local import two hops away
    ({"backend/main.py": "def f():\n    from services.llm import get\n",
      "backend/services/__init__.py": "",
      "backend/services/llm.py": "from services.fixtures import DeterministicTestProvider\n",
      "backend/services/fixtures.py": "class DeterministicTestProvider: pass\n"},
     "DeterministicTestProvider"),
    # legacy env switch
    ({"backend/main.py": "import os\nX = os.environ.get('MOCK_LLM_PROVIDER')\n"}, "MOCK_LLM_PROVIDER"),
    # test tooling
    ({"backend/main.py": "from unittest.mock import MagicMock\n"}, "unittest.mock"),
    # importing the test package
    ({"backend/main.py": "import tests.helpers\n", "backend/tests/__init__.py": "",
      "backend/tests/helpers.py": "x = 1\n"}, "non-production module"),
    # frontend fabricated data
    ({"backend/main.py": "x = 1\n", "frontend/lib/api.ts": "import { extendedDeals } from '../data/extended_deals';\n"},
     "fabricated deal dataset"),
])
def test_boundary_guard_detects_violations(tmp_path, capsys, files, expected):
    root = _tree(tmp_path, files)
    assert _guard().main(["guard", str(root)]) == 1
    assert expected in capsys.readouterr().out


def test_boundary_guard_fails_when_nothing_checked(tmp_path):
    assert _guard().main(["guard", str(tmp_path)]) == 1
