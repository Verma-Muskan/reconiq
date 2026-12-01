"""Runs the hand-specified cases in sample_data/scenarios."""

import json
from pathlib import Path

import pytest

from tests.factories import discrepancy_types, run

SCENARIO_DIR = Path(__file__).resolve().parents[4] / "sample_data" / "scenarios"
SCENARIOS = sorted(SCENARIO_DIR.glob("*.json"))


def test_scenarios_exist() -> None:
    assert len(SCENARIOS) >= 12


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda path: path.stem)
def test_scenario(path: Path) -> None:
    scenario = json.loads(path.read_text(encoding="utf-8"))
    outcome = run(scenario["input"])
    assert {
        "status": outcome.status.value,
        "discrepancy_types": discrepancy_types(outcome),
    } == scenario["expected"]
