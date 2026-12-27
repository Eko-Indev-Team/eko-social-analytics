"""Workspace isolation enforced at the ORM layer.

After authentication, the request's Session is bound to exactly one workspace
(``bind_workspace``). From then on:

* every ORM SELECT / UPDATE / DELETE touching a ``WorkspaceOwned`` model gets
  ``WHERE workspace_id = :active_workspace`` added automatically (including ``Session.get`` loads,
  joins and bulk updates), so another tenant's rows are invisible — an ID from another workspace
  behaves exactly like an ID that does not exist (404);
* new tenant rows are stamped with the active workspace, and a flush that would write a row into a
  *different* workspace raises ``CrossTenantWriteError`` (fail closed).

* in a **live** workspace (``workspaces.is_demo = false``) every ORM statement on a ``DemoMixin`` model also gets
  ``WHERE is_demo = false``: rows imported from the demonstration dataset never reach a live workspace's reads,
  aggregates, background jobs or writes, even if a seeded database is later used for real work (P0-4). A demo
  workspace sees its demo rows and its own live rows. The mode is read from the database when the workspace is
  bound, never from the client; an unknown workspace is treated as live (fail closed).

Belt and braces: SQLAlchemy applies loader criteria only where it recognises an ORM entity, and some shapes
(``select(func.count(), ...).where(Model.col ...)``, ``exists().where(...)``, the same nested in a subquery, or a Core
``Model.__table__``) are not recognised. So every SELECT in the statement tree (subqueries included) also gets explicit
``workspace_id`` (and, in a live workspace, ``is_demo``) conditions on each tenant table that appears directly in its
FROM list, and UPDATE / DELETE on a tenant table get the same conditions. Tables inside a JOIN keep the loader criteria
(in the ON clause), so outer joins keep their meaning; Core tables are not used in joins (static test). Duplicate
conditions are harmless. A bulk UPDATE may not set ``workspace_id`` (rows never move between workspaces) or, in a live
workspace, set ``is_demo``.

Sessions without a bound workspace (migrations, seeding, the auth lookup that resolves the
membership) are unfiltered by design. Services still check ownership explicitly where they accept
foreign keys from request bodies; this layer is the safety net, not the only check.
"""

from __future__ import annotations

from sqlalchemy import Delete, Select, Table, Update, event, select
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.sql import visitors
from sqlalchemy.sql.selectable import Alias

from app.models.base import DemoMixin, WorkspaceOwned

WORKSPACE_KEY = "workspace_id"
DEMO_WORKSPACE_KEY = "workspace_is_demo"


class CrossTenantWriteError(RuntimeError):
    pass


def bind_workspace(session: Session, workspace_id: str) -> None:
    from app.models import Workspace  # the models package imports this module's base classes

    session.info.pop(WORKSPACE_KEY, None)  # look the mode up unscoped
    is_demo = session.scalar(select(Workspace.is_demo).where(Workspace.id == workspace_id))
    session.info[DEMO_WORKSPACE_KEY] = bool(is_demo)  # missing workspace → live (fail closed)
    session.info[WORKSPACE_KEY] = workspace_id


def unbind_workspace(session: Session) -> None:
    """Back to an unbound session (schedulers that bound one workspace after another, then touch only job rows by id)."""
    session.info.pop(WORKSPACE_KEY, None)
    session.info.pop(DEMO_WORKSPACE_KEY, None)


def active_workspace(session: Session) -> str | None:
    return session.info.get(WORKSPACE_KEY)


def workspace_is_demo(session: Session) -> bool:
    """True only for a bound demo workspace. Unbound sessions and live workspaces are not demo."""
    return session.info.get(WORKSPACE_KEY) is not None and session.info.get(DEMO_WORKSPACE_KEY) is True


CROSS_WORKSPACE_OPTION = "nadia_cross_workspace"
"""Execution option for the rare, deliberate read across workspaces (ids and status only, e.g. "is this Meta asset still
connected elsewhere?"). Explicit and greppable: no other query shape escapes the tenant filters."""

_TENANT_TABLES: dict[Table, bool] | None = None  # tenant table -> has is_demo


def _tenant_tables() -> dict[Table, bool]:
    global _TENANT_TABLES
    if _TENANT_TABLES is None:
        from app.models import Base

        _TENANT_TABLES = {mapper.local_table: issubclass(mapper.class_, DemoMixin) for mapper in Base.registry.mappers
                          if issubclass(mapper.class_, WorkspaceOwned) and isinstance(mapper.local_table, Table)}
    return _TENANT_TABLES


