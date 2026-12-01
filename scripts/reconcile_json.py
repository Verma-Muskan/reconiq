"""Reconcile documents supplied as JSON and print the result.

    .venv\\Scripts\\python.exe scripts\\reconcile_json.py sample_data\\scenarios\\*.json

The file holds either an engine input, or a scenario with an "input" key.
Add --checks to list every rule that ran, or --json for the full output.
"""

import argparse
import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from pydantic import ValidationError  # noqa: E402

from app.domain.reconciliation import reconcile  # noqa: E402
from app.schemas.reconciliation import ReconciliationInput, ReconciliationOutcome  # noqa: E402


def print_summary(outcome: ReconciliationOutcome, show_checks: bool) -> None:
    print(f"Status: {outcome.status.value.replace('_', ' ').upper()}")
    if not outcome.discrepancies:
        print("No discrepancies.")
    for item in outcome.discrepancies:
        line = f" [{item.line_key}]" if item.line_key else ""
        print(f"- {item.severity.value.upper():6} {item.type.value}{line}: {item.description}")
        if item.expected_value is not None or item.actual_value is not None:
            print(f"         expected: {item.expected_value}   actual: {item.actual_value}")
        print(f"         action: {item.suggested_action}")
    if show_checks:
        print("Checks:")
        for check in outcome.checks:
            note = " (note)" if check.informational else ""
            print(f"  {check.status.value:12} {check.rule_id}{note}: {check.explanation}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+")
    parser.add_argument("--checks", action="store_true", help="list every rule that ran")
    parser.add_argument("--json", action="store_true", help="print the full output as JSON")
    options = parser.parse_args()

    # Windows shells do not expand wildcards, so do it here.
    paths = [Path(name) for pattern in options.files for name in sorted(glob.glob(pattern))]
    if not paths:
        print("No matching files.", file=sys.stderr)
        return 2
    for path in paths:
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
            data = ReconciliationInput.model_validate(content.get("input", content))
        except (OSError, json.JSONDecodeError, ValidationError) as error:
            print(f"{path}: {error}", file=sys.stderr)
            return 1
        outcome = reconcile(data)
        if options.json:
            print(outcome.model_dump_json(indent=2))
            continue
        print(f"\n=== {path.name} ===")
        if "description" in content:
            print(content["description"])
        print_summary(outcome, options.checks)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
