from dataclasses import dataclass

from cabinet.correction.receipts import read_correction_members, read_correction_receipt
from cabinet.layout.catalog import CabinetError
from cabinet.pickup.receipts import PickupReceipt


@dataclass(frozen=True)
class DeskCorrectionMember:
    grant_id: str
    correction_id: str
    actual_slot_id: str
    actual_deposit_id: str


def load_verified_correction(connection, correction_id: str) -> dict | None:
    row = connection.execute('''
        SELECT correction_id, cabinet_id, evidence FROM verified_corrections
        WHERE correction_id = ?
    ''', (correction_id,)).fetchone()
    return dict(row) if row is not None else None


def load_member(connection, grant_id: str) -> DeskCorrectionMember | None:
    row = connection.execute('''
        SELECT grant_id, correction_id, actual_slot_id, actual_deposit_id
        FROM correction_members WHERE grant_id = ?
    ''', (grant_id,)).fetchone()
    return DeskCorrectionMember(**dict(row)) if row is not None else None


def verify_correction_receipt(connection, key: bytes, cabinet_id: str, token: str) -> dict:
    receipt = read_correction_receipt(key, token)
    if receipt.cabinet_id != cabinet_id:
        raise CabinetError(409, 'wrong_cabinet')
    stored = load_verified_correction(connection, receipt.correction_id)
    if stored is not None:
        if stored['cabinet_id'] != cabinet_id or stored['evidence'] != token:
            raise CabinetError(409, 'receipt_conflict')
        return {'correction_id': receipt.correction_id, 'cabinet_id': cabinet_id, 'is_new': False}

    member_records = read_correction_members(key, token)
    connection.execute('''
        INSERT INTO verified_corrections (correction_id, cabinet_id, evidence)
        VALUES (?, ?, ?)
    ''', (receipt.correction_id, cabinet_id, token))
    for record in member_records:
        _ensure_grant_exists(connection, record['grant_id'], cabinet_id)
        _insert_member(
            connection,
            DeskCorrectionMember(
                grant_id=record['grant_id'],
                correction_id=receipt.correction_id,
                actual_slot_id=record['actual_slot_id'],
                actual_deposit_id=record['actual_deposit_id'],
            ),
        )
    _sweep_held_pickups(connection, receipt.correction_id)
    return {'correction_id': receipt.correction_id, 'cabinet_id': cabinet_id, 'is_new': True}


def _ensure_grant_exists(connection, grant_id: str, cabinet_id: str) -> None:
    row = connection.execute(
        'SELECT cabinet_id FROM grants WHERE grant_id = ?', (grant_id,),
    ).fetchone()
    if row is None:
        raise CabinetError(409, 'receipt_grant_conflict')
    if row['cabinet_id'] != cabinet_id:
        raise CabinetError(409, 'wrong_cabinet')


def _insert_member(connection, member: DeskCorrectionMember) -> None:
    existing = load_member(connection, member.grant_id)
    if existing is not None and existing != member:
        raise CabinetError(409, 'receipt_conflict')
    if existing is None:
        connection.execute('''
            INSERT INTO correction_members
                (grant_id, correction_id, actual_slot_id, actual_deposit_id)
            VALUES (?, ?, ?, ?)
        ''', (member.grant_id, member.correction_id, member.actual_slot_id, member.actual_deposit_id))


def _sweep_held_pickups(connection, correction_id: str) -> None:
    from cabinet.settle.close import close_corrected_grant

    rows = connection.execute('''
        SELECT grant_id, cabinet_id, slot_id, deposit_id, pickup_id, correction_id, evidence
        FROM held_corrected_pickups WHERE correction_id = ?
    ''', (correction_id,)).fetchall()
    for row in rows:
        member = load_member(connection, row['grant_id'])
        if member is None or member.actual_deposit_id != row['deposit_id'] \
                or member.actual_slot_id != row['slot_id']:
            raise CabinetError(409, 'receipt_pair_conflict')
        _record_verified_pickup(connection, row['grant_id'], row['evidence'])
        connection.execute('DELETE FROM held_corrected_pickups WHERE grant_id = ?', (row['grant_id'],))
        close_corrected_grant(connection, row['grant_id'], row['deposit_id'], row['pickup_id'])


def _record_verified_pickup(connection, grant_id: str, evidence: str) -> None:
    row = connection.execute(
        'SELECT evidence FROM verified_receipts WHERE grant_id = ? AND kind = ?',
        (grant_id, 'pickup'),
    ).fetchone()
    if row is not None:
        if row['evidence'] != evidence:
            raise CabinetError(409, 'receipt_conflict')
        return
    connection.execute('''
        INSERT INTO verified_receipts (grant_id, kind, evidence) VALUES (?, 'pickup', ?)
    ''', (grant_id, evidence))


def record_corrected_pickup(connection, pickup: PickupReceipt) -> str:
    """Persist a corrected pickup; return 'verified', 'held' or 'conflict'."""
    member = load_member(connection, pickup.grant_id)
    correction = load_verified_correction(connection, pickup.correction_id)
    expected = DeskCorrectionMember(
        grant_id=pickup.grant_id,
        correction_id=pickup.correction_id,
        actual_slot_id=pickup.slot_id,
        actual_deposit_id=pickup.deposit_id,
    )
    if member is not None and member != expected:
        return 'conflict'
    if correction is None:
        held = load_held_pickup(connection, pickup.grant_id)
        if held is not None and held.pickup_receipt != pickup.pickup_receipt:
            return 'conflict'
        if held is None:
            hold_corrected_pickup(connection, pickup)
        return 'held'
    if member is None:
        _insert_member(connection, expected)
    _record_verified_pickup(connection, pickup.grant_id, pickup.pickup_receipt)
    return 'verified'


def hold_corrected_pickup(connection, pickup: PickupReceipt) -> None:
    connection.execute('''
        INSERT OR REPLACE INTO held_corrected_pickups
            (grant_id, cabinet_id, slot_id, deposit_id, pickup_id, correction_id, evidence)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (
        pickup.grant_id, pickup.cabinet_id, pickup.slot_id, pickup.deposit_id,
        pickup.pickup_id, pickup.correction_id, pickup.pickup_receipt,
    ))


def load_held_pickup(connection, grant_id: str) -> PickupReceipt | None:
    row = connection.execute('''
        SELECT cabinet_id, slot_id, grant_id, deposit_id, pickup_id, correction_id,
               evidence AS pickup_receipt
        FROM held_corrected_pickups WHERE grant_id = ?
    ''', (grant_id,)).fetchone()
    if row is None:
        return None
    values = dict(row)
    return PickupReceipt(
        cabinet_id=values['cabinet_id'],
        slot_id=values['slot_id'],
        grant_id=values['grant_id'],
        deposit_id=values['deposit_id'],
        pickup_id=values['pickup_id'],
        pickup_receipt=values['pickup_receipt'],
        correction_id=values['correction_id'],
    )
