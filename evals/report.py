"""Summarize JSONL evidence. Usage: python -m evals.report evals/baseline.jsonl"""
from collections import Counter
import json
from pathlib import Path
from statistics import mean
import sys

from scripts.validate_dataset import DATA

STANDARD_RATES = {
    ("gemini","gemini-3.1-flash-lite"):(.25,1.50),
    ("groq","openai/gpt-oss-20b"):(.17,.36),
}

def summarize(path: Path) -> dict:
    rows=[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    latest={r["id"]:r for r in rows}
    restaurants={row["id"]:row for row in json.loads((DATA/"restaurants.json").read_text(encoding="utf-8"))}
    dessert_ids={case["id"] for case in json.loads((DATA/"intents.json").read_text(encoding="utf-8"))
                 if case["text"].startswith("a dessert ")}
    corrections=[]
    for row in latest.values():
        if row["status"]=="pass" and row["id"] in dessert_ids and any(
                restaurants[item["restaurant_id"]]["cuisine"]!="Desserts" for item in row["items"]):
            row["status"]="fail"
            corrections.append(row["id"])
    counts=Counter(r["status"] for r in latest.values())
    attempts=[a for r in rows for a in r["attempts"]]
    model_attempts = []
    for row in rows:
        for attempt in row["attempts"]:
            metrics = attempt.get("model_usage", {})
            if "attempts" in metrics:
                model_attempts.extend(metrics["attempts"])
            elif metrics:
                model_attempts.append({"provider":"gemini","model":row["model"],"outcome":"ok","usage":metrics})
    usage=[a["usage"] for a in model_attempts if a.get("usage")]
    priced_values = []
    for attempt in model_attempts:
        rate = STANDARD_RATES.get((attempt["provider"],attempt.get("model")))
        if rate and (u := attempt.get("usage")):
            priced_values.append((u.get("promptTokenCount",0) * rate[0] +
                                  (u.get("candidatesTokenCount",0)+u.get("thoughtsTokenCount",0))*rate[1])/1_000_000)
    inp=sum(u.get("promptTokenCount",0) for u in usage)
    out=sum(u.get("candidatesTokenCount",0)+u.get("thoughtsTokenCount",0) for u in usage)
    scorable=counts["pass"]+counts["fail"]
    return dict(category_mismatch_ids=corrections,intents=len(latest),outcomes=dict(counts),scorable_success_rate=counts["pass"]/scorable if scorable else None,
                violations=dict(Counter(v for r in latest.values() for v in r["violations"])),
                attempts=len(attempts),mean_tool_calls=mean(len(a.get("tool_calls",[])) for a in attempts),
                mean_latency_ms=mean(a["elapsed_ms"] for a in attempts),
                attempts_with_usage=len(usage),input_tokens=inp,output_tokens_including_thinking=out,
                provider_outcomes=dict(Counter(a["provider"]+":"+a["outcome"] for a in model_attempts)),
                reported_usage_standard_usd=round(sum(priced_values),8)
                    if usage and len(priced_values)==len(usage) else None)


if __name__=="__main__":
    print(json.dumps(summarize(Path(sys.argv[1])),indent=2))
