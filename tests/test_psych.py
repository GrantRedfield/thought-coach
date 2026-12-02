from thoughtcoach import psych


def test_phrases():
    assert psych.DEFEAT.search("i'm just not finding a single move without completely losing")
    assert psych.DEFEAT.search("white's probably winning, but okay")
    assert not psych.DEFEAT.search("i think i'm fine here")
    assert psych.JUDGING.search("why did i play that")
    assert not psych.JUDGING.search("this weakens my knight")  # noticing, not judging


class FakeGame:
    def __init__(self, mine):
        self.mine = mine

    def label(self, ply):
        n = (ply + 1) // 2
        return f"{n}. X" if ply % 2 else f"{n}... X"


def test_the_tide_turns_and_you_give_it_back():
    mine = {56: {"wp_before": 0.25, "wp_after": 0.20, "wp_loss": 0.05},
            58: {"wp_before": 0.43, "wp_after": 0.09, "wp_loss": 0.34}}
    [i] = psych.tide(FakeGame(mine), None)
    assert i["kind"] == "tide" and i["ply"] == 57 and not i["took"]
    assert "from 20% to 43%" in i["body"] and "gave it back (43% → 9%)" in i["body"]


def test_denying_it_is_not_giving_up():
    from thoughtcoach.psych import defeated
    assert defeated("I'm lost here")
    assert defeated("white is winning")
    assert not defeated("I don't think I'm lost")
    assert not defeated("I'm not sure, but it's not over, not busted")
    assert not defeated("no, I'm not losing")


def test_a_harsh_word_counts_only_when_it_is_about_yourself():
    yes = ["I'm so stupid", "so stupid", "I'm such an idiot", "why did i do that", "what am I doing", "that was stupid of me",
           "how dumb am I", "my move was terrible", "I played horribly there", "I played so bad", "I am being ridiculous", "oh god idiot",
           "I suck at endgames", "that's a terrible move by me"]
    no = ["so he's kinda fucking stupid here", "he's an idiot", "this guy is terrible", "what a stupid move by him", "his plan is dumb",
          "this position is awful", "my position is horrible", "that looks terrible for black", "it's not horrible", "I'm not stupid",
          "I am not sure he is stupid", "I don't think that's dumb", "the engine is stupid", "come on", "unbelievable",
          "terrible bishop on c8", "I think his knight is awful", "that was a ridiculous sacrifice"]
    for s in yes:
        assert psych.judging(s), s
    for s in no:
        assert not psych.judging(s), s


def test_a_remark_about_the_opponent_is_never_read_as_about_you():
    """Players talk about their opponent all the time ("he is ..."): neither card may fire on those."""
    for s in ["so he's kinda fucking stupid here", "he is terrible", "she's an idiot", "they are so bad", "he's just dumb", "his move is awful"]:
        assert not psych.judging(s), s
    for s in ["he should resign", "he's busted", "it's over for him", "he is lost here", "he's completely losing", "he has no moves", "he's collapsing"]:
        assert not psych.defeated(s, "white"), s
    assert not psych.defeated("this just loses for black", "white") and psych.defeated("this just loses for black", "black")
    assert psych.defeated("I'm lost", "white") and psych.judging("I'm so stupid")


def test_who_a_harsh_remark_is_about_across_many_phrasings():
    """Sixty-eight ways players talk: about their opponent, the position, a piece, or themselves, some only clear from
    the sentence before. A card about the player may fire on none of the first three."""
    from whose_cases import CASES
    wrong = [(t, prev, me, exp) for t, prev, me, exp in CASES if psych.judging(t, me, prev) != exp]
    assert not wrong, wrong


def test_the_model_must_agree_that_it_is_about_the_player(monkeypatch):
    from thoughtcoach import tone
    monkeypatch.setattr(tone, "llm_about", lambda prev, text, me=None: "opponent")
    assert not psych.harsh_on_self("I'm so stupid", "white")          # the model reads it as aimed elsewhere: no card
    monkeypatch.setattr(tone, "llm_about", lambda prev, text, me=None: "unclear")
    assert not psych.harsh_on_self("so stupid", "white")
    monkeypatch.setattr(tone, "llm_about", lambda prev, text, me=None: "self")
    assert psych.harsh_on_self("I'm so stupid", "white") and not psych.harsh_on_self("he's so stupid", "white")
    monkeypatch.setattr(tone, "llm_about", lambda prev, text, me=None: None)   # no model on this run: the rules alone
    assert psych.harsh_on_self("I'm so stupid", "white")


def test_a_bare_exclamation_right_after_the_opponents_move_is_not_about_you():
    import chess
    b0 = chess.Board(); b1 = b0.copy(); b1.push_san("e4"); b2 = b1.copy(); b2.push_san("e5")

    class G:
        boards = [b0, b1, b2]
        me = chess.WHITE
    assert psych._their_move_just_played(G, 2) and not psych._their_move_just_played(G, 1)   # after 1...e5 it is White's turn: Black just moved
    assert psych.bare_exclamation("So stupid!") and not psych.bare_exclamation("I'm so stupid") and not psych.bare_exclamation("he is stupid")
    assert not psych._their_move_just_played(object(), 0)                                        # nothing to go on: no claim


def test_mood_reads_this_guy_as_the_opponent():
    from thoughtcoach import tone
    assert tone.score("this guy is just losing", "white")[0] == 1      # bad for him is good news for you
    assert tone.score("I am just losing", "white")[0] == -1
    assert tone.who("so he's kinda fucking stupid here", "white", 23, 29) == "them"
    assert tone.who("my king is terrible", "white", 11, 19) == "thing" and tone.who("i'm so stupid", "white", 7, 13) == "me"
