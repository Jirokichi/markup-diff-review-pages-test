"""テスト計画書とシナリオテスト実装の対応関係を検証する。"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
import re

PROJECT_ROOT = Path(__file__).parents[2]
TEST_PLAN_PATH = PROJECT_ROOT / "docs/design/markup-diff-review-test-plan.adoc"
SCENARIO_ID_PATTERN = re.compile(r"ADR-SC-\d{3}")


@dataclass(frozen=True, slots=True)
class ScenarioTest:
    """pytestのscenario markerを持つテスト関数を表す。"""

    scenario_id: str
    function_name: str
    docstring: str


def test_test_plan_scenario_mappings_match_pytest_implementations() -> None:
    """テスト計画書のシナリオIDとpytest実装の双方向対応を検証する。"""
    test_plan = TEST_PLAN_PATH.read_text(encoding="utf-8")
    planned_ids = set(SCENARIO_ID_PATTERN.findall(test_plan))
    scenario_tests = tuple(_scenario_tests(PROJECT_ROOT / "tests"))
    implemented_ids = {test.scenario_id for test in scenario_tests}

    assert implemented_ids == planned_ids
    for scenario_test in scenario_tests:
        snake_case_id = scenario_test.scenario_id.lower().replace("-", "_")
        assert snake_case_id in scenario_test.function_name
        assert scenario_test.docstring.startswith(f"{scenario_test.scenario_id}:")
        assert f"`{scenario_test.function_name}`" in test_plan


def _scenario_tests(tests_root: Path) -> tuple[ScenarioTest, ...]:
    """テストツリーからscenario marker付きテストを取得する。

    Args:
        tests_root: unit/e2eテストを含むルートフォルダー。

    Returns:
        scenario markerで宣言されたテスト関数。
    """
    scenario_tests: list[ScenarioTest] = []
    for test_path in sorted(tests_root.rglob("test_*.py")):
        module = ast.parse(test_path.read_text(encoding="utf-8"), filename=test_path)
        for node in ast.walk(module):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            scenario_id = _scenario_marker_id(node)
            if scenario_id is None:
                continue
            scenario_tests.append(
                ScenarioTest(
                    scenario_id=scenario_id,
                    function_name=node.name,
                    docstring=ast.get_docstring(node, clean=False) or "",
                )
            )
    return tuple(scenario_tests)


def _scenario_marker_id(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> str | None:
    """テスト関数のscenario markerからシナリオIDを取得する。

    Args:
        node: Python AST上のテスト関数。

    Returns:
        scenario markerの第1引数。markerがなければNone。
    """
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call) or not decorator.args:
            continue
        function = decorator.func
        if not (
            isinstance(function, ast.Attribute)
            and function.attr == "scenario"
            and isinstance(function.value, ast.Attribute)
            and function.value.attr == "mark"
            and isinstance(function.value.value, ast.Name)
            and function.value.value.id == "pytest"
        ):
            continue
        scenario_id = decorator.args[0]
        if isinstance(scenario_id, ast.Constant) and isinstance(
            scenario_id.value,
            str,
        ):
            return scenario_id.value
    return None
