"""The tone of what you said while you played, set against how you played.

Each of your moves gets a mood from what you said while its position (or their move before it)
was on the board: upbeat, worried, neutral (you talked, but nothing with a tone) or quiet (nothing
said). The tone comes from plain word lists (no LLM, so it is easy to check and to argue with);
"not bad" and "no problem" count as upbeat, "not good" as worried.

Then, for your moves outside time trouble:

  by mood        how often a move went wrong, and where your average move took your win chance
  aggression     when the engine's best move was forcing (a capture or a check): how often you
                 played a forcing move yourself, worried against not worried
  calibration    upbeat while the engine had you below ROSY_BELOW, worried while it had you above
                 GLOOMY_ABOVE

Each comparison is a chance that the difference is real (bayes.py: Beta posteriors on the
two rates): stated as a finding from LIKELY on, otherwise kept as a note with its chance. Nothing here decides what a good move is: that is the engine.
"""

from __future__ import annotations

import re
import statistics

from .bayes import LIKELY, prob_greater_prior, sceptic, verdict
from .fmt import accuracy

UPBEAT = ["good", "great", "nice", "i like", "love", "winning", "better for me", "i'm better",
          "comfortable", "solid", "fine", "should be good", "should be fine", "easy", "crushing", "happy", "perfect", "beautiful", "got him", "got it", "free pawn", "up a pawn", "in trouble",
          "good position", "decent position", "no problem", "not bad", "not worried", "safe", "excellent", "jackpot",
          "he's lost", "she's lost", "they're lost", "much better", "promising", "confident"]
WORRIED = ["worried", "worry", "scary", "scared", "dangerous", "danger", "careful", "nervous", "trouble", "problem",
           "problems", "hate", "ugly", "awkward", "uncomfortable", "worse", "losing", "lost", "bad", "terrible",
           "don't like", "annoying", "pressure", "sketchy", "risky", "afraid", "oh no", "uh oh", "ugh", "damn",
           "i'm dead", "busted", "blunder", "oops", "panic", "concerned", "yikes",
           "not good", "i'm in trouble", "under attack", "attack on me", "tough", "difficult",
           "not what i expected", "what was that", "what the fuck", "what the hell", "so confused", "unfortunate",
           "too late", "collapse", "collapsed"]
NEGATIONS = {"not", "don't", "dont", "isn't", "wasn't", "doesn't", "no", "never", "nothing", "isnt"}
# Chess words that describe the position, not a mood, are left out on purpose: "weak" (a weak
# pawn), "strong", "like this" (a move), "hanging".
# Said about the other side, these are good news for you.
THEM = re.compile(r"\b(he|she|they|his|her|their|opponent|white|black)\b")
BAD_FOR_SUBJECT = {"trouble", "in trouble", "lost", "losing", "busted", "worse", "too late", "i'm dead"}
GOOD_FOR_SUBJECT = {"winning", "better", "much better", "crushing"}
ME_WORDS = {"i", "i'm", "im", "me", "my", "mine", "we", "we're", "us"}
THEM_WORDS = {"he", "he's", "hes", "she", "she's", "shes", "they", "they're", "theyre", "him", "his", "her", "their",
              "them", "opponent", "opponent's"}


def about_them(before: str, me: str | None = None) -> bool | None:
    """Whose game the words just before a phrase are about, from the nearest subject: True for the opponent ("he is
    losing", "my opponent's lost", "black is busted" when you're white), False for you ("I'm losing", "white is
    lost" when you're white), None when nothing says."""
    for w in reversed(re.findall(r"[a-z']+", before.lower().replace("’", "'"))[-5:]):
        if w in THEM_WORDS:
            return True
        if w in ME_WORDS:
            return False
        if w in ("white", "white's", "black", "black's") and me in ("white", "black"):
            return not w.startswith(me)
    return None


