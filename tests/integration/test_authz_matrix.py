"""Authorisation matrix generated from the OpenAPI spec: every operation x every role."""

from collections.abc import Callable
from uuid import uuid4

import httpx
import pytest

from assetflow.platform.config import Settings
from assetflow.platform.policy import RULES, Action
from assetflow.platform.principal import Role
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    create_user,
    login,
    make_tenant,
)

pytestmark = pytest.mark.integration

ALL = frozenset(Role)
ADMIN = frozenset({Role.ADMIN})
READERS = frozenset({Role.ADMIN, Role.AUDITOR})
STAFF_WRITE = frozenset({Role.ADMIN, Role.TECHNICIAN})
STAFF_READ = frozenset({Role.ADMIN, Role.TECHNICIAN, Role.AUDITOR})

# Written by hand, independent of policy.RULES: the test compares both to the live behaviour.
EXPECTED: dict[str, frozenset[Role]] = {
    "me_get": ALL,
    "users_list": STAFF_READ,
    "users_get": STAFF_READ,  # plus the record's owner, covered in test_users_api
    "users_create": ADMIN,
    "users_update": ADMIN,
    "me_assets": ALL,
    "assets_list": STAFF_READ,
    "assets_get": ALL,  # requesters only for assets they hold, covered in test_assets_api
    "assets_create": STAFF_WRITE,
    "assets_update": STAFF_WRITE,
    "assets_transition": STAFF_WRITE,
    "assets_history": STAFF_READ,
    "assets_assign": STAFF_WRITE,
    "assets_return": STAFF_WRITE,
    "assets_assignments": STAFF_READ,
    "audit_list": READERS,
    "audit_verify": READERS,
}
RAISERS = frozenset({Role.ADMIN, Role.TECHNICIAN, Role.REQUESTER})

TICKET_EXPECTED: dict[str, frozenset[Role]] = {
    "tickets_list": ALL,
    "tickets_get": ALL,
    "tickets_create": RAISERS,
    "tickets_update": STAFF_WRITE,
    "tickets_transition": RAISERS,
    "tickets_events": ALL,
    "comments_list": ALL,
    "comments_create": RAISERS,
    "attachments_list": ALL,
    "attachments_create": RAISERS,
    "notifications_list": ALL,
    "notifications_read": ALL,
    "sla_calendar_get": STAFF_READ,
    "sla_calendar_put": ADMIN,
    "sla_policies_get": STAFF_READ,
    "sla_policies_put": ADMIN,
}
REPORT_EXPECTED: dict[str, frozenset[Role]] = {
    "reports_asset_state_counts": STAFF_READ,
    "reports_ticket_volume": STAFF_READ,
    "reports_sla": STAFF_READ,
    "reports_mttr": STAFF_READ,
    "reports_warranty_forecast": STAFF_READ,
    "reports_utilisation": STAFF_READ,
    "reports_depreciation": READERS,
}
TEAM_EXPECTED: dict[str, frozenset[Role]] = {
    "teams_list": STAFF_READ,
    "teams_get": STAFF_READ,
    "teams_create": ADMIN,
    "teams_update": ADMIN,
    "teams_delete": ADMIN,
    "teams_member_add": ADMIN,
    "teams_member_remove": ADMIN,
}
EXPECTED.update(TEAM_EXPECTED)
ASSET_EXTRA_EXPECTED: dict[str, frozenset[Role]] = {
    "maintenance_list": STAFF_READ,
    "maintenance_open": STAFF_WRITE,
    "maintenance_close": STAFF_WRITE,
    "seats_get": STAFF_READ,
    "seats_assign": STAFF_WRITE,
    "seats_release": STAFF_WRITE,
}
EXPECTED.update(ASSET_EXTRA_EXPECTED)
TRIAGE_EXPECTED: dict[str, frozenset[Role]] = {
    "triage_get": STAFF_READ,
    "triage_accept": STAFF_WRITE,
    "triage_reject": STAFF_WRITE,
}
EXPECTED.update(TRIAGE_EXPECTED)
EXPECTED.update(TICKET_EXPECTED)
EXPECTED.update(REPORT_EXPECTED)
PUBLIC_API_OPERATIONS = {"auth_login", "auth_refresh", "auth_logout", "auth_jwks"}


async def _operations(client: httpx.AsyncClient) -> list[tuple[str, str, str, str]]:
    spec = (await client.get("/api/v1/openapi.json")).json()
    found = []
    for path, methods in spec["paths"].items():
        if not path.startswith("/api/v1/"):
            continue
        for method, operation in methods.items():
            found.append(
                (method.upper(), path, operation["operationId"], operation.get("x-required-action"))
            )
    return found


async def test_every_api_operation_declares_its_policy_and_is_in_the_matrix(
    client: httpx.AsyncClient,
) -> None:
    operations = await _operations(client)
    assert operations
    for method, path, operation_id, action in operations:
        assert action is not None, f"{method} {path} has no x-required-action"
        if action == "public":
            assert operation_id in PUBLIC_API_OPERATIONS, f"{operation_id} is public but unlisted"
        else:
            assert operation_id in EXPECTED, f"{operation_id} missing from the expected matrix"
            assert Action(action) in RULES
    assert {op[2] for op in operations if op[3] != "public"} == set(EXPECTED)


