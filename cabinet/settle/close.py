import sqlite3
from dataclasses import asdict, dataclass

from cabinet.layout.catalog import CabinetError
from cabinet.settle.verify import VerifiedReceipts


@dataclass(frozen=True)
class Closure:
    deposit_id: str
    pickup_id: str

    def to_json(self) -> dict:
        return asdict(self)


def close_if_complete(connection: sqlite3.Connection, grant_id: str, receipts: VerifiedReceipts) -> Closure | None:
    existing = load_closure(connection, grant_id)
    if existing is not None:
        return existing
    if receipts.deposit is None or receipts.pickup is None:
        return None
    closure = Closure(receipts.deposit.deposit_id, receipts.pickup.pickup_id)
    connection.execute('''
        INSERT INTO closures (grant_id, deposit_id, pickup_id) VALUES (?, ?, ?)
    ''', (grant_id, closure.deposit_id, closure.pickup_id))
    return closure


def close_corrected_grant(
    connection: sqlite3.Connection, grant_id: str, actual_deposit_id: str, pickup_id: str,
) -> Closure:
    existing = load_closure(connection, grant_id)
    if existing is not None:
        if existing.deposit_id != actual_deposit_id or existing.pickup_id != pickup_id:
            raise CabinetError(409, 'receipt_conflict')
        return existing
    closure = Closure(actual_deposit_id, pickup_id)
    connection.execute('''
        INSERT INTO closures (grant_id, deposit_id, pickup_id) VALUES (?, ?, ?)
    ''', (grant_id, closure.deposit_id, closure.pickup_id))
    return closure


def load_closure(connection: sqlite3.Connection, grant_id: str) -> Closure | None:
    row = connection.execute('SELECT deposit_id, pickup_id FROM closures WHERE grant_id = ?', (grant_id,)).fetchone()
    return Closure(**dict(row)) if row is not None else None


def list_unclosed_slots(connection: sqlite3.Connection, cabinet_id: str) -> set[str]:
    rows = connection.execute('''
        SELECT grant.grant_id, grant.slot_id AS original_slot,
               member.actual_slot_id AS actual_slot,
               member.actual_deposit_id AS actual_deposit_id,
               member.correction_id AS correction_id
        FROM grants AS grant
        LEFT JOIN correction_members AS member
          ON member.grant_id = grant.grant_id
        WHERE grant.cabinet_id = ? AND NOT EXISTS (
            SELECT 1 FROM closures WHERE closures.grant_id = grant.grant_id
        )
    ''', (cabinet_id,))
    occupied = set()
    for row in rows:
        if row['correction_id'] is not None:
            # A corrected work physically occupies its actual slot; that slot is
            # releasable only once the deposit held there is consumed by a closure.
            freed = connection.execute(
                'SELECT 1 FROM closures WHERE deposit_id = ?', (row['actual_deposit_id'],),
            ).fetchone()
            if freed is None:
                occupied.add(row['actual_slot'])
        else:
            occupied.add(row['original_slot'])
    return occupied
