from app.models.doctor import Doctor
from app.services.availability_service import (
    get_effective_appointment_durations,
)


def test_doctor_durations_override_organization_durations() -> None:
    doctor = Doctor(
        appointment_duration={"consultation": 45},
    )

    result = get_effective_appointment_durations(
        doctor,
        {"consultation": 30, "cleaning": 60},
    )

    assert result == {"consultation": 45}


def test_organization_durations_are_used_when_doctor_has_no_override() -> None:
    doctor = Doctor(appointment_duration=None)
    organization_durations = {"consultation": 30}

    result = get_effective_appointment_durations(
        doctor,
        organization_durations,
    )

    assert result == organization_durations


def test_empty_result_when_no_durations_are_configured() -> None:
    doctor = Doctor(appointment_duration=None)

    result = get_effective_appointment_durations(
        doctor,
        None,
    )

    assert result == {}