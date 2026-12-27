import json
from pathlib import Path

from unexport.core import detect, registry
from unexport.extractors.discord import DiscordExtractor

FIXTURE = Path(__file__).parent / "fixtures" / "discord"


def test_detected():
    assert DiscordExtractor.detect(FIXTURE)
    assert DiscordExtractor.detect(FIXTURE / "messages")
    channel = FIXTURE / "messages" / "c100000000000000001"
    assert DiscordExtractor.detect(channel)
    assert DiscordExtractor.detect(channel / "messages.json")
    assert "discord" in registry()
    assert DiscordExtractor.name in [d.extractor.name for d in detect(FIXTURE)]


def test_extracts_items():
    items = list(DiscordExtractor.extract(FIXTURE))
    assert len(items) == 3
    for item in items:
        assert item.source == "discord"
        assert item.kind == "conversation"
        assert item.body.strip()
        assert item.created_at
        assert item.metadata["message_count"] >= 1

    dm, general, random = items
    # Title comes from messages/index.json; the empty third row is skipped.
    assert dm.title == "Direct Message with alice#0001"
    assert dm.item_id == "100000000000000001"
    assert dm.metadata["channel_type"] == 1
    assert dm.metadata["message_count"] == 2
    assert dm.created_at == "2024-03-12T14:22:01.123456+00:00"
    assert "> Hey! Did you get the files?" in dm.body
    assert "> Sending them now\n> second line here" in dm.body
    assert "*(attachment: https://cdn.discordapp.com/attachments/" in dm.body

    # Older packages ship messages.csv; quoted commas and attachment-only
    # rows must survive.
    assert general.title == "general in Example Server"
    assert general.metadata["guild"] == "Example Server"
    assert general.metadata["message_count"] == 2
    assert "> Hello, Example Server!" in general.body
    assert "photo.png)*" in general.body

    # A null name in index.json falls back to channel.json.
    assert random.title == "random in Example Server"
    assert random.created_at == "2024-03-14T08:30:00+00:00"


def test_empty_channel_skipped_but_package_detected(tmp_path):
    channel = tmp_path / "messages" / "c100000000000000009"
    channel.mkdir(parents=True)
    (tmp_path / "messages" / "index.json").write_text(
        json.dumps({"100000000000000009": None}), encoding="utf-8"
    )
    (channel / "channel.json").write_text(
        json.dumps({"id": "100000000000000009", "type": 1}), encoding="utf-8"
    )
    (channel / "messages.json").write_text("[]", encoding="utf-8")
    assert DiscordExtractor.detect(tmp_path)
    assert list(DiscordExtractor.extract(tmp_path)) == []


def test_no_false_positives(tmp_path):
    channel = tmp_path / "messages" / "c123"
    channel.mkdir(parents=True)
    (channel / "messages.json").write_text(
        json.dumps([{"foo": "bar"}]), encoding="utf-8"
    )
    assert not DiscordExtractor.detect(tmp_path)
    assert not DiscordExtractor.detect(FIXTURE.parent / "chatgpt")
    assert not DiscordExtractor.detect(FIXTURE.parent / "telegram")
