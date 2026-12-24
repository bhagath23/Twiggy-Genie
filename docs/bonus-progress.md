# Bonus Feature Progress

- **Phase A (Time-of-day IST + Open-Meteo weather suggestions):** Complete & manually verified. Numbered list formatting in replies; discreet Open-Meteo attribution retained in UI only.
- **Phase B (Hinglish support):** Complete & manually verified. Zero extra LLM calls; negation-first confirmation safety; Hinglish replies.
- **Phase C (Voice ordering — Web Speech API):** Implemented in `frontend/src/voice.ts`, `frontend/src/main.tsx`, `frontend/src/style.css`. Review-before-send transcription (`en-IN` / `hi-IN`), speaker toggle for TTS, graceful error handling, no auto-confirmation.
- **Phase D (Group orders):** Skipped per plan.

## Remaining Tasks
- User manual verification of Phase C voice controls in Chrome/Edge (mic permission, `en-IN`/`hi-IN` transcription, TTS readout).
- Commit / push / deploy only after user review and approval.
