"""Speech with the punctuation and spacing a local recognizer produces."""

from brain_host import as_brain_host

from freefall import instant
from freefall.commands import parse_line, quote
from freefall.safety.gate import SafetyGate


def test_joined_words_in_a_spoken_brave_request_open_the_site_directly():
    for phrase in [
        "OpenBrave. OpenYoutube.com",
        "Open Brave, OpenYouTube.com.",
        "Hey Kitewake, open Brave open YouTube",
    ]:
        cmd = instant.match(phrase, platform="windows")
        assert cmd and cmd.kind == "open" and cmd.text.lower() == "brave https://youtube.com"
    assert instant.match("OpenBrave. OpenYoutube.com", platform="macos") is None
    assert instant.match("open OpenOffice", platform="windows").text == "OpenOffice"


def test_dictate_types_one_literal_line_including_punctuation_and_trailing_please(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    for phrase, text in [
        ("Dictate. The meeting is at 4 and I will bring coffee.", "The meeting is at 4 and I will bring coffee."),
        ("Dictate, send it now, please!", "send it now, please!"),
        ('Hey Kitewake, dictate: "hello" and press enter', '"hello" and press enter'),
        ("Dictate Café au lait.", "Café au lait."),
    ]:
        intent = instant.match(phrase, platform="windows")
        assert intent
        lines = instant.plan(intent, 640, 480)
        assert lines == ["type " + quote(text)]
        assert SafetyGate(platform="windows").needs_risk_check(parse_line(lines[0]))
    assert instant.match("dictate a note", platform="macos") is None
    assert instant.match("dictate", platform="windows") is None