# ---------------------------------------------------------------- who a remark is about
# Players talk about their opponent constantly ("he is ...", "what is this guy doing"), and about the position and the
# pieces ("my king is terrible"). A card about the PLAYER (hard on yourself, giving up) may only fire when the words
# are about the player. who() reads the subject a phrase belongs to; None means the sentence doesn't say, and the
# caller then looks at the sentence before, and stays silent if that doesn't say either.
ME_SUBJECT = {"i", "i'm", "im", "i've", "ive", "i'd", "i'll", "me", "myself", "we", "we're", "we've", "us"}
THEM_SUBJECT = THEM_WORDS | {"himself", "herself", "themselves", "theirs", "hers", "guy", "guys", "dude", "bro", "buddy", "pal", "man's",
                             "opponents", "player", "kid", "bot", "computer", "stockfish", "engine", "lichess"}
MY_OWN = {"move", "moves", "play", "playing", "fault", "mistake", "mistakes", "blunder", "blunders", "idea", "ideas", "calculation",
          "calculating", "brain", "head", "game", "decision", "decisions", "choice", "thinking", "bad"}
THING = {"position", "king", "queen", "rook", "rooks", "bishop", "bishops", "knight", "knights", "pawn", "pawns", "piece", "pieces",
         "structure", "endgame", "opening", "middlegame", "square", "squares", "file", "diagonal", "center", "centre", "kingside",
         "queenside", "line", "variation", "clock", "time", "mouse", "internet", "lag", "board", "sacrifice", "sac", "trade", "exchange",
         "attack", "defence", "defense", "threat", "plan", "weakness", "it", "it's", "its", "this", "that", "that's", "these", "those",
         "there", "there's", "here"}
CLAUSE_END = re.compile(r"[.;:!?]|,| but | because | although | though | while | whereas | and then ")
BY_ME = re.compile(r"^[^.,;!?]{0,22}?\b(?:(?:of|by|from) me|on my part|am i|was i|i am|i was|of mine)\b")
BY_THEM = re.compile(r"^[^.,;!?]{0,22}?\b(?:(?:of|by|from|for) (?:him|her|them|his|their)|(?:of|by|from|for) (?:white|black)|is he|was he|is she|are they|(?:he|she|they)(?:'s| is| was| are| were))\b")


def who(text: str, me: str | None = None, at: int | None = None, end: int | None = None) -> str | None:
    """Who or what the words at text[at:end] are about: "me", "them", "thing" (the position, a piece, a move nobody is
    named for), or None when the sentence doesn't say. With no span, the subject of the sentence's last clause.

    What follows the phrase wins ("stupid of me", "a terrible move by him"); then the nearest subject before it in the
    same clause ("he is ...", "my king is ...", "I am ..."). "White"/"black" are read with `me`, the player's colour."""
    low = text.lower().replace("’", "'")
    at = len(low) if at is None else at
    end = at if end is None else end
    after = low[end:end + 26]
    if BY_ME.search(after):
        return "me"
    m = BY_THEM.search(after)
    if m:
        colour = re.search(r"(white|black)", m.group(0))
        return "me" if colour and me and colour.group(1) == me else "them"
    nxt = re.findall(r"[a-z']+", after)[:2]          # "horrible position", "terrible bishop": the thing it describes
    following_thing = bool(nxt) and (nxt[0] in THING - {"it", "it's", "its", "this", "that", "that's", "these", "those", "there", "there's", "here"}
                                     or (len(nxt) > 1 and nxt[0] in ("for", "looking") and False))
    cut = 0
    for b in CLAUSE_END.finditer(low[:at]):
        cut = b.end()
    words = re.findall(r"[a-z']+", low[cut:at])
    seen_thing = following_thing
    for i in range(len(words) - 1, max(-1, len(words) - 10), -1):
        w = words[i]
        nextw = words[i + 1] if i + 1 < len(words) else (nxt[0] if nxt else "")
        if w in ("white", "white's", "black", "black's"):
            return ("me" if w.startswith(me) else "them") if me in ("white", "black") else "them"
        if w in THEM_SUBJECT or (w in ("this", "that", "the", "my") and nextw in ("guy", "dude", "opponent", "player", "kid", "bot", "computer", "engine")):
            return "them"
        if w == "my" or w == "mine":
            if nextw in THING:
                return "thing"            # "my king is terrible", "my position is awful": the position, not the player
            if nextw in MY_OWN or w == "mine":
                return "me"               # "my move was terrible", "my fault"
            continue
        if w in ME_SUBJECT:
            # "I have a horrible position", "I think the bishop is awful": the harsh word describes a thing
            return "thing" if seen_thing else "me"
        if w in THING:
            seen_thing = True
    return "thing" if seen_thing else None


