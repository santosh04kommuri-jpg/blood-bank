"""Fake versions of the teammates' functions.

We use these in Phases 0-4 while the real modules are not ready.
The function names, inputs and outputs match the shared format in rules.md.
All data here is fake. This is a student prototype, not for real medical use.
"""

VALID_STATUSES = ("AVAILABLE", "RESERVED", "ISSUED", "EXPIRED", "REMOVED")

# Fake "database" kept in memory. Field names match the blood_units table.
_FAKE_UNITS = [
    {
        "unit_id": "BU-FAKE-001",
        "ABO": "O",
        "Rh": "-",
        "collection_date": "2026-12-01",
        "expiry_date": "2026-12-20",
        "slot_id": "R1-S1-P01",
        "status": "AVAILABLE",
    },
    {
        "unit_id": "BU-FAKE-002",
        "ABO": "O",
        "Rh": "-",
        "collection_date": "2026-12-05",
        "expiry_date": "2027-01-15",
        "slot_id": "R1-S1-P02",
        "status": "AVAILABLE",
    },
    {
        "unit_id": "BU-FAKE-003",
        "ABO": "A",
        "Rh": "+",
        "collection_date": "2026-12-08",
        "expiry_date": "2027-01-05",
        "slot_id": "R2-S1-P01",
        "status": "AVAILABLE",
    },
    {
        "unit_id": "BU-FAKE-004",
        "ABO": "B",
        "Rh": "+",
        "collection_date": "2026-12-10",
        "expiry_date": "2027-02-10",
        "slot_id": "R3-S2-P05",
        "status": "AVAILABLE",
    },
    {
        "unit_id": "BU-FAKE-005",
        "ABO": "AB",
        "Rh": "+",
        "collection_date": "2026-12-12",
        "expiry_date": "2027-03-01",
        "slot_id": "R2-S2-P03",
        "status": "AVAILABLE",
    },
]


def get_available_units():
    """Return a list of fake units whose status is AVAILABLE."""
    return [unit.copy() for unit in _FAKE_UNITS if unit["status"] == "AVAILABLE"]


def update_status(unit_id, status):
    """Change a fake unit's status. Return True if changed, False if not."""
    if status not in VALID_STATUSES:
        return False
    for unit in _FAKE_UNITS:
        if unit["unit_id"] == unit_id:
            unit["status"] = status
            return True
    return False


def select_unit(units, abo, rh):
    """Return the fake unit expiring first, or None.

    This is only a placeholder: it matches the blood group exactly.
    The real compatibility and FEFO rules come from the matching teammate.
    """
    matching = [
        unit for unit in units
        if unit.get("ABO") == abo and unit.get("Rh") == rh
    ]
    if not matching:
        return None
    return min(matching, key=lambda unit: unit["expiry_date"])
