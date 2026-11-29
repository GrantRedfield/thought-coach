from thoughtcoach.bayes import interval, prob_above, prob_greater, prob_greater_prior, sceptic, span


def test_interval_and_span():
    lo, hi = interval(6, 16)
    assert 0.20 < lo < 0.23 and 0.57 < hi < 0.60
    assert span(6, 16) == "over many games probably 21–58%"


def test_chance_one_rate_beats_another():
    assert abs(prob_greater(6, 16, 3, 11) - 0.691) < 0.005  # checked against 200,000 samples
    assert abs(prob_greater(50, 100, 50, 100) - 0.5) < 1e-6
    assert abs(prob_greater_prior(6, 16, 3, 11, (1, 1)) - prob_greater(6, 16, 3, 11)) < 0.005


def test_a_sceptical_prior_keeps_tiny_samples_modest():
    assert prob_greater(3, 3, 0, 3) > 0.95
    assert prob_greater_prior(3, 3, 0, 3, sceptic(0.5)) < prob_greater(3, 3, 0, 3)


def test_prob_above():
    assert abs(prob_above(4, 5, 0.5) - 0.890625) < 1e-6


def test_prior_comparison_holds_at_the_edges():
    # Both rates at 100% (or 0%): the weight piles up against the edge, and a plain sum used to lose it
    # (10 of 10 against 8 of 8 came out as 0.14). Checked against 400,000 samples.
    assert abs(prob_greater_prior(10, 10, 8, 8, sceptic(1.0)) - 0.508) < 0.005
    assert abs(prob_greater_prior(20, 20, 24, 24, sceptic(1.0)) - 0.490) < 0.005
    assert abs(prob_greater_prior(0, 12, 0, 30, sceptic(0.0)) - 0.542) < 0.005
    assert abs(prob_greater_prior(0, 4, 4, 39, sceptic(4 / 43)) - 0.246) < 0.005
    # the same counts on both sides are a coin flip, and swapping the sides gives the complement
    assert abs(prob_greater_prior(7, 7, 7, 7, sceptic(1.0)) - 0.5) < 1e-9
    a, b = prob_greater_prior(33, 36, 44, 48, sceptic(0.9)), prob_greater_prior(44, 48, 33, 36, sceptic(0.9))
    assert abs(a + b - 1) < 1e-9
