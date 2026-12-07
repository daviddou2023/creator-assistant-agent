"""FastAPI entry point for the asynchronous review gateway."""

from fastapi import FastAPI
from app.routers.tasks import router as task_router


app = FastAPI(
    title="Creator Review Gateway", 
    version="0.1.0"
)
app.include_router(
    task_router,
    prefix="/api",
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "review-gateway"}
