"""FastAPI entry point for the asynchronous review gateway."""

from fastapi import FastAPI


app = FastAPI(title="Creator Review Gateway", version="0.1.0")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "review-gateway"}
