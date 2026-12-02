"""FastAPI application entry point."""
from fastapi import FastAPI

app = FastAPI(
    title="DevReady",
    description="GitHub-powered Developer Readiness Platform",
    version="1.0.0"
)


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "application": "DevReady"
    }


@app.get("/")
async def root():
    return {
        "message": "Welcome to DevReady API"
    }