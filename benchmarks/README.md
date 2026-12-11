# Benchmarks

Small coding tasks that show how well Derrick works with a model. Run them all with:

```bash
uv run python -m benchmarks groq/openai/gpt-oss-20b
```

This calls the real model, using your own API keys, so it can cost money. Name tasks after the model
to run only those. Each runs in its own temporary directory, where Derrick may change files and run
commands without asking.

A task passes if its check does. The model never sees the check. Results are added to
[results.jsonl](results.jsonl). Models vary, so one run isn't proof of anything.
