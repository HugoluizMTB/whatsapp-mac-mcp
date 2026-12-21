import pytest

from whatsapp_mac_mcp import calls, db, groups, shared

ANA, BRUNO, TEAM = "5511911110000@s.whatsapp.net", "111222333@lid", "120363000000000001@g.us"
CARD = "BEGIN:VCARD\nVERSION:3.0\nFN:Dr. Paulo\nitem1.TEL;waid=5511955550000:+55 11 95555-0000\nTEL;type=WORK:+55 11 3333-0000\nEND:VCARD"


def test_links_come_with_their_title_and_sender(world):
    team = world.chat("Team", TEAM)
    carla = world.member(team, "Carla", "444@lid")
    link = world.message(team, "read this https://example.com/post", member=carla, kind=7, minutes_ago=10)
    world.insert(world.db, "ZWAMESSAGEDATAITEM", ZMESSAGE=link, ZCONTENT1="https://example.com/post", ZTITLE="A post")
    world.message(team, "no link", member=carla, minutes_ago=5)
    out = shared.shared_items("links", None, None, 40).split("\n")
    assert out[0] == "# 1 links, newest last"
    assert out[1].startswith(f"[Team #{team}] ") and out[1].endswith(f"Carla: https://example.com/post  (A post) [link #{link}]")
    assert out[2] == "Open one with get_media and the number after #."
    assert db.read_chat("Team", 10).split("\n")[1].endswith(f"post [link #{link}]")


def test_documents_in_one_chat_list_name_size_and_how_to_open(world):
    ana = world.chat("Ana", ANA)
    doc = world.message(ana, "contract.pdf", kind=8, minutes_ago=10, mime="application/pdf", size=1572864,
                        title="please sign")
    world.message(world.chat("Bruno", BRUNO), "other.pdf", kind=8, mime="application/pdf", size=10)
    out = shared.shared_items("documents", "Ana", "1d", 40).split("\n")
    assert out[0] == f"# 1 documents in Ana (#{ana}), newest last"
    assert out[1].endswith(f"Ana: contract.pdf [document #{doc}: not downloaded]  please sign, 1.5 MB")
    assert out[2] == "Open one with get_media and the number after #."


def test_locations_and_contacts_carry_what_they_are(world):
    ana = world.chat("Ana", ANA)
    world.message(ana, None, kind=5, lat=-8.05, lon=-34.9, name="Marco Zero")
    world.message(ana, None, kind=4, mime=CARD, name="Paulo")
    places = shared.shared_items("locations", None, None, 40)
    assert "-8.050000,-34.900000 (Marco Zero) https://maps.google.com/?q=-8.050000,-34.900000" in places
    cards = shared.shared_items("contacts", None, None, 40)
    assert "Dr. Paulo: +55 11 95555-0000, +55 11 3333-0000" in cards and "get_media" not in cards


def test_unknown_kind_and_empty_results(world):
    world.message(world.chat("Ana", ANA), "hi")
    with pytest.raises(db.NotFound, match="links, photos"):
        shared.shared_items("memes", None, None, 40)
    assert shared.shared_items("videos", "Ana", None, 40).startswith("No videos found in Ana")


def test_group_info_lists_admins_first_and_who_left(world):
    team = world.chat("Team", TEAM, unread=4, created=world.at(100000), creator="444@lid")
    world.member(team, "Zeca", "111@lid")
    world.member(team, "Carla", "444@lid", admin=1)
    world.member(team, None, "5511977770000@s.whatsapp.net")
    world.member(team, "Gone", "666@lid", active=0)
    world.db.execute("insert into ZWAPROFILEPUSHNAME values ('666@lid', 'Gone Person')")
    world.insert(world.db, "ZWAGROUPMEMBERSCHANGE", ZCHANGEDATE=world.at(60), ZGROUPJID=TEAM, ZMEMBERJIDS="666@lid")
    world.message(team, "hello", minutes_ago=3)
    out = groups.group_info("Team").split("\n")
    assert out[0] == f"# Team (#{team})" and out[1].endswith(" by Carla")
    assert out[2].startswith("1 messages on this Mac, last ") and out[2].endswith(", 4 unread")
    assert out[3] == "3 other members, 1 of them admins:"
    assert out[4:7] == ["  Carla (admin)", "  +5511977770000", "  Zeca"]
    assert out[7] == "Left or were removed:" and out[8].endswith("  Gone Person")


def test_group_info_refuses_a_contact(world):
    world.message(world.chat("Ana", ANA), "hi")
    with pytest.raises(db.NotFound, match="one-to-one chat"):
        groups.group_info("Ana")


def test_calls_say_direction_outcome_and_who(world):
    world.message(world.chat("Bruno", BRUNO), "hi")
    world.message(world.chat("Team", TEAM), "hi")
    world.contacts.execute("insert into ZWAADDRESSBOOKCONTACT values ('Ana Souza', ?, '777@lid')", (ANA,))
    world.call("777@lid", minutes_ago=50, missed=1, video=1)
    world.call(BRUNO, minutes_ago=40, duration=125)
    world.call(BRUNO, minutes_ago=30, incoming=0)
    world.call("777@lid", minutes_ago=20, incoming=0, duration=59, group=TEAM)
    world.call("888@lid", minutes_ago=10)
    out = calls.list_calls(30, False, None).split("\n")
    assert out[0] == "# 5 calls, newest last"
    assert out[1].endswith("missed video call from Ana Souza") and out[2].endswith("call from Bruno, 2:05")
    assert out[3].endswith("call to Bruno, not answered") and out[4].endswith("call to Ana Souza, 0:59 (group Team)")
    assert out[5].endswith("call from 888, not answered here")
    missed = calls.list_calls(30, True, "2h")
    assert missed.startswith("# 1 missed calls") and "Ana Souza" in missed and "Bruno" not in missed
    assert calls.list_calls(30, True, "5m") == "No missed calls."


def test_a_call_with_no_participant_row_names_who_started_it(world):
    world.message(world.chat("Bruno", BRUNO), "hi")
    world.call(None, minutes_ago=5, missed=1, creator=BRUNO)
    world.call(None, minutes_ago=1, incoming=0, creator="999888777@lid")
    out = calls.list_calls(30, False, None).split("\n")
    assert out[1].endswith("missed call from Bruno") and out[2].endswith("call to unknown, not answered")


def test_calls_without_a_call_database(world, monkeypatch):
    monkeypatch.setattr(db, "CALLS", "/nonexistent/CallHistory.sqlite")
    with pytest.raises(db.NotFound, match="no call history"):
        calls.list_calls(30, False, None)


def test_message_lines_show_durations_and_only_files_have_a_download_state(world):
    ana = world.chat("Ana", ANA)
    voice = world.message(ana, None, kind=3, minutes_ago=3, duration=83)
    place = world.message(ana, None, kind=5, minutes_ago=2, lat=1.0, lon=2.0)
    world.message(ana, None, kind=14, minutes_ago=1)
    out = db.read_chat("Ana", 10).split("\n")
    assert out[1].endswith(f"Ana:  [audio #{voice}: 1:23, not downloaded]")
    assert out[2].endswith(f"Ana:  [location #{place}]") and out[3].endswith("Ana:  [deleted]")


def test_find_chats_shows_unread_and_the_real_date_of_a_pinned_chat(world):
    ana = world.chat("Ana", ANA, unread=2, pinned=True)
    world.message(ana, "hi", minutes_ago=5)
    out = db.find_chats("ana")
    assert out.startswith(f"#{ana}  Ana +5511911110000  (contact, 1 messages, last 20") and out.endswith(", 2 unread)")