def subject_of(text: str, me: str | None = None) -> str | None:
    """Who a whole sentence is mainly about ("he just took on e5" -> "them"), for the sentence that follows it."""
    low = text.lower().replace("’", "'")
    words = re.findall(r"[a-z']+", low)
    for i, w in enumerate(words[:8]):
        nextw = words[i + 1] if i + 1 < len(words) else ""
        if w in ("white", "white's", "black", "black's"):
            return ("me" if w.startswith(me) else "them") if me in ("white", "black") else "them"
        if w in THEM_SUBJECT or (w in ("this", "that", "the", "my") and nextw in ("guy", "dude", "opponent", "player", "kid", "bot", "computer", "engine")):
            return "them"
        if w in ME_SUBJECT or (w == "my" and nextw in MY_OWN):
            return "me"
        if w == "my" and nextw in THING:
            return "thing"
    return None


# The local model (Ollama), when the review run has it: the word lists decide WHETHER a sentence
# carries a mood (plain move talk stays neutral), the model reads the whole sentence (and the one
# before) to decide WHICH mood, so negation, comparison and context come out right ("the king is
# more exposed than mine", "I don't think I'm lost"). It also decides whether a defeat phrase
# really means giving up. Set by the review run; None means word lists only.
LLM: dict | None = None  # {"model": ..., "url": ..., "gpu": bool}
LLM_INSTRUCTIONS = """You read what a chess player said out loud during their own game. Judge the SENTENCE (the earlier sentence is only context).
Answer with JSON only: {"mood": "upbeat" | "worried" | "neutral", "gave_up": true | false}
- upbeat: the player feels good about their own game (confident, pleased, relieved), or says the opponent is in trouble.
- worried: the player feels bad or anxious about their own game or position, or says the opponent is doing well.
- neutral: calculating, naming moves or squares, describing, no feeling about how the game is going.
- gave_up: the player says THEIR OWN game is lost, over or hopeless. Denying it ("I'm not lost", "I don't think I'm lost") is NOT giving up.
- Work out WHO each sentence is about. "he", "she", "they", "my opponent" mean the opponent: "he is losing", "he's just lost" are good news for the player (upbeat, gave_up false). "White"/"Black" mean the player only if that is the player's colour.
Examples:
"I have a good position now" -> {"mood": "upbeat", "gave_up": false}
"I don't think I'm lost" -> {"mood": "upbeat", "gave_up": false}
"the king is a little more exposed than mine" -> {"mood": "upbeat", "gave_up": false}
"this is getting scary, my king is open" -> {"mood": "worried", "gave_up": false}
"I'm just lost here" -> {"mood": "worried", "gave_up": true}
"not bad" -> {"mood": "upbeat", "gave_up": false}
"he's in big trouble now" -> {"mood": "upbeat", "gave_up": false}
"he is just losing here" -> {"mood": "upbeat", "gave_up": false}
"it's too late for him" -> {"mood": "upbeat", "gave_up": false}"""
_read_cache: dict[tuple[str, str], dict | None] = {}
# No mood word, but a mood that needs the whole sentence to read: whose king is exposed, better than whose.
CONTEXT = re.compile(r"\b(exposed|than (mine|his|hers|theirs|yours|me|him|her|them)|better for (me|him|her|them)|"
                     r"worse for (me|him|her|them))\b")


