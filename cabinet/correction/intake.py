from dataclasses import dataclass

from cabinet.layout.catalog import CabinetError, require_identifier, require_object


@dataclass(frozen=True)
class CorrectionItem:
    credential: str
    deposit_id: str
    observed_work_id: str


@dataclass(frozen=True)
class CorrectionRequest:
    request_id: str
    items: tuple[CorrectionItem, CorrectionItem]

    def signature(self) -> tuple:
        return tuple(
            (item.credential, item.deposit_id, item.observed_work_id) for item in self.items
        )


def parse_correction_request(body: dict) -> CorrectionRequest:
    request_id = require_identifier(body.get('request_id'), 'request_id')
    raw_items = body.get('items')
    if not isinstance(raw_items, list) or len(raw_items) != 2:
        raise CabinetError(422, 'invalid_items')
    items = []
    for raw in raw_items:
        data = require_object(raw)
        items.append(CorrectionItem(
            credential=require_identifier(data.get('credential'), 'credential'),
            deposit_id=require_identifier(data.get('deposit_id'), 'deposit_id'),
            observed_work_id=require_identifier(data.get('observed_work_id'), 'observed_work_id'),
        ))
    return CorrectionRequest(request_id, (items[0], items[1]))
