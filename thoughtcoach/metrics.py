"""The measures used across Thought Coach, defined once: what each one counts, and where two similar-sounding ones
differ on purpose. Pages and analyses take their thresholds from here, and the wording below is what "How is this
measured?" shows. Bump VERSION when a definition changes, so a saved number can be told from a new one.
"""

from __future__ import annotations

import html

VERSION = "2026-11-30"

COSTLY = 0.05  # a costly decision: the move gave away 5%+ of the win chance (engine estimate)
HEAVY = 0.10  # a heavy loss: 10%+; used where only clear mistakes should count (what follows a slip, situations)
MARGIN = 0.05  # a move within 5% of the engine's best counts as good ("strong candidate", "several moves were fine")
THREAT = 0.10  # an opponent's idea is a real threat when ignoring it would cost 10%+
TIME_TROUBLE = 30  # seconds on the clock below which a decision is left out of thinking measures
OPENING_END, MIDDLE_END = 12, 30  # the opening runs to move 12, the middlegame to move 30, everywhere
BALANCED = (0.30, 0.70)  # "still in the balance", for comparing won and lost games
AHEAD, BEHIND = 0.65, 0.35

DEFINITIONS = [
    ("Costly decision", f"A move that gave away {COSTLY:.0%} or more of your win chance, by the engine's estimate. "
                        "Small losses add up, so this is deliberately sensitive."),
    ("Heavy loss", f"A move that gave away {HEAVY:.0%} or more. Used where only clear mistakes should count: the moves "
                   "after a slip, and comparisons between situations. It is a different, stricter line than a costly "
                   "decision, so the two percentages are never comparable."),
    ("Strong candidate", f"A move you drew or said that was within {MARGIN:.0%} of the engine's best."),
    ("Engine's best among your candidates", "The engine's first choice was one of the moves you drew or said. Counted only "
                                            "on positions where you recorded at least one candidate."),
    ("Strong candidate rejected", "You recorded a strong candidate and then played a move that was costly. An idea you had "
                                  "but did not draw or say cannot be counted either way."),
    ("Threat recorded", f"Your opponent had an idea worth {THREAT:.0%} or more, and you drew or said it. Not recording one "
                        "does not prove you missed it."),
    ("Threat stopped", "Whether the move you played dealt with that idea, whatever was recorded. Recording a threat and "
                       "stopping it are measured apart."),
    ("Only one move holds / several are fine", f"How many moves were within {MARGIN:.0%} of the best. Positions with one are "
                                               "harder for everyone."),
    ("Opening, middlegame, late game", f"To move {OPENING_END}, moves {OPENING_END + 1} to {MIDDLE_END}, and after move "
                                       f"{MIDDLE_END}: the same boundaries on every page."),
    ("Recording coverage", "The share of your moves with at least one arrow or spoken sentence."),
    ("Thinking style", "Each decision is placed by what you recorded: four or more arrows (your moves and theirs) or fewer, their idea first or "
                       "yours. Never by how the move turned out. Decisions with under "
                       f"{TIME_TROUBLE} seconds on the clock are left out."),
    ("Expected result", "The score your and your opponent's ratings predicted (the Elo curve), shown next to what you scored."),
    ("How sure", "Rates across decisions are resampled by whole games, because moves in one game are not independent. "
                 "A difference is labelled insufficient, early, promising or well supported, and small samples say so."),
]


def glossary() -> str:
    rows = "".join(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in DEFINITIONS)
    return (f"<dl class='mdef'>{rows}</dl><p class='cap'>Definitions version {VERSION}. Blitz games are left out of thinking "
            "measures: at that speed there is too little drawing and talking to measure.</p>")


CSS = """
.mdef { margin:6px 0 0; display:grid; grid-template-columns:minmax(140px, 240px) minmax(0, 1fr); gap:8px 18px; }
.mdef dt { font-weight:700; color:var(--fg); } .mdef dd { margin:0; color:var(--fg2); font-size:14.5px; }
@media (max-width:640px) { .mdef { grid-template-columns:1fr; gap:2px; } .mdef dd { margin:0 0 10px; } }
"""
