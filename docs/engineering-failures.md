# Engineering failure log

## Phase 4 — exact dish preference

The initial replacement test requested Idli Sambar and received Idli Sambar (Combo). The catalogue's substring search accepted both and ETA ranking put the combo first. The agent now ranks exact requested dish and restaurant names ahead of other eligible substring matches, using ETA and original IDs for subsequent ties. The regression test checks the actual replacement preview.
