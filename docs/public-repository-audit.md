# Public repository audit

## Material to review before publishing

| Location | Material |
| --- | --- |
| evals/baseline.jsonl, evals/after.jsonl, evals/dessert-fix.jsonl, evals/provider-reliability.jsonl | Case-level evidence includes case IDs, agent responses and tool outcomes. Responses and item records expose derived restaurant and dish names, catalogue IDs, prices and dietary or allergen attributes. Across the files, 95 rows contain answers and 34 contain item records. |
| docs/dataset.md, docs/engineering-failures.md, docs/agent.md, docs/walkthrough.md, evals/README.md | Findings, examples or failure explanations include original case details, excerpts, catalogue names, prices or IDs. |
| Backend tests, frontend integration test, MCP examples and deployment smoke | The regression fixtures and examples use some original identifiers, exact dish or restaurant names and sample wording. Use synthetic fixtures and examples for a public source export if permission is unresolved. |
| Existing eval aggregate JSON | Mostly telemetry. Some files retain an official case ID for rubric corrections. Use the new aggregate-only export for sharing. |

The supplied data README describes challenge use. The publicly posted competition rules request a repository and demo submission. I found no explicit redistribution grant for the source dataset or case-level evidence in the materials reviewed. Confirm permission with the organizers before publishing those materials. [Competition rules](https://acciojob.com/aiopen/rules)

## Git history

I scanned 180 distinct reachable blobs from local Git refs, including filenames and binary signatures. The scan found no exact copies of any of the six extracted source files, ZIP signatures, or exact matches for the long source description strings tested. It did find exact sample-request substrings in backend/tests/test_agent.py and docs/walkthrough.md. The four evaluation JSONL files above are also in reachable history. The scan does not cover unpublished remote refs, unreachable objects, re-encoded copies or organization storage outside this checkout.

## Prepared for sharing

Run python -m evals.public_summary from the repository root with the private source files available. The generated evals/public-summary.json uses an explicit field allowlist. It keeps aggregate verdict counts, assessed success, constraint violations, timing, tool usage, token totals and observed-token cost estimates. It omits answers, quotes, per-case details, identifiers, catalogue facts and dataset fingerprints.

The full evidence stays available unchanged in the local checkout. Adding the sanitized export or ignoring existing files cannot remove material already reachable in Git. For public release, use a separately reviewed clean export with synthetic fixtures, or obtain permission to publish the existing material and history. No history changes, evidence deletion or pushes were made.

Provider failures and dataset-blocked cases are reported separately from scorable intents. Costs estimate observed usage only. The different run sizes and excluded cases limit direct comparison.
