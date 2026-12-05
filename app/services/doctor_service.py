
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import EmailAlreadyRegisteredError
from app.core.security import hash_password
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from app.schemas.doctors import DoctorCreateReqst, DoctorUpdateReqst

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.exceptions import (
    DoctorAccessDeniedError,
    DoctorNotFoundError,
)


async def create_doctor(
        session: AsyncSession,
        current_user: User,
        data: DoctorCreateReqst,
) -> Doctor:

    try:
        user = User(
            email=str(data.email),
            hash_password=hash_password(
                data.password.get_secret_value()
            ),
            role=UserRole.DOCTOR,
            is_active=True,
            is_verified=False,
            organization_id=current_user.organization_id,
        )

        session.add(user)
        await session.flush()

        doctor = Doctor(
            user_id=user.id,
            organization_id=current_user.organization_id,
            name=data.name,
            speciality=data.speciality,
            qualifications=data.qualifications,
            years_of_experience=data.years_of_experience,
            bio=data.bio,
            languages=data.languages,
            break_times=[],
        )

        session.add(doctor)
        await session.flush()

        await session.commit()
        await session.refresh(doctor)

        return doctor
    except IntegrityError as exc:
        await session.rollback()

        original_error = exc.orig
        error_code = getattr(original_error, "args", (None,))[0]
        error_message = str(original_error).lower()

        if (
            error_code == 1062
            and "users.email" in error_message
        ):
            raise EmailAlreadyRegisteredError(
                "An acc with this email already exists."
            ) from exc

        raise

    except Exception:
        await session.rollback()
        raise


async def get_doctor(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
) -> Doctor:

    statement = (
        select(Doctor)
        .options(selectinload(Doctor.users))
        .where(
            Doctor.id == doctor_id,
            Doctor.organization_id == current_user.organization_id,
        )
    )

    result = await session.execute(statement)
    doctor = result.scalar_one_or_none()

    if doctor is None:
        raise DoctorNotFoundError

    if (
        current_user.role == UserRole.DOCTOR
        and doctor.user_id != current_user.id
    ):
        raise DoctorAccessDeniedError

    return doctor



async def set_doctor_active(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
    is_active: bool,
) -> Doctor:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    try:
        doctor.users.is_active = is_active

        await session.commit()

        return await get_doctor(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
        )

    except Exception:
        await session.rollback()
        raise


async def update_doctor(
        session: AsyncSession,
        current_user: User,
        doctor_id: int,
        data: DoctorUpdateReqst,

) -> Doctor:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    try:
        update_data = data.model_dump(exclude_unset=True)

        for field, value in update_data.items():
            setattr(doctor, field, value)

        await session.commit()

        return await get_doctor(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
        )

    except Exception:
        await session.rollback()
        raise