def _conditions(frm, workspace_id: str, live: bool) -> list:
    tables = _tenant_tables()
    base = frm.element if isinstance(frm, Alias) else frm
    if not isinstance(base, Table) or base not in tables:
        return []  # joins, subqueries and non-tenant tables: loader criteria / their own SELECTs cover them
    conditions = [frm.c.workspace_id == workspace_id]
    if live and tables[base]:
        conditions.append(frm.c.is_demo.is_(False))
    return conditions


def _explicit_from_criteria(statement, workspace_id: str, live: bool):
    """Adds the tenant conditions to every SELECT in the statement tree (the statement itself, subqueries, EXISTS)."""

    def scope(select_: Select) -> None:
        conditions = [c for frm in select_.get_final_froms() for c in _conditions(frm, workspace_id, live)]
        if conditions:
            select_._where_criteria += tuple(conditions)  # on the traversal's private clone

    # Statement objects are shared and cached: never mutate them. The traversal works on clones; options (which cannot
    # be cloned) are set aside on a shallow copy and put back on the result.
    options = getattr(statement, "_with_options", ())
    if options:
        statement = statement._generate()
        statement._with_options = ()
    scoped = visitors.cloned_traverse(statement, {}, {"select": scope})
    if options:
        scoped._with_options = options
    return scoped


def _scope_dml(statement, workspace_id: str, live: bool):
    """UPDATE / DELETE: scoped to the bound workspace (Core tables too); rows never move between workspaces."""
    table = getattr(statement, "table", None)
    tables = _tenant_tables()
    base = getattr(table, "element", table)
    if not isinstance(base, Table) or base not in tables:
        return statement
    if isinstance(statement, Update):
        keys = {getattr(k, "key", k) for k in (statement._values or {})}
        if "workspace_id" in keys:
            raise CrossTenantWriteError(f"Refusing to move {base.name} rows to another workspace")
        if live and "is_demo" in keys:
            raise CrossTenantWriteError(f"Refusing to reclassify {base.name} rows as demo data in a live workspace")
    return statement.where(*_conditions(base, workspace_id, live))


@event.listens_for(Session, "do_orm_execute")
def _scope_statements(state: ORMExecuteState) -> None:
    workspace_id = state.session.info.get(WORKSPACE_KEY)
    if workspace_id is None or state.execution_options.get(CROSS_WORKSPACE_OPTION):
        return
    if state.is_select or state.is_update or state.is_delete:
        options = [with_loader_criteria(WorkspaceOwned, lambda cls: cls.workspace_id == workspace_id, include_aliases=True)]
        live = state.session.info.get(DEMO_WORKSPACE_KEY) is not True
        if live:  # live workspace: demo rows do not exist
            options.append(with_loader_criteria(DemoMixin, lambda cls: cls.is_demo.is_(False), include_aliases=True))
        # Explicit conditions first (the traversal clones the statement tree), then the loader criteria options.
        if state.is_select:
            state.statement = _explicit_from_criteria(state.statement, workspace_id, live)
        elif isinstance(state.statement, (Update, Delete)):
            state.statement = _scope_dml(state.statement, workspace_id, live)
        state.statement = state.statement.options(*options)


@event.listens_for(Session, "before_flush")
def _guard_writes(session: Session, _flush_context, _instances) -> None:
    workspace_id = session.info.get(WORKSPACE_KEY)
    if workspace_id is None:
        return
    live = session.info.get(DEMO_WORKSPACE_KEY) is not True
    for obj in session.new:
        if live and isinstance(obj, DemoMixin) and obj.is_demo:
            raise CrossTenantWriteError(f"Refusing to create demo {type(obj).__name__} in a live workspace")
        if isinstance(obj, WorkspaceOwned):
            if obj.workspace_id is None:
                obj.workspace_id = workspace_id
            elif obj.workspace_id != workspace_id:
                raise CrossTenantWriteError(f"Refusing to create {type(obj).__name__} in another workspace")
    for obj in session.dirty:
        if isinstance(obj, WorkspaceOwned) and obj.workspace_id != workspace_id:
            raise CrossTenantWriteError(f"Refusing to modify {type(obj).__name__} outside the active workspace")
        if live and isinstance(obj, DemoMixin) and obj.is_demo:
            raise CrossTenantWriteError(f"Refusing to reclassify {type(obj).__name__} as demo data in a live workspace")
    for obj in session.deleted:
        if isinstance(obj, WorkspaceOwned) and obj.workspace_id != workspace_id:
            raise CrossTenantWriteError(f"Refusing to delete {type(obj).__name__} outside the active workspace")
