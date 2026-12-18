import time

import pytest

from conftest import pb
from whatsapp_mac_mcp import db, inbox, proto

ANA, BRUNO, TEAM = "5511911110000@s.whatsapp.net", "111222333@lid", "120363000000000001@g.us"
MY_LID = "999888777@lid"


def rows(out):
    return out.split("\n")[1:]


@pytest.mark.parametrize("text, seconds", [("90m", 5400), ("12h", 43200), ("3d", 259200), ("3 D", 259200)])
def test_start_takes_a_span_back_from_now(text, seconds):
    assert db.start(text) == pytest.approx(time.time() - db.EPOCH - seconds, abs=5)


def test_start_takes_a_date_with_or_without_time():
    assert db.start("2026-12-10 20:30") - db.start("2026-12-10") == 20.5 * 3600


def test_start_refuses_anything_else():
    with pytest.raises(db.NotFound, match="Invalid time 'yesterday'"):
        db.start("yesterday")


def test_recent_chats_show_unread_counts_and_no_message_text(world):
    ana = world.chat("Ana", ANA, unread=3)
    world.message(ana, "the secret plan", minutes_ago=5)
    marked = world.chat("Bruno", BRUNO, unread=-1, archived=1)
    world.message(marked, "hello", minutes_ago=60)
    out = inbox.list_chats("recent", 50, 14)
    assert "secret" not in out and "hello" not in out
    assert out.startswith("# 2 chats")
    assert ", 3 unread)" in rows(out)[0] and rows(out)[0].startswith(f"#{ana}  Ana  (contact, last ")
    assert rows(out)[1].endswith(", marked unread, archived)")


def test_a_pinned_chat_is_dated_and_sorted_by_its_last_message(world):
    pinned = world.chat("Pinned", TEAM, pinned=True)
    world.message(pinned, "old", minutes_ago=3 * 1440)
    fresh = world.chat("Ana", ANA)
    world.message(fresh, "new", minutes_ago=1)
    out = rows(inbox.list_chats("recent", 50, 14))
    assert [line.split("  ")[1] for line in out] == ["Ana", "Pinned"]
    assert ", pinned)" in out[1] and "last 30" not in out[1] and "(group, " in out[1]


def test_unread_view_keeps_only_unread_chats_and_skips_statuses(world):
    world.message(world.chat("Ana", ANA, unread=2), "a")
    world.message(world.chat("Bruno", BRUNO), "b")
    world.message(world.chat("Story", "5511911110000@status", unread=4), "c")
    out = inbox.list_chats("unread", 50, 14)
    assert out.startswith("# 1 unread chats") and "Ana" in out and "Bruno" not in out and "Story" not in out


def test_unread_view_says_so_when_there_is_nothing(world):
    world.message(world.chat("Ana", ANA), "a")
    assert inbox.list_chats("unread", 50, 14) == "No unread chats."


def test_unknown_view_is_refused(world):
    with pytest.raises(db.NotFound, match="waiting_for_me"):
        inbox.list_chats("everything", 50, 14)


def test_waiting_views_follow_who_wrote_last(world):
    ana = world.chat("Ana", ANA, unread=1)
    world.message(ana, "ping", me=1, minutes_ago=300)
    world.message(ana, "are you there?", minutes_ago=200)
    bruno = world.chat("Bruno", BRUNO)
    world.message(bruno, "hi", minutes_ago=5000)
    world.message(bruno, "sent the file", me=1, status=8, minutes_ago=3 * 1440)
    team = world.chat("Team", TEAM)
    world.message(team, "group noise", minutes_ago=1)
    mine = inbox.list_chats("waiting_for_me", 50, 14)
    assert "Ana" in mine and "they wrote" in mine and "3h ago, 1 unread)" in mine
    assert "Bruno" not in mine and "Team" not in mine
    theirs = inbox.list_chats("waiting_for_them", 50, 14)
    assert "Bruno" in theirs and "you wrote" in theirs and "3d ago, read)" in theirs and "Ana" not in theirs


def test_waiting_ignores_system_notices_and_old_chats(world):
    ana = world.chat("Ana", ANA)
    world.message(ana, "question?", minutes_ago=100)
    world.message(ana, None, me=1, kind=6, minutes_ago=50)
    old = world.chat("Bruno", BRUNO)
    world.message(old, "long ago", minutes_ago=40 * 1440)
    out = inbox.list_chats("waiting_for_me", 50, 14)
    assert "Ana" in out and "Bruno" not in out
    assert inbox.list_chats("waiting_for_them", 50, 14) == "Nobody is waiting for their reply in the last 14 days."


