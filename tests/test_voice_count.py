from thoughtcoach import story

from test_story import move, report


def _tone_row(m, mood):
    return {"ply": m["ply"], "move_number": m["move_number"], "move_san": m["move_san"], "mood": mood,
            "quote": "this is getting dangerous" if mood == "worried" else None, "phrases": [],
            "wp_before": m["wp_before"], "wp_after": m["wp_after"], "wp_loss": m["wp_loss"],
            "costly": m["mistake"], "best": "Bb5", "best_forcing": False, "played_forcing": False, "tt": False}


def _voice(all_moves=None, all_talked=None):
    moves = [move(n, "Bc4", 0.01) for n in range(8, 15)]  # 7 reviewed moves, after the opening
    r = report(moves, {})
    r["tone"] = {"moves": [_tone_row(m, "worried" if i < 5 else "quiet") for i, m in enumerate(moves)]}
    if all_moves:
        r["tone"].update(all_moves=all_moves, all_talked=all_talked)
    s = story.build(r, {"moves": []}, None, None)
    return s["voice"], story.render(s)


def test_voice_card_counts_every_move_of_the_game():
    v, page = _voice(all_moves=15, all_talked=5)
    assert (v["talked"], v["of"]) == (5, 15)
    assert "You talked through 5 of your 15 moves</h2>" in page


def test_older_reviews_say_the_count_is_after_the_opening():
    v, page = _voice()
    assert (v["talked"], v["of"]) == (5, 7)
    assert "You talked through 5 of your 7 moves after the opening" in page
