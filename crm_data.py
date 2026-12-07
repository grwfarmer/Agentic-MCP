"""
crm_data.py - a tiny, fake, Siebel-style CRM back end.

Why this file exists
--------------------
In a real engagement the MCP server would sit in front of an existing system
(Siebel REST/EAI, a middleware layer, or an API gateway). For the demo we
fake that system with SQLite so it runs anywhere with no setup.

The data model borrows Siebel conventions so it is recognisable:
  * Every record has a ROW_ID like "1-2ABC9" (Siebel style).
  * Three business components: Account, Contact, Service Request (SR).
  * SRs carry Area / Sub-Area / Severity / Status picklist values.

ALL DATA HERE IS INVENTED. No real customers.

Everything the MCP server needs goes through the functions at the bottom of
this file, so the server never writes SQL itself. That keeps a clean
"integration layer" boundary: swap this file for real Siebel calls and the
MCP server does not change.
"""

import random
import sqlite3
import string
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path(__file__).parent / "crm.db"

# Picklists, like Siebel List of Values (LOVs). The server validates writes
# against these so the agent cannot invent new values.
SR_STATUSES = ["Open", "In Progress", "Pending Customer", "Closed"]
SR_SEVERITIES = ["1-Critical", "2-High", "3-Medium", "4-Low"]
SR_AREAS = {
    "Billing": ["Incorrect Charge", "Refund Request", "Payment Failure"],
    "Technical": ["Outage", "Degraded Service", "Configuration"],
    "Account": ["Change of Address", "Contract Query", "Cancellation"],
}


def _row_id() -> str:
    """Make a Siebel-style ROW_ID, e.g. '1-7XK2P'."""
    return "1-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=5))


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # rows behave like dicts
    return conn


# ---------------------------------------------------------------------------
# Database set-up and seed data
# ---------------------------------------------------------------------------