def llm_read(prev: str, text: str, me: str | None = None, nxt: str = "") -> dict | None:
    """The model's reading of one sentence ({"mood", "gave_up"}), or None without a model."""
    if not LLM:
        return None
    key = (prev, text, me, nxt)
    if key in _read_cache:
        return _read_cache[key]
    import json
    import urllib.request

    body = {"model": LLM["model"], "format": "json", "stream": False, "keep_alive": "30m",
            "options": {"temperature": 0, **({} if LLM.get("gpu") else {"num_gpu": 0})},
            "prompt": f"{LLM_INSTRUCTIONS}\n\n" + (f"The player is {me}. " if me else "")
                      + f"Earlier sentence: \"{prev}\"\nSENTENCE: \"{text}\"\nNext sentence: \"{nxt}\"\nJSON:"}
    out = None
    try:
        from .voice import _post  # (falls back to the CPU if the model won't load on the GPU)
        a = json.loads(_post(f"{LLM['url']}/api/generate", body, 120)["response"])
        if a.get("mood") in ("upbeat", "worried", "neutral"):
            out = {"mood": a["mood"], "gave_up": bool(a.get("gave_up"))}
    except Exception:  # noqa: BLE001 - no model, or an odd answer: the word lists decide
        out = None
    _read_cache[key] = out
    return out


ABOUT_INSTRUCTIONS = """You read what a chess player said out loud during their own game. The SENTENCE contains a harsh or critical remark. Decide who or what that remark is aimed at (the earlier sentence is only context).
Answer with JSON only: {"about": "self" | "opponent" | "position" | "unclear"}
- self: the player is criticising THEMSELVES, their own move or their own play ("I'm so stupid", "why did I do that", "what a terrible move by me").
- opponent: aimed at the opponent or something the opponent did. "he", "she", "they", "this guy", "my opponent" are the opponent. "White"/"Black" is the opponent unless it is the player's own colour.
- position: about the position, a piece, the clock, the engine, the mouse, or anything that is not a person.
- unclear: the words don't say who it is about. When in doubt, answer unclear.
Examples:
"so he's kinda fucking stupid here" -> {"about": "opponent"}
"I'm such an idiot" -> {"about": "self"}
"my king is in a terrible spot" -> {"about": "position"}
"what a stupid move" -> {"about": "unclear"}
Earlier: "he just hung his knight" SENTENCE: "so dumb" -> {"about": "opponent"}
Earlier: "I just hung my knight" SENTENCE: "so dumb" -> {"about": "self"}"""
_about_cache: dict = {}


def llm_about(prev: str, text: str, me: str | None = None) -> str | None:
    """The model's reading of who a harsh remark is aimed at ("self", "opponent", "position", "unclear"), or None
    without a model (the rules decide alone)."""
    if not LLM:
        return None
    key = (prev, text, me)
    if key in _about_cache:
        return _about_cache[key]
    import json

    body = {"model": LLM["model"], "format": "json", "stream": False, "keep_alive": "30m",
            "options": {"temperature": 0, **({} if LLM.get("gpu") else {"num_gpu": 0})},
            "prompt": f"{ABOUT_INSTRUCTIONS}\n\n" + (f"The player is {me}. " if me else "")
                      + f"Earlier: \"{prev}\"\nSENTENCE: \"{text}\"\nJSON:"}
    out = None
    try:
        from .voice import _post
        a = json.loads(_post(f"{LLM['url']}/api/generate", body, 120)["response"]).get("about")
        out = a if a in ("self", "opponent", "position", "unclear") else None
    except Exception:  # noqa: BLE001 - no model, or an odd answer: the rules decide
        out = None
    _about_cache[key] = out
    return out


def mood(text: str, prev: str = "", me: str | None = None, nxt: str = "") -> tuple[int, list[str]]:
    """Like score(), but when a mood word is there and the model is available, the model reads the
    whole sentence (with the ones either side, and your colour) to decide which way it goes."""
    sign, found = score(text, me)
    if found or CONTEXT.search(text.lower()):
        a = llm_read(prev, text, me, nxt)
        if a:
            sign = {"upbeat": 1, "worried": -1, "neutral": 0}[a["mood"]]
    return sign, found


MIN_MOVES = 8   # moves in each group before comparing them (one game)
FINDING_MIN = 5  # and never a finding from fewer moves than this in a group
MIN_MOVES_ALL = 20  # ... across games
GAP = 0.08      # costly-move rates this far apart count as a difference
ROSY_BELOW, GLOOMY_ABOVE = 0.40, 0.65


