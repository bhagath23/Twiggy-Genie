# Try an ordering conversation in PowerShell

Use the root README to start PostgreSQL, migrate and seed. Set GEMINI_API_KEY and persist GENIE_STATE_KEY in the private server environment. To initialize a missing state key in a fresh local setup, run:

```powershell
.\.venv\Scripts\python -c "from dotenv import dotenv_values,set_key; from cryptography.fernet import Fernet; dotenv_values('.env').get('GENIE_STATE_KEY') or set_key('.env','GENIE_STATE_KEY',Fernet.generate_key().decode())" | Out-Null
.\.venv\Scripts\python -m alembic upgrade head
.\.venv\Scripts\python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010
```

In a second window, create an evaluation identity and conversation:

```powershell
$api = 'http://127.0.0.1:8010/api'
$profile = '{"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500}'
$t = Invoke-RestMethod "$api/eval/token" -Method Post -ContentType application/json -Body $profile
$h = @{Authorization="Bearer $($t.token)"}
$c = Invoke-RestMethod "$api/conversations" -Method Post -Headers $h
$url = "$api/conversations/$($c.id)/messages"
$body = @{request_id=[guid]::NewGuid(); text='Order a vegetarian dosa under 500 rupees without peanuts within 60 minutes'} | ConvertTo-Json
(Invoke-WebRequest $url -Method Post -Headers $h -ContentType application/json -Body $body).Content
```

Read the actual confirmation_required event. To decline, send a fresh request_id and text “no”. To adjust an item, send “make it two” and review the resulting preview or rejection. To approve the displayed current preview:

```powershell
$approval = @{request_id=[guid]::NewGuid(); text='confirm'} | ConvertTo-Json
(Invoke-WebRequest $url -Method Post -Headers $h -ContentType application/json -Body $approval).Content
Invoke-RestMethod $url -Headers $h
```

If additional_approval_required appears, review the higher-budget requirement and send a second fresh request only if you approve. Inspect order_placed for the actual order ID. To track it, send “track my order” in that conversation. All orders are simulated.

Run the focused tests with `.\.venv\Scripts\python -m pytest backend/tests/test_agent.py -q -rs` from the root. The live test is gated on a configured Gemini credential.

