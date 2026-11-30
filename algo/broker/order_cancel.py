"""Отмена активных заявок счёта при аварийной паузе роботов (ADR 30.11).

Пауза останавливает только будущие сигналы: уже отправленная заявка может
исполниться позже и разойтись с моделью позиций. Здесь отменяются только заявки
паузируемых роботов — фонд, чужие счета и резервации `pending` не трогаются.
Ошибки одной заявки не мешают отменить остальные и не срывают паузу.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import trade_journal as tj

CANCELLABLE = ("sent", "partial", "uncertain")


def cancel_account_orders(broker: Any, account: str, robot_ids: set[str] | list[str], *,
                          journal: Path | None = None,
                          csv_path: Path | None = None) -> dict[str, Any]:
    """Отменить активные заявки указанных роботов; вернуть итог по каждой."""
    ids = {str(item) for item in robot_ids}
    out: dict[str, Any] = {
        "checked": 0, "cancelled": [], "failed": [], "skipped": [],
    }
    if not ids:
        return out
    for row in tj.records(limit=500, account=account, path=journal):
        if str(row.get("status") or "") not in CANCELLABLE:
            continue
        config = str(row.get("config") or "")
        if not ids.intersection(config.split("+")):
            continue
        out["checked"] += 1
        cid = str(row.get("client_order_id") or "")
        order_id = str(row.get("order_id") or "")
        if not order_id:
            finder = getattr(broker, "find_order", None)
            if finder is None:
                out["skipped"].append(f"{cid}: нет order_id и find_order")
                continue
            try:
                found = finder(cid, account)
            except Exception as exc:  # noqa: BLE001 — одна заявка не роняет остальные
                out["failed"].append(f"{cid}: поиск — {type(exc).__name__}")
                continue
            if found is None:
                out["skipped"].append(f"{cid}: заявка не найдена у брокера")
                continue
            found_order = found.get("order", found)
            order_id = str(found_order.get("order_id")
                           or found_order.get("id") or "")
            if not order_id:
                out["skipped"].append(f"{cid}: у брокера нет order_id")
                continue
        try:
            broker.cancel_order(order_id, account)
            tj.mark_execution(cid, status="cancelled", executed_qty=0,
                              detail="отменено при авто-паузе",
                              path=journal, csv_path=csv_path)
            out["cancelled"].append(cid)
        except Exception as exc:  # noqa: BLE001 — пауза важнее одной отмены
            out["failed"].append(f"{cid}: {type(exc).__name__}: {exc}"[:200])
    return out
