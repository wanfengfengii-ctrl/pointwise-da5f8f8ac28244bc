import json
import sqlite3
from dataclasses import dataclass
from uuid import uuid4

from cabinet.correction.intake import parse_correction_request
from cabinet.correction.members import MemberRecord, deposit_already_corrected, record_members
from cabinet.correction.receipts import make_correction_receipt
from cabinet.deposit.check import check_delivery_grant
from cabinet.deposit.occupancy import CurrentDeposit, find_current_deposit
from cabinet.deposit.receipts import find_deposit_receipt
from cabinet.deposit.storage import kiosk_transaction
from cabinet.desk.receipts import GrantReceipt
from cabinet.layout.catalog import CabinetError
from cabinet.layout.fit import fits_width
from cabinet.layout.installation import load_cabinet


@dataclass(frozen=True)
class _Member:
    grant: GrantReceipt
    current: CurrentDeposit
    observed_work_id: str

    @property
    def grant_id(self) -> str:
        return self.grant.grant_id

    @property
    def deposit_id(self) -> str:
        return self.current.deposit_id


def _load_previous(connection: sqlite3.Connection, request_id: str) -> dict | None:
    row = connection.execute(
        'SELECT evidence AS correction_receipt, correction_id, cabinet_id, request_signature '
        'FROM correction_requests WHERE request_id = ?',
        (request_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def _build_member(connection, local_cabinet_id: str, grant_key: bytes, item) -> _Member:
    grant = check_delivery_grant(connection, grant_key, local_cabinet_id, item.credential)
    receipt = find_deposit_receipt(connection, grant.grant_id)
    if receipt is None or receipt.deposit_id != item.deposit_id:
        raise CabinetError(409, 'correction_deposit_mismatch')
    current = find_current_deposit(connection, grant.cabinet_id, grant.slot_id)
    if current is None or current.grant_id != grant.grant_id or current.deposit_id != item.deposit_id:
        raise CabinetError(409, 'correction_deposit_not_current')
    return _Member(grant=grant, current=current, observed_work_id=item.observed_work_id)


def _validate_pair(connection, cabinet_id: str, first: _Member, second: _Member) -> None:
    if first.grant.cabinet_id != cabinet_id or second.grant.cabinet_id != cabinet_id:
        raise CabinetError(409, 'wrong_cabinet')
    if first.grant.slot_id == second.grant.slot_id:
        raise CabinetError(409, 'correction_same_slot')
    if first.grant.grant_id == second.grant.grant_id or first.deposit_id == second.deposit_id:
        raise CabinetError(409, 'correction_same_deposit')
    if first.grant.work_id == second.grant.work_id:
        raise CabinetError(409, 'correction_indistinguishable_works')
    if first.observed_work_id != second.grant.work_id or second.observed_work_id != first.grant.work_id:
        raise CabinetError(409, 'correction_labels_not_swapped')

    cabinet = load_cabinet(connection, cabinet_id)
    slot_widths = {slot.slot_id: slot for slot in cabinet.slots}
    for member, host in ((first, second.grant.slot_id), (second, first.grant.slot_id)):
        slot = slot_widths.get(host)
        if slot is None or not fits_width(slot, member.grant.width):
            raise CabinetError(409, 'correction_actual_slot_misfit')


def _crossed_records(first: _Member, second: _Member) -> list[MemberRecord]:
    """Each work's actual deposit is the other grant's physical deposit."""
    return [
        MemberRecord(
            grant_id=first.grant_id,
            deposit_id=first.deposit_id,
            actual_grant_id=second.current.grant_id,
            actual_deposit_id=second.current.deposit_id,
            actual_slot_id=second.current.slot_id,
        ),
        MemberRecord(
            grant_id=second.grant_id,
            deposit_id=second.deposit_id,
            actual_grant_id=first.current.grant_id,
            actual_deposit_id=first.current.deposit_id,
            actual_slot_id=first.current.slot_id,
        ),
    ]


def accept_correction(
    store_path, local_cabinet_id: str, grant_key: bytes, receipt_key: bytes, body: dict,
) -> dict:
    request = parse_correction_request(body)
    signature = json.dumps(request.signature(), separators=(',', ':'), ensure_ascii=False)
    with kiosk_transaction(store_path) as connection:
        previous = _load_previous(connection, request.request_id)
        if previous is not None:
            if previous['cabinet_id'] != local_cabinet_id:
                raise CabinetError(409, 'wrong_cabinet')
            if previous['request_signature'] != signature:
                raise CabinetError(409, 'request_conflict')
            return {
                'correction_id': previous['correction_id'],
                'cabinet_id': previous['cabinet_id'],
                'correction_receipt': previous['correction_receipt'],
            }

        first = _build_member(connection, local_cabinet_id, grant_key, request.items[0])
        second = _build_member(connection, local_cabinet_id, grant_key, request.items[1])
        _validate_pair(connection, local_cabinet_id, first, second)
        if deposit_already_corrected(connection, first.deposit_id) \
                or deposit_already_corrected(connection, second.deposit_id):
            raise CabinetError(409, 'correction_already_recorded')

        correction_id = uuid4().hex
        records = _crossed_records(first, second)
        record_members(connection, records, correction_id)
        receipt = make_correction_receipt(receipt_key, correction_id, local_cabinet_id, records)
        connection.execute('''
            INSERT INTO correction_requests
                (request_id, correction_id, cabinet_id, request_signature, evidence)
            VALUES (?, ?, ?, ?, ?)
        ''', (request.request_id, correction_id, local_cabinet_id, signature, receipt.correction_receipt))
        return receipt.to_json()
