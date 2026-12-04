"""Typed dashboard operations for an explicitly delegated workspace administrator."""

import base64
import inspect
import os
import json
from functools import lru_cache

from fastapi import HTTPException
from mcp import types
from pydantic import BaseModel, ConfigDict, Field, create_model
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from . import (
    actions,
    artifacts,
    auth,
    automation,
    connectors,
    domain,
    llm,
    runtime,
    subscription,
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Catalog(Input):
    query: str = Field("", max_length=120)


class Portfolio(Input):
    after_id: int = Field(0, ge=0, le=2**63 - 1)
    limit: int = Field(50, ge=1, le=200)


def portfolio(workspace_id, page):
    with domain.connect() as db:
        rows = db.execute(
            """
            SELECT p.id,p.name,statement_timestamp() AS as_of,
              (SELECT count(*) FROM profiles WHERE workspace_id=p.workspace_id AND persona_id=p.id) AS profiles,
              (SELECT count(*) FROM tasks WHERE workspace_id=p.workspace_id AND persona_id=p.id AND status<>'done') AS open_tasks,
              d.drafts,d.scheduled,d.published,d.needs_attention
            FROM personas p CROSS JOIN LATERAL (
              SELECT count(*) FILTER (WHERE status='draft') AS drafts,
                count(*) FILTER (WHERE status='scheduled') AS scheduled,
                count(*) FILTER (WHERE status='published') AS published,
                count(*) FILTER (WHERE status IN ('failed','uncertain')) AS needs_attention
              FROM drafts WHERE workspace_id=p.workspace_id AND persona_id=p.id
            ) d WHERE p.workspace_id=%s AND p.id>%s ORDER BY p.id LIMIT %s
            """,
            (workspace_id, page.after_id, page.limit + 1),
        ).fetchall()
    items = rows[: page.limit]
    return {
        "items": items,
        "next_after_id": items[-1]["id"] if len(rows) > page.limit else None,
    }


class Describe(Input):
    operation: str = Field(min_length=1, max_length=100)


class Execute(Describe):
    arguments: dict = Field(default_factory=dict)
    acting_persona_id: int | None = Field(None, gt=0, strict=True)


class BriefPage(Input):
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0, le=10000000)


ENTRYPOINTS = {
    "get_hq_brief": (BriefPage, "Read the HQ queue, bindings, inbox coverage, schedules and context."),
    "workspace_portfolio": (
        Portfolio,
        "Read current operational counts across personas in one snapshot per page. Continue with next_after_id.",
    ),
    "workspace_catalog": (
        Catalog,
        "Find dashboard operations by name or HTTP path. Empty query lists all.",
    ),
    "workspace_describe": (
        Describe,
        "Get the operation's argument schema, HTTP method and persona requirement.",
    ),
    "workspace_execute": (
        Execute,
        "Execute a discovered dashboard operation using its schema and explicit persona when required.",
    ),
}

# Only reviewed browser handlers enter the catalog. Host credentials, browser
# sessions and callbacks retain their own transports and authentication.
HANDLERS = {
    domain: """get_personas create_persona edit_persona persona_avatar get_profiles add_profile get_drafts
        add_draft edit_draft approve cancel complete_manual confirm_absent get_events events_page get_tasks
        add_task claim finish get_wiki put_wiki wiki_history metrics calendar export_context save_insight insights""",
    automation: """schedules add_schedule pause resume relationships add_relationship edit_relationship
        remove_relationship draft_detail""",
    actions: """available definitions propose review policies set_policy correct cancel_execution action_metrics
        executions request status history evidence verify""",
    runtime: "register hosts manage_host create_identity identities bind_profiles runtime_events",
    artifacts: "availability upload download",
    connectors: "providers configure status disconnect",
    llm: """openrouter_status configure_openrouter delete_openrouter gemini_status configure_gemini
        delete_gemini models generate""",
    subscription: "status login callback cancel models logout generate",
    auth: "users create_user disable reset",
}

# A persona is required for these operations. Resource parent IDs are immutable.
# A global report or cross-persona relationship is explicitly workspace-wide.
PERSONA_TARGETS = {
    "personas": "domain.edit_persona domain.persona_avatar domain.get_wiki domain.put_wiki domain.wiki_history domain.export_context",
    "drafts": "domain.edit_draft domain.approve domain.cancel domain.complete_manual domain.confirm_absent automation.draft_detail",
    "tasks": "domain.claim domain.finish",
    "task_schedules": "automation.pause automation.resume",
    "action_executions": "actions.correct actions.cancel_execution actions.status actions.history actions.evidence actions.verify artifacts.upload artifacts.download",
    "profiles": "domain.add_draft domain.save_insight actions.available actions.set_policy actions.request connectors.status connectors.disconnect",
    "action_proposals": "actions.review",
    "browser_identities": "runtime.bind_profiles",
    "data.persona_id": "domain.add_profile domain.add_task automation.add_schedule runtime.create_identity actions.propose",
}
OPTIONAL_PERSONA = {
    "domain.get_personas",
    "domain.get_profiles",
    "domain.get_drafts",
    "domain.get_tasks",
    "domain.get_events",
    "domain.events_page",
    "domain.calendar",
    "domain.insights",
    "actions.executions",
    "actions.action_metrics",
}
TARGET = {
    name: table for table, names in PERSONA_TARGETS.items() for name in names.split()
}


