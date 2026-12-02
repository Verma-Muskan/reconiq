# Investigation agent results

**Not measured yet.** No LLM key was available when this was written, so the agent has been
tested only with a scripted model (it checks the loop, tools and accept/reject flow, not how
well a real model reasons).

To measure it, put `LLM_PROVIDER=groq` and `LLM_API_KEY` (or use Ollama) in `.env`, start the
stack, and run:

```powershell
.venv\Scripts\python.exe evaluation\agent_eval.py --write
```

It reports, on synthetic documents: how often a misread value is corrected to the document's
real value, how often the agent wrongly proposes a correction for a genuine discrepancy, the
share of steps that were valid tool calls, steps per run and seconds per run.
