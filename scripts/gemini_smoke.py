
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from app.ai.client import GeminiClient
from app.ai.prompts import PATIENT_MESSAGE_ANALYSIS_PROMPT
from app.ai.schemas import PatientMessageAnalysis
from app.core.config import settings


async def main() -> None:
    clinic_timezone = "Asia/Kolkata"
    today = datetime.now(ZoneInfo(clinic_timezone)).date()

    system_prompt = PATIENT_MESSAGE_ANALYSIS_PROMPT.format(
        today=today.isoformat(),
        clinic_timezone=clinic_timezone,
    )

    client = GeminiClient(
        api_key=settings.gemini_api_key.get_secret_value(),
        model=settings.gemini_model,
        timeout_seconds=settings.gemini_timeout_seconds,
        max_retries=settings.gemini_max_retries,
    )

    try:
        result = await client.generate_structured(
            system=system_prompt,
            user_text="Hi, I need a cleaning next Tuesday morning",
            schema=PatientMessageAnalysis,
        )

        print("Gemini response:")
        print(result.model_dump(mode="json"))

    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
