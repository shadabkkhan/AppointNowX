from app.routers.organizations import router as organizations_router

from app.core.config import settings
from app.routers.auth import router as auth_router
from app.routers.doctors import router as doctors_router
from app.routers.doctor_availability import router as doctor_availability_router
from app.routers.admins import router as admins_router

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from app.routers.appointments import router as appointments_router
from app.routers.ai import router as ai_router

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from app.ai.client import GeminiClient

from app.ai.tool_executor import PendingBookingStore

from app.ai.ai_chat import StaffChatStore

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    client: GeminiClient | None = None

    try:
        client = GeminiClient(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_seconds=settings.gemini_timeout_seconds,
            max_retries=settings.gemini_max_retries,
        )

        app.state.gemini_client = client

        yield

    finally:
        if client is not None:
            await client.close()

app = FastAPI(
    title="AppointNowX",
    description="AppointNowX - An Agentic AI dental appointment booking platform",
    version="1.0.0",
    lifespan=lifespan,
)

app.state.pending_booking_store = PendingBookingStore()
app.state.staff_chat_store = StaffChatStore()

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    sanitized_errors = [
        {
            "type": error["type"],
            "loc": error["loc"],
            "msg": error["msg"],
        }
        for error in exc.errors()
    ]

    return JSONResponse(
        status_code=422,
        content={"detail": sanitized_errors},
    )

@app.get("/api/v1/health")
async def health_check():
    return {
        "status": "ok"
    }

app.include_router(
    auth_router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    organizations_router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    doctors_router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    doctor_availability_router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    admins_router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    appointments_router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    ai_router,
    prefix=settings.api_v1_prefix,
)