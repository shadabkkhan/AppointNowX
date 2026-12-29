from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.booking_agent import run_booking_agent
from app.ai.errors import (
    AIResponseInvalidError,
    AIRateLimitedError,
    AIServiceError,
    AIUnavailableError,
)
from app.ai.tool_executor import ToolExecutor
from app.core.deps import require_roles
from app.core.time import get_now
from app.db.session import get_db
from app.models.organization import Organization
from app.models.user import User, UserRole
from app.schemas.ai import AIChatReqst, AIChatResponse


router = APIRouter(
    prefix="/ai",
    tags=["AI"],
)


@router.post(
    "/chat",
    response_model=AIChatResponse,
)
async def chat_endpoint(
    data: AIChatReqst,
    request: Request,
    now: datetime = Depends(get_now),
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AIChatResponse:

    organization = await session.scalar(
        select(Organization).where(
            Organization.id == current_user.organization_id
        )
    )

    if organization is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        )

    if not organization.chat_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="AI chat is disabled for this organization.",
        )

    try:
        clinic_timezone = ZoneInfo(organization.timezone)
    except ZoneInfoNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Clinic timezone is not configured correctly.",
        ) from None

    clinic_now = now.astimezone(clinic_timezone)

    gemini_client = getattr(
        request.app.state,
        "gemini_client",
        None,
    )

    if gemini_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI service is unavailable.",
        )

    chat_store = request.app.state.staff_chat_store

    async with chat_store.lock_for(
        current_user.organization_id,
        current_user.id,
    ):
        conversation = chat_store.get(
            current_user.organization_id,
            current_user.id,
        )

        user_message = {
            "role": "user",
            "parts": [{"text": data.message}],
        }

        conversation.append(user_message)

        executor = ToolExecutor(
            session=session,
            organization_id=current_user.organization_id,
            user_id=current_user.id,
            now=now,
            pending_booking_store=request.app.state.pending_booking_store,
        )

        try:
            reply = await run_booking_agent(
                llm=gemini_client,
                executor=executor,
                messages=[user_message],
                today=clinic_now.date(),
                clinic_timezone=organization.timezone,
                conversation_history=conversation,
            )

        except AIRateLimitedError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI service is temporarily rate limited. Please try again.",
            ) from None

        except AIUnavailableError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI service is temporarily unavailable.",
            ) from None

        except AIResponseInvalidError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI service returned an invalid response.",
            ) from None

        except AIServiceError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI service request failed.",
            ) from None

        chat_store.save(
            current_user.organization_id,
            current_user.id,
            conversation,
        )

    return AIChatResponse(
        reply=reply,
        tools_used=executor.tools_used,
    )