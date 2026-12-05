
import pytest
from sqlalchemy import select

from app.core.tokens import create_access_token
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from tests.factories import (
    TEST_PASSWORD,
    make_organization,
    make_user,
)


pytestmark = pytest.mark.anyio


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


async def create_doctor(
    client,
    owner: User,
    *,
    email: str,
    name: str,
    speciality: str = "Dentistry",
) -> int:
    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": email,
            "password": TEST_PASSWORD,
            "name": name,
            "speciality": speciality,
        },
    )

    assert response.status_code == 201, response.text
    return response.json()["id"]


async def set_doctor_flags(
    db_session,
    doctor_id: int,
    *,
    walk_in: bool,
    on_leave: bool,
    is_active: bool = True,
) -> None:
    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None

    user = await db_session.scalar(
        select(User).where(User.id == doctor.user_id)
    )
    assert user is not None

    doctor.walk_in = walk_in
    doctor.on_leave = on_leave
    user.is_active = is_active

    await db_session.flush()


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_only_see_own_organization_doctors(
    client,
    db_session,
    role,
):
    organization_a = await make_organization(db_session)
    organization_b = await make_organization(db_session)

    owner_a = await make_user(
        db_session,
        organization=organization_a,
        role=UserRole.OWNER,
    )
    reader_a = await make_user(
        db_session,
        organization=organization_a,
        role=role,
    )
    owner_b = await make_user(
        db_session,
        organization=organization_b,
        role=UserRole.OWNER,
    )

    doctor_a_id = await create_doctor(
        client,
        owner_a,
        email="doctor-a@example.com",
        name="Dr Clinic A",
    )
    doctor_b_id = await create_doctor(
        client,
        owner_b,
        email="doctor-b@example.com",
        name="Dr Clinic B",
    )

    response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(reader_a),
    )

    assert response.status_code == 200
    data = response.json()

    assert data["total"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["id"] == doctor_a_id
    assert doctor_b_id not in [
        item["id"] for item in data["items"]
    ]


async def test_doctor_cannot_list_doctors(client, db_session):
    doctor_user = await make_user(
        db_session,
        role=UserRole.DOCTOR,
    )

    response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(doctor_user),
    )

    assert response.status_code == 403


async def test_listing_requires_authentication(client):
    response = await client.get("/api/v1/doctors")

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("params", "expected_name"),
    [
        ({"name": "alpha"}, "Dr Alpha"),
        ({"speciality": "ORTHODONTICS"}, "Dr Beta"),
        ({"is_active": "false"}, "Dr Beta"),
        ({"walk_in": "true"}, "Dr Alpha"),
        (
            {
                "name": "alpha",
                "speciality": "dentistry",
                "walk_in": "true",
                "on_leave": "false",
                "is_active": "true",
            },
            "Dr Alpha",
        ),
    ],
)
async def test_doctor_listing_filters(
    client,
    db_session,
    params,
    expected_name,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    alpha_id = await create_doctor(
        client,
        owner,
        email="filter-alpha@example.com",
        name="Dr Alpha",
        speciality="Dentistry",
    )
    beta_id = await create_doctor(
        client,
        owner,
        email="filter-beta@example.com",
        name="Dr Beta",
        speciality="Orthodontics",
    )

    await set_doctor_flags(
        db_session,
        alpha_id,
        walk_in=True,
        on_leave=False,
        is_active=True,
    )
    await set_doctor_flags(
        db_session,
        beta_id,
        walk_in=False,
        on_leave=True,
        is_active=False,
    )

    response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        params=params,
    )

    assert response.status_code == 200
    data = response.json()

    assert data["total"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["name"] == expected_name


async def test_doctor_listing_pagination_is_stable(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    names = [
        "Dr Echo",
        "Dr Alpha",
        "Dr Delta",
        "Dr Charlie",
        "Dr Bravo",
    ]

    for index, name in enumerate(names):
        await create_doctor(
            client,
            owner,
            email=f"pagination-{index}@example.com",
            name=name,
        )

    first_response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        params={"limit": 2, "offset": 0},
    )
    second_response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        params={"limit": 2, "offset": 2},
    )
    beyond_response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        params={"limit": 2, "offset": 10},
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert beyond_response.status_code == 200

    first = first_response.json()
    second = second_response.json()
    beyond = beyond_response.json()

    first_ids = [item["id"] for item in first["items"]]
    second_ids = [item["id"] for item in second["items"]]

    assert first["total"] == 5
    assert second["total"] == 5
    assert beyond["total"] == 5

    assert [item["name"] for item in first["items"]] == [
        "Dr Alpha",
        "Dr Bravo",
    ]
    assert [item["name"] for item in second["items"]] == [
        "Dr Charlie",
        "Dr Delta",
    ]

    assert len(set(first_ids).intersection(second_ids)) == 0
    assert beyond["items"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
    ],
)
async def test_invalid_pagination_parameters_return_422(
    client,
    db_session,
    params,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        params=params,
    )

    assert response.status_code == 422


async def test_percent_search_is_treated_as_literal(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    await create_doctor(
        client,
        owner,
        email="percent-search@example.com",
        name="Dr Normal",
    )

    response = await client.get(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        params={"name": "%"},
    )

    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert response.json()["items"] == []