def test_whats_new_groups_by_chat_and_drops_chats_where_only_i_wrote(world):
    ana = world.chat("Ana", ANA, unread=2)
    world.message(ana, "first", minutes_ago=30)
    world.message(ana, "my answer", me=1, minutes_ago=20)
    world.message(ana, "too old", minutes_ago=3000)
    bruno = world.chat("Bruno", BRUNO)
    world.message(bruno, "only me here", me=1, minutes_ago=10)
    team = world.chat("Team", TEAM)
    carla = world.member(team, "Carla", "444@lid")
    world.message(team, "standup at 10", member=carla, minutes_ago=5)
    out = inbox.whats_new("24h", 100, "all")
    assert out.startswith("# 3 messages in 2 chats since ") and "(now " in out.split("\n")[0]
    assert f"# Ana (#{ana}), contact, 2 unread" in out and f"# Team (#{team}), group" in out
    assert out.index("first") < out.index("my answer") and "Carla: standup at 10" in out
    assert "too old" not in out and "only me here" not in out
    assert "Team" not in inbox.whats_new("24h", 100, "contacts")


def test_whats_new_says_when_messages_were_left_out(world):
    ana = world.chat("Ana", ANA)
    for i in range(5):
        world.message(ana, f"m{i}", minutes_ago=10 - i)
    out = inbox.whats_new("1h", 3, "all")
    assert "m4" in out and "m2" in out and "m1" not in out and "Only the latest 3 messages fit" in out


def test_whats_new_with_nothing(world):
    world.message(world.chat("Ana", ANA), "old", minutes_ago=5000)
    assert inbox.whats_new("1h", 100, "all").startswith("Nothing new since ")
    with pytest.raises(db.NotFound, match="all, contacts or groups"):
        inbox.whats_new("1h", 100, "everyone")


def test_search_crosses_chats_ignoring_case_and_accents(world):
    ana = world.chat("Ana", ANA)
    world.message(ana, "A REUNIÃO mudou", minutes_ago=50)
    team = world.chat("Team", TEAM)
    world.message(team, "reuniao amanhã", me=1, minutes_ago=10)
    world.message(team, "nothing here", minutes_ago=5)
    out = inbox.search("Reunião", 40, None, "all")
    assert out.startswith("# 2 messages") and f"[Ana #{ana}]" in out and f"[Team #{team}]" in out
    assert "nothing here" not in out
    assert "Ana" not in inbox.search("reuniao", 40, "30m", "all")
    assert inbox.search("zebra", 40, None, "all") == "No messages match."
    with pytest.raises(db.NotFound):
        inbox.search(" a ", 40, None, "all")


def group_with_a_message_of_mine(world):
    team = world.chat("Team", TEAM)
    carla = world.member(team, "Carla", "444@lid")
    world.message(team, "who can review my PR today?", me=1, stanza="MINE1", minutes_ago=600)
    world.message(team, "lunch?", member=carla, stanza="THEIRS1", minutes_ago=500)
    return team, carla


def test_replies_to_me_finds_replies_and_mentions(world):
    team, carla = group_with_a_message_of_mine(world)
    world.message(team, "I can", member=carla, minutes_ago=400, metadata=pb((5, "MINE1"), (6, MY_LID)))
    world.message(team, "pizza", member=carla, minutes_ago=300, metadata=pb((5, "THEIRS1"), (6, "444@lid")))
    world.message(team, "@999888777 look", member=carla, minutes_ago=200, metadata=pb((8, "555@lid"), (8, MY_LID)))
    world.message(team, "@555 look", member=carla, minutes_ago=100, metadata=pb((8, "555@lid")))
    out = inbox.replies_to_me("7d", 40)
    assert out.startswith("# 2 replies and mentions")
    assert "Carla: I can" in out and "in reply to your message: who can review my PR today?" in out
    assert "look (mentions you)" in out and "pizza" not in out and "@555 look" not in out


def test_a_reply_in_another_chat_with_the_same_id_is_not_to_me(world):
    team, carla = group_with_a_message_of_mine(world)
    other = world.chat("Other", "120363000000000002@g.us")
    world.message(other, "unrelated", minutes_ago=50, metadata=pb((5, "MINE1"), (6, MY_LID)))
    assert inbox.replies_to_me("7d", 40).startswith("No replies to you")


def test_mentions_are_found_even_when_the_period_has_no_reply_to_learn_my_id_from(world):
    team, carla = group_with_a_message_of_mine(world)
    world.message(team, "old reply", member=carla, minutes_ago=30 * 1440, metadata=pb((5, "MINE1"), (6, MY_LID)))
    world.message(team, "@999888777 ping", member=carla, minutes_ago=10, metadata=pb((8, MY_LID)))
    out = inbox.replies_to_me("1d", 40)
    assert out.startswith("# 1 replies") and "ping (mentions you)" in out and "old reply" not in out


