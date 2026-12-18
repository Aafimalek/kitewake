"""Windows' own speech voices (SAPI), which read planner replies aloud. Nothing here uses the microphone."""

DEFAULT = "Windows default"
# SAPI.SpVoice.Rate runs from -10 to 10. Three steps keep every choice understandable.
RATES = {"Slow": -3, "Normal": 0, "Fast": 3}
SAMPLE = "This is how Kitewake reads a reply aloud."


def names():
    """Every speech voice installed on this PC, by the name Windows shows. Empty when Windows offers none."""
    try:
        from win32com.client import Dispatch

        return [token.GetDescription() for token in Dispatch("SAPI.SpVoice").GetVoices()]
    except Exception:
        return []


def speaker(name, rate):
    """A voice ready to read a reply. A name Windows no longer has keeps the voice Windows picks."""
    from win32com.client import Dispatch

    voice = Dispatch("SAPI.SpVoice")
    for token in voice.GetVoices():
        if token.GetDescription() == name:
            voice.Voice = token
            break
    voice.Rate = RATES.get(rate, 0)
    return voice
