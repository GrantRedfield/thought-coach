"""Nothing on the site makes sound unless the visitor clicks for it. A film on the home page once tried to start with
sound, and a browser that trusted the site let it."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAKES_SOUND = re.compile(r"new Audio\b|<audio\b|AudioContext|speechSynthesis|SpeechSynthesisUtterance")


def _pages():
    yield from (ROOT / "thoughtcoach").glob("*.py")  # everything that writes a player's pages
    for ext in ("*.html", "*.js"):
        yield from (ROOT / "deploy" / "site").rglob(ext)


def test_no_page_can_make_sound_by_itself():
    for f in _pages():
        text = f.read_text(encoding="utf-8", errors="ignore")
        assert not MAKES_SOUND.search(text), f"{f.name} can play sound"
        for tag in re.findall(r"<video\b[^>]*>", text, re.I):
            assert re.search(r"\bmuted\b", tag), f"{f.name}: a video that isn't muted to begin with"
        if "<video" in text.lower():
            # unmuted in one place only, and that place is the click on "Turn sound on" (or on the picture)
            assert len(re.findall(r"muted\s*=\s*false", text)) <= 1, f"{f.name}: sound can be switched on in more than one place"
            assert not re.search(r"muted\s*=\s*false", text) or re.search(r"const sound = \(\) => \{[^}]*muted = false", text), f.name
