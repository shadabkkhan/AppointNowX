import pytest

from factories import make_user, TEST_PASSWORD
from app.models.user import UserRole
from app.core.exceptions import InvalidCredentialsError, AccountDisabledError
from app.services.auth_service import authenticate_user
import app.services.auth_service as auth_service

async def test_user_with_correct_credentials(db_session):

    create_user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )


    user = await authenticate_user(
        db_session,
        create_user.email,
        TEST_PASSWORD
    )

    assert user.id == create_user.id
    assert user.email == create_user.email
    assert user.role == UserRole.OWNER


async def test_wrong_credential(db_session):

    create_user = await make_user(
        db_session,
        role=UserRole.OWNER,

    )

    with pytest.raises(InvalidCredentialsError):
        await authenticate_user(
        db_session,
        create_user.email,
        "Hello"
    )


async def test_email_not_exist(db_session):

    with pytest.raises(InvalidCredentialsError):
        await authenticate_user(
            db_session,
            "Shadab123@gmail.com",
            TEST_PASSWORD,
        )


async def test_email_matching_case_insensitive(db_session):

    create_user = await make_user(
        db_session,
        role=UserRole.OWNER,
        email="test@example.com",
    )

    user = await authenticate_user(
        db_session,
        "TEST@example.com",
        TEST_PASSWORD
    )

    assert user.id == create_user.id


async def test_inactive_account_with_correct_password(db_session):
    create_user = await make_user(
        db_session,
        role=UserRole.OWNER,
        is_active=False
    )

    with pytest.raises(AccountDisabledError):
        await authenticate_user(
            db_session,
            create_user.email,
            TEST_PASSWORD
        )


async def test_inactive_account_with_wrong_password(db_session):
    create_user = await make_user(
        db_session,
        role=UserRole.OWNER,
        is_active=False,
    )

    with pytest.raises(InvalidCredentialsError):
        await authenticate_user(
            db_session,
            create_user.email,
            "WrongPassword@example123"
        )


async def test_dummy_hash_password(db_session, monkeypatch):
    calls = []

    def verify_fake_password(plain_password, hashed_password):
        calls.append((plain_password, hashed_password))
        return False

    monkeypatch.setattr(
        auth_service,
        "verify_password",
        verify_fake_password,
    )

    with pytest.raises(InvalidCredentialsError):
        await authenticate_user(
            db_session,
            "unknown@example.com",
            TEST_PASSWORD,
        )

    assert len(calls) == 1


async def test_password_longer_than_72_bytes(db_session):
    create_user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    
    with pytest.raises(InvalidCredentialsError):
        await authenticate_user(
            db_session,
            create_user.email,
            "This is a simple ASCII string that is guaranteed to be at least seventy-three characters long."
        )



@pytest.mark.parametrize(
        "role",
        [
            UserRole.OWNER,
            UserRole.DOCTOR,
            UserRole.ADMIN,
        ],
    )

async def test_all_3_roles_can_authenticate(db_session, role):

    create_user = await make_user(
        db_session,
        role=role,
    )

    user = await authenticate_user(
        db_session,
        create_user.email,
        TEST_PASSWORD
    )

    assert user.role == role