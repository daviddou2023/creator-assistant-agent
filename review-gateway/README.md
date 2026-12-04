# Review Gateway

The gateway owns HTTP authentication, task persistence, idempotency, queueing,
Redis progress events, and SSE delivery. The current `app/service_runtime.py`
is a Flask compatibility adapter for the existing dashboard; `app/main.py` is
the new FastAPI entry point and will replace it during the next migration step.

Install the Agent core first, then this project:

```powershell
python -m pip install -e ..\agent-core
python -m pip install -e .
uvicorn app.main:app --reload
```
