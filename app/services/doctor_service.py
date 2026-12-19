
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import EmailAlreadyRegisteredError
from app.core.security import hash_password
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from app.schemas.doctors import DoctorCreateReqst, DoctorUpdateReqst, DoctorListFilters

from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.core.exceptions import (
    DoctorAccessDeniedError,
    DoctorNotFoundError,
)

from app.models.organization import Organization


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


async def update_doctor_appointment_durations(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
    appointment_duration: dict[str, int],
) -> Doctor:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    try:
        doctor.appointment_duration = (
            dict(appointment_duration)
            if appointment_duration
            else None
        )

        await session.commit()

        return await get_doctor(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
        )

    except Exception:
        await session.rollback()
        raise


def _build_doctor_list_conditions(
    organization_id: int,
    filters: DoctorListFilters,
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        Doctor.organization_id == organization_id,
    ]

    if filters.name is not None:
        conditions.append(
            Doctor.name.contains(filters.name, autoescape=True)
        )

    if filters.speciality is not None:
        conditions.append(
            Doctor.speciality.contains(
                filters.speciality,
                autoescape=True,
            )
        )

    if filters.is_active is not None:
        conditions.append(User.is_active == filters.is_active)

    if filters.walk_in is not None:
        conditions.append(Doctor.walk_in == filters.walk_in)

    if filters.on_leave is not None:
        conditions.append(Doctor.on_leave == filters.on_leave)

    return conditions


async def list_doctors(
    session: AsyncSession,
    current_user: User,
    filters: DoctorListFilters,
    limit: int,
    offset: int,
) -> tuple[list[tuple[Doctor, User]], int]:

    conditions = _build_doctor_list_conditions(
        organization_id=current_user.organization_id,
        filters=filters,
    )

    rows_statement = (
        select(Doctor, User)
        .join(User, Doctor.user_id == User.id)
        .where(*conditions)
        .order_by(Doctor.name, Doctor.id)
        .limit(limit)
        .offset(offset)
    )

    count_statement = (
        select(func.count(Doctor.id))
        .join(User, Doctor.user_id == User.id)
        .where(*conditions)
    )

    rows_result = await session.execute(rows_statement)
    count_result = await session.execute(count_statement)

    rows = [
        (doctor, user)
        for doctor, user in rows_result.all()
    ]

    total = count_result.scalar_one()

    return rows, total


async def list_bookable_doctors(
    session: AsyncSession,
    organization_id: int,
    speciality: str | None = None,
) -> list[dict[str, object]]:

    from app.services.availability_service import (
        get_effective_appointment_durations,
    )
    conditions: list[ColumnElement[bool]] = [
        Doctor.organization_id == organization_id,
        User.is_active.is_(True),
        Doctor.on_leave.is_(False),
    ]

    if speciality is not None and speciality.strip():
        conditions.append(
            func.lower(Doctor.speciality).contains(
                speciality.strip().lower(),
                autoescape=True,
            )
        )

    statement = (
        select(Doctor, Organization.appointment_duration)
        .join(User, Doctor.user_id == User.id)
        .join(
            Organization,
            Doctor.organization_id == Organization.id,
        )
        .where(*conditions)
        .order_by(Doctor.name, Doctor.id)
        .limit(20)
    )

    result = await session.execute(statement)

    doctors: list[dict[str, object]] = []

    for doctor, organization_durations in result.all():
        effective_durations = get_effective_appointment_durations(
            doctor,
            organization_durations,
        )

        appointment_types = list(effective_durations.keys())

        if not appointment_types:
            continue

        doctors.append(
            {
                "id": doctor.id,
                "name": doctor.name,
                "speciality": doctor.speciality,
                "appointment_types": appointment_types,
            }
        )

    return doctors