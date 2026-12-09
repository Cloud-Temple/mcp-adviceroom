from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.auth.context import current_token_info
from app.mcp.tools import register_tools
from app.routers import debates
from app.services.debate.models import Debate


class ToolRegistry(dict):
    def tool(self):
        def register(fn):
            self[fn.__name__] = fn
            return fn
        return register


@pytest.mark.asyncio
async def test_mcp_debate_reads_enforce_ownership_in_memory_and_storage(monkeypatch):
    tools = ToolRegistry()
    register_tools(tools)
    mine = Debate(question="Débat du demandeur", owner="alice")
    other = Debate(question="Débat privé", owner="bob")
    legacy = str(uuid4())
    mine_archived = str(uuid4())
    monkeypatch.setattr(debates, "_active_debates", {d.id: d for d in (mine, other)})
    store = Mock(available=True)
    records = {legacy: {"owner": ""}, mine_archived: {"owner": "alice"}}
    store.load_debate.side_effect = records.get
    store.list_debates.return_value = [{"id": id, "size": 20} for id in records]

    with patch("app.services.storage.s3_store.get_debate_store", return_value=store):
        token = current_token_info.set({"client_name": "alice", "permissions": ["read"]})
        try:
            assert (await tools["debate_status"](mine.id))["status"] == "created"
            assert (await tools["debate_status"](mine_archived))["status"] == "ok"
            missing = await tools["debate_status"](str(uuid4()))
            assert (await tools["debate_status"](other.id)) == missing
            assert (await tools["debate_status"](legacy)) == missing
            listing = await tools["debate_list"]()
            assert listing["total"] == 2
            assert {d["debate_id"] for d in listing["debates"]} == {mine.id, mine_archived}
        finally:
            current_token_info.reset(token)

        token = current_token_info.set({"client_name": "admin", "permissions": ["admin"]})
        try:
            assert (await tools["debate_status"](legacy))["status"] == "ok"
            assert (await tools["debate_list"]())["total"] == 4
        finally:
            current_token_info.reset(token)


@pytest.mark.asyncio
async def test_mcp_provider_list_serves_registry_to_readers():
    tools = ToolRegistry()
    register_tools(tools)

    token = current_token_info.set({"client_name": "writer", "permissions": ["write"]})
    try:
        assert (await tools["provider_list"]())["status"] == "error"
    finally:
        current_token_info.reset(token)

    token = current_token_info.set({"client_name": "reader", "permissions": ["read"]})
    from app.services.llm.router import LLMRouter

    router = LLMRouter()
    router.load()
    try:
        with patch("app.services.llm.router.get_llm_router", return_value=router):
            catalog = await tools["provider_list"]()
        assert catalog["status"] == "ok"
        assert set(catalog["categories"]) == {"snc", "openai", "anthropic", "google"}
        assert all(category["models"] for category in catalog["categories"].values())
    finally:
        current_token_info.reset(token)


def test_delete_requires_persisted_ownership_before_storage_mutation(monkeypatch):
    debate_id = str(uuid4())
    store = Mock(available=True)
    store.load_debate.return_value = None
    monkeypatch.setattr(debates, "get_debate_store", lambda: store)
    actor = {"client_name": "alice", "permissions": ["write"]}

    with pytest.raises(HTTPException) as absent:
        debates.delete_owned_debate(debate_id, actor)
    assert absent.value.status_code == 404
    store.delete_debate.assert_not_called()

    store.load_debate.return_value = {"owner": "bob"}
    with pytest.raises(HTTPException) as inaccessible:
        debates.delete_owned_debate(debate_id, actor)
    assert inaccessible.value.status_code == 404
    store.delete_debate.assert_not_called()

    store.load_debate.return_value = {"owner": "alice"}
    store.delete_debate.return_value = False
    with pytest.raises(HTTPException) as unavailable:
        debates.delete_owned_debate(debate_id, actor)
    assert unavailable.value.status_code == 503


@pytest.mark.asyncio
async def test_deleted_debate_is_not_recreated_by_background_task(monkeypatch):
    import asyncio

    debate = Debate(question="Débat supprimé", owner="alice")
    queue = asyncio.Queue()
    active = {debate.id: debate}
    monkeypatch.setattr(debates, "_active_debates", active)
    monkeypatch.setattr(debates, "_debate_events", {debate.id: queue})
    monkeypatch.setattr(debates, "_debate_events_history", {debate.id: []})

    async def run(_):
        active.pop(debate.id)
        yield {"type": "debate_end"}

    store = Mock(available=True)
    monkeypatch.setattr(debates, "get_debate_store", lambda: store)
    monkeypatch.setattr(debates, "get_orchestrator", lambda: Mock(run=run))

    await debates._run_debate_task(debate.id)

    store.save_debate.assert_not_called()
    store.save_events.assert_not_called()
    assert queue.get_nowait() is None


def test_s3_authorization_read_failure_preserves_active_debate(monkeypatch):
    debate = Debate(question="Débat encore accessible", owner="alice")
    active = {debate.id: debate}
    monkeypatch.setattr(debates, "_active_debates", active)
    store = Mock(available=True)
    store.load_debate.side_effect = TimeoutError
    monkeypatch.setattr(debates, "get_debate_store", lambda: store)

    with pytest.raises(HTTPException) as unavailable:
        debates.delete_owned_debate(debate.id, {"client_name": "alice", "permissions": ["write"]})

    assert unavailable.value.status_code == 503
    store.load_debate.assert_called_once_with(debate.id, strict=True)
    store.delete_debate.assert_not_called()
    assert active == {debate.id: debate}