def init_db() -> None:
    """Create the tables and fill them with fake data, if not done already."""
    conn = _connect()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS account (
            row_id    TEXT PRIMARY KEY,
            name      TEXT NOT NULL,
            location  TEXT,
            type      TEXT,     -- Customer / Prospect
            status    TEXT,     -- Active / Inactive
            industry  TEXT
        );
        CREATE TABLE IF NOT EXISTS contact (
            row_id      TEXT PRIMARY KEY,
            account_id  TEXT REFERENCES account(row_id),
            first_name  TEXT,
            last_name   TEXT,
            email       TEXT,
            phone       TEXT,
            is_primary  INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS service_request (
            row_id      TEXT PRIMARY KEY,
            sr_number   TEXT UNIQUE,
            account_id  TEXT REFERENCES account(row_id),
            contact_id  TEXT REFERENCES contact(row_id),
            area        TEXT,
            sub_area    TEXT,
            severity    TEXT,
            status      TEXT,
            abstract    TEXT,   -- Siebel's name for the one-line summary
            description TEXT,
            created     TEXT,
            updated     TEXT
        );
        """
    )
    already_seeded = conn.execute("SELECT COUNT(*) FROM account").fetchone()[0] > 0
    if not already_seeded:
        _seed(conn)
    conn.commit()
    conn.close()


def _seed(conn: sqlite3.Connection) -> None:
    random.seed(42)  # same fake data every time, so demos are repeatable
    accounts = [
        ("Northwind Utilities", "Reading", "Customer", "Active", "Energy"),
        ("Bluebell Telecom", "Leeds", "Customer", "Active", "Telecoms"),
        ("Harbour Insurance Group", "Bristol", "Customer", "Active", "Insurance"),
        ("Kestrel Logistics", "Birmingham", "Prospect", "Active", "Transport"),
        ("Oakfield Housing Trust", "Manchester", "Customer", "Inactive", "Public Sector"),
    ]
    first_names = ["Sarah", "James", "Priya", "Tom", "Aisha", "David", "Emma", "Raj", "Claire", "Ben"]
    last_names = ["Patel", "Jones", "Smith", "Khan", "Taylor", "Brown", "Wilson", "Evans", "Hughes", "Clarke"]

    sr_counter = 1000500
    now = datetime(2026, 12, 1, 9, 0)
    for name, location, acc_type, status, industry in accounts:
        acc_id = _row_id()
        conn.execute(
            "INSERT INTO account VALUES (?,?,?,?,?,?)",
            (acc_id, name, location, acc_type, status, industry),
        )
        contact_ids = []
        for i in range(2):
            first, last = random.choice(first_names), random.choice(last_names)
            con_id = _row_id()
            contact_ids.append(con_id)
            domain = name.split()[0].lower() + ".example"
            conn.execute(
                "INSERT INTO contact VALUES (?,?,?,?,?,?,?)",
                (con_id, acc_id, first, last, f"{first}.{last}@{domain}".lower(),
                 f"01632 {random.randint(100000, 999999)}", 1 if i == 0 else 0),
            )
        for _ in range(random.randint(1, 3)):
            area = random.choice(list(SR_AREAS))
            sub_area = random.choice(SR_AREAS[area])
            created = now - timedelta(days=random.randint(1, 30))
            sr_counter += random.randint(1, 50)
            conn.execute(
                "INSERT INTO service_request VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (_row_id(), f"1-{sr_counter}", acc_id, random.choice(contact_ids),
                 area, sub_area, random.choice(SR_SEVERITIES),
                 random.choice(SR_STATUSES), f"{sub_area} reported by customer",
                 f"Customer raised a {sub_area.lower()} issue ({area}).",
                 created.isoformat(timespec="minutes"), created.isoformat(timespec="minutes")),
            )


# ---------------------------------------------------------------------------
# The "integration layer": the only functions the MCP server calls
# ---------------------------------------------------------------------------

def search_accounts(name_contains: str) -> list[dict]:
    conn = _connect()
    rows = conn.execute(
        "SELECT * FROM account WHERE name LIKE ? ORDER BY name",
        (f"%{name_contains}%",),  # parameterised: no SQL injection
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_account(account_id: str) -> dict | None:
    conn = _connect()
    acc = conn.execute("SELECT * FROM account WHERE row_id = ?", (account_id,)).fetchone()
    if acc is None:
        conn.close()
        return None
    contacts = conn.execute(
        "SELECT * FROM contact WHERE account_id = ? ORDER BY is_primary DESC", (account_id,)
    ).fetchall()
    conn.close()
    result = dict(acc)
    result["contacts"] = [dict(c) for c in contacts]
    return result


def list_service_requests(account_id: str, status: str | None = None) -> list[dict]:
    conn = _connect()
    sql = "SELECT * FROM service_request WHERE account_id = ?"
    params: list = [account_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    rows = conn.execute(sql + " ORDER BY created DESC", params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_service_request(sr_number: str) -> dict | None:
    conn = _connect()
    row = conn.execute("SELECT * FROM service_request WHERE sr_number = ?", (sr_number,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_service_request(account_id: str, contact_id: str, area: str, sub_area: str,
                           severity: str, abstract: str, description: str) -> dict:
    """Create an SR. Validates against the picklists, like Siebel would."""
    if area not in SR_AREAS:
        raise ValueError(f"Unknown area '{area}'. Allowed: {list(SR_AREAS)}")
    if sub_area not in SR_AREAS[area]:
        raise ValueError(f"Unknown sub-area '{sub_area}' for {area}. Allowed: {SR_AREAS[area]}")
    if severity not in SR_SEVERITIES:
        raise ValueError(f"Unknown severity '{severity}'. Allowed: {SR_SEVERITIES}")

    conn = _connect()
    contact = conn.execute(
        "SELECT 1 FROM contact WHERE row_id = ? AND account_id = ?", (contact_id, account_id)
    ).fetchone()
    if contact is None:
        conn.close()
        raise ValueError("Contact not found on that account.")

    last = conn.execute("SELECT MAX(CAST(SUBSTR(sr_number, 3) AS INTEGER)) FROM service_request").fetchone()[0]
    sr_number = f"1-{(last or 1000000) + 1}"
    stamp = datetime.now().isoformat(timespec="minutes")
    conn.execute(
        "INSERT INTO service_request VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (_row_id(), sr_number, account_id, contact_id, area, sub_area, severity,
         "Open", abstract, description, stamp, stamp),
    )
    conn.commit()
    conn.close()
    return get_service_request(sr_number)


def update_service_request_status(sr_number: str, new_status: str, comment: str) -> dict:
    if new_status not in SR_STATUSES:
        raise ValueError(f"Unknown status '{new_status}'. Allowed: {SR_STATUSES}")
    conn = _connect()
    cur = conn.execute(
        "UPDATE service_request SET status = ?, updated = ?, "
        "description = description || char(10) || ? WHERE sr_number = ?",
        (new_status, datetime.now().isoformat(timespec="minutes"),
         f"[Status -> {new_status}] {comment}", sr_number),
    )
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        raise ValueError(f"No service request {sr_number}.")
    return get_service_request(sr_number)
