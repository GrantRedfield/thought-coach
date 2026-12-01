"""Secondary navigation: links with an address per view, one selected, nothing rendered for a single view."""
from thoughtcoach import home, ui


def test_subnav_links_carry_the_view_in_the_address_and_select_the_first():
    nav = ui.subnav("form", [("overview", "Overview"), ("time", "Time management")], "Progress views")
    assert "href='#form/overview'" in nav and "href='#form/time'" in nav
    assert nav.count("aria-selected='true'") == 1 and "data-sub='overview' aria-selected='true'" in nav
    assert "role='tablist'" in nav and "aria-label='Progress views'" in nav


def test_one_view_needs_no_navigation_and_an_empty_view_no_box():
    assert ui.subnav("form", [("overview", "Overview")], "x") == ""
    assert ui.subview("time", "") == ""
    assert " hidden" in ui.subview("time", "<p>x</p>") and " hidden" not in ui.subview("overview", "<p>x</p>", first=True)


def test_every_discovery_has_exactly_one_subject():
    subjects = {k for k, _ in home.DISC_CATS}
    assert set(home.DISC_CAT.values()) <= subjects
