"""FastAPI application used by the Electron desktop shell and web UI."""

import asyncio
import hashlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .. import config
from ..agent.instructions import BASE_SYSTEM_PROMPT
from ..agent.runtime import AgentRuntime, OpenAIAgentsRuntime
from ..agent.tool_adapter import ProjectToolFactory
from ..harness.execution_snapshot import ExecutionSnapshot, ProjectExecutionContext, build_execution_snapshot
from ..harness.event_projector import canonical_event_from_row
from ..harness.service import EVENT_SCHEMA_VERSION, HARNESS_VERSION, AgentHarness
from ..harness.state_machine import project_v1_run_status
from ..permissions import PermissionService
from ..plugins import (
    DEFAULT_PLUGINS_DIR,
    DEFAULT_USER_PLUGINS_DIR,
    PluginConflict,
    PluginImmutable,
    PluginLoadError,
    PluginManager,
    PluginManagerError,
    PluginNotFound,
)
from ..sessions.store import InvalidState, SessionStore, StoreNotFound, TERMINAL_RUN_STATUSES, new_id
from ..projects import ProjectDataError, ProjectService
from ..skills.definition import SkillDefinition
from .attachments import (
    MAX_CONTEXT_CHARS_PER_ATTACHMENT,
    MAX_CONTEXT_CHARS_TOTAL,
    MAX_HISTORICAL_ATTACHMENT_MESSAGES,
    MAX_HISTORICAL_CONTEXT_CHARS,
    AttachmentError,
    AttachmentManager,
)
from .schemas import (
    ApprovalDecision,
    ApprovalResolve,
    MessageCreate,
    PluginInstall,
    ProjectOpen,
    ProjectRelocate,
    ProjectUpdate,
    RunCreate,
    ThreadCreate,
    ThreadUpdate,
    TurnCreate,
    ToolReconcile,
)


API_VERSION = "0.2.0"
BASE_SYSTEM_PROMPT_VERSION = "base-2026-08-15"
POLICY_PROFILE_VERSION = "1"
SANDBOX_PROFILE_VERSION = "3"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "data" / "agent_app.db"
DEFAULT_ATTACHMENT_ROOT = PROJECT_ROOT / "data" / "uploads"
DEFAULT_ARTIFACT_ROOTS = (PROJECT_ROOT / "data" / "charts",)
ENV_PATH = PROJECT_ROOT / ".env"

# The first four capabilities are the only starter cards shown on the empty
# conversation screen.  Keep this order explicit: filesystem discovery is
# alphabetical, while the product's homepage has a deliberate task flow.
HOMEPAGE_SKILL_ORDER = (
    "doc-qa",
    "query-data",
    "visualize-data",
    "write-analysis-report",
)

_SKILL_INTERFACE_FALLBACKS = {
    "doc-qa": {
        "display_name": "知识库问答",
        "short_description": "Answer questions from trusted knowledge-base documents",
        "default_prompt": "先检索业务规则，告诉我复购率的准确计算口径，并标注来源。",
    },
}

load_dotenv(ENV_PATH, override=False)


def _runtime_environment_path() -> Path:
    configured = os.getenv("KNOWLEDGE_AGENT_ENV_FILE", "").strip()
    return Path(configured).expanduser() if configured else ENV_PATH


def _load_runtime_environment() -> Path:
    """Load the same environment file for every API entry point.

    Electron passes the project root explicitly; honoring an optional env-file
    path keeps packaged/relocated launches from silently falling back to YAML
    defaults.  ``override=False`` preserves explicit process-level overrides.
    """

    env_path = _runtime_environment_path()
    load_dotenv(env_path, override=False)
    return env_path


def _is_local_base_url(base_url: str) -> bool:
    if not base_url:
        return False
    try:
        hostname = (urlparse(base_url).hostname or "").lower()
    except ValueError:
        return False
    return hostname in {"localhost", "127.0.0.1", "::1"}


