from dataclasses import asdict, dataclass

from cabinet.deposit.evidence import evidence_identifiers, open_evidence, seal_evidence
from cabinet.layout.catalog import CabinetError, require_identifier


CORRECTION_FIELDS = ('correction_id', 'cabinet_id')
MEMBER_FIELDS = ('grant_id', 'deposit_id', 'actual_grant_id', 'actual_deposit_id', 'actual_slot_id')


@dataclass(frozen=True)
class CorrectionReceipt:
    correction_id: str
    cabinet_id: str
    correction_receipt: str

    def to_json(self) -> dict:
        return asdict(self)


def make_correction_receipt(key: bytes, correction_id: str, cabinet_id: str, members: list | None = None):
    facts = {'correction_id': correction_id, 'cabinet_id': cabinet_id}
    if members is not None:
        facts['members'] = [
            {
                'grant_id': record.grant_id,
                'deposit_id': record.deposit_id,
                'actual_grant_id': record.actual_grant_id,
                'actual_deposit_id': record.actual_deposit_id,
                'actual_slot_id': record.actual_slot_id,
            }
            for record in members
        ]
    token = seal_evidence(key, 'correction', facts)
    return CorrectionReceipt(
        correction_id=correction_id,
        cabinet_id=cabinet_id,
        correction_receipt=token,
    )


def read_correction_receipt(key: bytes, token: str) -> CorrectionReceipt:
    facts = evidence_identifiers(key, 'correction', token, CORRECTION_FIELDS)
    return CorrectionReceipt(**facts, correction_receipt=token)


def read_correction_members(key: bytes, token: str) -> list[dict]:
    envelope = open_evidence(key, 'correction', token)
    raw_members = envelope.get('members')
    if not isinstance(raw_members, list) or len(raw_members) != 2:
        raise CabinetError(409, 'invalid_evidence_binding')
    members = []
    for raw in raw_members:
        if not isinstance(raw, dict):
            raise CabinetError(409, 'invalid_evidence_binding')
        members.append({field: require_identifier(raw.get(field), field) for field in MEMBER_FIELDS})
    return members

