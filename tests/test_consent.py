import io
import json

from thoughtcoach import consent


def test_on_unless_switched_off():
    assert consent.allowed({})
    assert consent.allowed({"puzzles": True})
    assert not consent.allowed({"puzzles": False})
    assert not consent.allowed(None)


class _S3:
    def __init__(self, objs):
        self.objs = objs

    def get_paginator(self, _):
        objs = self.objs

        class P:
            def paginate(self, Bucket, Prefix):
                return [{"Contents": [{"Key": k} for k in objs if k.startswith(Prefix)]}]
        return P()

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objs[Key])}


def test_load_allowed_leaves_out_off_and_unreadable():
    s3 = _S3({"users/a.json": json.dumps({}).encode(), "users/b.json": json.dumps({"puzzles": False}).encode(),
              "users/c.json": b"not json", "users/d/extra.json": b"{}", "usage/e.json": b"{}"})
    assert consent.load_allowed(s3, "bucket") == {"a"}


def test_small_groups_are_not_published():
    assert not consent.enough([f"p{i}" for i in range(9)])
    assert not consent.enough(["p1"] * 30)            # one player counted thirty times is still one player
    assert consent.enough([f"p{i}" for i in range(10)])


def test_a_phrase_needs_many_different_players():
    by = {f"p{i}": ["i think", "he wants"] for i in range(10)}
    by["p0"] = ["i think", "he wants", "my secret plan"] + ["only me"] * 50
    out = consent.shared_phrases(by)
    assert out == {"i think": 10, "he wants": 10}
    assert consent.shared_phrases(by, min_players=2) == out   # the floor can be raised, never lowered


def test_reading_a_players_reviews_follows_the_sharing_switch():
    from thoughtcoach import consent
    assert consent.readable({"id": "a"}) and consent.readable({"id": "a", "puzzles": True})
    assert not consent.readable({"id": "a", "puzzles": False}) and not consent.readable(None)
