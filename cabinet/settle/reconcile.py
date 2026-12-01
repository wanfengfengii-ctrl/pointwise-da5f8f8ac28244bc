from cabinet.correction.desk import (
    load_member,
    record_corrected_pickup,
    verify_correction_receipt,
)
from cabinet.deposit.receipts import read_deposit_receipt
from cabinet.desk.receipts import load_grant
from cabinet.desk.storage import desk_transaction
from cabinet.layout.catalog import CabinetError, require_identifier
from cabinet.pickup.receipts import read_pickup_receipt
from cabinet.settle.close import close_corrected_grant, close_if_complete, load_closure
from cabinet.settle.verify import VerifiedReceipts, require_matching_receipts


class HttpStatusPayload(dict):
    def __init__(self, payload: dict, status: int):
        super().__init__(payload)
        self.http_status = status


def load_verified_receipts(connection, key: bytes, grant_id: str) -> VerifiedReceipts:
    rows = connection.execute('''
        SELECT kind, evidence FROM verified_receipts WHERE grant_id = ?
    ''', (grant_id,))
    tokens = {row['kind']: row['evidence'] for row in rows}
    return VerifiedReceipts(
        deposit=read_deposit_receipt(key, tokens['deposit']) if 'deposit' in tokens else None,
        pickup=read_pickup_receipt(key, tokens['pickup']) if 'pickup' in tokens else None,
    )


def _record_new_receipts(
    connection, grant_id: str, before: VerifiedReceipts, after: VerifiedReceipts,
) -> None:
    for kind, token in after.to_json().items():
        if token is not None and before.to_json()[kind] is None:
            connection.execute('''
                INSERT INTO verified_receipts (grant_id, kind, evidence) VALUES (?, ?, ?)
            ''', (grant_id, kind.removesuffix('_receipt'), token))


def _merge_receipts(
    connection, key: bytes, grant_id: str, incoming: VerifiedReceipts,
) -> tuple[VerifiedReceipts, object | None]:
    previous = load_verified_receipts(connection, key, grant_id)
    verified = previous.merged_with(incoming)
    _record_new_receipts(connection, grant_id, previous, verified)
    closure = close_if_complete(connection, grant_id, verified)
    return verified, closure


def _grant_payload(connection, key: bytes, grant, verified: VerifiedReceipts, closure) -> dict:
    return {
        'cabinet_id': grant.cabinet_id,
        'grant_id': grant.grant_id,
        'status': 'closed' if closure is not None else 'pending',
        **verified.to_json(),
        'closure': closure.to_json() if closure is not None else None,
    }


def _handle_corrected_pickup(connection, key: bytes, cabinet_id: str, pickup) -> tuple[int, dict]:
    if pickup.cabinet_id != cabinet_id:
        raise CabinetError(409, 'wrong_cabinet')
    grant = load_grant(connection, pickup.grant_id)
    if grant is None:
        raise CabinetError(409, 'receipt_grant_conflict')
    outcome = record_corrected_pickup(connection, pickup)
    if outcome == 'conflict':
        raise CabinetError(409, 'receipt_conflict')
    if outcome == 'held':
        return 202, {
            'cabinet_id': cabinet_id,
            'grant_id': grant.grant_id,
            'status': 'pending',
            'deposit_receipt': None,
            'pickup_receipt': pickup.pickup_receipt,
            'closure': None,
        }

    close_corrected_grant(connection, grant.grant_id, pickup.deposit_id, pickup.pickup_id)
    closure = load_closure(connection, grant.grant_id)
    verified = load_verified_receipts(connection, key, grant.grant_id)
    return 200, _grant_payload(connection, key, grant, verified, closure)


