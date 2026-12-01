from cabinet.correction.members import find_correction_member
from cabinet.deposit.occupancy import CurrentDeposit
from cabinet.deposit.storage import kiosk_transaction
from cabinet.layout.catalog import CabinetError
from cabinet.pickup.receipts import find_pickup_receipt, make_pickup_receipt, record_pickup_receipt
from cabinet.pickup.release import release_actual_deposit, release_bound_deposit
from cabinet.pickup.tickets import find_pickup_binding


def redeem_pickup(store_path, local_cabinet_id: str, receipt_key: bytes, ticket: str):
    with kiosk_transaction(store_path) as connection:
        binding = find_pickup_binding(connection, ticket)
        if binding is None:
            raise CabinetError(409, 'pickup_not_found')
        if binding.cabinet_id != local_cabinet_id:
            raise CabinetError(409, 'wrong_cabinet')
        previous = find_pickup_receipt(connection, binding.deposit_id)
        if previous is not None:
            return previous

        member = find_correction_member(connection, binding.grant_id, binding.deposit_id)
        if member is None:
            released = release_bound_deposit(connection, binding)
            receipt = make_pickup_receipt(receipt_key, released)
        else:
            actual = CurrentDeposit(
                binding.cabinet_id, member.actual_slot_id,
                member.actual_grant_id, member.actual_deposit_id,
            )
            released = release_actual_deposit(connection, actual)
            receipt = make_pickup_receipt(
                receipt_key, released,
                correction_id=member.correction_id,
                binding_deposit_id=binding.deposit_id,
                owner_grant_id=binding.grant_id,
            )
        record_pickup_receipt(connection, receipt)
        return receipt
