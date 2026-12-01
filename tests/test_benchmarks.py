"""Benchmarks: yours and the band's are the same measure, thin evidence says so, and a won game is never 'slipped'."""
from thoughtcoach import benchmarks as bm

BAND = {"early_spender": {"p25": 0.29, "mid": 0.33, "p75": 0.40}, "time_trouble": {"p25": 0.17, "mid": 0.29, "p75": 0.43},
        "left_at_end": {"p25": 0.22, "mid": 0.31, "p75": 0.37}, "converted": {"p25": 0.83, "mid": 0.88, "p75": 0.91}}


def test_one_game_is_counted_the_same_way_for_everyone():
    clocks = [600 - 10 * i for i in range(1, 41)]  # 10 s a move: 200 left after 40 moves
    m = bm.game_measures(clocks, 600, [0.5] * 20 + [0.85] * 20, won=True)
    assert round(m["early_spender"], 3) == round(1 - 400 / 600, 3) and m["time_trouble"] == 0.0 and m["converted"] == 1.0
    assert "converted" not in bm.game_measures(clocks, 600, [0.5] * 40, won=False)  # never clearly winning: not a chance
    assert bm.game_measures([50] * 12, 600, [], False)["time_trouble"] == 1.0  # under a tenth of the time
    assert bm.game_measures([300] * 5, 600, [], False) == {}  # too short to say anything


def test_the_reading_is_plain_and_says_when_it_is_thin():
    assert bm.compare("left_at_end", (0.30, 20, 6.0), BAND)["read"] == "About the same as players at your rating."
    c = bm.compare("time_trouble", (0.05, 20, 1.0), BAND)
    assert c["side"] == -1 and "time trouble is rarer for you" in c["read"] and "too few" not in c["read"]
    assert "too few to be sure" in bm.compare("time_trouble", (0.05, 8, 0.0), BAND)["read"]
    assert bm.compare("converted", (0.5, 2, 1.0), BAND) is None  # two winning positions: nothing shown
    assert bm.compare("converted", (0.6, 9, 5.0), BAND)["side"] == -1
    assert bm.band_of(2326) == ("2300", "2300 and above") and bm.band_of(None) is None


def test_slipped_only_when_clearly_winning_and_not_won():
    def game(result, top):
        ms = [{"move_number": n, "wp_after": top if n == 24 else 0.5, "clock_after": 250} for n in range(1, 31)]
        return {"game": {"my_color": "white", "result": result, "white_elo": "2326", "time_control": "600+0"}}, {"moves": ms}
    line = bm.slipped(*game("0-1", 0.9))
    assert line.startswith("You were clearly winning at move 24 (90%) and the game ended in a loss.") and "4:10, so time wasn't the reason" in line
    assert bm.slipped(*game("1-0", 0.9)) is None and bm.slipped(*game("0-1", 0.7)) is None
    assert "ended in a draw" in bm.slipped(*game("1/2-1/2", 0.85))
