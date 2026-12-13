import json
from pathlib import Path

from app import create_app
from app.services.response_service import assess_response
from app.services.review_service import build_review
from app.services.scenario_comparison_service import (
    BASE_POLICY_VERSION,
    CUSTOMER_MESSAGE,
    build_scenario_comparison,
)
from scripts.seed_demo import seed


def main() -> None:
    app = create_app()
    seed(app)
    dataset_path = (
        Path(__file__).resolve().parents[1]
        / "data"
        / "olist_scenario_evaluation.json"
    )
    examples = json.loads(dataset_path.read_text(encoding="utf-8"))
    decision_correct = 0
    simulation_version_correct = 0
    base_version_correct = 0
    consistency_correct = 0

    with app.app_context():
        for example in examples:
            comparison = build_scenario_comparison(
                example["scenario_id"],
                customer_unique_id=example["customer_unique_id"],
            )
            matching_indices = [
                index
                for index, option in enumerate(comparison.test_options)
                if option.order.order_id == example["order_id"]
                and option.evaluated_on.isoformat() == example["evaluated_on"]
            ]
            if not matching_indices:
                raise RuntimeError(
                    "Labeled scenario case is unavailable: "
                    f"{example['scenario_id']} / {example['order_id']} / "
                    f"{example['evaluated_on']}"
                )
            case_index = matching_indices[0]
            context = build_review(
                example["order_id"],
                CUSTOMER_MESSAGE,
                scenario_id=example["scenario_id"],
                scenario_case_id=f"{example['scenario_id']}:{case_index}",
                customer_unique_id=example["customer_unique_id"],
            )
            policy_version = (
                context.selection.policy.version if context.selection.policy else None
            )
            response_text = example.get("sample_draft", context.draft.text)
            assessment = assess_response(response_text, context.decision.outcome)

            decision_match = (
                context.decision.outcome.value == example["expected_outcome"]
            )
            simulation_match = (
                policy_version == example["expected_policy_version"]
            )
            base_match = (
                BASE_POLICY_VERSION == example["expected_base_policy_version"]
            )
            consistency_match = (
                assessment.consistent == example["expected_draft_consistent"]
            )
            decision_correct += int(decision_match)
            simulation_version_correct += int(simulation_match)
            base_version_correct += int(base_match)
            consistency_correct += int(consistency_match)

            statuses = (
                f"decision={'PASS' if decision_match else 'FAIL'} "
                f"policy={'PASS' if simulation_match and base_match else 'FAIL'} "
                f"draft={'PASS' if consistency_match else 'FAIL'}"
            )
            print(
                f"{example['scenario_id']} / {example['order_id']}: "
                f"expected={example['expected_outcome']} "
                f"actual={context.decision.outcome.value}; "
                f"policy={BASE_POLICY_VERSION}->{policy_version}; "
                f"draft_consistent={assessment.consistent} {statuses}"
            )

    total = len(examples)
    print(
        f"Decision accuracy: {decision_correct}/{total} "
        f"({decision_correct / total:.0%})"
    )
    print(
        f"Policy-version selection: "
        f"base={base_version_correct}/{total}, "
        f"simulation={simulation_version_correct}/{total}"
    )
    print(
        f"Draft consistency grading: {consistency_correct}/{total} "
        f"({consistency_correct / total:.0%})"
    )
    if any(
        score != total
        for score in (
            decision_correct,
            simulation_version_correct,
            base_version_correct,
            consistency_correct,
        )
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