def test_policy_table_matches_the_hand_written_matrix() -> None:
    by_operation = {
        "me_get": Action.ME_READ,
        "users_list": Action.USER_LIST,
        "users_get": Action.USER_READ,
        "users_create": Action.USER_CREATE,
        "users_update": Action.USER_UPDATE,
        "me_assets": Action.ME_ASSETS,
        "assets_list": Action.ASSET_LIST,
        "assets_get": Action.ASSET_READ,
        "assets_create": Action.ASSET_CREATE,
        "assets_update": Action.ASSET_UPDATE,
        "assets_transition": Action.ASSET_TRANSITION,
        "assets_history": Action.ASSET_HISTORY,
        "assets_assign": Action.ASSET_ASSIGN,
        "assets_return": Action.ASSET_RETURN,
        "assets_assignments": Action.ASSIGNMENT_LIST,
        "audit_list": Action.AUDIT_LIST,
        "audit_verify": Action.AUDIT_VERIFY,
        "tickets_list": Action.TICKET_LIST,
        "tickets_get": Action.TICKET_READ,
        "tickets_create": Action.TICKET_CREATE,
        "tickets_update": Action.TICKET_UPDATE,
        "tickets_transition": Action.TICKET_TRANSITION,
        "tickets_events": Action.TICKET_EVENTS,
        "comments_list": Action.COMMENT_LIST,
        "comments_create": Action.COMMENT_CREATE,
        "attachments_list": Action.ATTACHMENT_LIST,
        "attachments_create": Action.ATTACHMENT_CREATE,
        "notifications_list": Action.NOTIFICATION_LIST,
        "notifications_read": Action.NOTIFICATION_READ,
        "sla_calendar_get": Action.SLA_READ,
        "sla_calendar_put": Action.SLA_WRITE,
        "sla_policies_get": Action.SLA_READ,
        "sla_policies_put": Action.SLA_WRITE,
        "reports_asset_state_counts": Action.REPORT_READ,
        "reports_ticket_volume": Action.REPORT_READ,
        "reports_sla": Action.REPORT_READ,
        "reports_mttr": Action.REPORT_READ,
        "reports_warranty_forecast": Action.REPORT_READ,
        "reports_utilisation": Action.REPORT_READ,
        "reports_depreciation": Action.REPORT_FINANCE,
        "maintenance_list": Action.MAINTENANCE_LIST,
        "maintenance_open": Action.MAINTENANCE_WRITE,
        "maintenance_close": Action.MAINTENANCE_WRITE,
        "seats_get": Action.SEAT_LIST,
        "seats_assign": Action.SEAT_WRITE,
        "seats_release": Action.SEAT_WRITE,
        "teams_list": Action.TEAM_LIST,
        "teams_get": Action.TEAM_LIST,
        "teams_create": Action.TEAM_WRITE,
        "teams_update": Action.TEAM_WRITE,
        "teams_delete": Action.TEAM_WRITE,
        "teams_member_add": Action.TEAM_WRITE,
        "teams_member_remove": Action.TEAM_WRITE,
        "triage_get": Action.TRIAGE_READ,
        "triage_accept": Action.TRIAGE_DECIDE,
        "triage_reject": Action.TRIAGE_DECIDE,
    }
    for operation, action in by_operation.items():
        assert RULES[action].roles == EXPECTED[operation], operation


async def test_every_role_gets_exactly_the_access_the_matrix_says(
    client: httpx.AsyncClient, integration_settings: Callable[..., Settings]
) -> None:
    tenant: TenantFixture = await make_tenant(integration_settings(), "matrix")
    admin = await admin_token(client, tenant)
    tokens = {Role.ADMIN: admin}
    for role in (Role.TECHNICIAN, Role.REQUESTER, Role.AUDITOR):
        email = f"{role.value}@{tenant.slug}.example.com"
        assert (await create_user(client, admin, email, role.value)).status_code == 201
        tokens[role] = (await login(client, tenant.slug, email)).json()["access_token"]

    checked = 0
    for method, path, operation_id, action in await _operations(client):
        if action == "public":
            continue
        url = (
            path.replace("{user_id}", str(uuid4()))
            .replace("{asset_id}", str(uuid4()))
            .replace("{ticket_id}", str(uuid4()))
            .replace("{notification_id}", str(uuid4()))
            .replace("{team_id}", str(uuid4()))
            .replace("{record_id}", str(uuid4()))
        )
        anonymous = await client.request(method, url, json={})
        assert anonymous.status_code == 401, f"anonymous {operation_id}"
        for role, token in tokens.items():
            response = await client.request(method, url, headers=bearer(token), json={})
            if role in EXPECTED[operation_id]:
                assert response.status_code not in (401, 403), f"{role} {operation_id}"
            else:
                assert response.status_code == 403, f"{role} {operation_id}: {response.status_code}"
            checked += 1
    assert checked == len(EXPECTED) * len(Role)
