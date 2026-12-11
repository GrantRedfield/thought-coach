"""Progress of a review while it runs, for the hosted service's live page.

    progress.report("engine", done=12, total=41, move={...})

Does nothing unless a hook is set (the hosted worker sets one that publishes the review's status).
Stages, in order (STAGES); each report says which stage is running and what it has found so far.
"""

from __future__ import annotations

from typing import Callable

STAGES = [
    ("game", "Fetching your game from lichess"),
    ("engine", "Stockfish checks every move you played"),
    ("voice", "Transcribing what you said"),
    ("tagging", "Picking out the moves you talked about"),
    ("thinking", "Lining up your arrows and words with each move"),
    ("report", "Comparing your thinking with the engine"),
    ("strike", "Finding who struck first"),
    ("story", "Writing your game story"),
]

HOOK: Callable[[str, dict], None] | None = None


class Told(ValueError):
    """A review that can't go on, with a message written for the player ("lichess has no game with this id"). Any
    other error is the program's, and the player is told only that something went wrong."""


class Declined(Told):
    """A game that isn't reviewed because too little thinking was recorded in it. Not a failure of the review: the
    player is told why, and what to do next game."""


# Moves with an arrow or words behind them before a game is reviewed at all. The same number as style.MIN_GAME: below
# it a game is never compared with the player's usual thinking, so a review could only repeat what an engine says.
MIN_RECORDED = 6
ELSEWHERE = ("For this game, lichess's own computer analysis (Stockfish) will tell you as much as Thought Coach could. "
             "Next game, draw an arrow for each move you consider, yours and theirs, and {voice} say your thinking out loud.")


# Moves of your own before a game is reviewed, or counted among your games: a game agreed drawn or given up in the
# opening has no decisions in it to review, and would sit in every chart as an empty bar.
MIN_PLAYED = 8


def too_short(n: int) -> str:
    """What the player is told when a game ended after too few of their moves (n) to be reviewed."""
    return (f"This game ended after {n} of your moves, and a review needs at least {MIN_PLAYED}: "
            "there is not enough of a game here to review. Your next full game will be reviewed as usual.")


def enough(n: int, arrows: int) -> bool:
    """Whether a game has enough recorded thinking to review: MIN_RECORDED moves with an arrow or words behind them, or
    more than MIN_RECORDED arrows and circles drawn in all (a short game where a lot was drawn on a few moves)."""
    return n >= MIN_RECORDED or arrows > MIN_RECORDED


def too_little(n: int, voice_on: bool, arrows: int | None = None) -> str:
    """What the player is told when a game has too few moves with recorded thinking (n of them) to be reviewed."""
    had = ("None of your moves had" if not n else f"Only {n} of your moves had") + " an arrow or words behind " + ("it" if n == 1 else "them")
    if arrows:
        had += f" ({arrows} arrow{'' if arrows == 1 else 's'} or circle{'' if arrows == 1 else 's'} in all)"
    return (f"{had}, and a thinking review needs at least {MIN_RECORDED} such moves, or more than {MIN_RECORDED} arrows. "
            + ELSEWHERE.format(voice="keep voice on and" if voice_on else "turn voice on and"))


def report(stage: str, **data) -> None:
    if HOOK is not None:
        try:
            HOOK(stage, data)
        except Exception:  # progress must never break a review
            pass