DESCRIPTIVE = {"good", "great", "nice", "bad", "ugly", "solid", "easy", "awkward", "dangerous", "terrible", "beautiful", "perfect"}
FEELING_NOUNS = {"position", "game", "sign", "feeling", "day", "start", "result", "one"}


def _words(text: str) -> str:
    return " " + re.sub(r"[^a-z' ]+", " ", text.lower().replace("’", "'")) + " "


def score(text: str, me: str | None = None) -> tuple[int, list[str]]:
    """+1 for each upbeat phrase, -1 for each worried one ("not good" is worried, "not bad" upbeat,
    "he's in trouble" upbeat), with the phrases found."""
    low = _words(text)
    total, found, used = 0, [], set()
    for phrase, sign in sorted([(p, 1) for p in UPBEAT] + [(p, -1) for p in WORRIED], key=lambda x: -len(x[0])):
        start = 0
        while True:
            at = low.find(f" {phrase} ", start)
            if at < 0:
                break
            span = set(range(at, at + len(phrase) + 2))
            start = at + 1
            if span & used:  # inside a longer phrase already counted ("not bad" holds "bad")
                continue
            used |= span
            before = low[:at].split()[-3:]
            after = low[at + len(phrase) + 1:].split()[:1]
            if phrase in DESCRIPTIVE and before[-1:] in (["a"], ["an"], ["the"], ["that"], ["this"]) and after \
                    and after[0] not in FEELING_NOUNS:
                continue  # "a good portion of the center", "the bad bishop": describing the board, not a feeling
            s = sign
            if set(before) & NEGATIONS and not phrase.startswith(("not ", "no ")):
                s = -s  # "isn't good", "no danger"
            if phrase in BAD_FOR_SUBJECT | GOOD_FOR_SUBJECT and (
                    about_them(low[:at], me) or who(low, me, at, at + len(phrase) + 1) == "them" or re.match(r" ?(for|to) (him|her|them)\b", low[at + len(phrase) + 1:])):
                # about the opponent: bad for them is good news for you ("he's in trouble", "too late for him")
                s = 1 if phrase in BAD_FOR_SUBJECT else -1
                if set(before) & NEGATIONS:
                    s = -s  # "he isn't lost"
            total += s
            found.append(phrase)
    return (1 if total > 0 else -1 if total < 0 else 0), found


def _forcing(san: str | None) -> bool:
    return bool(san) and ("x" in san or "+" in san or "#" in san)


def analyse(game, me, report: dict, recording: dict | None, transcript: dict | None, utterances) -> dict | None:
    """{"moves": [one row per reviewed move of yours]} or None without a voice recording."""
    if not (recording and transcript and utterances):
        return None
    from .insights import Game
    from .psych import Voice

    g = Game(game, me, report)
    v = Voice(g, recording, transcript, utterances)
    said: dict[int, list[dict]] = {}
    for i, c in enumerate(v.clauses):
        pos = v.position_at(c["t"])
        if pos is not None:
            said.setdefault(pos, []).append({**c, "prev": v.clauses[i - 1]["text"] if i else "",
                                             "next": v.clauses[i + 1]["text"] if i + 1 < len(v.clauses) else ""})
    tt = report["thresholds"].get("time_trouble", 30)
    rows = []
    for ply, m in sorted(g.mine.items()):
        clauses = said.get(ply - 2, []) + said.get(ply - 1, [])  # their turn before it, then yours
        colour = "white" if g.me else "black"
        scored = [(mood(c["text"], c.get("prev", ""), colour, c.get("next", "")), c["text"].strip()) for c in clauses]
        total = sum(s for (s, _), _ in scored)
        feeling = "quiet" if not clauses else "upbeat" if total > 0 else "worried" if total < 0 else "neutral"
        # The quote: a clear mood, said plainly ("I have a good position" over "not back rank problems").
        plain = lambda text: not (set(_words(text).split()) & NEGATIONS)  # noqa: E731
        strongest = max(scored, key=lambda x: (abs(x[0][0]), plain(x[1]), len(x[1])), default=None)
        quote = strongest[1].rstrip(",.") if strongest and strongest[0][0] else None
        rows.append({"ply": ply, "move_number": m["move_number"], "move_san": m["move_san"], "mood": feeling,
                     "quote": quote, "phrases": sorted({p for (_, ps), _ in scored for p in ps}),
                     "wp_before": m["wp_before"], "wp_after": m["wp_after"], "wp_loss": m["wp_loss"],
                     "costly": bool(m["mistake"]), "best": m.get("best_move_san"),
                     "best_forcing": _forcing(m.get("best_move_san")), "played_forcing": _forcing(m["move_san"]),
                     "tt": m.get("clock_before") is not None and m["clock_before"] < tt})
    # Every move of yours in the game, the opening too: "you talked through 13 of your 15 moves" must count
    # the whole game, not only the moves the review looks at.
    mine_all = [p for p in range(1, len(g.boards)) if g.boards[p - 1].turn == g.me]
    talked_all = sum(1 for p in mine_all if said.get(p - 2) or said.get(p - 1))
    return {"moves": rows, "all_moves": len(mine_all), "all_talked": talked_all}


