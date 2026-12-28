
import argparse
import asyncio
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.booking_agent import run_booking_agent
from app.ai.client import GeminiClient
from app.ai.tool_executor import ToolExecutor
from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.organization import Organization


class SmokeToolExecutor:
    """Allow booking preparation, with explicit control over creation."""

    def __init__(
        self,
        executor: ToolExecutor,
        allow_booking: bool,
    ) -> None:
        self.executor = executor
        self.allow_booking = allow_booking

    def set_current_user_message(self, message: str) -> None:
        self.executor.set_current_user_message(message)


    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        if (
            tool_name == "book_appointment"
            and self.executor._pending_booking is not None
            and not self.allow_booking
        ):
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Interactive AppointNowX booking-agent smoke test."
    )
    parser.add_argument(
        "--allow-booking",
        action="store_true",
        help="Allow actual appointment creation after confirmation.",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()

    organization_id = int(
        input("Development organization ID: ").strip()
    )

    if organization_id <= 0:
        raise ValueError("Organization ID must be positive.")

    allow_booking = False

    if args.allow_booking:
        acknowledgement = input(
            '\nType "CREATE REAL APPOINTMENTS" to enable booking: '
        ).strip()

        if acknowledgement != "CREATE REAL APPOINTMENTS":
            print("Booking creation disabled.")
        else:
            allow_booking = True

    async with AsyncSessionLocal() as session:
        organization = await get_organization(
            session,
            organization_id,
        )

        clinic_timezone = organization.timezone
        timezone = ZoneInfo(clinic_timezone)

        executor = ToolExecutor(
            session=session,
            organization_id=organization_id,
            now=datetime.now(timezone),
        )

        smoke_executor = SmokeToolExecutor(
            executor=executor,
            allow_booking=allow_booking,
        )

        client = GeminiClient(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_seconds=settings.gemini_timeout_seconds,
            max_retries=settings.gemini_max_retries,
        )

        conversation_history: list[dict[str, Any]] = []

        print("\nAppointNowX interactive smoke test")
        print(f"Organization: {organization.name}")
        print(f"Timezone: {clinic_timezone}")
        print(f"Booking creation enabled: {allow_booking}")
        print("\nEnter patient messages. Type /quit to exit.\n")

        try:
            while True:
                try:
                    user_text = input("Patient: ").strip()
                except EOFError:
                    break

                if user_text.lower() in {"/quit", "/exit"}:
                    break

                if not user_text:
                    continue

                conversation_history.append(
                    {
                        "role": "user",
                        "parts": [{"text": user_text}],
                    }
                )

                # Refresh the time before every patient turn.
                executor.now = datetime.now(timezone)

                try:
                    response = await run_booking_agent(
                        llm=client,
                        executor=smoke_executor,
                        messages=conversation_history,
                        conversation_history=conversation_history,
                        today=executor.now.date(),
                        clinic_timezone=clinic_timezone,
                    )

                    print(f"\nAssistant: {response}\n")

                except Exception:
                    print(
                        "\nThe agent encountered an error. "
                        "See the traceback above.\n"
                    )
                    raise

        except KeyboardInterrupt:
            print("\nSmoke test interrupted.")

        finally:
            await client.close()

    print("\nSmoke test ended.")


if __name__ == "__main__":
    asyncio.run(main())
