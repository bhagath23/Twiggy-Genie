# Twiggy Genie

AccioJob India AI Open Round 2 · AI Engineering Build · Phase 1

This checkout provides a FastAPI liveness service and an offline audit of the supplied v1 catalog. Ordering, authentication, MCP, the agent and the UI are future work.

## Run locally in PowerShell

From the repository root with Python 3.12 installed, run the following. Skip the first command if the virtual environment already exists.

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r backend/requirements.txt
& $python -m pip check
& $python scripts/validate_dataset.py
& $python -m pytest -q
& $python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second PowerShell window, run `Invoke-RestMethod http://127.0.0.1:8000/` and `Invoke-RestMethod http://127.0.0.1:8000/health`. Expect the name Twiggy Genie and status ok, respectively. Stop Uvicorn with Ctrl+C. Health indicates process liveness only.

The Python requirements pin direct dependencies, including libraries reserved for later phases. No database, Docker daemon, Node installation, .env or API key is needed to run Phase 1.

## Dataset

The six extracted files live in `data/twiggy_genie_v1/`. Keep them unchanged. The validator reads JSON, compares both CSV exports and checks the sample intent structures. It never executes intent text. Errors return exit code 1. Warnings are visible and return 0 unless strict mode is enabled.

```powershell
.\.venv\Scripts\python.exe scripts/validate_dataset.py --strict --all-ids
```

Strict mode is expected to return 1 on the supplied v1 data. Use `--data-dir PATH` to audit a different copy.

See the [audit notes](docs/dataset.md), [architecture and planned contract](ARCHITECTURE.md) and [contributor instructions](AGENTS.md).