def _handle_plain_pickup(connection, key: bytes, cabinet_id: str, deposit, pickup) -> dict:
    reference = deposit or pickup
    if reference.cabinet_id != cabinet_id:
        raise CabinetError(409, 'wrong_cabinet')
    require_matching_receipts(deposit, pickup)
    grant = load_grant(connection, reference.grant_id)
    if grant is None or (
        grant.cabinet_id, grant.slot_id, grant.grant_id
    ) != (reference.cabinet_id, reference.slot_id, reference.grant_id):
        raise CabinetError(409, 'receipt_grant_conflict')
    incoming = VerifiedReceipts(deposit, pickup)
    verified, closure = _merge_receipts(connection, key, grant.grant_id, incoming)
    return _grant_payload(connection, key, grant, verified, closure)


def _handle_corrected_deposit(connection, key: bytes, cabinet_id: str, deposit) -> dict:
    # An original deposit receipt stays bound to its issuing grant; on a corrected
    # grant it is recorded for the record but never drives slot matching or closure.
    if deposit.cabinet_id != cabinet_id:
        raise CabinetError(409, 'wrong_cabinet')
    grant = load_grant(connection, deposit.grant_id)
    if grant is None or (
        grant.cabinet_id, grant.slot_id, grant.grant_id
    ) != (deposit.cabinet_id, deposit.slot_id, deposit.grant_id):
        raise CabinetError(409, 'receipt_grant_conflict')
    previous = load_verified_receipts(connection, key, grant.grant_id)
    if previous.deposit is not None and previous.deposit != deposit:
        raise CabinetError(409, 'receipt_conflict')
    if previous.deposit is None:
        connection.execute('''
            INSERT INTO verified_receipts (grant_id, kind, evidence)
            VALUES (?, 'deposit', ?)
        ''', (grant.grant_id, deposit.deposit_receipt))
    verified = load_verified_receipts(connection, key, grant.grant_id)
    return _grant_payload(connection, key, grant, verified, load_closure(connection, grant.grant_id))


def reconcile_receipts(store_path, key: bytes, body: dict):
    cabinet_id = require_identifier(body.get('cabinet_id'), 'cabinet_id')
    deposit_token = body.get('deposit_receipt')
    pickup_token = body.get('pickup_receipt')
    correction_token = body.get('correction_receipt')
    if deposit_token is None and pickup_token is None and correction_token is None:
        raise CabinetError(422, 'receipt_required')
    for name, token in (
        ('deposit_receipt', deposit_token),
        ('pickup_receipt', pickup_token),
        ('correction_receipt', correction_token),
    ):
        if token is not None:
            require_identifier(token, name)

    with desk_transaction(store_path) as connection:
        correction_result = None
        if correction_token is not None:
            correction_result = verify_correction_receipt(connection, key, cabinet_id, correction_token)

        deposit = read_deposit_receipt(key, deposit_token) if deposit_token is not None else None
        pickup = read_pickup_receipt(key, pickup_token) if pickup_token is not None else None

        if pickup is not None and pickup.correction_id is not None:
            if correction_token is not None and pickup.correction_id != correction_result['correction_id']:
                raise CabinetError(409, 'receipt_conflict')
            status, payload = _handle_corrected_pickup(connection, key, cabinet_id, pickup)
            if deposit is not None:
                if deposit.grant_id != pickup.grant_id:
                    raise CabinetError(409, 'receipt_pair_conflict')
                payload = _handle_corrected_deposit(connection, key, cabinet_id, deposit)
            return HttpStatusPayload(payload, status)

        if deposit is not None and load_member(connection, deposit.grant_id) is not None:
            payload = _handle_corrected_deposit(connection, key, cabinet_id, deposit)
            if correction_token is not None and pickup is None:
                return {
                    'cabinet_id': cabinet_id,
                    'correction_id': correction_result['correction_id'],
                }
            return payload

        if deposit is None and pickup is None:
            return {
                'cabinet_id': cabinet_id,
                'correction_id': correction_result['correction_id'],
            }

        return _handle_plain_pickup(connection, key, cabinet_id, deposit, pickup)
