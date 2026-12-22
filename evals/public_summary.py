"""Export aggregate evaluation metrics without copying case-level evidence."""
import json
from pathlib import Path

from evals.report import summarize

RUNS = {"baseline": "baseline.jsonl", "first_comparison": "after.jsonl",
        "targeted_reruns": "dessert-fix.jsonl", "provider_smoke": "provider-reliability.jsonl"}
COUNTS = ("pass", "fail", "dataset_blocked", "provider_error")
METRICS = ("intents", "scorable_success_rate", "attempts", "mean_tool_calls",
           "mean_latency_ms", "attempts_with_usage", "input_tokens",
           "output_tokens_including_thinking", "reported_usage_standard_usd")


def main() -> None:
    root = Path(__file__).resolve().parent
    result = {}
    for label, filename in RUNS.items():
        stats = summarize(root / filename)
        result[label] = {
            **{key: stats[key] for key in METRICS},
            "outcomes": {key: stats["outcomes"].get(key, 0) for key in COUNTS},
            "observed_constraint_violations": sum(stats["violations"].values()),
        }
    (root / "public-summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
