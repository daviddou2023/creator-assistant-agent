# Agent Core

Framework-independent LangGraph engine for evidence-driven short-video review.
The package exposes `video_review_agent.runtime.run_agent_task` for workers and
keeps the fixed benchmark under `eval/` so it can run without a web service.

Install from the repository root:

```powershell
python -m pip install -e .\agent-core
python .\demo.py --platform json --video-id demo-video-001
```
