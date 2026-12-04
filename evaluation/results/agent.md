# Investigation agent results

Measured on 2026-12-02 with `evaluation/agent_eval.py --cases 2` against Groq
`openai/gpt-oss-20b` (free tier), on synthetic documents. A small sample: treat it as an
indication, not a benchmark.

| Measure | Result |
|---|---|
| Runs | 8 (2 where a value was misread, 6 genuine discrepancies) |
| Runs that finished with a finding | **0 of 8** |
| Misread values corrected to the document's real value | **0 of 2** |
| Genuine discrepancies where a correction was proposed anyway (should be 0) | 0 of 6 |
| Steps that were valid tool calls | 11 of 11 |
| Median steps per run before it ended | 1 |
| Median seconds per run | 41.4 |

## What this means

With this model the agent is **not usable yet**. Every run ended as *failed* after one to three
steps, and failed runs change nothing, which is the safe outcome. The cause is on the model side:
after seeing the result of a step, `gpt-oss-20b` often answers in its own function-call format
instead of the JSON the request asks for, and Groq rejects that with HTTP 400
(`tool_use_failed` or `json_validate_failed`). The client retries up to five times, which did
not help for the prompts that failed.

Things tried that helped a little (all kept): the model is asked for low reasoning effort;
the prompt calls tools "actions" and the field `action`; history is clipped; 429 and 400 of
these kinds are retried; the error code (never the message) is shown. What was **not** tried:
native function calling (the provider's own tool-call API), a larger model, or Ollama.
The loop, tools, guards and accept/reject flow are covered by automated tests that use a
scripted model, so they are verified; the model's reasoning is what is unproven.

Free-tier limits also matter: Groq allows about 8,000 tokens per minute for this model, and
each step re-sends the history.

## Reproduce

```powershell
.venv\Scripts\python.exe evaluation\agent_eval.py --cases 2
```
