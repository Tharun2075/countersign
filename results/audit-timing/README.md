# Audit timing

Software timing, not a user study. `python3 tools/audit_timing.py` builds one fresh demo in a temp folder
(MEKO_MODE=fake, GB_LLM=off, zero Meko quota), then answers 24 fixed questions 10 times each from the evidence the
run leaves: 20 "what was decided on PR-x, under which clauses, who decides next" (every other shipped request), which
decisions cited L-01, where PR-0019's L-01 came from, which decisions L-02's revocation reopened, and whether
`countersign verify` passes. Answers are scored against `data/expected.json`. Result: `summary.json`.