def _group(rows: list[dict]) -> dict:
    n = len(rows)
    return {"n": n, "costly": sum(r["costly"] for r in rows),
            "rate": sum(r["costly"] for r in rows) / n if n else 0.0,
            "before": statistics.mean(r["wp_before"] for r in rows) if n else None,
            "after": statistics.mean(r["wp_after"] for r in rows) if n else None,
            "acc": accuracy(r.get("wp_loss") for r in rows)}


def stats(rows: list[dict], min_moves: int = MIN_MOVES) -> dict:
    """Tone against play for these moves (one game, or many). Findings only where there is enough."""
    rows = [r for r in rows if not r["tt"]]
    by = {k: _group([r for r in rows if r["mood"] == k]) for k in ("upbeat", "worried", "neutral", "quiet")}
    talked = [r for r in rows if r["mood"] != "quiet"]
    chances = [r for r in rows if r["best_forcing"]]
    worried_ch = [r for r in chances if r["mood"] == "worried"]
    other_ch = [r for r in chances if r["mood"] != "worried"]
    out = {"by": by, "moves": len(rows), "talked": len(talked),
           "aggression": {"worried": (sum(r["played_forcing"] for r in worried_ch), len(worried_ch)),
                          "other": (sum(r["played_forcing"] for r in other_ch), len(other_ch))},
           "rosy": [r for r in rows if r["mood"] == "upbeat" and r["wp_before"] < ROSY_BELOW],
           "gloomy": [r for r in rows if r["mood"] == "worried" and r["wp_before"] > GLOOMY_ABOVE],
           "findings": []}
    up, wo = by["upbeat"], by["worried"]
    out["notes"] = []  # comparisons that aren't sure yet, with how sure they are
    # A sceptical prior: both groups start out like FINDING_MIN typical moves of yours.
    prior = sceptic(sum(r["costly"] for r in rows) / len(rows) if rows else 0.25)
    if up["n"] >= 3 and wo["n"] >= 3:
        p = prob_greater_prior(wo["costly"], wo["n"], up["costly"], up["n"], prior)  # worried moves go wrong more
        out["p_worried_worse"] = p
        counts = f"{wo['n']} worried, {up['n']} upbeat moves"
        if max(p, 1 - p) >= LIKELY and min(up["n"], wo["n"]) >= FINDING_MIN:
            better, worse = ("upbeat", "worried") if p >= 0.5 else ("worried", "upbeat")
            out["findings"].append(
                f"You play better when you sound {better}: {by[worse]['rate']:.0%} of your {worse} moves went wrong, "
                f"against {by[better]['rate']:.0%} of your {better} ones. {verdict(max(p, 1 - p)).capitalize()} · {counts}.")
        else:
            out["notes"].append(
                f"No clear link yet between your mood and your play: {wo['rate']:.0%} of worried moves went wrong, "
                f"{up['rate']:.0%} of upbeat ones. {verdict(max(p, 1 - p)).capitalize()} · {counts}.")
    (wf, wn), (of, on) = out["aggression"]["worried"], out["aggression"]["other"]
    if wn >= 3 and on >= 3:
        rate = (of + wf) / (on + wn)
        p = prob_greater_prior(of, on, wf, wn, sceptic(rate))  # the forcing move more often when not worried
        out["p_worry_holds_back"] = p
        if p >= LIKELY and wn >= FINDING_MIN:
            out["findings"].append(
                f"Worry holds back your attacking moves: when the best move was a capture or a check you played one "
                f"{wf / wn:.0%} of the time while worried, {of / on:.0%} otherwise. {verdict(p).capitalize()} · "
                f"{wn} and {on} positions.")
        elif p <= 1 - LIKELY and wn >= FINDING_MIN:
            out["findings"].append(
                f"Worry doesn't stop you attacking: with a capture or check as the best move you played one "
                f"{wf / wn:.0%} of the time while worried, {of / on:.0%} otherwise ({verdict(1 - p)}).")
        else:
            out["notes"].append(
                f"Does worry hold back your attacking moves? Too few to say yet · {wn} worried positions where the best move "
                f"was a capture or a check.")
    return out


