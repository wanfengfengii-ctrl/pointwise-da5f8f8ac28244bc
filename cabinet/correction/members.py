import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class CorrectionMember:
    grant_id: str
    deposit_id: str
    actual_grant_id: str
    actual_deposit_id: str
    actual_slot_id: str
    correction_id: str


@dataclass(frozen=True)
class MemberRecord:
    grant_id: str
    deposit_id: str
    actual_grant_id: str
    actual_deposit_id: str
    actual_slot_id: str


def record_members(connection: sqlite3.Connection, records: list[MemberRecord], correction_id: str) -> None:
    for record in records:
        connection.execute('''
            INSERT INTO correction_members
                (grant_id, deposit_id, actual_grant_id, actual_deposit_id,
                 actual_slot_id, correction_id)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (
            record.grant_id, record.deposit_id,
            record.actual_grant_id, record.actual_deposit_id,
            record.actual_slot_id, correction_id,
        ))


def find_correction_member(
    connection: sqlite3.Connection, grant_id: str, deposit_id: str,
) -> CorrectionMember | None:
    row = connection.execute('''
        SELECT grant_id, deposit_id, actual_grant_id, actual_deposit_id,
               actual_slot_id, correction_id
        FROM correction_members WHERE grant_id = ? AND deposit_id = ?
    ''', (grant_id, deposit_id)).fetchone()
    return CorrectionMember(**dict(row)) if row is not None else None


def deposit_already_corrected(connection: sqlite3.Connection, deposit_id: str) -> bool:
    row = connection.execute(
        'SELECT 1 FROM correction_members WHERE deposit_id = ?', (deposit_id,),
    ).fetchone()
    return row is not None
