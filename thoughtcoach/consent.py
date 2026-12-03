"""The one gate for research that pools players' recorded thinking (arrows, timing, transcripts of what was said).

The privacy page promises three things, and every script that pools players' data goes through here so they hold:

1. Whose data: only players whose sharing switch is on ("Let my games be used for puzzles and pooled research",
   `users/<id>.json` "puzzles", on unless switched off). `allowed` / `load_allowed`.
2. How small a group: no figure is published for fewer than MIN_PLAYERS players. `enough`.
3. Whose words: a word or phrase is published only if at least MIN_PLAYERS different players used it, so nothing
   published can be one person's sentence. `shared_phrases`.

4. Who reads one player's reviews (privacy page, "Who can see your reviews", from 3 December 2026): the owner and AI
   assistants working for him may open a player's recordings, reviews and transcripts only if that same switch is on.
   `readable`. Check it before opening any player's files by hand or in an assistant session.

Never read or used in research, whatever the switch says: voice audio (deleted once transcribed), the player's own notes about a
game (reflections, marked moves, reset routine), training and puzzle attempts.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping

MIN_PLAYERS = 10   # the smallest group a published figure, or a published phrase, may come from


def allowed(user: Mapping | None) -> bool:
    """Whether this player's games may be pooled into research: on unless they switched it off."""
    return user is not None and user.get("puzzles", True) is not False


def readable(user: Mapping | None) -> bool:
    """Whether the owner, or an AI assistant working for him, may open this player's recordings, reviews and
    transcripts: the same switch as research. Never their notes, reset routine, training or puzzle attempts."""
    return allowed(user)


def load_allowed(s3, bucket: str) -> set[str]:
    """The ids of every player whose switch is on, read from the data bucket (users/<id>.json). A player whose file
    can't be read is left out: unknown is treated as off."""
    out = set()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="users/"):
        for o in page.get("Contents") or []:
            key = o["Key"]
            if not key.endswith(".json") or key.count("/") != 1:
                continue
            try:
                user = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
            except Exception:  # noqa: BLE001 - unreadable means left out
                continue
            if isinstance(user, dict) and allowed(user):
                out.add(key[len("users/"):-len(".json")])
    return out


def enough(players: Iterable[str]) -> bool:
    """Whether a figure pooled from these players may be published."""
    return len(set(players)) >= MIN_PLAYERS


def shared_phrases(by_player: Mapping[str, Iterable[str]], min_players: int = MIN_PLAYERS) -> dict[str, int]:
    """{phrase: how many different players used it}, keeping only phrases at least `min_players` players used.
    `by_player`: each player's phrases (already normalised by the caller). The count is of players, never of
    utterances: one talkative player can't carry a phrase over the line."""
    seen: dict[str, set[str]] = {}
    for pid, phrases in by_player.items():
        for ph in set(phrases):
            seen.setdefault(ph, set()).add(pid)
    return {ph: len(ps) for ph, ps in seen.items() if len(ps) >= max(min_players, MIN_PLAYERS)}