def live_notes(tone_result: dict | None, limit: int = 3) -> list[dict]:
    """A few things your voice showed, for the live page while the review finishes. Each one quotes your words as its
    evidence and says what the words sounded like, never what you felt: {"head", "body", "quote", "move"}.
    Only clear patterns (two or more moves, or a quote against the board); nothing when the voice says little."""
    rows = (tone_result or {}).get("moves") or []
    talked = [r for r in rows if r["mood"] != "quiet"]
    if len(talked) < 4:
        return []
    # a question ("is d6 just winning here") isn't evidence of a mood either way: never quote one as such
    asked = re.compile(r"^(is|are|am|can|could|should|would|will|do|does|did|was|were|what|why|how|where|which)\b", re.I)
    plain = lambda r: bool(r.get("quote")) and not asked.match(r["quote"].strip()) and not r["quote"].strip().endswith("?")  # noqa: E731
    out = []
    third = max(1, len(rows) // 3)
    early = [r for r in rows[:third] if r["mood"] != "quiet"]
    up = [r for r in early if r["mood"] == "upbeat"]
    down = [r for r in early if r["mood"] == "worried"]
    if len(up) >= 2 and not down:
        q = next((r for r in up if plain(r)), None)
        out.append({"head": "Early on, your words sounded sure",
                    "body": f"{len(up)} of your first {third} moves came with upbeat words, none worried.",
                    "quote": q and q["quote"], "move": q and f"{q['move_number']}. {q['move_san']}"})
    elif len(down) >= 2 and not up:
        q = next((r for r in down if plain(r)), None)
        out.append({"head": "Early on, your words sounded uneasy",
                    "body": f"{len(down)} of your first {third} moves came with worried words.",
                    "quote": q and q["quote"], "move": q and f"{q['move_number']}. {q['move_san']}"})
    # worried words while the position was good, or upbeat words while it was bad: the voice against the board
    calm = [r for r in talked if r["mood"] == "worried" and plain(r) and r["wp_after"] >= 0.6]
    if calm:
        r = max(calm, key=lambda r: r["wp_after"])
        out.append({"head": "Better than it sounded", "body": f"Your words sounded worried, and the engine had you at "
                    f"{r['wp_after']:.0%}.", "quote": r["quote"], "move": f"{r['move_number']}. {r['move_san']}"})
    rosy = [r for r in talked if r["mood"] == "upbeat" and plain(r) and r["wp_before"] <= 0.4]
    if rosy:
        r = min(rosy, key=lambda r: r["wp_before"])
        out.append({"head": "Upbeat in a hard spot", "body": f"Your words sounded upbeat while the engine had you at "
                    f"{r['wp_before']:.0%}.", "quote": r["quote"], "move": f"{r['move_number']}. {r['move_san']}"})
    n_all, n_talk = (tone_result or {}).get("all_moves"), (tone_result or {}).get("all_talked")
    out.append({"head": "You talked it through", "body": (f"Words came with {n_talk} of your {n_all} moves." if n_all else
                f"Words came with {len(talked)} of your {len(rows)} moves after the opening."),
                "quote": None, "move": None})
    return out[:limit]
