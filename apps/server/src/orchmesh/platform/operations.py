"""Stable side-effect identities and receipts. Do not infer success from a retry."""

import hashlib
import json

from ..storage import Operation, Task


def identity(*parts) -> str:
    return hashlib.sha256(
        json.dumps(
            parts,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def check_receipt(existing: Operation, tool: str, args: dict) -> dict | None:
    if existing.tool != tool or existing.input_ref != identity(args):
        raise ValueError("Operation identity conflict")
    return existing.receipt


def local_receipt(
    task: Task, key: str, name: str, args: dict, result: dict
) -> Operation:
    return Operation(
        task_id=task.id,
        operation_id=key,
        tool=name,
        input_ref=identity(args),
        writer_epoch=task.writer_epoch,
        receipt={"result": result},
    )
