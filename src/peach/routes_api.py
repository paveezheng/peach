"""JSON 契约的 HTTP 出口。

绝大多数端点不在这里逐个声明：`/api/{route:path}` 把路径交给 `web_router` 的两张
处理器表，加一个 API 只需要在那里注册。这里只留三类必须自己写的：
探测类（providers、sources）、本机副作用（reveal）和流式上传（taste/import）。

注册顺序有意义。`/api/{route:path}` 是 catch-all，`api.py` 必须最后 include 这个
router；同理本模块内部两条 catch-all 写在文件末尾，具名端点写在前面。
`/api/stream-plan` 与 `/api/stream-cancel` 在 `routes_media` 里，那个 router 也要
先 include。
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import uuid
import weakref
from collections import OrderedDict
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from browserexport.common import BrowserexportError
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse

from . import web_ai_custom_tasks, web_ai_library, ai_openai_oauth, ai_prompts, web_ai_search, ai_usage, interface_text, push_discovery, web_contract, web_router, web_tasks
from . import chatgpt_transfer, distribution, web_ai_attachment, web_ai_help
from .executors import run_in_external_net, run_in_fast_local
from .field_owners import RevisionConflict
from .folder_rules import FolderRuleConflict
from .interaction import reveal_path
from .jobs import TaskRunConflict
from .update_tasks import UpdateBusy
from .platform import is_unmapped, translate_ledger_path
from .providers import ProviderUnavailable
from .routes_auth import authenticated_client, open_access, password_session, require_auth
from .system_language import interface_language
from .web_local_access import host_ai_client, local_client, loopback_client, private_ai_client
from .task_runs import task_label
from .task_control import Cancelled as TaskCancelled
from .taste_history import analyze_history, import_history_exports, write_manifest
from .user_messages import UserFacingError, UserValueError, error_fields, message_fields, response_status

router = APIRouter()

LOGGER = logging.getLogger(__name__)


@router.get("/api/providers")
def provider_health(request: Request, args: dict[str, str] = Depends(require_auth)):
    return request.app.state.providers.health()


def _ai_access(request: Request, *, subscription=False, discovery=False) -> bool:
    """Return True when access is limited to the shared ChatGPT subscription."""
    site = request.headers.get("sec-fetch-site", "").lower()
    if site and site != "same-origin":
        raise HTTPException(403, message_fields("api.auth.submitFromSettings"))
    if not private_ai_client(request):
        raise HTTPException(403, message_fields("api.aiLibrary.privateAccess"))
    if (site == "same-origin" and host_ai_client(request)) or authenticated_client(request):
        return False
    if subscription and open_access(request) and (
            (discovery and distribution.docker()) or _oauth_client(request)):
        return True
    raise HTTPException(403, message_fields("api.aiLibrary.lanSignIn"))


def _ai_admin(request: Request):
    _ai_access(request)
    if not local_client(request):
        raise HTTPException(403, message_fields("api.configuration.openOnHost"))


def _oauth_client(request: Request) -> bool:
    if not private_ai_client(request):
        return False
    docker = distribution.docker()
    if not docker and host_ai_client(request):
        return True
    if password_session(request):
        return not docker or ai_openai_oauth.migrated(request.app.state)
    if not open_access(request):
        return False
    status = ai_openai_oauth.status(request.app.state, transfer_only=docker)
    return status["configured"] and status.get("share_with_lan") is True


def _ai_payload(body):
    # Validation errors for key-carrying routes must never echo arbitrary request bodies.
    if not isinstance(body, dict):
        raise HTTPException(400, message_fields("api.aiLibrary.invalid"))
    return body


def _ai_key_payload(request: Request, body):
    payload = _ai_payload(body)
    if payload.get("api_key") and request.url.scheme != "https" and not loopback_client(request):
        headless_lan = (os.environ.get("PEACH_HEADLESS_MANAGED") == "1"
                        and authenticated_client(request) and private_ai_client(request))
        if not headless_lan:
            raise HTTPException(403, message_fields("api.aiLibrary.credentialTransport"))
    return payload


def _ai_language(request: Request, preferred=None) -> str:
    return (interface_language(preferred) or interface_language(request.query_params.get("lang"))
            or interface_text.request_language(request.headers.get("accept-language")))


@router.get("/api/ai-library/connections")
def ai_connections(request: Request, response: Response, _args=Depends(require_auth)):
    shared_only = _ai_access(request, subscription=True, discovery=True)
    response.headers["Cache-Control"] = "no-store"
    docker = distribution.docker()
    pairable = docker and (request.url.scheme == "https" or loopback_client(request))
    admin = _nas_owner(request) if docker else host_ai_client(request)
    open_mode = open_access(request)
    result = {"providers": [], "task_profiles": {}} if shared_only else web_ai_library.connections(request.app.state)
    result["settings_editable"] = not shared_only and local_client(request)
    if admin or _oauth_client(request) or (docker and (open_mode or password_session(request))):
        oauth = ai_openai_oauth.status(request.app.state, transfer_only=docker)
        if not admin:
            visible = _oauth_client(request) and oauth["configured"]
            sharing_off = open_mode and oauth["configured"] and not visible
            oauth = {"configured": visible, "sharing_off": sharing_off, "status": "connected" if visible else "disconnected",
                     "model": oauth["model"] if visible else ai_openai_oauth.DEFAULT_MODEL}
        oauth.update(manage=admin, manage_nas=admin and not docker and chatgpt_transfer.desktop_available(), pairable=pairable,
                    open_mode=open_mode, transfer_only=docker)
        providers = result["providers"]
        first_custom = next((index for index, provider in enumerate(providers) if provider.get("custom")), len(providers))
        providers.insert(first_custom, {"id": "openai-oauth", "label": "ChatGPT", **oauth,
                                       **web_ai_library.connection_choices("openai-oauth", oauth["model"])})
    return result


@router.post("/api/ai-library/connections")
def ai_configure(request: Request, response: Response, body: Any = Body(...), _args=Depends(require_auth)):
    _ai_admin(request)
    response.headers["Cache-Control"] = "no-store"
    result = web_ai_library.configure(request.app.state, _ai_key_payload(request, body))
    return {**result, "settings_editable": True}


@router.get("/api/ai-library/prompts")
def ai_prompt_settings(request: Request, response: Response, _args=Depends(require_auth)):
    _ai_admin(request)
    response.headers["Cache-Control"] = "no-store"
    return ai_prompts.settings(request.app.state, _ai_language(request))


@router.post("/api/ai-library/prompts")
def ai_configure_prompt(request: Request, response: Response, body: Any = Body(...), _args=Depends(require_auth)):
    _ai_admin(request)
    response.headers["Cache-Control"] = "no-store"
    return ai_prompts.configure(request.app.state, _ai_payload(body), _ai_language(request))


@router.get("/api/ai-library/custom-tasks")
def ai_fixed_tasks(request: Request, response: Response, edit: bool = False, _args=Depends(require_auth)):
    if edit:
        _ai_admin(request)
    else:
        shared_only = _ai_access(request, subscription=True)
    response.headers["Cache-Control"] = "no-store"
    result = web_ai_custom_tasks.list_tasks(request.app.state, edit=edit, allow_oauth=_oauth_client(request))
    if not edit and shared_only:
        result["tasks"] = [task for task in result["tasks"] if task["provider"] in (None, "openai-oauth")]
    return result


@router.post("/api/ai-library/custom-tasks")
def ai_configure_fixed_task(request: Request, response: Response, body: Any = Body(...), _args=Depends(require_auth)):
    _ai_admin(request)
    response.headers["Cache-Control"] = "no-store"
    return web_ai_custom_tasks.configure(request.app.state, _ai_payload(body), allow_oauth=_oauth_client(request))


_AI_PRIVATE_HEADERS = {"Cache-Control": "no-store"}


async def _read_ai_attachment_payload(request: Request) -> dict:
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > web_ai_attachment.MAX_REQUEST_BYTES:
            raise UserValueError("api.aiLibrary.attachmentTooLarge", status_code=413)
        body.extend(part)
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise UserValueError("api.aiLibrary.invalid") from None
    if not isinstance(payload, dict):
        raise UserValueError("api.aiLibrary.invalid")
    return payload


async def _run_ai_attachment_task(request: Request, task, *, assistant_usage=False):
    shared_only = _ai_access(request, subscription=True)
    usage = None
    totals = {"requests": 0, "measured": 0, "input_tokens": 0, "output_tokens": 0}
    aggregate = False

    def receive_usage(tokens):
        nonlocal usage
        if aggregate:
            totals["requests"] += 1
            if tokens is not None:
                totals["measured"] += 1
                totals["input_tokens"] += tokens.input_tokens
                totals["output_tokens"] += tokens.output_tokens
            usage = totals
        else:
            usage = asdict(tokens) if tokens is not None else None

    try:
        payload = await _read_ai_attachment_payload(request)
        aggregate = assistant_usage and payload.get("assistant") is True
        result = await run_in_external_net(
            task, request.app.state, payload, allow_oauth=_oauth_client(request), on_usage=receive_usage,
            **({"oauth_only": True} if shared_only else {}),
            prompt_language=_ai_language(request, payload.get("prompt_language")),
        )
        return JSONResponse({**result, "usage": usage}, headers=_AI_PRIVATE_HEADERS)
    except UserFacingError as exc:
        return JSONResponse({**error_fields(exc), "usage": usage}, status_code=response_status(exc),
                            headers=_AI_PRIVATE_HEADERS)


@router.post("/api/ai-library/custom-tasks/run")
async def ai_run_fixed_task(request: Request, _args=Depends(require_auth)):
    return await _run_ai_attachment_task(request, web_ai_custom_tasks.run)


@router.get("/api/ai-library/usage")
def ai_usage_summary(request: Request, days: int = Query(30, ge=1, le=90), _args=Depends(require_auth)):
    shared_only = _ai_access(request, subscription=True)
    try:
        return ai_usage.summary(request.app.state.web_contract.follow_state_root, include_oauth=_oauth_client(request), days=days, oauth_only=shared_only)
    except (OSError, sqlite3.Error):
        LOGGER.exception("Could not read library AI usage")
        raise HTTPException(503, message_fields("api.aiLibrary.usageUnavailable")) from None


@router.get("/api/ai-library/account-usage")
def ai_account_usage(request: Request, provider: str,
                     days: int = Query(30, ge=1, le=90), _args=Depends(require_auth)):
    _ai_access(request, subscription=provider == "openai-oauth")
    return ai_usage.account_usage(request.app.state, provider, days)


@router.post("/api/ai-library/search-plan")
async def ai_search_plan(request: Request, _args=Depends(require_auth)):
    return await _run_ai_attachment_task(request, web_ai_search.plan, assistant_usage=True)


@router.post("/api/ai-library/help-search")
async def ai_help_search(request: Request, _args=Depends(require_auth)):
    shared_only = _ai_access(request, subscription=True)
    usage = {"requests": 0, "measured": 0, "input_tokens": 0, "output_tokens": 0}

    def receive_usage(tokens):
        usage["requests"] += 1
        if tokens is not None:
            usage["measured"] += 1
            usage["input_tokens"] += tokens.input_tokens
            usage["output_tokens"] += tokens.output_tokens

    try:
        payload = await _read_ai_attachment_payload(request)
        result = await run_in_external_net(
            web_ai_help.search,
            request.app.state, payload, allow_oauth=_oauth_client(request), on_usage=receive_usage,
            **({"oauth_only": True} if shared_only else {}),
            prompt_language=_ai_language(request, payload.get("prompt_language")),
            public_topic_only=payload.get("public_topic_only") is True,
        )
        return JSONResponse({**result, "usage": usage if usage["requests"] else None}, headers=_AI_PRIVATE_HEADERS)
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc), headers=_AI_PRIVATE_HEADERS)


@router.get("/api/ai-library/external-search")
async def ai_external_search(request: Request, q: str, _args=Depends(require_auth)):
    _ai_access(request, subscription=True)
    try:
        return await run_in_external_net(web_ai_search.external, request.app.state.web_contract, q)
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))


def ai_search_models(request: Request, provider: str, _args=Depends(require_auth)):
    shared_only = _ai_access(request, subscription=provider == "openai-oauth")
    try:
        if provider != "openai-oauth":
            return web_ai_library.connection_models(request.app.state, {"provider": provider})
        if not _oauth_client(request):
            raise HTTPException(403, message_fields("api.configuration.openOnHost"))
        return web_ai_library.oauth_model_catalog(request.app.state, require_shared=shared_only)
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))
    except web_ai_library.InferenceError as exc:
        return JSONResponse(message_fields("api.aiLibrary." + exc.code, key="error"), status_code=502)


@router.get("/api/ai-library/search-models")
async def _route_ai_search_models(request: Request, provider: str, _args=Depends(require_auth)):
    return await run_in_external_net(ai_search_models, request, provider, _args)


def ai_verify_connection(request: Request, body: Any = Body(...), _args=Depends(require_auth)):
    _ai_admin(request)
    try:
        return web_ai_library.verify_connection(request.app.state, _ai_key_payload(request, body))
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))


@router.post("/api/ai-library/connections/verify")
async def _route_ai_verify_connection(request: Request, body: Any = Body(...), _args=Depends(require_auth)):
    return await run_in_external_net(ai_verify_connection, request, body, _args)


@router.post("/api/ai-library/task-profile")
def ai_task_profile(request: Request, body: dict = Body(...), _args=Depends(require_auth)):
    _ai_admin(request)
    try:
        return web_ai_library.configure_task(request.app.state, body, allow_oauth=_oauth_client(request))
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))


def ai_connection_models(request: Request, body: Any = Body(...), _args=Depends(require_auth)):
    _ai_admin(request)
    try:
        return web_ai_library.connection_models(request.app.state, _ai_key_payload(request, body))
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))


@router.post("/api/ai-library/connections/models")
async def _route_ai_connection_models(request: Request, body: Any = Body(...), _args=Depends(require_auth)):
    return await run_in_external_net(ai_connection_models, request, body, _args)


def _nas_owner(request):
    return (distribution.docker() and (request.url.scheme == "https" or loopback_client(request))
            and chatgpt_transfer.browser_owner(request.app.state, request.cookies.get(chatgpt_transfer.OWNER_COOKIE)))


@router.post("/api/ai-library/openai/oauth/browser")
def ai_pair_browser(request: Request, response: Response, _args=Depends(require_auth)):
    _ai_access(request, subscription=True, discovery=True)
    if not distribution.docker() or (request.url.scheme != "https" and not loopback_client(request)):
        raise HTTPException(403, message_fields("api.aiLibrary.credentialTransport"))
    proof = secrets.token_urlsafe(32)
    response.set_cookie(chatgpt_transfer.OWNER_COOKIE, proof, max_age=chatgpt_transfer.OWNER_SECONDS,
                        path="/api/ai-library", httponly=True, secure=request.url.scheme == "https", samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"challenge": chatgpt_transfer.browser_challenge(request.app.state, proof)}


@router.post("/api/ai-library/openai/oauth")
def ai_openai_sign_in(request: Request, body: dict = Body(...), _args=Depends(require_auth)):
    docker = distribution.docker()
    _ai_access(request, subscription=docker, discovery=docker)
    if not (_nas_owner(request) if docker else host_ai_client(request)):
        raise HTTPException(403, message_fields("api.configuration.openOnHost"))
    try:
        if body.get("disconnect") is True:
            return ai_openai_oauth.disconnect(request.app.state, transfer_only=docker)
        if "set_sharing" in body:
            if (type(body["set_sharing"]) is not bool or not open_access(request)
                    or (docker and not ai_openai_oauth.migrated(request.app.state))):
                raise web_ai_library.InferenceError("provider")
            ai_openai_oauth.set_lan_sharing(ai_openai_oauth.store_for(request.app.state), body["set_sharing"])
            return ai_openai_oauth.status(request.app.state, transfer_only=docker)
        if docker:
            raise HTTPException(403, message_fields("api.configuration.openOnHost"))
        model = body.get("model", ai_openai_oauth.DEFAULT_MODEL)
        if not isinstance(model, str):
            raise web_ai_library.InferenceError("provider")
        if body.get("set_model") is True:
            return ai_openai_oauth.set_model(request.app.state, model)
        result_url = str(request.base_url.replace(path=ai_openai_oauth.RESULT_PATH))
        return ai_openai_oauth.start(request.app.state, model, result_url=result_url,
                                    share_with_lan=body.get("share_with_lan") is True and open_access(request))
    except web_ai_library.InferenceError as exc:
        code = "oauthAuth" if exc.code == "auth" else exc.code
        return JSONResponse(message_fields("api.aiLibrary." + code, key="error"), status_code=400)


def ai_manage_nas(request: Request, body: dict = Body(...), _args=Depends(require_auth)):
    _ai_access(request)
    same_page = (request.headers.get("sec-fetch-site") == "same-origin"
                 or request.headers.get("origin") == str(request.base_url).rstrip("/"))
    if not host_ai_client(request) or not same_page or not chatgpt_transfer.desktop_available():
        raise HTTPException(403, message_fields("api.configuration.openOnHost"))
    try:
        return chatgpt_transfer.desktop_action(request.app.state.http_transport.client, body)
    except web_ai_library.InferenceError as exc:
        code = exc.code if exc.code in {"destination", "nasBusy", "nasPairExpired", "expired", "permission_required",
                                        "oauthCallbackUnavailable"} else "nasConnectionFailed"
    except (OSError, ValueError, subprocess.SubprocessError):
        code = "nasConnectionFailed"
    return JSONResponse(message_fields("api.aiLibrary." + code, key="error"), status_code=400)


@router.post("/api/ai-library/openai/oauth/nas")
async def _route_ai_manage_nas(request: Request, body: dict = Body(...), _args=Depends(require_auth)):
    return await run_in_external_net(ai_manage_nas, request, body, _args)


@router.post("/api/ai-library/openai/oauth/models")
async def ai_openai_models(request: Request, _args=Depends(require_auth)):
    shared_only = _ai_access(request, subscription=True)
    if not _oauth_client(request):
        raise HTTPException(403, message_fields("api.configuration.openOnHost"))
    try:
        return await run_in_external_net(web_ai_library.oauth_model_catalog, request.app.state, require_shared=shared_only)
    except web_ai_library.InferenceError as exc:
        return JSONResponse(message_fields("api.aiLibrary." + exc.code, key="error"), status_code=502)


@router.get("/api/ai-library/assets/{asset_id}")
def ai_asset_detail(request: Request, asset_id: int, _args=Depends(require_auth)):
    _ai_access(request, subscription=True)
    return web_ai_library.detail(request.app.state.web_contract, asset_id)


def ai_asset_suggest(request: Request, asset_id: int, body: dict = Body(...), _args=Depends(require_auth)):
    shared_only = _ai_access(request, subscription=True)
    allow_oauth = _oauth_client(request)
    if body.get("provider") == "openai-oauth" and not allow_oauth:
        raise HTTPException(403, message_fields("api.configuration.openOnHost"))
    try:
        return web_ai_library.suggest(
            request.app.state, asset_id, body, allow_oauth=allow_oauth, oauth_only=shared_only,
            prompt_language=_ai_language(request, body.get("prompt_language")),
        )
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))


@router.post("/api/ai-library/assets/{asset_id}")
async def _route_ai_asset_suggest(request: Request, asset_id: int, body: dict = Body(...), _args=Depends(require_auth)):
    return await run_in_external_net(ai_asset_suggest, request, asset_id, body, _args)


@router.post("/api/ai-library/assets/{asset_id}/approve")
def ai_asset_approve(request: Request, asset_id: int, body: dict = Body(...), _args=Depends(require_auth)):
    _ai_access(request)
    return web_ai_library.approve(request.app.state.web_contract, asset_id, body)


def sources_payload(request: Request) -> dict[str, Any]:
    rows = request.app.state.mount_reachability.sources()
    rows.append({"location": "online", "declared": None, "resolved": None,
                 "mapped": True, "online": True, "state": "ok", "message": ""})
    return {
        "ok": True,
        "sources": rows,
        "offline": [row["location"] for row in rows if row["online"] is False],
        "offline_roots": [root["root_id"] for row in rows for root in row.get("roots", [])
                          if root.get("root_id") and root["online"] is False],
    }


def libraries_payload() -> dict[str, Any]:
    from . import media_libraries, settings_file
    from .media_sources import cost_for
    config = settings_file.active()
    return {"libraries": [{"id": row["id"], "name": row["name"], "icon": row["icon"], "folders": len(row["roots"]),
                           "color": row["color"], "policy": row["policy"], "stages": row["stages"],
                           "roots": [{"root_id": root["root_id"], "location": root["location"]} for root in row["roots"]],
                           "metered": any(cost_for(root['location'], root['root'], config) == 'metered'
                                          for root in row['roots'])}
                          for row in media_libraries.libraries(config)]}


@router.get("/api/sources")
async def source_health(request: Request, args: dict[str, str] = Depends(require_auth)):
    """无副作用的来源可达性。前端据此把脱盘来源的筛选置灰。"""
    payload = await run_in_fast_local(sources_payload, request)
    return _respond_json(request, payload, cacheable=True)


@router.get("/api/libraries")
async def media_library_list(request: Request, args: dict[str, str] = Depends(require_auth)):
    payload = await run_in_fast_local(libraries_payload)
    return _respond_json(request, payload, cacheable=True)


@router.get("/api/bootstrap")
async def bootstrap(request: Request, args: dict[str, str] = Depends(require_auth)):
    """首屏初始化聚合：一次返回来源可达性、账本设置、媒体库清单与新手教程进度。"""
    contract = request.app.state.web_contract

    def _build():
        from .web_state import revision_snapshot
        with revision_snapshot():
            return {
                "sources": sources_payload(request),
                "settings": web_contract.dispatch_api_get(contract, "/api/settings", {}),
                "libraries": libraries_payload(),
                "tutorial_progress": web_contract.dispatch_api_get(contract, "/api/tutorial-progress", {}),
            }

    payload = await run_in_fast_local(_build)
    return _respond_json(request, payload, cacheable=True)


@router.get("/api/events")
async def sse_events_stream(request: Request, args: dict[str, str] = Depends(require_auth)):
    """多路复用 SSE 事件流：推送结果版本、任务与入库通知，取代 2–10 秒空闲轮询。"""
    contract = request.app.state.web_contract
    include_task_notices = args.get("task_notices") == "1"
    headers = {
        "Cache-Control": "no-cache, no-store",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(
        contract.events.stream(contract, request, include_task_notices=include_task_notices),
        media_type="text/event-stream",
        headers=headers,
    )


def _own_data_path(raw: str) -> Path | None:
    """把前端递回来的路径收回到 Peach 自己的数据目录里，越界的一律返回 `None`。

    页面上看得见的本机路径只有这一类：凭据文件、问题日志、卸载会删的那几个目录，
    全都是服务端按 `DIRECTORY_KEYS` 自己算出来发下去的。所以这里不信任递回来的那
    一串，而是拿同一份设置重算一遍边界再比对——`resolve()` 之后 `..` 与符号链接都
    已经落到真实位置上，能过这一关的只可能是服务端本来就展示过的东西。
    """
    from . import settings_file

    if not raw.strip():
        return None
    config = settings_file.active()
    try:
        target = Path(raw).expanduser().resolve()
    except OSError:
        return None
    for root in [config.data_root, *(config.directory(key) for key in settings_file.DIRECTORY_KEYS)]:
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if target == resolved or target.is_relative_to(resolved):
            return target
    return None


@router.post("/api/reveal")
def reveal(request: Request, body: dict[str, Any] = Body(default_factory=dict), args: dict[str, str] = Depends(require_auth)):
    """定位文件；无桌面时返回服务端路径。媒体按 `id`，应用数据按 `path`。

    媒体那条用于「跳过去自己整理网盘目录」：A:/B: 是 CloudDrive 挂上来的盘符，在
    资源管理器里和本地目录没有区别。它的路径一律由服务端按 asset id 查出来——
    `q_item` 刻意不把 `path` 发给前端，这里不能反过来让前端把路径传进来，所以
    `id` 在场时 `path` 连看都不看。

    `path` 那条留给页面上本来就印着全路径的几处（凭据文件、问题日志、数据目录）：
    人读到路径，下一步就是去那儿看一眼。边界仍在服务端（`_own_data_path`）。

    写不进 ledger，所以不受 reader 的只读闸门约束；但它会在**服务端所在的
    机器**上弹窗，从 Mac 浏览时弹在 Windows 那台，也正是文件所在的机器。
    """
    if body.get("id") is None and body.get("path") is not None:
        # 这一条的原因要一路显示到路径旁边，所以每种都自带一句中文：页面那层的统一错误
        # 映射按状态码说话，410／501 落在它的表外，只剩一句「操作未完成」。
        target = _own_data_path(str(body.get("path") or ""))
        if target is None:
            return JSONResponse({"error": "path not in the data root",
                                 **message_fields("api.routes.revealOutsideDataRoot")}, status_code=403)
        if not target.exists():
            return JSONResponse({"error": "file missing",
                                 **message_fields("api.routes.revealMissing")}, status_code=410)
        try:
            if not reveal_path(target):
                from .nas_directories import file_position
                return {"ok": True, **file_position(target)}
        except OSError as error:
            LOGGER.warning("reveal failed for %s: %s", target, error)
            return JSONResponse({"error": "reveal failed",
                                 **message_fields("api.routes.revealFailed")}, status_code=500)
        return {"ok": True, "path": str(target)}
    try:
        asset_id = int(body.get("id"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "id must be an integer"}, status_code=400)
    asset = request.app.state.repository.media_asset(asset_id)
    if asset is None or not asset.path:
        return JSONResponse({"error": "not found"}, status_code=404)
    target = translate_ledger_path(asset.path)
    from .nas_directories import available as desktop_available, file_position
    if not desktop_available():
        # 网页目录负责呈现离线、丢失和最后位置，定位入口不先阻塞探测文件。
        return {"ok": True, **file_position(target, asset.path), "id": asset_id,
                "location": asset.location}
    if is_unmapped(target):
        return JSONResponse(
            {"error": "source not mapped", "location": asset.location},
            status_code=409)
    from . import media_io
    try:
        present = media_io.bounded(media_io.mount_key(target), target.exists)
    except OSError:
        # 网盘在期限内答不上：说明是盘没响应，不当成文件已删去提示对账。
        return JSONResponse({"error": "source unreachable", "location": asset.location,
                             **message_fields("api.routes.revealUnreachable")}, status_code=503)
    if not present:
        # 文件已经不在了——正是「删完回来同步」的入口，前端据此提示对账。
        return JSONResponse(
            {"error": "file missing", "location": asset.location},
            status_code=410)
    try:
        if not reveal_path(target):
            from .nas_directories import file_position
            return {"ok": True, **file_position(target, asset.path), "id": asset_id,
                    "location": asset.location}
    except OSError as error:
        LOGGER.warning("reveal failed for asset %s: %s", asset_id, error)
        return JSONResponse({"error": "reveal failed"}, status_code=500)
    return {"ok": True, "id": asset_id, "location": asset.location}


@router.get("/api/providers/opencode-go/models")
async def opencode_go_models(request: Request, args: dict[str, str] = Depends(require_auth)):
    try:
        models = await run_in_external_net(request.app.state.opencode_go.list_models)
    except ProviderUnavailable:
        return JSONResponse({"error": "provider unavailable"}, status_code=502)
    return {"ok": True, "provider": "opencode-go", "models": models}


@router.post("/api/item-cover")
async def item_cover_set(
    request: Request,
    _args: dict[str, str] = Depends(require_auth),
):
    """编辑资料里换封面（ADR-0165）。请求体就是图片字节，`id` 与 `origin` 走查询参数，
    不用 multipart：与 `/api/taste/import` 同一个理由，不为一张图引入表单解析依赖。"""
    from .item_cover import MAX_BYTES, set_user_cover
    contract = request.app.state.web_contract
    try:
        asset_id = int(request.query_params.get("id") or 0)
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        return JSONResponse(message_fields("errors.itemEdit.malformed", key="error"), status_code=400)
    if declared > MAX_BYTES:
        return JSONResponse(message_fields("errors.itemCover.tooLarge", key="error"), status_code=413)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BYTES:
            return JSONResponse(message_fields("errors.itemCover.tooLarge", key="error"), status_code=413)
    try:
        receipt = await asyncio.to_thread(set_user_cover, contract, asset_id, bytes(body),
                                          origin=str(request.query_params.get("origin") or "upload"))
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))
    contract.cache_bust()
    item = await asyncio.to_thread(web_contract.q_item, contract, asset_id)
    return _json({"ok": True, "receipt": receipt, "item": item})


@router.post("/api/item-cover/restore")
def item_cover_restore(
    request: Request,
    body: dict = Body(...),
    _args: dict[str, str] = Depends(require_auth),
):
    """换回刮削封面：有备份放回备份，没有就撤掉用户那张，等下一次采集补上。"""
    from .item_cover import restore_user_cover
    contract = request.app.state.web_contract
    asset_id = int(body.get("id") or 0)
    try:
        receipt = restore_user_cover(contract, asset_id)
    except UserFacingError as exc:
        return JSONResponse(error_fields(exc), status_code=response_status(exc))
    contract.cache_bust()
    return _json({"ok": True, "receipt": receipt, "item": web_contract.q_item(contract, asset_id)})


@router.post("/api/taste/import")
async def taste_import(
    request: Request,
    _args: dict[str, str] = Depends(require_auth),
):
    """Stream one private history export to local storage, then import it.

    This deliberately avoids multipart/form-data and its extra parser dependency.  The
    browser sends the file bytes as-is and provides only a display filename header.
    """
    contract = request.app.state.web_contract
    maximum = 1024 * 1024 * 1024
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > maximum:
        return JSONResponse(message_fields("api.routes.importTooLarge", key="error"), status_code=413)
    filename = unquote(request.headers.get("x-peach-filename") or "history-export")
    filename = re.sub(r"[^\w.()\-\u3400-\u9fff]+", "-", os.path.basename(filename)).strip(".-")
    filename = filename[-160:] or "history-export"
    root = contract.taste_history_import_root
    root.mkdir(parents=True, exist_ok=True)
    temporary = root / f".{uuid.uuid4().hex}.part"
    imported_target: Path | None = None
    digest = hashlib.sha256()
    size = 0
    try:
        with temporary.open("xb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > maximum:
                    raise OverflowError
                digest.update(chunk)
                await asyncio.to_thread(handle.write, chunk)
        if not size:
            raise UserValueError("api.routes.importEmpty")
        target = root / f"{digest.hexdigest()[:12]}-{filename}"
        if target.exists():
            temporary.unlink()
        else:
            os.replace(temporary, target)
            imported_target = target
        results = await asyncio.to_thread(
            import_history_exports, [target], contract.taste_history_store,
        )
        analysis = await asyncio.to_thread(
            analyze_history, contract.taste_history_store, contract.taste_history_root,
        )
        await asyncio.to_thread(
            write_manifest, contract.taste_history_manifest, results, analysis,
        )
        contract.cache_bust()
        dashboard = await asyncio.to_thread(web_contract.q_taste, contract, {"window": "all"})
        return _json({
            "refresh": results,
            "dashboard": dashboard,
        })
    except OverflowError:
        temporary.unlink(missing_ok=True)
        return JSONResponse(message_fields("api.routes.importTooLarge", key="error"), status_code=413)
    except (BrowserexportError, OSError, ValueError, TypeError) as exc:
        temporary.unlink(missing_ok=True)
        if imported_target is not None:
            imported_target.unlink(missing_ok=True)
        LOGGER.warning("taste history import rejected: %s", exc)
        return JSONResponse(error_fields(exc), status_code=400)


def _not_found(exc: KeyError) -> JSONResponse:
    """任务那两条路由的 404：带 code 的（`jobs.TaskRunMissing`）给原句与 code，
    别的 `KeyError` 照旧给原句。`str(KeyError(...))` 会把消息连引号一起带出来，取 args 才是那句话本身。"""
    if isinstance(exc, UserFacingError):
        return JSONResponse(error_fields(exc), status_code=404)
    return JSONResponse({"error": str(exc.args[0])}, status_code=404)


def task_run_detail(request: Request, run_id: int,
                    _args: dict[str, str] = Depends(require_auth)):
    """任务中心里的某一轮。带路径参数，所以进不了 `web_router` 那两张精确匹配的表。"""
    try:
        return web_tasks.q_task(request.app.state.web_contract, run_id)
    except KeyError as exc:
        return _not_found(exc)


@router.get("/api/tasks/{run_id}")
async def _route_task_run_detail(request: Request, run_id: int,
                                 _args: dict[str, str] = Depends(require_auth)):
    result = await run_in_fast_local(task_run_detail, request, run_id, _args)
    if isinstance(result, Response):
        return result
    return _respond_json(request, result, cacheable=True)


@router.post('/api/tasks/{run_id}/control')
def task_run_control(request: Request, run_id: int, body: dict = Body(default_factory=dict),
                     _args: dict[str, str] = Depends(require_auth)):
    from . import task_control
    contract = request.app.state.web_contract
    try:
        run = contract.task_runs.get(run_id)
        if (run is not None and run.active and run.task_key == 'library-processing'
                and body.get('action') != 'set_speed'):
            from .web_library_processing import _active_run, _current, w_library_processing
            current = _current(contract)
            active = _active_run(contract, current)
            if active is None or active.id != run_id:
                raise UserValueError('api.routes.taskChanged')
            if not contract.task_runs.enabled or run.host != contract.task_runs.host:
                return JSONResponse(message_fields('api.routes.taskOnOtherHost', key='error'), status_code=403)
            w_library_processing(contract, {'action': body.get('action'), 'job_id': current.get('job_id'),
                                             'speed_mode': body.get('speed_mode')})
        else:
            task_control.request(contract.task_runs, run_id, body.get('action'), mode=body.get('speed_mode'))
        contract.followups.wake()
        return web_tasks.q_task(contract, run_id)
    except KeyError as exc:
        return _not_found(exc)
    except PermissionError as exc:
        return JSONResponse({'error': str(exc)}, status_code=403)
    except ValueError as exc:
        return JSONResponse(error_fields(exc), status_code=409)


@router.post(push_discovery.WEBHOOK_PATH, status_code=204)
def clouddrive_inbox(request: Request, body: dict[str, Any] = Body(default_factory=dict)):
    """CloudDrive2 的文件变更通知。

    这条路不走 `require_auth`：推送方是一台服务，不是带着会话 cookie 的浏览器。三道门
    换成各自更硬的判据——来源必须是回环或局域网，请求头里的共享密钥必须对上，云端路径
    必须落在已配置的前缀表内。前两道不成立时回 404 而不是 401：这个端点对外不必承认
    自己存在。

    收下就返回，映射与登记都交给去抖队列。上游会等这个响应，在这里做任何遍历都可能把
    它堵住（见 `docs/reference-snapshots/amane-watcher.md`）。
    """
    service = request.app.state.push_discovery
    if not (service.available and service.config.enabled and service.config.cloud):
        raise HTTPException(404, message_fields("http.notFound"))
    host = request.client.host if request.client else ""
    if not push_discovery.allowed_source(host):
        LOGGER.warning("Push discovery rejected a request from %s", host or "an unknown address")
        raise HTTPException(404, message_fields("http.notFound"))
    if not service.secret.matches(request.headers.get(push_discovery.SECRET_HEADER, "")):
        LOGGER.warning("Push discovery rejected a request with a mismatched key")
        raise HTTPException(404, message_fields("http.notFound"))
    for cloud_path in push_discovery.parse_notification(body):
        try:
            service.submit_cloud(cloud_path)
        except push_discovery.CloudPathError as exc:
            # 一条路径映射不出来，同一批里的其余条目照常登记。
            LOGGER.info("Push discovery skipped a cloud path: %s", exc)
    return Response(status_code=204)


@router.get("/api/background-issues")
async def background_issues(request: Request, _args: dict[str, str] = Depends(require_auth)):
    """任务中心「需要处理」：各后台服务此刻存在的问题。只读，不出网，不启动任何服务。"""
    from . import settings_file

    def _collect():
        state = request.app.state
        try:
            config = settings_file.load_config()
        except settings_file.SettingsFileError:
            # 设置文件本身坏了由配置页报；依赖它的几项这一次读不出来，其余照常。
            config = None
        if config is not None and not config.present:
            config = None
        return {"issues": state.background_issues.collect(state, state.web_contract, config)}

    payload = await run_in_fast_local(_collect)
    return _json(payload)


@router.get("/api/notification-context")
def notification_context(request: Request, _args: dict[str, str] = Depends(require_auth)):
    from . import access
    from .web_local_access import local_client
    from .startup_diagnostics import snapshot
    from .settings_file import active

    state = request.app.state
    local = local_client(request)
    settings = state.settings
    result = {
        "lan_without_password": local and settings.configured and settings.host in {"0.0.0.0", "::"}
        and access.load(settings.access_path)["mode"] == "open",
        "startup": None,
    }
    if local:
        run = snapshot(active().directory("state")).get("capture")
        if run and run["status"] != "capturing":
            stages = run.get("stages", ())
            stage = next((row["stage"] for row in reversed(stages) if row["status"] == "failed"), None)
            if stage is None:
                stage = next((row["stage"] for row in reversed(stages) if row["status"] == "unavailable"), None)
            result["startup"] = {"status": run["status"], "started_at": run.get("started_at"),
                                 "finished_at": run.get("finished_at"), "issue_stage": stage}
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


def _conflict(error: TaskRunConflict) -> JSONResponse:
    """手动触发撞上在跑的那一轮：409，并带上挡路那一轮的 id。

    不用 500 也不用 200：这不是故障，用户的请求也没有生效。前端拿 `blocking_run_id`
    直接跳到活动页上的那一行，比一句「已有任务在进行」有用得多。

    `message` 是给人看的那句话（带 `message_code`），任务名在这里用 `task_label` 填进参数：
    异常自己住在 `jobs` 里，那一层在 `task_runs` 下面，拿不到任务名表。
    """
    return JSONResponse(
        {"error": "task already running", "task_key": error.task_key,
         "blocking_run_id": error.blocking_run_id,
         **message_fields("api.routes.taskAlreadyRunning", {"task": task_label(error.task_key)})},
        status_code=409)


#: 走通用契约入口、却是运行 Peach 那台电脑的配置：生成预览与编解码方式、时间轴缩略图档位。
#: 只有配置页读写它们，读写都按 `/api/configuration/*` 的本机判据放行，非本机一律 403。
#: 判据由组装点 `api.create_app` 挂在 `app.state.local_only`：路由模块之间只许依赖 `routes_auth`。
LOCAL_ONLY_ROUTES = frozenset({"/api/media-processing", "/api/thumbnail-jobs"})


try:
    from compression import zstd as _stdlib_zstd
except ImportError:  # pragma: no cover
    _stdlib_zstd = None

try:
    import msgspec as _msgspec
    _MSGSPEC_ENCODER = _msgspec.json.Encoder()
except ImportError:  # pragma: no cover
    _msgspec = None
    _MSGSPEC_ENCODER = None

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover
    _orjson = None

_ORIG_JSON_DUMPS = json.dumps

#: 64 MiB 线级响应缓存预算：存已编码 JSON 原文与按需压缩的 zstd/gzip 字节及强 ETag。
_WIRE_CACHE_MAX_BYTES = 64 * 1024 * 1024
_WIRE_CACHE_MAX_ENTRIES = 128
_WIRE_COMPRESS_MIN_BYTES = 1024
_SERIALIZED_MIN_BYTES = 32768
_SERIALIZED_GZIP_LEVEL = 4
_SERIALIZED_ZSTD_LEVEL = 3
_WIRE_LOCK = threading.Lock()

#: 幂等只读接口白名单：发强 ETag + `private, no-cache` 并支持 `If-None-Match` 304。
#: 凭据、配置、AI、下载、入驻、错误上报与写接口均不在此列，保持 `Cache-Control: no-store`。
CACHEABLE_GET_ROUTES = frozenset({
    "/api/items", "/api/item", "/api/parts", "/api/editions",
    "/api/entity", "/api/entity/shapes", "/api/entity/latest",
    "/api/facets", "/api/tops", "/api/stats", "/api/stats/items",
    "/api/index", "/api/folders", "/api/photos", "/api/photo-set",
    "/api/duplicates", "/api/quality-goals", "/api/ads", "/api/related",
    "/api/playlists", "/api/playlist", "/api/suggest", "/api/search/recommendations",
    "/api/taste", "/api/taste/signals", "/api/review", "/api/review/auto-landings",
    "/api/follow", "/api/follow/tags", "/api/follow/authors",
    "/api/feeds", "/api/feeds/discoveries", "/api/wants",
    "/api/jav/discoveries", "/api/jav/releases", "/api/jav/catalog",
    "/api/settings", "/api/tutorial-progress", "/api/library-shortcuts",
    "/api/library-shortcuts/queue", "/api/custom-metadata",
    "/api/post-setup-tutorial", "/api/result-updates", "/api/tasks",
    "/api/bootstrap", "/api/sources", "/api/libraries",
})


class EncodedEntry:
    __slots__ = ("etag_base", "raw", "zstd", "gzip", "total_bytes", "owner_ref")

    def __init__(self, etag_base: str, raw: bytes, *, zstd_bytes: bytes | None = None,
                 gzip_bytes: bytes | None = None, owner_ref: object = None) -> None:
        self.etag_base = etag_base
        self.raw = raw
        self.zstd = zstd_bytes
        self.gzip = gzip_bytes
        self.total_bytes = len(raw) + (len(zstd_bytes) if zstd_bytes else 0) + (len(gzip_bytes) if gzip_bytes else 0)
        self.owner_ref = owner_ref


class _WireBucket:
    __slots__ = ("entries", "fast_refs", "total_bytes")

    def __init__(self) -> None:
        self.entries: OrderedDict[object, EncodedEntry] = OrderedDict()
        self.fast_refs: OrderedDict[tuple[str, tuple[tuple[str, str], ...], bool], tuple[tuple, EncodedEntry]] = OrderedDict()
        self.total_bytes = 0

    def put(self, key: object, entry: EncodedEntry) -> None:
        previous = self.entries.pop(key, None)
        if previous is not None:
            self.total_bytes -= previous.total_bytes
        self.entries[key] = entry
        self.total_bytes += entry.total_bytes
        self.evict()

    def evict(self) -> None:
        while len(self.entries) > _WIRE_CACHE_MAX_ENTRIES or (
            self.total_bytes > _WIRE_CACHE_MAX_BYTES and len(self.entries) > 1
        ):
            _, removed = self.entries.popitem(last=False)
            self.total_bytes -= removed.total_bytes
        while len(self.fast_refs) > _WIRE_CACHE_MAX_ENTRIES:
            self.fast_refs.popitem(last=False)


_WIRE_CACHE: weakref.WeakKeyDictionary[object, _WireBucket] = weakref.WeakKeyDictionary()


def _parse_encoding_quality(header: str, name: str) -> float | None:
    wildcard: float | None = None
    for item in header.split(","):
        token, _, params = item.strip().partition(";")
        token_l = token.strip().lower()
        if token_l != name and token_l != "*":
            continue
        q = 1.0
        for param in params.split(";"):
            part = param.strip().lower()
            if part.startswith("q="):
                try:
                    q = float(part[2:])
                except ValueError:
                    q = 0.0
        if token_l == name:
            return q
        wildcard = q
    return wildcard


def _accepts_gzip(header: str) -> bool:
    q = _parse_encoding_quality(header, "gzip")
    return q is not None and q > 0


def _accepts_zstd(header: str) -> bool:
    if _stdlib_zstd is None:
        return False
    q = _parse_encoding_quality(header, "zstd")
    return q is not None and q > 0


def _negotiate_encoding(header: str) -> str | None:
    if not header:
        return None
    if _accepts_zstd(header):
        return "zstd"
    if _accepts_gzip(header):
        return "gzip"
    return None


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    raw = if_none_match.strip()
    if raw == "*" or raw == etag:
        return True
    target = etag.removeprefix("W/")
    for part in raw.split(","):
        candidate = part.strip()
        if candidate == etag or candidate.removeprefix("W/") == target:
            return True
    return False


def _rep_etag(etag_base: str, encoding: str | None) -> str:
    suffix = f"-{encoding}" if encoding else ""
    return f'"{etag_base}{suffix}"'


def _zstd_compress(data: bytes) -> bytes:
    assert _stdlib_zstd is not None
    return _stdlib_zstd.compress(data, level=_SERIALIZED_ZSTD_LEVEL)


def _reject_nonfinite(
    root: Any,
    _isfinite=math.isfinite,
    _float=float,
    _dict=dict,
    _list=list,
    _tuple=tuple,
) -> None:
    """保持与 `json.dumps(..., allow_nan=False)` 一致的非有限浮点拒绝语义。"""
    stack = [root]
    pop = stack.pop
    append = stack.append
    while stack:
        cur = pop()
        t = type(cur)
        if t is _dict:
            for value in cur.values():
                tv = type(value)
                if tv is _float:
                    if not _isfinite(value):
                        raise ValueError("Out of range float values are not JSON compliant")
                elif tv is _dict or tv is _list or tv is _tuple:
                    append(value)
        elif t is _list or t is _tuple:
            for value in cur:
                tv = type(value)
                if tv is _float:
                    if not _isfinite(value):
                        raise ValueError("Out of range float values are not JSON compliant")
                elif tv is _dict or tv is _list or tv is _tuple:
                    append(value)
        elif t is _float and not _isfinite(cur):
            raise ValueError("Out of range float values are not JSON compliant")


def _serialize_bytes(payload) -> bytes | Response:
    if json.dumps is _ORIG_JSON_DUMPS:
        if _MSGSPEC_ENCODER is not None:
            try:
                encoded = _MSGSPEC_ENCODER.encode(payload)
            except TypeError:
                encoded = None
            if encoded is not None:
                if b"null" in encoded:
                    _reject_nonfinite(payload)
                return encoded
        if _orjson is not None:
            try:
                encoded = _orjson.dumps(payload)
            except TypeError:
                encoded = None
            if encoded is not None:
                if b"null" in encoded:
                    _reject_nonfinite(payload)
                return encoded
    try:
        return json.dumps(payload, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":"), default=jsonable_encoder).encode("utf-8")
    except TypeError:
        # JSON 原生键之外的日期、路径等，沿用框架转换键和值的规则。
        return JSONResponse(jsonable_encoder(payload))


def _etag_base_for_bytes(raw: bytes) -> str:
    return "peach-" + hashlib.blake2b(raw, digest_size=12).hexdigest()


def _bucket_for(contract: object) -> _WireBucket | None:
    try:
        bucket = _WIRE_CACHE.get(contract)
        if bucket is None:
            bucket = _WireBucket()
            _WIRE_CACHE[contract] = bucket
        return bucket
    except TypeError:
        return None


def _response_from_entry(
    entry: EncodedEntry,
    *,
    encoding: str | None,
    if_none_match: str | None = None,
    cache_control: str | None = None,
    emit_etag: bool = False,
    bucket: _WireBucket | None = None,
) -> Response:
    use_enc = encoding if len(entry.raw) >= _WIRE_COMPRESS_MIN_BYTES else None
    etag = _rep_etag(entry.etag_base, use_enc) if emit_etag else None
    if etag is not None and _etag_matches(if_none_match, etag):
        headers = {"ETag": etag, "Vary": "Accept-Encoding"}
        if cache_control is not None:
            headers["Cache-Control"] = cache_control
        return Response(status_code=304, headers=headers)

    headers: dict[str, str] = {"Vary": "Accept-Encoding"}
    if etag is not None:
        headers["ETag"] = etag
    if cache_control is not None:
        headers["Cache-Control"] = cache_control

    if use_enc == "zstd" and _stdlib_zstd is not None:
        body = entry.zstd
        if body is None:
            body = _zstd_compress(entry.raw)
            with _WIRE_LOCK:
                if entry.zstd is None:
                    entry.zstd = body
                    entry.total_bytes += len(body)
                    if bucket is not None:
                        bucket.total_bytes += len(body)
                        bucket.evict()
        headers["Content-Encoding"] = "zstd"
        return Response(body, media_type="application/json", headers=headers)

    if use_enc == "gzip":
        body = entry.gzip
        if body is None:
            body = gzip.compress(entry.raw, compresslevel=_SERIALIZED_GZIP_LEVEL, mtime=0)
            with _WIRE_LOCK:
                if entry.gzip is None:
                    entry.gzip = body
                    entry.total_bytes += len(body)
                    if bucket is not None:
                        bucket.total_bytes += len(body)
                        bucket.evict()
        headers["Content-Encoding"] = "gzip"
        return Response(body, media_type="application/json", headers=headers)

    return Response(entry.raw, media_type="application/json", headers=headers)


def _cached_json_response(contract: object, payload: object, *, accepts_gzip: bool,
                          accepts_zstd: bool = False) -> Response | None:
    """兼容直接传入缓存对象的 `_json(payload, contract=contract)` 调用路径（O(1) 判定，不扫描全表）。"""
    checker = getattr(contract, "is_cached_object", None)
    if not isinstance(payload, (dict, list)) or checker is None or not checker(payload):
        return None
    encoding = "zstd" if (accepts_zstd and _stdlib_zstd is not None) else ("gzip" if accepts_gzip else None)
    obj_key = ("obj", id(payload))
    with _WIRE_LOCK:
        bucket = _bucket_for(contract)
        entry = bucket.entries.get(obj_key) if bucket is not None else None
        if entry is not None and entry.owner_ref is payload:
            assert bucket is not None
            bucket.entries.move_to_end(obj_key)
        else:
            entry = None
    if entry is not None:
        return _response_from_entry(entry, encoding=encoding, bucket=bucket)

    encoded = _serialize_bytes(payload)
    if isinstance(encoded, Response):
        return encoded
    if len(encoded) < _SERIALIZED_MIN_BYTES:
        return Response(encoded, media_type="application/json")
    zstd_bytes = _zstd_compress(encoded) if encoding == "zstd" and _stdlib_zstd is not None else None
    gzip_bytes = gzip.compress(encoded, compresslevel=_SERIALIZED_GZIP_LEVEL, mtime=0) if encoding == "gzip" else None
    entry = EncodedEntry(
        _etag_base_for_bytes(encoded),
        encoded,
        zstd_bytes=zstd_bytes,
        gzip_bytes=gzip_bytes,
        owner_ref=payload,
    )
    with _WIRE_LOCK:
        bucket = _bucket_for(contract)
        if bucket is not None:
            bucket.put(obj_key, entry)
    return _response_from_entry(entry, encoding=encoding, bucket=bucket)


def _json(payload, *, contract: object = None, accepts_gzip: bool = False,
          accepts_zstd: bool = False) -> Response:
    """契约读接口的 JSON 响应，绕过 FastAPI 递归 `jsonable_encoder`，优先使用 msgspec/orjson。"""
    if isinstance(payload, Response):
        return payload
    if contract is not None:
        cached = _cached_json_response(
            contract, payload, accepts_gzip=accepts_gzip, accepts_zstd=accepts_zstd,
        )
        if cached is not None:
            return cached
    encoded = _serialize_bytes(payload)
    if isinstance(encoded, Response):
        return encoded
    return Response(encoded, media_type="application/json")


def _respond_json(request: Request, payload: Any, *, cacheable: bool = False) -> Response:
    """编码并按需发强 ETag + `private, no-cache` + 304 + Zstd/GZip。"""
    if isinstance(payload, Response):
        return payload
    encoded = _serialize_bytes(payload)
    if isinstance(encoded, Response):
        return encoded
    if not cacheable:
        return Response(encoded, media_type="application/json")
    encoding = _negotiate_encoding(request.headers.get("accept-encoding", ""))
    entry = EncodedEntry(_etag_base_for_bytes(encoded), encoded)
    return _response_from_entry(
        entry,
        encoding=encoding,
        if_none_match=request.headers.get("if-none-match"),
        cache_control="private, no-cache",
        emit_etag=True,
    )


def _stat_sig_fast(path: Path | None) -> tuple[int, int] | None:
    if path is None:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _event_loop_fast_sig(contract, route_path: str) -> tuple | None:
    """事件循环级 L1 轻量状态签名：未发生任何库或目录写入时 0 SQL、0 线程池跳转直接回 304/缓存字节。"""
    from . import settings_file

    watcher = getattr(contract, "_dir_watcher", None)
    db_parent = contract.db_path.parent
    db_watch_gen = watcher.generation(db_parent) if watcher is not None else -1
    if db_watch_gen >= 0:
        db_part: object = ("w", db_watch_gen)
    else:
        db_part = ("s", _stat_sig_fast(contract.db_path), _stat_sig_fast(Path(f"{contract.db_path}-wal")))

    def _dir_part(root: Path | None) -> object:
        if root is None:
            return None
        if watcher is not None:
            gen = watcher.generation(root)
            if gen >= 0:
                return ("w", gen)
        return _stat_sig_fast(root)

    landed_total = sum(contract.cache_landed.values()) if contract.cache_landed else 0
    if route_path == "/api/entity/shapes":
        return (contract.cache_generation, landed_total, db_part, _dir_part(contract.cover_root))
    if route_path == "/api/review":
        from .review_csv import candidate_root_version
        return (
            contract.cache_generation,
            landed_total,
            db_part,
            candidate_root_version(contract.candidate_root),
            _dir_part(contract.cover_root),
            _dir_part(contract.avatar_root),
        )
    if route_path in ("/api/items", "/api/facets", "/api/index", "/api/duplicates", "/api/ads"):
        return (
            contract.cache_generation,
            landed_total,
            contract.local_poster_version,
            db_part,
            id(settings_file.active()),
            tuple(contract.database.media_roots),
            _dir_part(contract.cover_root),
            _dir_part(contract.avatar_root),
            _dir_part(contract.logo_root),
            _dir_part(contract.snapshot_root) if route_path == "/api/items" else None,
            web_router.daily_ordinal() if route_path == "/api/items" else None,
        )
    return None


def _l1_wire_hit(contract, route_path: str, args: dict[str, str], *, read_only: bool) -> tuple[EncodedEntry, _WireBucket] | None:
    fast_sig = _event_loop_fast_sig(contract, route_path)
    if fast_sig is None:
        return None
    clean_args = tuple(sorted((k, v) for k, v in args.items() if k != "t"))
    ref_key = (route_path, clean_args, read_only)
    with _WIRE_LOCK:
        bucket = _WIRE_CACHE.get(contract)
        if bucket is None:
            return None
        hit = bucket.fast_refs.get(ref_key)
        if hit is not None and hit[0] == fast_sig:
            bucket.fast_refs.move_to_end(ref_key)
            return hit[1], bucket
    return None


def _store_wire_entry(
    contract,
    route_path: str,
    args: dict[str, str],
    *,
    read_only: bool,
    version_key: tuple,
    entry: EncodedEntry,
) -> _WireBucket | None:
    fast_sig = _event_loop_fast_sig(contract, route_path)
    clean_args = tuple(sorted((k, v) for k, v in args.items() if k != "t"))
    ref_key = (route_path, clean_args, read_only)
    with _WIRE_LOCK:
        bucket = _bucket_for(contract)
        if bucket is not None:
            bucket.put(version_key, entry)
            if fast_sig is not None:
                bucket.fast_refs[ref_key] = (fast_sig, entry)
                bucket.fast_refs.move_to_end(ref_key)
                bucket.evict()
        return bucket


def api_get(request: Request, route: str, args: dict[str, str] = Depends(require_auth)):
    from . import product_usage, settings_file

    route_path = f"/api/{route}"
    if route_path in LOCAL_ONLY_ROUTES:
        request.app.state.local_only(request)
    features = product_usage.catalog_features(route, args)
    state = request.app.state
    sync = state.sync
    read_only = bool(sync is not None and sync.read_only)
    cacheable = route_path in CACHEABLE_GET_ROUTES
    headers = getattr(request, "headers", None)
    encoding = _negotiate_encoding(headers.get("accept-encoding", "")) if headers else None
    if_none_match = headers.get("if-none-match") if headers else None

    def _run():
        return _api_get_sync(
            request,
            route,
            route_path,
            args,
            read_only=read_only,
            cacheable=cacheable,
            encoding=encoding,
            if_none_match=if_none_match,
        )

    if features:
        return product_usage.observe_response(settings_file.active(), features, _run)
    return _run()


@router.get("/api/{route:path}")
async def _route_api_get(request: Request, route: str, args: dict[str, str] = Depends(require_auth)):
    from . import product_usage, settings_file

    route_path = f"/api/{route}"
    if route_path in LOCAL_ONLY_ROUTES:
        request.app.state.local_only(request)

    features = product_usage.catalog_features(route, args)
    state = request.app.state
    contract = state.web_contract
    sync = state.sync
    read_only = bool(sync is not None and sync.read_only)
    cacheable = route_path in CACHEABLE_GET_ROUTES
    encoding = _negotiate_encoding(request.headers.get("accept-encoding", ""))
    if_none_match = request.headers.get("if-none-match")

    # L1 事件循环零跳转快路径：命中 64 MB 线级缓存时无需任何 SQL 或线程池切换。
    if cacheable:
        l1 = _l1_wire_hit(contract, route_path, args, read_only=read_only)
        if l1 is not None:
            entry, bucket = l1
            response = _response_from_entry(
                entry,
                encoding=encoding,
                if_none_match=if_none_match,
                cache_control="private, no-cache",
                emit_etag=True,
                bucket=bucket,
            )
            if features:
                product_usage.observe_response(settings_file.active(), features, lambda: response)
            return response

    def _run_sync():
        return _api_get_sync(
            request,
            route,
            route_path,
            args,
            read_only=read_only,
            cacheable=cacheable,
            encoding=encoding,
            if_none_match=if_none_match,
        )

    runner = run_in_external_net if route_path in web_router.ACCOUNT_ROUTES else run_in_fast_local
    if features:
        return await runner(lambda: product_usage.observe_response(settings_file.active(), features, _run_sync))
    return await runner(_run_sync)


def _api_get_sync(
    request: Request,
    route: str,
    route_path: str,
    args: dict[str, str],
    *,
    read_only: bool,
    cacheable: bool,
    encoding: str | None,
    if_none_match: str | None,
):
    from .web_state import revision_snapshot

    state = request.app.state
    contract = state.web_contract
    version_key: tuple | None = None

    with revision_snapshot():
        if cacheable:
            try:
                version_key = web_router.route_wire_version(contract, route_path, args, read_only=read_only)
            except Exception:
                version_key = None
            if version_key is not None:
                with _WIRE_LOCK:
                    bucket = _WIRE_CACHE.get(contract)
                    hit = bucket.entries.get(version_key) if bucket is not None else None
                    if hit is not None:
                        assert bucket is not None
                        bucket.entries.move_to_end(version_key)
                if hit is not None:
                    # L2 版本键命中：刷新 L1 快签名，跳过处理器计算、JSON 编码与压缩。
                    _store_wire_entry(
                        contract, route_path, args, read_only=read_only, version_key=version_key, entry=hit,
                    )
                    return _response_from_entry(
                        hit,
                        encoding=encoding,
                        if_none_match=if_none_match,
                        cache_control="private, no-cache",
                        emit_etag=True,
                        bucket=bucket,
                    )
        try:
            payload = web_contract.dispatch_api_get(contract, route_path, args)
            if route == "review" and read_only:
                payload = state.review_mirror.resolve(payload)
        except TaskRunConflict as exc:
            return _conflict(exc)
        except TaskCancelled:
            return JSONResponse(message_fields('api.routes.taskCanceled', key='error'), status_code=409)
        except UpdateBusy as exc:
            return JSONResponse({'error': 'update in progress', **message_fields(exc.code, exc.params)}, status_code=409)
        except FolderRuleConflict as exc:
            return JSONResponse({'error': 'folder rule conflict', **message_fields(exc.code, exc.params)}, status_code=409)
        except KeyError:
            return JSONResponse({"error": "not found"}, status_code=404)
        except UserFacingError as exc:
            # 带 code 的拒收（含 `UserValueError`）给原句与 code，不加异常类名前缀；5xx 照旧记进日志。
            status = response_status(exc)
            if status >= 500:
                LOGGER.exception("unhandled GET contract error for /api/%s", route)
            return JSONResponse(error_fields(exc), status_code=status)
        except (TypeError, ValueError) as exc:
            return JSONResponse({"error": f"{type(exc).__name__}: {exc}"}, status_code=400)
        except Exception:
            LOGGER.exception("unhandled GET contract error for /api/%s", route)
            return JSONResponse({"error": "internal server error"}, status_code=500)

    # 序列化留在 try 外：结果编码失败与以前一样是一个 500，不被上面翻成 400。
    if isinstance(payload, Response):
        return payload
    encoded = _serialize_bytes(payload)
    if isinstance(encoded, Response):
        return encoded
    if not cacheable:
        return Response(encoded, media_type="application/json")

    entry = EncodedEntry(_etag_base_for_bytes(encoded), encoded)
    bucket: _WireBucket | None = None
    if version_key is not None:
        bucket = _store_wire_entry(
            contract, route_path, args, read_only=read_only, version_key=version_key, entry=entry,
        )
    return _response_from_entry(
        entry,
        encoding=encoding,
        if_none_match=if_none_match,
        cache_control="private, no-cache",
        emit_etag=True,
        bucket=bucket,
    )


def api_post(
    request: Request,
    route: str,
    body: dict[str, Any] = Body(default_factory=dict),
    _args: dict[str, str] = Depends(require_auth),
):
    from . import product_usage, settings_file

    features = product_usage.post_features(route, body)
    if features:
        return product_usage.observe_response(settings_file.active(), features, lambda: _api_post(request, route, body))
    return _api_post(request, route, body)


@router.post("/api/{route:path}")
async def _route_api_post(
    request: Request,
    route: str,
    body: dict[str, Any] = Body(default_factory=dict),
    _args: dict[str, str] = Depends(require_auth),
):
    route_path = f"/api/{route}"
    runner = run_in_external_net if route_path in web_router.ACCOUNT_ROUTES else run_in_fast_local
    return await runner(api_post, request, route, body, _args)


def _api_post(request: Request, route: str, body: dict[str, Any]):
    sync = request.app.state.sync
    route_path = f"/api/{route}"
    if route_path in LOCAL_ONLY_ROUTES:
        request.app.state.local_only(request)
    if (sync is not None and sync.read_only
            and route_path not in web_contract.READ_ONLY_POST_ROUTES):
        # 非写入端或冲突状态都只读；继续写只会产生无法自动合并的分叉。
        # 但只读的 POST 要放行：它们用 POST 只是因为要带请求体，并不碰账本。
        # `detail` 是诊断信息，`message` 是给用户的可读解释与恢复方式。
        return JSONResponse(
            {
                "error": "ledger read-only",
                "detail": sync.detail,
                "message": sync.read_only_message,
                "message_code": sync.read_only_phrase["code"],
                "message_params": sync.read_only_phrase.get("params", {}),
            },
            status_code=409,
        )
    try:
        result = web_contract.dispatch_api_post(
            request.app.state.web_contract, route_path, body)
    except TaskCancelled:
        return JSONResponse(message_fields('api.routes.taskCanceled', key='error'), status_code=409)
    except TaskRunConflict as exc:
        return _conflict(exc)
    except UpdateBusy as exc:
        return JSONResponse({'error': 'update in progress', **message_fields(exc.code, exc.params)}, status_code=409)
    except KeyError:
        return JSONResponse({"error": "not found"}, status_code=404)
    except RevisionConflict as exc:
        # 客户端手上的取值已经不是账本现在这一个。回 409 并带上现值，页面据此刷新
        # 再让人重判；当成 400 的话，「你填错了」和「有人先改了」读起来一模一样。
        return JSONResponse(
            {
                "error": "field revision conflict",
                "message": str(exc),
                "expected_revision": exc.expected,
                "revisions": {str(key): value for key, value in exc.revisions.items()},
            },
            status_code=409,
        )
    except (UserFacingError, TypeError, ValueError) as exc:
        # 拒收原因只落本机错误日志，诊断包据此解释页面上的 4xx；4xx 不远程上报。
        # 带 code 的拒收（含 `UserValueError`）给原句与 code，不加异常类名前缀。
        from .error_reporting import event
        coded = isinstance(exc, UserFacingError)
        status = response_status(exc) if coded else 400
        event('http-request', exc, method='POST', route=route_path.lstrip('/'), status_code=status)
        return JSONResponse(error_fields(exc) if coded else {"error": f"{type(exc).__name__}: {exc}"},
                            status_code=status)
    except Exception:
        LOGGER.exception("unhandled POST contract error for /api/%s", route)
        return JSONResponse({"error": "internal server error"}, status_code=500)
    return _json(result)
