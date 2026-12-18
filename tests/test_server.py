import asyncio

import pytest

from whatsapp_mac_mcp.server import create_app

TOOLS = {"find_chats", "list_chats", "whats_new", "search_messages", "replies_to_me", "read_receipts", "shared_items",
         "group_info", "list_calls", "read_chat", "messages_from", "get_media", "add_favorite", "remove_favorite",
         "list_favorites", "favorites_recent"}


@pytest.fixture
def mcp(world, tmp_path, monkeypatch):
    monkeypatch.setenv("WA_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("WA_MCP_PASSWORD", "a-long-enough-password")
    monkeypatch.delenv("WA_MCP_TRANSCRIBE", raising=False)
    return create_app()[0]


def call(mcp, tool, **arguments):
    result = asyncio.run(mcp.call_tool(tool, arguments))
    return result[0] if isinstance(result, tuple) else result


def test_every_tool_is_registered(mcp):
    assert {t.name for t in asyncio.run(mcp.list_tools())} == TOOLS


def test_tools_answer_through_mcp_and_turn_mistakes_into_text(world, mcp):
    ana = world.chat("Ana", "5511911110000@s.whatsapp.net", unread=2)
    world.message(ana, "hello", minutes_ago=5)
    assert f"#{ana}  Ana  (contact, last " in call(mcp, "list_chats", show="unread")[0].text
    assert "Ana: hello" in call(mcp, "whats_new")[0].text
    assert call(mcp, "list_chats", show="nope")[0].text.startswith("Unknown view 'nope'")
    assert call(mcp, "whats_new", since="soon")[0].text.startswith("Invalid time 'soon'")
    assert call(mcp, "get_media", message=999)[0].text == "There is no message #999."
    assert call(mcp, "group_info", chat="Ana")[0].text.endswith("is a one-to-one chat, not a group.")


def test_get_media_returns_an_image_block(world, mcp):
    ana = world.chat("Ana", "5511911110000@s.whatsapp.net")
    data = b"\xff\xd8\xff\xe0" + b"\x00" * 32
    pk = world.message(ana, None, kind=1, path=world.file("Media/a/p.jpg", data))
    block = call(mcp, "get_media", message=pk)[0]
    assert block.type == "image" and block.mimeType == "image/jpeg"


def test_a_transcriber_command_that_cannot_be_parsed_stops_the_server(world, tmp_path, monkeypatch):
    monkeypatch.setenv("WA_MCP_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("WA_MCP_PASSWORD", "a-long-enough-password")
    monkeypatch.setenv("WA_MCP_TRANSCRIBE", 'whisper "unclosed')
    with pytest.raises(SystemExit, match="WA_MCP_TRANSCRIBE"):
        create_app()