def _runtime_configuration(*, injected_runtime: bool) -> dict:
    _load_runtime_environment()
    provider = str(config.get("llm.provider", "openai") or "openai").lower()
    model = str(config.get("llm.model", "Agent Runtime") or "Agent Runtime")
    base_url = str(config.get("llm.base_url", "") or "").strip()
    configured_key_env = str(config.get("llm.api_key_env", "") or "").strip()
    default_key_env = "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
    # A remote OpenAI-compatible endpoint still needs a credential by default;
    # only explicitly local endpoints are treated as keyless.  Users can pick
    # a custom credential variable through llm.api_key_env.
    credential_env = configured_key_env or (
        None if base_url and _is_local_base_url(base_url) else default_key_env
    )
    raw_secret = os.getenv(credential_env, "").strip() if credential_env else ""
    credential_configured = bool(raw_secret and not raw_secret.lower().startswith("replace_with"))
    configuration_errors: list[str] = []
    if provider not in {"openai", "anthropic"}:
        configuration_errors.append("unsupported_provider")
    if not model or model == "Agent Runtime":
        configuration_errors.append("missing_model")
    if base_url:
        try:
            parsed = urlparse(base_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                configuration_errors.append("invalid_base_url")
        except ValueError:
            configuration_errors.append("invalid_base_url")
    if credential_env and not credential_configured:
        configuration_errors.append("missing_credential")

    agent_ready = injected_runtime or not configuration_errors
    setup_hint = None
    if not agent_ready and "missing_credential" in configuration_errors and credential_env:
        setup_hint = "在项目根目录 .env 中配置 %s，然后重新检测。" % credential_env
    elif not agent_ready:
        setup_hint = "请检查 .env 与 config/settings.yaml 中的 provider、model 和 API 地址。"
    return {
        "agent_ready": agent_ready,
        "agent_status": "ready" if agent_ready else "needs_configuration",
        "provider": provider,
        "model": model,
        "credential_env": credential_env,
        "credential_configured": credential_configured,
        "configuration_errors": configuration_errors,
        "setup_hint": setup_hint,
    }


def _skill_capability(definition: SkillDefinition) -> dict:
    """Project a loaded Skill into the small, UI-safe capability contract."""

    interface = definition.interface
    fallback = _SKILL_INTERFACE_FALLBACKS.get(definition.name, {})
    return {
        "name": definition.name,
        "display_name": interface.display_name or fallback.get("display_name") or definition.name,
        "short_description": (
            interface.short_description
            or fallback.get("short_description")
            or definition.description
        ),
        "default_prompt": (
            interface.default_prompt
            or fallback.get("default_prompt")
            or definition.description
        ),
        "plugin": definition.plugin_name,
    }


def _production_execution_snapshot_provider(
    *,
    store: SessionStore,
    plugin_manager: PluginManager,
    permission_service: PermissionService,
    runtime: AgentRuntime,
    injected_runtime: bool,
    tool_factory: Callable[[ProjectExecutionContext | None], list[Any]],
) -> Callable[[str], ExecutionSnapshot]:
    """Build a fresh, content-addressed snapshot for each newly created Run.

    The provider is deliberately attached at the composition root.  It reads
    the live Plugin Registry only while freezing a new Run; queued and paused
    Runs use the immutable snapshot persisted by ``AgentHarness`` instead.
    """

    def build_snapshot(thread_id: str) -> ExecutionSnapshot:
        project_context: ProjectExecutionContext | None = None
        project = store.get_project_context_for_thread(thread_id)
        if project is not None and project.get("active_revision_id"):
            catalog = store.get_project_catalog(str(project["id"]))
            revision = catalog.get("revision") if isinstance(catalog.get("revision"), dict) else {}
            tables = catalog.get("tables") if isinstance(catalog.get("tables"), list) else []
            revision_hash = str(revision.get("revision_hash") or "")
            if not revision_hash:
                revision_hash = hashlib.sha256(
                    (
                        "%s:%s"
                        % (
                            str(revision.get("source_fingerprint") or ""),
                            str(revision.get("catalog_hash") or ""),
                        )
                    ).encode("utf-8")
                ).hexdigest()
            project_context = ProjectExecutionContext(
                project_id=str(project["id"]),
                root_fingerprint=str(project.get("root_fingerprint") or ""),
                revision_id=str(revision.get("id") or project["active_revision_id"]),
                revision_hash=revision_hash,
                catalog_hash=str(revision.get("catalog_hash") or ""),
                engine="duckdb",
                table_names=tuple(
                    str(table.get("name") or "")
                    for table in tables
                    if isinstance(table, dict) and str(table.get("name") or "")
                ),
            )
        runtime_configuration = _runtime_configuration(injected_runtime=injected_runtime)
        provider = str(runtime_configuration.get("provider") or config.get("llm.provider", "openai"))
        model = str(runtime_configuration.get("model") or config.get("llm.model", "gpt-5-mini"))
        credential_env = runtime_configuration.get("credential_env")
        base_url = str(config.get("llm.base_url", "") or "")
        configured_key_env = str(config.get("llm.api_key_env", "") or "")
        temperature = float(config.get("llm.temperature", 0) or 0)
        max_tokens = int(config.get("llm.max_tokens", 4096) or 4096)
        max_turns = int(config.get("agent.max_iterations", 10) or 10)

        # Keep configuration declarative and credential-free.  The snapshot
        # builder performs a second redaction pass for nested/URL secrets.
        provider_settings = {
            "base_url": base_url,
            "api_key_env": str(credential_env) if credential_env else None,
            "configured_api_key_env": configured_key_env or None,
        }
        model_settings = {
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        policy_profile = {
            "name": "permission-service",
            "version": POLICY_PROFILE_VERSION,
            "decision_authority": type(permission_service).__name__,
            "approval_mode": str(getattr(runtime, "approval_mode", "run_state")),
            "confirmation_source": "ToolPolicy.requires_confirmation",
        }
        sandbox_backend = os.getenv("KNOWLEDGE_AGENT_SANDBOX_BACKEND", "local").strip().lower() or "local"
        if sandbox_backend == "docker":
            sandbox_profile = {
                "name": "docker-python-and-tool-scopes",
                "version": SANDBOX_PROFILE_VERSION,
                "backend": "docker",
                "image": os.getenv("KNOWLEDGE_AGENT_SANDBOX_IMAGE", "python:3.12-slim"),
                "enforceable_dimensions": [
                    "filesystem_scope",
                    "python_ast_validation",
                    "container_process_isolation",
                    "process_timeout",
                    "process_group_termination",
                    "environment_filtering",
                    "read_only_root_filesystem",
                    "network_isolation",
                    "memory_limit",
                    "cpu_limit",
                    "pids_limit",
                    "output_cap",
                    "capability_drop",
                    "sqlite_query_only",
                ],
                "network_isolation": True,
                "memory_isolation": True,
                "filesystem_isolation": True,
                "shared_sandbox": False,
            }
        else:
            sandbox_profile = {
                "name": "local-process-python-and-tool-scopes",
                "version": SANDBOX_PROFILE_VERSION,
                "backend": "local",
                "enforceable_dimensions": [
                    "filesystem_scope",
                    "python_ast_validation",
                    "python_isolated_subprocess",
                    "process_timeout",
                    "process_group_termination",
                    "environment_filtering",
                    "temporary_working_directory",
                    "cpu_limit",
                    "output_cap",
                    "sqlite_query_only",
                ],
                "network_isolation": False,
                "memory_isolation": False,
                "filesystem_isolation": False,
                "shared_sandbox": False,
            }
        context_limits = {
            "max_history_messages": 500,
            "max_historical_attachment_messages": MAX_HISTORICAL_ATTACHMENT_MESSAGES,
            "max_historical_attachment_characters": MAX_HISTORICAL_CONTEXT_CHARS,
            "max_attachment_characters_total": MAX_CONTEXT_CHARS_TOTAL,
            "max_attachment_characters_each": MAX_CONTEXT_CHARS_PER_ATTACHMENT,
        }
        loop_limits = {
            "max_turns": max_turns,
        }
        return build_execution_snapshot(
            harness_version=HARNESS_VERSION,
            event_schema_version=EVENT_SCHEMA_VERSION,
            base_instructions=BASE_SYSTEM_PROMPT,
            base_instructions_version=BASE_SYSTEM_PROMPT_VERSION,
            provider=provider,
            model=model,
            skill_registry=plugin_manager.registry,
            plugin_manager=plugin_manager,
            tools=tool_factory(project_context),
            policy_profile=policy_profile,
            sandbox_profile=sandbox_profile,
            context_limits=context_limits,
            loop_limits=loop_limits,
            provider_settings=provider_settings,
            model_settings=model_settings,
            credential_reference=str(credential_env) if credential_env else None,
            project_context=project_context,
        )

    return build_snapshot


def _artifact_download_path(artifact: dict, approved_roots: Sequence[Path]) -> Path:
    raw_path = str(artifact.get("path") or "").strip()
    if not raw_path:
        raise StoreNotFound("Artifact not found")
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise StoreNotFound("Artifact not found") from exc
    if not resolved.is_file():
        raise StoreNotFound("Artifact not found")
    for root in approved_roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise StoreNotFound("Artifact not found")


def _artifact_download_name(artifact: dict, path: Path) -> str:
    raw_name = str(artifact.get("name") or path.name).replace("\\", "/")
    name = Path(raw_name).name
    name = "".join(character for character in name if character not in "\x00\r\n").strip()
    return name or path.name


def _canonical_run_view(store: SessionStore, run: dict) -> dict:
    """Add canonical Attempt identity without changing the v1 Run shape."""

    result = dict(run)
    try:
        result["canonical_status"] = project_v1_run_status(run).value
    except (TypeError, ValueError):
        # Preserve the legacy payload if an old/custom Store returns a row
        # with a status vocabulary this API version does not know yet.
        pass
    run_id = str(run.get("id") or run.get("run_id") or "")
    if run_id and callable(getattr(store, "get_run_identity", None)):
        try:
            identity = store.get_run_identity(run_id)
        except StoreNotFound:
            # A pre-v3 compatibility row may not have a canonical identity
            # yet; preserve the v1 payload instead of failing list transport.
            return result
        result.update(
            {
                "turn_id": identity.get("turn_id"),
                "attempt_ordinal": identity.get("attempt_ordinal"),
                "resume_count": identity.get("resume_count"),
                "legacy_attempt": identity.get(
                    "legacy_attempt",
                    identity.get("attempt", run.get("attempt")),
                ),
            }
        )
    return result


def _canonical_event_view(event: dict, *, identity: Optional[dict] = None) -> dict:
    """Project one durable Store event into the v2 Event envelope.

    New Stores already return canonical records.  The fallback projection is
    intentionally read-only and lets a v2 client replay a v1 database while
    its migration is being applied; it does not write a second event stream.
    """

    record = dict(event)
    payload = record.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    identity = identity or {}
    record.setdefault("thread_id", identity.get("thread_id"))
    record.setdefault("turn_id", identity.get("turn_id"))
    record.setdefault("run_id", identity.get("run_id"))
    record.setdefault("sequence", record.get("id"))
    canonical = canonical_event_from_row(record)
    result = canonical.to_dict()
    item_id = result.get("item_id") or payload.get("item_id")
    if item_id is None:
        # Historical records may not have an Item foreign key.  Do not invent
        # reasoning/plan Items; only preserve stable domain identifiers when
        # the event payload actually provides one.
        item_id = payload.get("tool_call_id") or payload.get("approval_id")
    if item_id is not None:
        result["item_id"] = item_id
    return result


def create_app(
    database_path: Optional[str] = None,
    *,
    attachment_root: Optional[str] = None,
    artifact_roots: Optional[Sequence[str | Path]] = None,
    bundled_plugins_dir: Optional[str | Path] = None,
    user_plugins_dir: Optional[str | Path] = None,
    host_skills_dir: Optional[str | Path] = None,
    project_data_root: Optional[str | Path] = None,
    project_service: Optional[ProjectService] = None,
    runtime: Optional[AgentRuntime] = None,
    executor=None,
) -> FastAPI:
    injected_runtime = runtime is not None
    store = SessionStore(database_path or os.getenv("KNOWLEDGE_AGENT_DB_PATH", str(DEFAULT_DATABASE_PATH)))
    if project_data_root is not None:
        effective_project_data_root = Path(project_data_root).expanduser().resolve()
    elif os.getenv("KNOWLEDGE_AGENT_DATA_ROOT", "").strip():
        effective_project_data_root = Path(os.environ["KNOWLEDGE_AGENT_DATA_ROOT"]).expanduser().resolve()
    elif store.database_path != ":memory:":
        effective_project_data_root = Path(store.database_path).expanduser().resolve().parent
    else:
        effective_project_data_root = PROJECT_ROOT / "data"
    attachments = AttachmentManager(
        attachment_root or os.getenv("KNOWLEDGE_AGENT_ATTACHMENT_ROOT", str(DEFAULT_ATTACHMENT_ROOT)),
        project_data_root=effective_project_data_root,
    )
    approved_artifact_roots = tuple(
        Path(root).expanduser().resolve()
        for root in (DEFAULT_ARTIFACT_ROOTS if artifact_roots is None else artifact_roots)
    )
    plugin_manager = PluginManager(
        store,
        bundled_plugins_dir=bundled_plugins_dir or DEFAULT_PLUGINS_DIR,
        user_plugins_dir=user_plugins_dir or os.getenv(
            "KNOWLEDGE_AGENT_USER_PLUGINS_DIR",
            str(DEFAULT_USER_PLUGINS_DIR),
        ),
        host_skills_dir=host_skills_dir,
    )
    permission_service = PermissionService()
    effective_project_service = project_service or ProjectService(
        store,
        effective_project_data_root,
    )
    project_tool_factory = ProjectToolFactory(effective_project_service.resolve_revision)
    effective_runtime = runtime or OpenAIAgentsRuntime(
        tool_factory=project_tool_factory,
        skill_registry_provider=lambda: plugin_manager.registry,
        permission_service=permission_service,
    )
    execution_snapshot_provider = _production_execution_snapshot_provider(
        store=store,
        plugin_manager=plugin_manager,
        permission_service=permission_service,
        runtime=effective_runtime,
        injected_runtime=injected_runtime,
        tool_factory=project_tool_factory,
    )
    harness = AgentHarness(
        store,
        runtime=effective_runtime,
        executor=executor,
        attachments=attachments,
        execution_snapshot_provider=execution_snapshot_provider,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.initialize()
        plugin_manager.reload()
        # Resume genuinely queued work and close orphaned running work without
        # replaying tool side effects after a desktop process restart.
        harness.recover_active_runs()
        yield
        effective_project_service.shutdown()
        harness.shutdown()

    api = FastAPI(
        title="Veyrin Desktop API",
        version=API_VERSION,
        lifespan=lifespan,
    )
    api.state.store = store
    api.state.session_store = store
    api.state.harness = harness
    # Compatibility alias for existing API/tests while AgentHarness becomes
    # the single production orchestration object.
    api.state.run_service = harness
    api.state.plugin_manager = plugin_manager
    api.state.permission_service = permission_service
    api.state.project_service = effective_project_service
    api.state.execution_snapshot_provider = execution_snapshot_provider
    api.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|null)$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @api.exception_handler(StoreNotFound)
    async def handle_not_found(_request: Request, exc: StoreNotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @api.exception_handler(InvalidState)
    async def handle_invalid_state(_request: Request, exc: InvalidState):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @api.exception_handler(AttachmentError)
    async def handle_attachment_error(_request: Request, exc: AttachmentError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @api.exception_handler(ProjectDataError)
    async def handle_project_data_error(_request: Request, exc: ProjectDataError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @api.exception_handler(PluginNotFound)
    async def handle_plugin_not_found(_request: Request, exc: PluginNotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @api.exception_handler(PluginConflict)
    @api.exception_handler(PluginImmutable)
    async def handle_plugin_conflict(_request: Request, exc: PluginManagerError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @api.exception_handler(PluginLoadError)
    @api.exception_handler(PluginManagerError)
    async def handle_plugin_error(_request: Request, exc: Exception):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @api.get("/api/health")
    def health():
        database_ok = store.healthcheck()
        dispatcher = harness.dispatcher_health()
        health_status = (
            "error"
            if not database_ok
            else "ok"
            if dispatcher["dispatcher_ready"]
            else "degraded"
        )
        return {
            "status": health_status,
            "database": "ok" if database_ok else "error",
            "version": API_VERSION,
            "runtime": "openai-agents",
            **dispatcher,
            **_runtime_configuration(injected_runtime=injected_runtime),
        }

    @api.get("/api/skills")
    def list_skills():
        registry = plugin_manager.registry
        definitions = {skill.name: skill for skill in registry.list_skills()}
        return {
            "items": [
                _skill_capability(definitions[name])
                for name in HOMEPAGE_SKILL_ORDER
                if name in definitions
            ]
        }

    @api.get("/api/plugins")
    def list_plugins():
        return {"items": plugin_manager.list_plugins()}

    @api.get("/api/plugin-marketplaces")
    def list_plugin_marketplaces():
        # Keep the catalog honest until a Marketplace source is configured.
        return {"items": []}

    @api.get("/api/plugins/{plugin_name}")
    def get_plugin(plugin_name: str):
        return plugin_manager.get_plugin(plugin_name)

    @api.post("/api/plugins/install", status_code=status.HTTP_201_CREATED)
    def install_plugin(body: PluginInstall):
        return plugin_manager.install(body.source_path)

    @api.post("/api/plugins/{plugin_name}/enable")
    def enable_plugin(plugin_name: str):
        return plugin_manager.enable(plugin_name)

    @api.post("/api/plugins/{plugin_name}/disable")
    def disable_plugin(plugin_name: str):
        return plugin_manager.disable(plugin_name)

    @api.delete("/api/plugins/{plugin_name}", status_code=status.HTTP_204_NO_CONTENT)
    def uninstall_plugin(plugin_name: str):
        plugin_manager.uninstall(plugin_name)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @api.get("/api/projects")
    def list_projects(include_archived: bool = False):
        return {"items": store.list_projects(include_archived=include_archived)}

    @api.post("/api/projects/open", status_code=status.HTTP_201_CREATED)
    def open_project(body: ProjectOpen):
        return effective_project_service.open_folder(body.root_path)

    @api.get("/api/projects/{project_id}")
    def get_project(project_id: str):
        return store.get_project(project_id)

    @api.patch("/api/projects/{project_id}")
    def update_project(project_id: str, body: ProjectUpdate):
        return effective_project_service.update_project(
            project_id,
            display_name=body.display_name,
            archived=body.archived,
        )

    @api.post("/api/projects/{project_id}/rescan", status_code=status.HTTP_202_ACCEPTED)
    def rescan_project(project_id: str):
        return effective_project_service.rescan(project_id)

    @api.post("/api/projects/{project_id}/relocate", status_code=status.HTTP_202_ACCEPTED)
    def relocate_project(project_id: str, body: ProjectRelocate):
        return effective_project_service.relocate(project_id, body.root_path)

    @api.get("/api/projects/{project_id}/catalog")
    def get_project_catalog(project_id: str):
        return store.get_project_catalog(project_id)

    @api.get("/api/projects/{project_id}/tables/{table_name}")
    def get_project_table(project_id: str, table_name: str):
        return effective_project_service.get_table(project_id, table_name)

    @api.post("/api/threads", status_code=status.HTTP_201_CREATED)
    def create_thread(body: ThreadCreate):
        return store.create_thread(body.title, project_id=body.project_id)

    @api.get("/api/threads")
    def list_threads(
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
    ):
        return {"items": store.list_threads(include_archived=include_archived, limit=limit)}

    @api.get("/api/threads/{thread_id}")
    def get_thread(thread_id: str):
        return store.get_thread(thread_id)

    @api.patch("/api/threads/{thread_id}")
    def update_thread(thread_id: str, body: ThreadUpdate):
        return store.update_thread(thread_id, title=body.title, archived=body.archived)

    @api.delete("/api/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_thread(thread_id: str):
        artifacts = harness.delete_thread(thread_id)
        attachments.delete_thread(thread_id)
        for artifact in artifacts:
            try:
                path = _artifact_download_path(artifact, approved_artifact_roots)
            except StoreNotFound:
                continue
            try:
                path.unlink()
            except OSError:
                # The database row is already gone; a missing or concurrently
                # removed artifact should not turn an otherwise successful
                # thread deletion into a 500 response.
                continue
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @api.get("/api/threads/{thread_id}/messages")
    def list_messages(thread_id: str, limit: int = Query(default=500, ge=1, le=2_000)):
        return {"items": store.list_messages(thread_id, limit=limit)}

    @api.post("/api/threads/{thread_id}/messages", status_code=status.HTTP_201_CREATED)
    def create_message(thread_id: str, body: MessageCreate):
        metadata = dict(body.metadata)
        metadata.pop("attachments", None)
        persisted_attachments = []
        message_id = new_id("msg")
        if body.attachments:
            store.get_thread(thread_id)
            persisted_attachments = attachments.persist(
                thread_id,
                [item.model_dump() for item in body.attachments],
                message_id=message_id,
            )
            metadata["attachments"] = persisted_attachments
        try:
            return store.create_message(
                thread_id,
                body.role,
                body.content,
                message_id=message_id,
                metadata=metadata,
            )
        except Exception:
            attachments.delete_files(persisted_attachments)
            raise

    @api.get("/api/threads/{thread_id}/runs")
    def list_runs(thread_id: str, limit: int = Query(default=100, ge=1, le=500)):
        # Additive canonical Attempt identity lets the desktop join legacy
        # Run rows back to their durable Turn without changing v1 fields.
        return {"items": [_canonical_run_view(store, run) for run in store.list_runs(thread_id, limit=limit)]}

    @api.post("/api/threads/{thread_id}/turns", status_code=status.HTTP_202_ACCEPTED)
    def start_turn(thread_id: str, body: TurnCreate):
        """Create one canonical Turn and its first Run/Attempt.

        ``start_turn`` is the canonical Harness entry point.  The fallback is
        deliberately temporary compatibility behavior for an old in-process
        Harness while an existing database is being migrated; it still uses
        the same v1 atomic message+run transaction and never writes a second
        execution loop.
        """

        runtime_configuration = _runtime_configuration(injected_runtime=injected_runtime)
        if not runtime_configuration["agent_ready"]:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=runtime_configuration["setup_hint"] or "Agent runtime is not configured",
            )
        prompt = body.input or body.content
        if not prompt:
            raise HTTPException(status_code=422, detail="Provide inline input")
        if body.input and body.content:
            raise HTTPException(status_code=422, detail="Provide only one of input or content")

        persisted_attachments = []
        message_id = new_id("msg")
        metadata: dict = {}
        try:
            if body.attachments:
                # Validate the Thread before touching the filesystem.  The
                # Harness/Store transaction remains authoritative for durable
                # Message + Turn + Run creation; files are cleaned up on failure.
                store.get_thread(thread_id)
                persisted_attachments = attachments.persist(
                    thread_id,
                    [item.model_dump() for item in body.attachments],
                    message_id=message_id,
                )
                metadata["attachments"] = persisted_attachments

            starter = getattr(harness, "start_turn", None)
            if callable(starter):
                created = starter(
                    thread_id,
                    prompt,
                    message_id=message_id,
                    metadata=metadata,
                    approved_tools=body.approved_tools,
                )
                message = turn = run = None
                if isinstance(created, tuple):
                    if len(created) == 3:
                        message, turn, run = created
                    elif len(created) == 2:
                        first, second = created
                        if isinstance(first, dict) and str(first.get("id", "")).startswith("turn_"):
                            turn, run = first, second
                        else:
                            message, run = first, second
                elif isinstance(created, dict):
                    message = created.get("message") or created.get("input_message")
                    turn = created.get("turn")
                    run = created.get("run") or created
                else:
                    # Permit a small typed result object at the composition
                    # root without coupling the transport to that class.
                    message = getattr(created, "message", None) or getattr(
                        created, "input_message", None
                    )
                    turn = getattr(created, "turn", None)
                    run = getattr(created, "run", None)
                    if run is None:
                        raise TypeError("Harness.start_turn returned an unsupported result")
            else:
                # Compatibility with Phase 1 harnesses; this branch disappears
                # once all composition roots expose the canonical method.
                message, run = harness.start_run_with_input(
                    thread_id,
                    prompt,
                    message_id=message_id,
                    metadata=metadata,
                    approved_tools=body.approved_tools,
                )
                turn = None
        except Exception:
            attachments.delete_files(persisted_attachments)
            raise

        run = dict(run or {})
        turn_id = (turn or {}).get("id") or run.get("turn_id")
        get_identity = getattr(store, "get_run_identity", None)
        if not turn_id and run.get("id") and callable(get_identity):
            try:
                turn_id = get_identity(str(run["id"])).get("turn_id")
            except StoreNotFound:
                turn_id = None
        if turn_id and callable(getattr(store, "get_turn", None)):
            turn = store.get_turn(str(turn_id))
        elif turn is None:
            # Keep the endpoint useful against an unmigrated store, while
            # making the missing canonical identity explicit to v2 clients.
            turn = {"id": None, "thread_id": thread_id, "status": run.get("status")}
        response = {
            "turn": turn,
            "run": _canonical_run_view(store, run),
        }
        if message:
            response["input_message"] = message
        return response

    @api.get("/api/turns/{turn_id}")
    def get_turn(turn_id: str):
        getter = getattr(store, "get_turn", None)
        if not callable(getter):
            raise HTTPException(status_code=501, detail="Canonical Turn storage is not available")
        return getter(turn_id)

    @api.get("/api/threads/{thread_id}/turns")
    def list_turns(thread_id: str, limit: int = Query(default=100, ge=1, le=500)):
        getter = getattr(store, "list_turns", None)
        if not callable(getter):
            raise HTTPException(status_code=501, detail="Canonical Turn storage is not available")
        return {"items": getter(thread_id, limit=limit)}

    @api.get("/api/turns/{turn_id}/runs")
    def list_turn_runs(turn_id: str, limit: int = Query(default=100, ge=1, le=500)):
        getter = getattr(store, "list_turn_runs", None)
        if not callable(getter):
            raise HTTPException(status_code=501, detail="Canonical Turn storage is not available")
        runs = getter(turn_id, limit=limit)
        return {"items": [_canonical_run_view(store, run) for run in runs]}

    @api.post("/api/threads/{thread_id}/runs", status_code=status.HTTP_202_ACCEPTED)
    def start_run(thread_id: str, body: RunCreate):
        runtime_configuration = _runtime_configuration(injected_runtime=injected_runtime)
        if not runtime_configuration["agent_ready"]:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=runtime_configuration["setup_hint"] or "Agent runtime is not configured",
            )
        prompt = body.input or body.content
        if bool(body.message_id) == bool(prompt):
            raise HTTPException(
                status_code=422,
                detail="Provide exactly one of message_id or input",
            )
        message = None
        if prompt:
            persisted_attachments = []
            message_id = new_id("msg")
            if body.attachments:
                store.get_thread(thread_id)
                persisted_attachments = attachments.persist(
                    thread_id,
                    [item.model_dump() for item in body.attachments],
                    message_id=message_id,
                )
            metadata = {"attachments": persisted_attachments} if persisted_attachments else {}
            try:
                message, run = harness.start_run_with_input(
                    thread_id,
                    prompt,
                    message_id=message_id,
                    metadata=metadata,
                    approved_tools=body.approved_tools,
                )
            except Exception:
                attachments.delete_files(persisted_attachments)
                raise
        else:
            if body.attachments:
                raise HTTPException(status_code=422, detail="Attachments require inline input")
            message_id = str(body.message_id)
            existing = store.get_message(message_id)
            if existing["thread_id"] != thread_id:
                raise StoreNotFound("Message not found in thread")
            run = harness.start_run(
                thread_id,
                message_id,
                approved_tools=body.approved_tools,
            )
        response = dict(run)
        if message:
            response["input_message"] = message
        return response

    @api.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        return _canonical_run_view(store, store.get_run_bundle(run_id))

    @api.get("/api/runs/{run_id}/tool-intents")
    def list_tool_intents(
        run_id: str,
        state: Optional[str] = Query(default=None, max_length=32),
        limit: int = Query(default=500, ge=1, le=5_000),
    ):
        return {"items": store.list_tool_intents(run_id, state=state, limit=limit)}

    @api.get("/api/tool-intents/{intent_id}")
    def get_tool_intent(intent_id: str):
        return store.get_tool_intent(intent_id)

    @api.post("/api/tool-intents/{intent_id}/reconcile")
    def reconcile_tool_intent(intent_id: str, body: ToolReconcile):
        return store.reconcile_tool_intent(
            intent_id,
            body.disposition,
            note=body.note,
            receipt=body.receipt,
            reference=body.reference,
        )

    def event_stream_response(
        request: Request,
        run_id: str,
        after: int,
        last_event_id: Optional[str],
    ):
        store.get_run(run_id)
        cursor = after
        if last_event_id:
            try:
                cursor = max(cursor, int(last_event_id))
            except ValueError:
                raise HTTPException(status_code=400, detail="Last-Event-ID must be an integer")

        async def event_source():
            nonlocal cursor
            idle_ticks = 0
            while True:
                if await request.is_disconnected():
                    return
                events = store.list_events(run_id, after_id=cursor, limit=500)
                for event in events:
                    cursor = event["id"]
                    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str)
                    yield "id: %s\nevent: %s\ndata: %s\n\n" % (event["id"], event["type"], payload)
                run = store.get_run(run_id)
                if not events and (run["status"] in TERMINAL_RUN_STATUSES or run["status"] == "requires_action"):
                    return
                if events:
                    idle_ticks = 0
                else:
                    idle_ticks += 1
                    if idle_ticks >= 60:
                        idle_ticks = 0
                        yield ": keep-alive\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(
            event_source(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @api.get("/api/runs/{run_id}/events")
    async def get_events(
        request: Request,
        run_id: str,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=1_000, ge=1, le=5_000),
        stream: bool = False,
        canonical: bool = False,
        last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    ):
        if stream or "text/event-stream" in request.headers.get("accept", ""):
            return event_stream_response(request, run_id, after, last_event_id)
        if canonical:
            records = getattr(store, "list_event_records", None)
            if callable(records):
                try:
                    items = records(run_id, after_id=after, limit=limit)
                except TypeError:
                    items = records(run_id, after_sequence=after, limit=limit)
            else:
                identity = {"run_id": run_id}
                run = store.get_run(run_id)
                identity["thread_id"] = run.get("thread_id")
                items = [
                    _canonical_event_view(event, identity=identity)
                    for event in store.list_events(run_id, after_id=after, limit=limit)
                ]
            return {"items": items, "events": items}
        events = store.list_events(run_id, after_id=after, limit=limit)
        return {"items": events, "events": events}

    @api.get("/api/runs/{run_id}/items")
    def list_run_items(run_id: str, limit: int = Query(default=1_000, ge=1, le=5_000)):
        getter = getattr(store, "list_items", None)
        if not callable(getter):
            raise HTTPException(status_code=501, detail="Canonical Item storage is not available")
        return {"items": getter(run_id=run_id, limit=limit)}

    @api.get("/api/turns/{turn_id}/items")
    def list_turn_items(turn_id: str, limit: int = Query(default=1_000, ge=1, le=5_000)):
        getter = getattr(store, "list_items", None)
        if not callable(getter):
            raise HTTPException(status_code=501, detail="Canonical Item storage is not available")
        return {"items": getter(turn_id=turn_id, limit=limit)}

    @api.get("/api/runs/{run_id}/events/stream")
    async def stream_events(
        request: Request,
        run_id: str,
        after: int = Query(default=0, ge=0),
        last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    ):
        return event_stream_response(request, run_id, after, last_event_id)

    @api.get("/api/runs/{run_id}/stream")
    async def canonical_stream_events(
        request: Request,
        run_id: str,
        after: int = Query(default=0, ge=0),
        last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    ):
        """Stream canonical slash Events while retaining the v1 SSE alias."""

        run_record = store.get_run(run_id)
        cursor = after
        if last_event_id:
            try:
                cursor = max(cursor, int(last_event_id))
            except ValueError:
                raise HTTPException(status_code=400, detail="Last-Event-ID must be an integer")

        list_records = getattr(store, "list_event_records", None)
        identity = {
            "run_id": run_id,
            "thread_id": run_record.get("thread_id"),
        }
        get_identity = getattr(store, "get_run_identity", None)
        if callable(get_identity):
            try:
                identity.update(get_identity(run_id))
            except StoreNotFound:
                # Keep streaming a legacy Run whose canonical identity has not
                # been backfilled yet; the run-level envelope remains valid.
                pass

        async def event_source():
            nonlocal cursor
            idle_ticks = 0
            while True:
                if await request.is_disconnected():
                    return
                if callable(list_records):
                    try:
                        records = list(
                            list_records(
                                run_id,
                                after_id=cursor,
                                limit=500,
                            )
                        )
                    except TypeError:
                        # Compatibility with an in-process pre-v3 Store that
                        # only exposed the per-Run sequence argument.
                        records = list(
                            list_records(
                                run_id,
                                after_sequence=cursor,
                                limit=500,
                            )
                        )
                else:
                    # A read-only compatibility projection for a v1 database.
                    records = store.list_events(run_id, after_id=cursor, limit=500)
                events = [_canonical_event_view(event, identity=identity) for event in records]
                for event in events:
                    event_id = event.get("id")
                    if event_id is None:
                        event_id = event.get("sequence")
                    try:
                        cursor = max(cursor, int(event_id))
                    except (TypeError, ValueError):
                        # Canonical IDs are integers by contract.  A malformed
                        # historical row must not break the stream loop.
                        continue
                    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str)
                    yield "id: %s\nevent: %s\ndata: %s\n\n" % (
                        event_id,
                        event["type"],
                        payload,
                    )
                run = store.get_run(run_id)
                waiting = run["status"] in {"requires_action", "waiting_for_approval"}
                if not events and (
                    run["status"] in TERMINAL_RUN_STATUSES
                    or run["status"] == "interrupted"
                    or waiting
                ):
                    return
                if events:
                    idle_ticks = 0
                else:
                    idle_ticks += 1
                    if idle_ticks >= 60:
                        idle_ticks = 0
                        yield ": keep-alive\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(
            event_source(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @api.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: str):
        return harness.cancel(run_id)

    @api.post("/api/runs/{run_id}/retry", status_code=status.HTTP_202_ACCEPTED)
    def retry_run(run_id: str):
        return harness.retry(run_id)

    @api.post("/api/approvals/{approval_id}/approve", status_code=status.HTTP_202_ACCEPTED)
    def approve_tool_call(approval_id: str, body: ApprovalDecision = ApprovalDecision()):
        return harness.decide_approval(
            approval_id,
            approved=True,
            note=body.note,
            remember=body.remember,
        )

    @api.post("/api/approvals/{approval_id}/reject")
    def reject_tool_call(approval_id: str, body: ApprovalDecision = ApprovalDecision()):
        return harness.decide_approval(
            approval_id,
            approved=False,
            note=body.note,
            remember=body.remember,
        )

    @api.post("/api/approvals/{approval_id}/resolve", status_code=status.HTTP_202_ACCEPTED)
    def resolve_approval(approval_id: str, body: ApprovalResolve):
        return harness.decide_approval(
            approval_id,
            approved=body.decision == "approved",
            note=body.note,
            remember=body.remember,
        )

    @api.get("/api/threads/{thread_id}/artifacts")
    def list_artifacts(thread_id: str):
        store.get_thread(thread_id)
        return {"items": store.list_artifacts(thread_id=thread_id)}

    @api.get("/api/artifacts/{artifact_id}/download")
    def download_artifact(artifact_id: str):
        artifact = store.get_artifact(artifact_id)
        path = _artifact_download_path(artifact, approved_artifact_roots)
        return FileResponse(
            path,
            filename=_artifact_download_name(artifact, path),
            content_disposition_type="attachment",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return api


app = create_app()
