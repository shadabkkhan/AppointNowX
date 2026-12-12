import pytest
from pydantic import ValidationError

from app.schemas.patients import PatientInfo


def test_patient_info_accepts_valid_data_and_normalizes_fields() -> None:
    patient = PatientInfo(
        name="  Ali   Khan  ",
        phone="+91 98765-43210",
        email=" TEST@EXAMPLE.COM ",
        age=25,
    )

    assert patient.name == "Ali Khan"
    assert patient.phone == "+919876543210"
    assert patient.email == "test@example.com"
    assert patient.age == 25


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "A", "phone": "+919876543210"},
        {"name": "Ali", "phone": "12345"},
        {"name": "Ali", "phone": "+919876543210", "age": 131},
        {
            "name": "Ali",
            "phone": "+919876543210",
            "unknown": "value",
        },
    ],
)
def test_patient_info_rejects_invalid_data(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        PatientInfo.model_validate(payload)