def test_read_receipts_in_a_group_count_who_read(world):
    team = world.chat("Team", TEAM)
    reader, other = pb((1, b"\x01" * 8), (4, 0), (5, 12)), pb((1, b"\x02" * 8), (4, 3))
    world.message(team, "all read", me=1, status=8, minutes_ago=30, receipt=pb((2, reader), (2, reader), (3, 1700000000)))
    world.message(team, "one read", me=1, status=6, minutes_ago=20, receipt=pb((2, reader), (2, other)))
    world.message(team, "no receipt", me=1, status=1, minutes_ago=10)
    world.message(team, "not mine", minutes_ago=5)
    out = inbox.read_receipts("Team", 10).split("\n")
    assert out[0] == f"# Team (#{team}), your last 3 messages"
    assert out[1].endswith("all read  → read by all 2") and out[2].endswith("one read  → read by 1 of 2")
    assert out[3].endswith("no receipt  → sent") and len(out) == 4


def test_read_receipts_with_a_contact_use_the_message_state(world):
    ana = world.chat("Ana", ANA)
    world.message(ana, "seen", me=1, status=8, minutes_ago=20)
    world.message(ana, "arrived", me=1, status=6, minutes_ago=10)
    world.message(ana, "pending", me=1, status=0, minutes_ago=1)
    out = inbox.read_receipts("Ana", 10).split("\n")
    assert out[1].endswith("→ read") and out[2].endswith("→ delivered") and out[3].endswith("→ state unknown")
    assert "read receipts off" in out[4]


def test_blobs_that_are_not_protobuf_are_ignored():
    assert proto.fields(b"\xff\xff\xff") == [] and proto.fields(None) == [] and proto.fields(b"\x0a\x09abc") == []
    assert proto.quoted(b"garbage") is None and proto.mentions(None) == [] and proto.receipts(b"\x12") == (0, 0)


def test_search_takes_percent_and_underscore_literally(world):
    ana = world.chat("Ana", ANA)
    world.message(ana, "user id 1000", minutes_ago=3)
    world.message(ana, "set user_id to 100%", minutes_ago=2)
    assert inbox.search("user_id", 40, None, "all").startswith("# 1 messages")
    assert inbox.search("100%", 40, None, "all").startswith("# 1 messages")
    assert inbox.search("__", 40, None, "all") == "No messages match."
    assert db.read_chat("Ana", 10, text="user_id").startswith(f"# Ana (#{ana}), 1 messages")


def test_channels_bots_and_broadcast_lists_are_not_chats(world):
    world.message(world.chat("Ana", ANA, unread=1), "hi")
    for name, jid in (("News", "120363111@newsletter"), ("Meta AI", "13135550002@bot"), ("List", "1700000000@broadcast")):
        world.message(world.chat(name, jid, unread=9), "noise")
    for view in ("recent", "unread"):
        out = inbox.list_chats(view, 50, 14)
        assert out.startswith("# 1 ") and "Ana" in out and "News" not in out and "Meta AI" not in out and "List" not in out


def test_whats_new_is_not_crowded_out_by_my_own_messages(world):
    ana = world.chat("Ana", ANA)
    world.message(ana, "the one that matters", minutes_ago=50)
    bruno = world.chat("Bruno", BRUNO)
    for i in range(6):
        world.message(bruno, f"me again {i}", me=1, minutes_ago=10 - i)
    out = inbox.whats_new("1h", 3, "all")
    assert "the one that matters" in out and "me again" not in out


def test_mentions_match_any_of_the_ids_i_go_by(world):
    team, carla = group_with_a_message_of_mine(world)
    other = world.chat("Other", "120363000000000002@g.us")
    world.message(other, "mine too", me=1, stanza="MINE2", minutes_ago=90 * 1440)
    world.message(other, "old", minutes_ago=80 * 1440, metadata=pb((5, "MINE2"), (6, "5511900000000@s.whatsapp.net")))
    world.message(team, "recent reply", member=carla, minutes_ago=30, metadata=pb((5, "MINE1"), (6, MY_LID)))
    world.message(other, "@5511900000000 hey", minutes_ago=20, metadata=pb((8, "5511900000000@s.whatsapp.net")))
    out = inbox.replies_to_me("1d", 40)
    assert out.startswith("# 2 replies") and "hey (mentions you)" in out and "recent reply" in out
