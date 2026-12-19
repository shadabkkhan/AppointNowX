
import asyncio
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.booking_agent import run_booking_agent
from app.ai.client import GeminiClient
from app.ai.tool_executor import ToolExecutor
from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.organization import Organization


class ReadOnlyToolExecutor:
    """Allow discovery and availability checks, never actual bookings."""

    def __init__(self, executor: ToolExecutor) -> None:
        self.executor = executor

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        if tool_name == "book_appointment":
            return {
                "ok": False,
                "error": "booking_disabled_in_smoke_test",
            }

        return await self.executor.execute(tool_name, arguments)


async def get_organization(
    session: AsyncSession,
    organization_id: int,
) -> Organization:
    organization = await session.get(Organization, organization_id)

    if organization is None:
        raise ValueError("Organization was not found.")

    return organization


async def main() -> None:
    organization_id = int(input("Development organization ID: ").strip())
    doctor_id = int(input("Doctor ID: ").strip())
    appointment_type = input("Appointment type: ").strip()
    target_date = date.fromisoformat(
        input("Appointment date (YYYY-MM-DD): ").strip()
    )

    if organization_id <= 0 or doctor_id <= 0:
        raise ValueError("Organization ID and doctor ID must be positive.")

    if len(appointment_type) < 2:
        raise ValueError("Appointment type must contain at least 2 characters.")

    async with AsyncSessionLocal() as session:
        organization = await get_organization(session, organization_id)

        clinic_timezone = organization.timezone
        now = datetime.now(ZoneInfo(clinic_timezone))

        executor = ReadOnlyToolExecutor(
            ToolExecutor(
                session=session,
                organization_id=organization_id,
                now=now,
            )
        )

        client = GeminiClient(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_seconds=settings.gemini_timeout_seconds,
            max_retries=settings.gemini_max_retries,
        )

        try:
            user_message = (
                "Please list bookable doctors and check availability. "
                f"Check doctor ID {doctor_id}, "
                f"appointment type {appointment_type}, "
                f"on {target_date.isoformat()}. "
                "Show the available slots in the clinic timezone. "
                "Do not attempt to book an appointment."
            )

            result = await run_booking_agent(
                llm=client,
                executor=executor,
                messages=[
                    {
                        "role": "user",
                        "parts": [{"text": user_message}],
                    }
                ],
                today=now.date(),
                clinic_timezone=clinic_timezone,
            )

            print("\nGemini booking-agent response:")
            print(result)

            print("\nSmoke test completed.")
            print("Booking execution was disabled.")

        finally:
            await client.close()


if __name__ == "__main__":
    asyncio.run(main())
