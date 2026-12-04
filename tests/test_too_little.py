"""A game with too little recorded thinking isn't reviewed: the player is told why, where to look instead, and what to
do next game. It is not a failed review."""
import json

from thoughtcoach import progress, worker


def test_the_message_says_why_where_to_look_and_what_to_do_next_game():
    for n, start in ((0, "None of your moves had an arrow or words behind them"), (1, "Only 1 of your moves had an arrow or words behind it"),
                     (5, "Only 5 of your moves had an arrow or words behind them")):
        msg = progress.too_little(n, voice_on=False)
        assert msg.startswith(start) and f"at least {progress.MIN_RECORDED} such moves, or more than {progress.MIN_RECORDED} arrows" in msg
        assert "lichess's own computer analysis (Stockfish)" in msg
        assert "draw an arrow for each move you consider" in msg and "turn voice on and say your thinking out loud" in msg
    assert "keep voice on and say your thinking out loud" in progress.too_little(3, voice_on=True)


def test_the_player_gets_the_whole_message_and_it_is_not_counted_as_a_failure():
    err = progress.Declined(progress.too_little(2, False))
    assert isinstance(err, progress.Told) and worker.plain_error(err) == str(err)  # nothing cut off

    class S3:
        def __init__(self): self.o = {}
        def get_object(self, Bucket, Key): return {"Body": __import__("io").BytesIO(self.o[Key])}
        def put_object(self, Bucket, Key, Body, **kw): self.o[Key] = Body

    s3 = S3()
    worker._status(s3, "site", "someone", "AbCd1234", "error", error=str(err), declined=True)
    st = json.loads(s3.o["status/someone/AbCd1234.json"])
    assert st["state"] == "error" and st["declined"] is True and "Stockfish" in st["error"]
    worker._status(s3, "site", "someone", "AbCd1234", "error", error="something went wrong")  # a later, real failure
    assert "declined" not in json.loads(s3.o["status/someone/AbCd1234.json"])
    worker._status(s3, "site", "someone", "AbCd1234", "running")
    assert "declined" not in json.loads(s3.o["status/someone/AbCd1234.json"])


def test_more_than_six_arrows_is_enough_even_on_few_moves():
    assert progress.enough(6, 0) and progress.enough(4, 7) and progress.enough(4, 10)
    assert not progress.enough(5, 6) and not progress.enough(0, 0)
    assert "(5 arrows or circles in all)" in progress.too_little(4, True, 5) and "(1 arrow or circle in all)" in progress.too_little(1, False, 1)


def test_a_piece_picked_up_is_not_recorded_thinking():
    from thoughtcoach.align import recorded_moves
    windows = [{"shapes": [{"source": "pickup", "kind": "picked_up"}]}, {"shapes": [{"source": "hover", "kind": "candidate"}]},
               {"shapes": []}, {"shapes": [{"kind": "candidate"}]}, {"shapes": [{"source": "voice", "kind": "candidate"}]},
               {"shapes": [{"source": "pickup", "kind": "picked_up"}, {"source": "arrow", "kind": "key_square"}]}]
    assert recorded_moves({"windows": windows}) == 3
