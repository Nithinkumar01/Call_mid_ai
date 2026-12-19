"""Teams, agent assignment and supervisor scope (TEAM-01, TEAM-02, EMP-01, EMP-02, EMP-05)."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from app.core.config import Settings
from tests.api.conftest import API, Account, Mailpit, invite_member, register, set_plan


async def team(client: AsyncClient, admin: Account, name: str, **extra: Any) -> dict[str, Any]:
    r = await client.post(f"{API}/teams", headers=admin.headers, json={"name": name, **extra})
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def add(
    client: AsyncClient, admin: Account, team_id: str, user_id: str, role: str = "agent"
) -> Any:
    return await client.post(
        f"{API}/teams/{team_id}/members",
        headers=admin.headers,
        json={"user_id": user_id, "role": role},
    )


@pytest.fixture
async def org(client: AsyncClient, settings: Settings, mailpit: Mailpit) -> dict[str, Any]:
    """An organization with two teams, two supervisors and three agents."""
    admin = await register(client, settings)
    await set_plan(settings, admin.organization_id, "growth")  # 15 seats
    sup1_id, sup1 = await invite_member(
        client, settings, mailpit, admin, "sup1@acme.example.com", "supervisor"
    )
    sup2_id, sup2 = await invite_member(
        client, settings, mailpit, admin, "sup2@acme.example.com", "supervisor"
    )
    agents = {}
    for name in ("ravi", "priya", "zed"):
        agents[name] = await invite_member(
            client, settings, mailpit, admin, f"{name}@acme.example.com", languages=["te", "en"]
        )
    alpha = await team(client, admin, "Alpha", description="Inbound sales")
    beta = await team(client, admin, "Beta")
    for user_id, t, role in (
        (sup1_id, alpha, "supervisor"),
        (sup2_id, beta, "supervisor"),
        (agents["ravi"][0], alpha, "agent"),
        (agents["priya"][0], alpha, "agent"),
        (agents["zed"][0], beta, "agent"),
    ):
        assert (await add(client, admin, t["id"], user_id, role)).status_code == 200
    return {
        "admin": admin,
        "sup1": (sup1_id, sup1),
        "sup2": (sup2_id, sup2),
        "agents": agents,
        "alpha": alpha,
        "beta": beta,
    }


async def test_team_detail_counts_and_user_team(client: AsyncClient, org: dict[str, Any]) -> None:
    admin = org["admin"]
    detail = (await client.get(f"{API}/teams/{org['alpha']['id']}", headers=admin.headers)).json()
    assert detail["agent_count"] == 2
    assert [a["full_name"] for a in detail["agents"]] == ["Priya", "Ravi"]
    assert [s["email"] for s in detail["supervisors"]] == ["sup1@acme.example.com"]

    ravi_id = org["agents"]["ravi"][0]
    ravi = (await client.get(f"{API}/users/{ravi_id}", headers=admin.headers)).json()
    assert ravi["team"] == {"id": org["alpha"]["id"], "name": "Alpha"}
    assert ravi["languages"] == ["te", "en"]

    listing = (await client.get(f"{API}/teams", headers=admin.headers)).json()
    assert [(t["name"], t["agent_count"]) for t in listing["items"]] == [("Alpha", 2), ("Beta", 1)]

    by_team = (
        await client.get(
            f"{API}/users", headers=admin.headers, params={"team_id": org["beta"]["id"]}
        )
    ).json()
    assert [u["full_name"] for u in by_team["items"]] == ["Zed"]


async def test_agent_has_one_primary_team_and_moves(
    client: AsyncClient, org: dict[str, Any]
) -> None:
    admin = org["admin"]
    ravi_id = org["agents"]["ravi"][0]
    r = await add(client, admin, org["beta"]["id"], ravi_id)
    assert r.status_code == 200
    assert {a["user_id"] for a in r.json()["agents"]} == {ravi_id, org["agents"]["zed"][0]}
    alpha = (await client.get(f"{API}/teams/{org['alpha']['id']}", headers=admin.headers)).json()
    assert alpha["agent_count"] == 1  # moved, not copied
    # Adding again is idempotent.
    assert (await add(client, admin, org["beta"]["id"], ravi_id)).status_code == 200


async def test_role_rules_for_membership(client: AsyncClient, org: dict[str, Any]) -> None:
    admin = org["admin"]
    sup1_id = org["sup1"][0]
    ravi_id = org["agents"]["ravi"][0]
    r = await add(client, admin, org["beta"]["id"], sup1_id, "agent")
    assert r.json()["error"]["code"] == "member_role_mismatch"
    r = await add(client, admin, org["beta"]["id"], ravi_id, "supervisor")
    assert r.json()["error"]["code"] == "member_role_mismatch"
    # A supervisor can supervise many teams; an admin can supervise too.
    assert (await add(client, admin, org["beta"]["id"], sup1_id, "supervisor")).status_code == 200
    r = await add(client, admin, org["beta"]["id"], str(admin.user_id), "supervisor")
    assert r.status_code == 200
    assert len(r.json()["supervisors"]) == 3


async def test_team_names_are_unique_among_active_teams(
    client: AsyncClient, org: dict[str, Any]
) -> None:
    admin = org["admin"]
    r = await client.post(f"{API}/teams", headers=admin.headers, json={"name": "alpha"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "team_name_taken"
    gamma = await team(client, admin, "Gamma")
    r = await client.patch(
        f"{API}/teams/{gamma['id']}", headers=admin.headers, json={"name": "BETA"}
    )
    assert r.json()["error"]["code"] == "team_name_taken"

    await client.post(f"{API}/teams/{gamma['id']}/archive", headers=admin.headers)
    await team(client, admin, "Gamma")  # an archived team's name can be reused
    r = await client.post(f"{API}/teams/{gamma['id']}/unarchive", headers=admin.headers)
    assert r.json()["error"]["code"] == "team_name_taken"


async def test_archive_rules(client: AsyncClient, org: dict[str, Any]) -> None:
    admin = org["admin"]
    beta_id = org["beta"]["id"]
    r = await client.post(f"{API}/teams/{beta_id}/archive", headers=admin.headers)
    assert r.status_code == 409
    assert r.json()["error"]["details"] == {"agents": 1}

    zed_id = org["agents"]["zed"][0]
    r = await client.delete(f"{API}/teams/{beta_id}/members/{zed_id}", headers=admin.headers)
    assert r.status_code == 200
    archived = (await client.post(f"{API}/teams/{beta_id}/archive", headers=admin.headers)).json()
    assert archived["archived_at"] is not None
    assert archived["supervisors"] == []  # supervision ends with the team

    assert (await add(client, admin, beta_id, zed_id)).json()["error"]["code"] == "team_archived"
    active = (await client.get(f"{API}/teams", headers=admin.headers)).json()
    assert [t["name"] for t in active["items"]] == ["Alpha"]
    archived_list = (
        await client.get(f"{API}/teams", headers=admin.headers, params={"status": "archived"})
    ).json()
    assert [t["name"] for t in archived_list["items"]] == ["Beta"]
    assert (await client.post(f"{API}/teams/{beta_id}/unarchive", headers=admin.headers)).json()[
        "archived_at"
    ] is None

    r = await client.delete(f"{API}/teams/{beta_id}/members/{zed_id}", headers=admin.headers)
    assert r.status_code == 404  # not a member any more


async def test_supervisor_scope_follows_team_assignment(
    client: AsyncClient, org: dict[str, Any]
) -> None:
    admin = org["admin"]
    sup1_id, sup1 = org["sup1"]
    ravi_id = org["agents"]["ravi"][0]
    zed_id = org["agents"]["zed"][0]

    teams = (await client.get(f"{API}/teams", headers=sup1.headers)).json()
    assert [t["name"] for t in teams["items"]] == ["Alpha"]
    assert (
        await client.get(f"{API}/teams/{org['beta']['id']}", headers=sup1.headers)
    ).status_code == 404

    users = (await client.get(f"{API}/users", headers=sup1.headers)).json()
    assert {u["full_name"] for u in users["items"]} == {"Ravi", "Priya", "Sup1"}
    assert (await client.get(f"{API}/users/{ravi_id}", headers=sup1.headers)).status_code == 200
    assert (await client.get(f"{API}/users/{zed_id}", headers=sup1.headers)).status_code == 404

    # Supervisors read but never manage.
    assert (await add(client, sup1, org["alpha"]["id"], zed_id)).status_code == 403
    r = await client.post(f"{API}/teams", headers=sup1.headers, json={"name": "Mine"})
    assert r.status_code == 403

    # The scope is re-read on every request: moving Zed into Alpha is visible at once...
    await add(client, admin, org["alpha"]["id"], zed_id)
    assert (await client.get(f"{API}/users/{zed_id}", headers=sup1.headers)).status_code == 200
    # ...and removing the supervisor from Alpha takes everything away immediately.
    await client.delete(
        f"{API}/teams/{org['alpha']['id']}/members/{sup1_id}", headers=admin.headers
    )
    assert (await client.get(f"{API}/teams", headers=sup1.headers)).json()["total"] == 0
    assert (await client.get(f"{API}/users/{ravi_id}", headers=sup1.headers)).status_code == 404


async def test_agents_cannot_see_teams(client: AsyncClient, org: dict[str, Any]) -> None:
    _, ravi = org["agents"]["ravi"]
    assert (await client.get(f"{API}/teams", headers=ravi.headers)).status_code == 403


async def test_invite_and_edit_with_team_and_profile(
    client: AsyncClient, settings: Settings, mailpit: Mailpit, org: dict[str, Any]
) -> None:
    admin = org["admin"]
    alpha_id = org["alpha"]["id"]
    r = await client.post(
        f"{API}/users",
        headers=admin.headers,
        json={
            "email": "new@acme.example.com",
            "full_name": "New Agent",
            "role": "agent",
            "team_id": alpha_id,
            "languages": ["hi", "hi", "en"],
            "hire_date": "2026-11-01",
        },
    )
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["team"]["id"] == alpha_id
    assert new["languages"] == ["hi", "en"]  # de-duplicated
    assert new["hire_date"] == "2026-11-01"

    r = await client.post(
        f"{API}/users",
        headers=admin.headers,
        json={
            "email": "s3@acme.example.com",
            "full_name": "S",
            "role": "supervisor",
            "team_id": alpha_id,
        },
    )
    assert r.json()["error"]["code"] == "team_requires_agent"
    r = await client.post(
        f"{API}/users",
        headers=admin.headers,
        json={
            "email": "x@acme.example.com",
            "full_name": "X",
            "role": "agent",
            "languages": ["xx"],
        },
    )
    assert r.status_code == 422

    beta_id = org["beta"]["id"]
    r = await client.patch(
        f"{API}/users/{new['id']}", headers=admin.headers, json={"team_id": beta_id}
    )
    assert r.json()["team"]["id"] == beta_id
    r = await client.patch(
        f"{API}/users/{new['id']}", headers=admin.headers, json={"team_id": None}
    )
    assert r.json()["team"] is None
    r = await client.patch(
        f"{API}/users/{new['id']}",
        headers=admin.headers,
        json={"languages": None, "hire_date": None},
    )
    assert (r.json()["languages"], r.json()["hire_date"]) == ([], None)


async def test_role_change_removes_mismatched_memberships(
    client: AsyncClient, org: dict[str, Any]
) -> None:
    admin = org["admin"]
    ravi_id = org["agents"]["ravi"][0]
    sup1_id = org["sup1"][0]
    r = await client.put(
        f"{API}/users/{ravi_id}/roles", headers=admin.headers, json={"roles": ["supervisor"]}
    )
    assert r.json()["team"] is None  # a supervisor has no primary team
    r = await client.put(
        f"{API}/users/{sup1_id}/roles", headers=admin.headers, json={"roles": ["agent"]}
    )
    assert r.status_code == 200
    alpha = (await client.get(f"{API}/teams/{org['alpha']['id']}", headers=admin.headers)).json()
    assert alpha["supervisors"] == []
    assert alpha["agent_count"] == 1


async def test_team_branch_must_belong_to_org(
    client: AsyncClient, settings: Settings, org: dict[str, Any]
) -> None:
    other = await register(client, settings, org="Other Co")
    foreign = (
        await client.post(f"{API}/branches", headers=other.headers, json={"name": "F", "code": "F"})
    ).json()
    r = await client.post(
        f"{API}/teams", headers=org["admin"].headers, json={"name": "G", "branch_id": foreign["id"]}
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_branch"
    r = await add(client, org["admin"], org["alpha"]["id"], str(other.user_id))
    assert r.json()["error"]["code"] == "invalid_user"
