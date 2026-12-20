from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from sqlalchemy import text

from core.config import settings
from core.exceptions import AppException
from database.database import engine
from utils.response import error_envelope

from routers import (
    auth,
    department,
    asset,
    category,
    allocation,
    transfer,
    booking,
    maintenance,
    audit,
    report,
    users,
    notification,
)

app = FastAPI(title="AssetFlow API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppException)
async def app_exception_handler(request, exc: AppException):
    return JSONResponse(
        status_code=exc.status_code,
        content=error_envelope(exc.error_code, exc.message, exc.detail),
    )


app.include_router(auth.router)
app.include_router(department.router)
app.include_router(asset.router)
app.include_router(category.router)
app.include_router(allocation.router)
app.include_router(transfer.router)
app.include_router(booking.router)
app.include_router(maintenance.router)
app.include_router(audit.router)
app.include_router(report.router)
app.include_router(users.router)
app.include_router(notification.router)


@app.get("/health")
def health_check():
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/health/ready")
def readiness_check():
    """Readiness: the process can actually reach PostgreSQL."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse(status_code=503, content={"status": "unavailable", "database": "down"})
    return {"status": "ok", "database": "up"}
