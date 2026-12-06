"""Fill a running AssetFlow with synthetic demo data (standard library only).

Usage (after `tenant-create`):
    python scripts/seed_demo.py --tenant acme --email admin@acme.test --password '...'
"""

import argparse
import json
import urllib.request
from datetime import date, timedelta

PEOPLE = [
    ("Priya Nair", "technician"),
    ("Tom Becker", "technician"),
    ("Ana Costa", "requester"),
    ("Liam O'Brien", "requester"),
    ("Mei Tanaka", "requester"),
    ("Sam Okafor", "auditor"),
]
ASSETS = [
    ("laptop", "ThinkPad T14 Gen 5", 1450, 150, 36),
    ("laptop", "MacBook Pro 14", 2300, 300, 48),
    ("laptop", "Dell Latitude 7450", 1650, 150, 36),
    ("laptop", "ThinkPad X1 Carbon", 1900, 200, 36),
    ("peripheral", "Dell U2723QE Monitor", 620, 40, 60),
    ("peripheral", "Logitech MX Keys", 110, 0, 36),
    ("peripheral", "Jabra Evolve2 Headset", 280, 20, 36),
    ("license", "Microsoft 365 E3", 4200, 0, 12),
]
TICKETS = [
    (
        "Laptop will not boot after update",
        "Black screen after the latest firmware update.",
        "hardware",
    ),
    ("Need access to the finance share", "New starter in accounts payable.", "access"),
    ("VPN drops every few minutes", "Happens on home Wi-Fi only.", "network"),
    ("Install Figma on my laptop", "Needed for the design review.", "software"),
    ("Second monitor flickers", "Flickers when the dock is connected.", "hardware"),
    ("Cannot print to floor 3 printer", "Queue shows an error.", "other"),
]


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/") + "/api/v1"
        self.token = ""

    def call(self, method: str, path: str, body: dict | None = None, version: int | None = None):
        headers = {"Content-Type": "application/json", "X-AF-CSRF": "1"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if version is not None:
            headers["If-Match"] = f'"v{version}"'
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=30) as res:
            raw = res.read()
        return json.loads(raw) if raw else None


def login(base: str, tenant: str, email: str, password: str) -> Client:
    client = Client(base)
    session = client.call(
        "POST", "/auth/login", {"tenant": tenant, "email": email, "password": password}
    )
    client.token = session["access_token"]
    return client


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()
    admin = login(args.url, args.tenant, args.email, args.password)

    domain = args.email.split("@", 1)[1]
    users = {}
    for name, role in PEOPLE:
        email = f"{name.split()[0].lower()}@{domain}"
        user = admin.call(
            "POST",
            "/users",
            {"email": email, "password": args.password, "display_name": name, "role": role},
        )
        users[name] = (user, email)
    print(f"created {len(users)} users (same password as the admin)")

    assets = []
    for i, (kind, name, cost, salvage, life) in enumerate(ASSETS, start=1):
        bought = date.today() - timedelta(days=90 * i)
        body = {
            "type": kind,
            "tag": f"{kind[:2].upper()}-{1000 + i}",
            "name": name,
            "serial": f"SN{70000 + i}",
            "purchase_date": bought.isoformat(),
            "purchase_cost": f"{cost}.00",
            "salvage_value": f"{salvage}.00",
            "useful_life_months": life,
            "warranty_end": (bought + timedelta(days=365 * 3)).isoformat(),
            "license_seats": 50 if kind == "license" else None,
        }
        asset = admin.call("POST", "/assets", body)
        asset = admin.call(
            "POST", f"/assets/{asset['id']}/transitions", {"to_state": "in_stock"}, asset["version"]
        )
        assets.append(asset)
    holders = [users["Ana Costa"][0]["id"], users["Liam O'Brien"][0]["id"]]
    for asset, holder in zip(assets[:2], holders, strict=True):
        admin.call(
            "POST", f"/assets/{asset['id']}/assignments", {"user_id": holder}, asset["version"]
        )
    print(f"created {len(assets)} assets, 2 assigned")

    requester_names = ["Ana Costa", "Liam O'Brien", "Mei Tanaka"]
    tech = login(args.url, args.tenant, users["Priya Nair"][1], args.password)
    for i, (title, text, category) in enumerate(TICKETS):
        who = login(args.url, args.tenant, users[requester_names[i % 3]][1], args.password)
        ticket = who.call(
            "POST", "/tickets", {"title": title, "description": text, "category": category}
        )
        if i % 3 == 0:
            continue
        ticket = tech.call(
            "POST",
            f"/tickets/{ticket['id']}/transitions",
            {"to_state": "triaged"},
            ticket["version"],
        )
        if i % 3 == 1:
            continue
        ticket = tech.call(
            "POST",
            f"/tickets/{ticket['id']}/transitions",
            {"to_state": "in_progress"},
            ticket["version"],
        )
        tech.call("POST", f"/tickets/{ticket['id']}/comments", {"body": "Looking into this now."})
    print(f"created {len(TICKETS)} tickets")


if __name__ == "__main__":
    main()
