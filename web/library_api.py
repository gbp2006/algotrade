"""API Библиотеки: алгоритмы → шаблоны роботов → развёрнутые инстансы.

Шаблон живет в `robot_templates` и не имеет счёта: торговать может только инстанс,
созданный через `deploy`. Все действия панели имеют кнопки в `webui/src/sections/Library.tsx`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from algo import robot_library as lib, robot_schedule, robot_templates as rt
from algo.robot_naming import generated_id
from algo.robot_store import ConflictError, RobotStore, StoreError
from web import instances_api as ia

router = APIRouter(prefix="/api", tags=["library"])


def get_store() -> RobotStore:
    return ia.get_store()


def _fail(exc: Exception) -> None:
    if isinstance(exc, ConflictError):
        raise HTTPException(409, str(exc))
    if isinstance(exc, StoreError):
        raise HTTPException(400, str(exc))
    raise HTTPException(400, str(exc))


def specs_payload(store: RobotStore) -> list[dict[str, Any]]:
    out = []
    for spec in lib.list_specs():
        saved = store.get_algorithm_description(spec.id)
        out.append({
            "id": spec.id, "strategy": spec.strategy,
            "title": ia.sd.name(spec.strategy),
            "description": saved or spec.description,
            "custom_description": bool(saved),
            "about": ia.sd.describe(spec.strategy),
            "defaults": spec.defaults, "schema": spec.schema,
            "instruments": list(spec.instruments), "examples": list(spec.examples),
        })
    return out


def templates_payload(store: RobotStore) -> list[dict[str, Any]]:
    out = []
    for template in store.list_templates():
        row = dict(template)
        row["deployments"] = len(store.list_instances(template_id=template["id"]))
        out.append(row)
    return out


@router.get("/library")
def library(store: RobotStore = Depends(get_store)):
    return {"specs": specs_payload(store), "templates": templates_payload(store)}


@router.patch("/specs/{spec_id}/description")
def update_spec_description(spec_id: str, payload: dict,
                            store: RobotStore = Depends(get_store)):
    try:
        description = store.set_algorithm_description(
            spec_id, str(payload.get("description") or ""))
    except (StoreError, ValueError) as exc:
        _fail(exc)
    return {"id": spec_id, "description": description}


@router.post("/library/templates", status_code=201)
def create_template(payload: dict, store: RobotStore = Depends(get_store)):
    data = dict(payload)
    name = str(data.get("name") or "").strip()
    tid = str(data.get("id") or "").strip() or generated_id(
        name or str(data.get("spec_id") or "template"),
        f"{data.get('spec_id') or 'template'}-template",
        lambda iid: store.get_template(iid) is not None)
    try:
        return store.create_template({**data, "id": tid, "name": name or tid})
    except (StoreError, ValueError) as exc:
        _fail(exc)


@router.patch("/library/templates/{tid}")
def update_template(tid: str, payload: dict,
                    store: RobotStore = Depends(get_store)):
    data = dict(payload)
    try:
        version = int(data.pop("version"))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(400, "нужна версия шаблона (version)") from exc
    try:
        return store.update_template(tid, data, version,
                                     reason=str(data.get("reason") or ""))
    except (StoreError, ValueError) as exc:
        _fail(exc)


@router.delete("/library/templates/{tid}")
def delete_template(tid: str, store: RobotStore = Depends(get_store)):
    try:
        return store.delete_template(tid)
    except StoreError as exc:
        _fail(exc)


@router.post("/library/templates/from-instance/{iid}", status_code=201)
def template_from_instance(iid: str, payload: dict,
                           store: RobotStore = Depends(get_store)):
    instance = store.get_instance(iid)
    if instance is None:
        raise HTTPException(404, f"нет инстанса {iid}")
    data = rt.template_from_instance(
        instance, store, name=str((payload or {}).get("name") or ""))
    data["id"] = generated_id(
        data["name"], f"{data['spec_id']}-{iid}",
        lambda iid_: store.get_template(iid_) is not None)
    try:
        return store.create_template(data)
    except (StoreError, ValueError) as exc:
        _fail(exc)


@router.post("/library/templates/{tid}/clone", status_code=201)
def clone_template(tid: str, payload: dict,
                   store: RobotStore = Depends(get_store)):
    template = store.get_template(tid)
    if template is None:
        raise HTTPException(404, f"нет шаблона {tid}")
    data = rt.clone_template(
        template, str((payload or {}).get("name") or f"{template['name']} — копия"),
        lambda iid: store.get_template(iid) is not None)
    try:
        return store.create_template(data)
    except (StoreError, ValueError) as exc:
        _fail(exc)


@router.post("/library/templates/{tid}/deploy")
def deploy_template(tid: str, payload: dict,
                    store: RobotStore = Depends(get_store)):
    template = store.get_template(tid)
    if template is None:
        raise HTTPException(404, f"нет шаблона {tid}")
    ids = [str(x) for x in (payload or {}).get("accounts") or []]
    if not ids:
        raise HTTPException(400, "выберите хотя бы один счёт")
    accounts, errors = [], []
    for acc_id in ids:
        acc = store.get_account(acc_id)
        if acc is None:
            errors.append(f"{acc_id}: счёт не описан в store")
            continue
        if str(acc.get("mode") or "LIVE").upper() == "LIVE" and not acc.get("enabled", 1):
            errors.append(f"{acc_id}: LIVE-счёт отключён")
            continue
        accounts.append(acc)
    created: list[dict[str, Any]] = []
    for data in rt.deploy_data(template, accounts, store):
        mode = data.pop("_account_mode")
        try:
            inst = ia.create_view(store, data)
            schedule = rt.schedule_for_instance(template, inst)
            robot_schedule.save_schedule(store, inst, schedule)
            created.append({**inst, "account_mode": mode})
        except (StoreError, ValueError) as exc:
            errors.append(f"{data.get('id')}: {exc}")
    ia.invalidate_analytics()
    return {"created": created, "errors": errors}


@router.get("/library/templates/{tid}/deployments")
def deployments(tid: str, store: RobotStore = Depends(get_store)):
    if store.get_template(tid) is None:
        raise HTTPException(404, f"нет шаблона {tid}")
    rows = store.list_instances(template_id=tid)
    return [{**row, "params_match": rt.params_match(
        store.get_template(tid), row)} for row in rows]


@router.post("/library/templates/{tid}/apply/{iid}")
def apply_template(tid: str, iid: str,
                   store: RobotStore = Depends(get_store)):
    """Применить вариант к тому же инстансу/счёту: новая версия + пауза."""
    template = store.get_template(tid)
    if template is None:
        raise HTTPException(404, f"нет шаблона {tid}")
    instance = store.get_instance(iid)
    if instance is None:
        raise HTTPException(404, f"нет инстанса {iid}")
    payload = {
        "version": instance["version"],
        "reason": f"применён шаблон {tid}",
        "params": template["params"],
        "instrument": template["instrument"],
        "description": template["description"],
        # Режим экземпляра остаётся прежним: он определяется привязанным счётом.
        "pricing": template.get("pricing"),
        "capital": template.get("capital"),
        "exposure": template.get("exposure"),
        "max_qty": template.get("max_qty"),
        "trade_on_expiry": template["trade_on_expiry"],
        "template_id": tid,
    }
    result = ia.update_view(store, iid, payload)
    ia.invalidate_analytics()
    return result
