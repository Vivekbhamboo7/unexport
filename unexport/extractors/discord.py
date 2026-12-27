from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from ..core import register
from ..models import Item
from .base import find_all, read_json, read_text

# Discord's "Request all of my Data" package holds one folder per channel:
#   messages/index.json                  channel id -> human name (or null)
#   messages/c<channel_id>/channel.json  channel metadata (type, name, guild)
#   messages/c<channel_id>/messages.json your messages in that channel
# Older packages use messages/<channel_id>/ and messages.csv instead of JSON.
# Only your own messages are included, so rows carry no author field.
_PATTERNS = [
    "messages/*/messages.json",
    "messages/*/messages.csv",
    "*/messages/*/messages.json",
    "*/messages/*/messages.csv",
    "*/messages.json",  # pointed at the messages/ folder itself
    "*/messages.csv",
    "messages.json",  # pointed at a single channel folder
    "messages.csv",
]

_ROW_KEYS = {"ID", "Timestamp", "Contents"}


def _sources(path: Path) -> list[Path]:
    if path.is_file():
        return [path] if path.name in ("messages.json", "messages.csv") else []
    return find_all(path, _PATTERNS)


def _read_rows(source: Path) -> list[dict]:
    """Message rows from a messages.json / messages.csv, [] if not Discord-shaped."""
    try:
        if source.suffix.lower() == ".csv":
            reader = csv.DictReader(io.StringIO(read_text(source)))
            if not reader.fieldnames or not _ROW_KEYS.issubset(reader.fieldnames):
                return []
            return [row for row in reader if isinstance(row, dict)]
        data = read_json(source)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict) and _ROW_KEYS.issubset(row)]


def _channel_names(source: Path) -> dict[str, str]:
    """Channel id -> name from the messages/index.json next to the channel folders."""
    index = source.parent.parent / "index.json"
    try:
        data = read_json(index)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v.strip() for k, v in data.items() if isinstance(v, str) and v.strip()}


def _channel_meta(source: Path) -> dict:
    try:
        data = read_json(source.parent / "channel.json")
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _iso_timestamp(value: object) -> str | None:
    """'2024-03-12 14:22:01.123456+00:00' -> ISO-8601 (naive stamps read as UTC)."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.isoformat()


@register
class DiscordExtractor:
    name = "discord"
    description = "Discord messages from a 'Request all of my Data' package"
    homepage = "https://support.discord.com/hc/en-us/articles/360004027692"
    how_to_export = (
        "Discord → **User Settings → Privacy & Safety → Request all of my Data**. "
        "Wait for the email, unzip the package, and point unexport at the folder. "
        "Reads `messages/c<channel_id>/messages.json` (or `messages.csv` in older "
        "packages), one note per channel. Discord only includes your own messages."
    )

    @classmethod
    def detect(cls, path: Path) -> bool:
        # A channel folder whose messages carry Discord's ID/Timestamp/Contents
        # keys is specific enough; an all-empty package still has index.json
        # naming its channels next to channel.json files.
        if any(_read_rows(source) for source in _sources(path)):
            return True
        if path.is_dir():
            for index in find_all(path, ["messages/index.json", "*/messages/index.json"]):
                try:
                    named = read_json(index)
                except Exception:
                    continue
                if isinstance(named, dict) and find_all(
                    index.parent, ["*/channel.json"]
                ):
                    return True
        return False

    @classmethod
    def extract(cls, path: Path) -> Iterator[Item]:
        # One file per channel folder; JSON wins if a package somehow has both.
        channels: dict[Path, Path] = {}
        for source in _sources(path):
            current = channels.get(source.parent)
            if current is None or source.suffix.lower() == ".json":
                channels[source.parent] = source

        for folder in sorted(channels):
            source = channels[folder]
            rows = _read_rows(source)
            meta = _channel_meta(source)
            channel_id = str(meta.get("id") or folder.name.lstrip("c"))
            guild = (meta.get("guild") or {}).get("name")

            blocks: list[str] = []
            dates: list[str] = []
            ordered = sorted(
                rows,
                key=lambda r: (_iso_timestamp(r.get("Timestamp")) or "", str(r.get("ID"))),
            )
            for row in ordered:
                text = str(row.get("Contents") or "").strip()
                attachments = str(row.get("Attachments") or "").split()
                if not text and not attachments:
                    continue
                stamp = _iso_timestamp(row.get("Timestamp"))
                if stamp:
                    dates.append(stamp)
                line = text
                for url in attachments:
                    line = (line + "\n" if line else "") + f"*(attachment: {url})*"
                quoted = "\n".join(
                    f"> {part}" if part.strip() else ">" for part in line.splitlines()
                )
                header = f"**{stamp}**" if stamp else "**Message**"
                blocks.append(f"{header}\n{quoted}")
            if not blocks:
                continue

            title = _channel_names(source).get(channel_id)
            if not title and meta.get("name"):
                title = f"{meta['name']} in {guild}" if guild else str(meta["name"])
            if not title:
                title = (
                    "Direct Message"
                    if meta.get("type") == 1
                    else f"Discord channel {channel_id}"
                )
            yield Item(
                source=cls.name,
                kind="conversation",
                title=title,
                body="\n\n".join(blocks),
                created_at=min(dates) if dates else None,
                metadata={
                    "channel_id": channel_id,
                    "channel_type": meta.get("type"),
                    "guild": guild,
                    "message_count": len(blocks),
                },
                item_id=channel_id,
            )
