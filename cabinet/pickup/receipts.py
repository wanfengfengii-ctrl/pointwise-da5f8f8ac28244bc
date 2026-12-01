import sqlite3
from dataclasses import asdict, dataclass
from uuid import uuid4

from cabinet.deposit.evidence import evidence_identifiers, open_evidence, seal_evidence
from cabinet.layout.catalog import require_identifier
from cabinet.pickup.release import ReleasedDeposit


PICKUP_FIELDS = ('cabinet_id', 'slot_id', 'grant_id', 'deposit_id', 'pickup_id')


@dataclass(frozen=True)
class PickupReceipt:
    cabinet_id: str
    slot_id: str
    grant_id: str
    deposit_id: str
    pickup_id: str
    pickup_receipt: str
    correction_id: str | None = None
    binding_deposit_id: str | None = None

    def to_json(self) -> dict:
        payload = {
            'cabinet_id': self.cabinet_id,
            'slot_id': self.slot_id,
            'grant_id': self.grant_id,
            'deposit_id': self.deposit_id,
            'pickup_id': self.pickup_id,
            'pickup_receipt': self.pickup_receipt,
        }
        if self.correction_id is not None:
            payload['correction_id'] = self.correction_id
        return payload


def make_pickup_receipt(
    key: bytes, released: ReleasedDeposit, correction_id: str | None = None,
    binding_deposit_id: str | None = None, owner_grant_id: str | None = None,
) -> PickupReceipt:
    facts = {**asdict(released.actual), 'pickup_id': uuid4().hex}
    if correction_id is not None:
        facts['correction_id'] = correction_id
        facts['grant_id'] = owner_grant_id
    token = seal_evidence(key, 'pickup', facts)
    return PickupReceipt(
        cabinet_id=released.actual.cabinet_id,
        slot_id=released.actual.slot_id,
        grant_id=owner_grant_id if owner_grant_id is not None else released.actual.grant_id,
        deposit_id=released.actual.deposit_id,
        pickup_id=facts['pickup_id'],
        pickup_receipt=token,
        correction_id=correction_id,
        binding_deposit_id=binding_deposit_id if binding_deposit_id is not None else released.actual.deposit_id,
    )


def record_pickup_receipt(connection: sqlite3.Connection, receipt: PickupReceipt) -> None:
    connection.execute('''
        INSERT INTO pickup_receipts
            (binding_deposit_id, cabinet_id, slot_id, grant_id, deposit_id,
             pickup_id, correction_id, evidence)
        VALUES (:binding_deposit_id, :cabinet_id, :slot_id, :grant_id, :deposit_id,
                :pickup_id, :correction_id, :pickup_receipt)
    ''', {
        'binding_deposit_id': receipt.binding_deposit_id,
        'cabinet_id': receipt.cabinet_id,
        'slot_id': receipt.slot_id,
        'grant_id': receipt.grant_id,
        'deposit_id': receipt.deposit_id,
        'pickup_id': receipt.pickup_id,
        'correction_id': receipt.correction_id,
        'pickup_receipt': receipt.pickup_receipt,
    })


def _from_row(row: sqlite3.Row) -> PickupReceipt:
    values = dict(row)
    return PickupReceipt(
        cabinet_id=values['cabinet_id'],
        slot_id=values['slot_id'],
        grant_id=values['grant_id'],
        deposit_id=values['deposit_id'],
        pickup_id=values['pickup_id'],
        pickup_receipt=values['evidence'],
        correction_id=values['correction_id'],
        binding_deposit_id=values['binding_deposit_id'],
    )


def find_pickup_receipt(connection: sqlite3.Connection, binding_deposit_id: str) -> PickupReceipt | None:
    row = connection.execute('''
        SELECT binding_deposit_id, cabinet_id, slot_id, grant_id, deposit_id,
               pickup_id, correction_id, evidence
        FROM pickup_receipts WHERE binding_deposit_id = ?
    ''', (binding_deposit_id,)).fetchone()
    return _from_row(row) if row is not None else None


def read_pickup_receipt(key: bytes, token: str) -> PickupReceipt:
    facts = evidence_identifiers(key, 'pickup', token, PICKUP_FIELDS)
    envelope = open_evidence(key, 'pickup', token)
    correction_id = None
    if 'correction_id' in envelope:
        correction_id = require_identifier(envelope.get('correction_id'), 'correction_id')
    return PickupReceipt(
        cabinet_id=facts['cabinet_id'],
        slot_id=facts['slot_id'],
        grant_id=facts['grant_id'],
        deposit_id=facts['deposit_id'],
        pickup_id=facts['pickup_id'],
        pickup_receipt=token,
        correction_id=correction_id,
    )