@lru_cache
def operations():
    from . import agents

    entries = {}
    for module, names in {**HANDLERS, agents: "key_list issue_key revoke_key"}.items():
        router = runtime.control if module is runtime else module.router
        routes = {
            r.endpoint.__name__: r for r in router.routes if hasattr(r, "endpoint")
        }
        for name in names.split():
            route = routes[name]
            # The gateway supplies the issuer's current administrator grant.
            # Fail closed if a reviewed handler acquires another dependency.
            auth_params = [
                d.name
                for d in route.dependant.dependencies
                if d.call in (auth.actor, auth.editor, auth.admin)
            ]
            if len(auth_params) != 1 or any(
                d.call
                not in (auth.actor, auth.editor, auth.admin, runtime.private_response)
                for d in route.dependant.dependencies
            ):
                raise RuntimeError(f"Review MCP authorization for {name}")
            fn = route.endpoint
            operation = f"{module.__name__.split('.')[-1]}.{name}"
            fields = {}
            for key, param in inspect.signature(fn).parameters.items():
                if key == auth_params[0]:
                    continue
                fields[key] = (
                    param.annotation,
                    ... if param.default is param.empty else param.default,
                )
            model = create_model(name + "Arguments", __base__=Input, **fields)
            entries[operation] = (route, model, auth_params[0])
    return entries


def discovery():
    return [
        types.Tool(
            name=name, description=description, inputSchema=model.model_json_schema()
        )
        for name, (model, description) in ENTRYPOINTS.items()
    ]


def summary(name, route):
    return {
        "operation": name,
        "method": next(iter(route.methods)),
        "path": route.path,
        "scope": "persona"
        if name in TARGET
        else "workspace_or_persona"
        if name in OPTIONAL_PERSONA
        else "workspace",
    }


def bind_persona(who, name, args, persona_id):
    table = TARGET.get(name)
    if name in OPTIONAL_PERSONA and persona_id is not None:
        with domain.connect() as db:
            domain.persona_exists(db, who, persona_id)
        return {**who, "persona_id": persona_id}
    if not table:
        if persona_id is not None:
            raise HTTPException(422, "Workspace-wide operation; omit acting_persona_id")
        return who
    if persona_id is None:
        raise HTTPException(
            422, "Supply the acting_persona_id from the selected context"
        )
    with domain.connect() as db:
        domain.persona_exists(db, who, persona_id)
        if table == "data.persona_id":
            parent = args["data"].persona_id or persona_id
        elif table == "personas":
            parent = args["id"]
        else:
            resource = next(
                (
                    args[key]
                    for key in ("id", "pid", "profile_id", "action_id")
                    if key in args
                ),
                None,
            )
            if resource is None:
                resource = args["data"].profile_id
            row = domain.required(
                db.execute(
                    f"SELECT persona_id FROM {table} WHERE workspace_id=%s AND id=%s",
                    (who["workspace_id"], resource),
                ).fetchone()
            )
            parent = row["persona_id"]
        if parent != persona_id:
            raise HTTPException(404, "Record outside selected persona")
    return {**who, "persona_id": persona_id}


def audit_request(who, operation):
    with domain.connect() as db:
        domain.event(
            db,
            who["workspace_id"],
            who.get("persona_id"),
            "agent.operation_requested",
            who["agent_id"],
            operation,
            domain.principal(who),
        )


async def dispatch(name, identity, arguments):
    if (
        identity.get("agent_kind") not in ("workspace_admin", "hq_coordinator")
        or (identity.get("agent_kind") == "hq_coordinator" and name != "get_hq_brief")
        or identity.get("role") != "admin"
    ):
        raise HTTPException(403, "Workspace administrator grant required")
    if os.getenv("ORBIT_HQ_MODE") == "1":
        from .hub import owner_user
        owner_user(identity)
    data = ENTRYPOINTS[name][0].model_validate(arguments)
    if isinstance(data, BriefPage):
        from .hub import owner_user, snapshot
        owner_user(identity)
        return await run_in_threadpool(snapshot, identity, limit=data.limit, offset=data.offset)
    if isinstance(data, Portfolio):
        return await run_in_threadpool(portfolio, identity["workspace_id"], data)
    catalog = operations()
    if isinstance(data, Catalog):
        rows = [summary(op, route) for op, (route, _, _) in catalog.items()]
        return [
            row
            for row in rows
            if data.query.lower() in (row["operation"] + " " + row["path"]).lower()
        ]
    if data.operation not in catalog:
        raise HTTPException(404, "Unknown dashboard operation")
    route, model, identity_param = catalog[data.operation]
    if isinstance(data, Execute):
        if os.getenv("ORBIT_HQ_MODE") == "1" and ("GET" not in route.methods and data.operation not in {
            "domain.add_task", "domain.add_draft", "domain.put_wiki", "domain.claim", "domain.finish",
            "domain.add_profile", "automation.add_schedule"
        } or data.operation.startswith(("auth.", "agents.", "connectors.", "subscription.", "llm."))):
            raise HTTPException(403, "Operation requires the owner or is disabled in HQ")
        values = model.model_validate(data.arguments)
        # Preserve nested model_fields_set and endpoint defaults.
        kwargs = {key: getattr(values, key) for key in model.model_fields}
        who = {k: identity[k] for k in ("workspace_id", "agent_id", "role", "user_id")}
        who = await run_in_threadpool(
            bind_persona, who, data.operation, kwargs, data.acting_persona_id
        )
        if "GET" not in route.methods:
            await run_in_threadpool(audit_request, who, data.operation)
        fn = route.endpoint
        kwargs[identity_param] = who
        result = (
            await fn(**kwargs)
            if inspect.iscoroutinefunction(fn)
            else await run_in_threadpool(fn, **kwargs)
        )
        if isinstance(result, Response):
            if result.media_type == "application/json":
                return json.loads(result.body)
            return {
                "media_type": result.media_type,
                "base64": base64.b64encode(result.body).decode("ascii"),
            }
        return result
    return {**summary(data.operation, route), "inputSchema": model.model_json_schema()}
