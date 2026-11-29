
import pytest
from app.schemas.auth import LoginRequest
from pydantic import ValidationError

def test_valid_email_and_password():
    login_request = LoginRequest(
        email="test@example.com",
        password="TestPassword123!",
    )

    assert login_request.email == "test@example.com"
    assert login_request.password.get_secret_value() == "TestPassword123!"


def test_email_normalization():

    login_request = LoginRequest(
        email="    TEST@EXAMPLE.COM    ",
        password="TestPassword123!"
    )

    assert login_request.email == "test@example.com"
    assert login_request.password.get_secret_value() == "TestPassword123!"


def test_empty_password_is_rejected():

    with pytest.raises(ValidationError):
        login_request = LoginRequest(
            email="Test@example.com",
            password="",
        )


def test_whitespace_only_password():
    with pytest.raises(ValidationError):
        login_request = LoginRequest(
            email="Test@example.com",
            password="    ",
        )


def test_missing_required_fields():
    with pytest.raises(ValidationError):
        login_request = LoginRequest(
            email="Test@example.com",
        )

    with pytest.raises(ValidationError):
        login_request = LoginRequest(
            password="TestPassword123!"
        )

def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        login_request = LoginRequest(
            email="Test@example.com",
            password="TestPassowrd123!",
            role="Owner",
        )

def test_passowrd_must_not_appear():
    login_request = LoginRequest(
        email="Test@example.com",
        password="TestPassword123!",
    )

    as_str = str(login_request)
    assert "TestPassword123!" not in as_str
    assert "*********" in as_str

