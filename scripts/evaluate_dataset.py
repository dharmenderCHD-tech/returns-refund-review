import json
from datetime import date
from pathlib import Path

from app import create_app
from app.services.eligibility_service import evaluate_return
from app.services.order_service import get_order
from app.services.policy_service import select_policy
from scripts.seed_demo import seed


def main() -> None:
    app = create_app()
    seed(app)
    dataset_path = Path(__file__).resolve().parents[1] / "data" / "evaluation.json"
    examples = json.loads(dataset_path.read_text(encoding="utf-8"))
    correct = 0
    with app.app_context():
        for example in examples:
            order = get_order(example["order_id"])
            if order is None:
                raise RuntimeError(f"Evaluation order missing: {example['order_id']}")
            result = evaluate_return(
                order,
                select_policy(order),
                evaluated_on=date.fromisoformat(example["evaluated_on"]),
            )
            matched = result.outcome.value == example["expected"]
            correct += int(matched)
            print(
                f"{example['order_id']}: expected={example['expected']} "
                f"actual={result.outcome.value} {'PASS' if matched else 'FAIL'}"
            )
    print(f"Deterministic decision accuracy: {correct}/{len(examples)} ({correct / len(examples):.0%})")
    if correct != len(examples):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
