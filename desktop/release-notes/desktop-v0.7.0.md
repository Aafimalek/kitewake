Kitewake 0.7.0 starts and steps through ChatGPT tasks sooner, names each step while it runs and helps you choose a faster speech model.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Faster ChatGPT tasks

- Each step ends as soon as the model sends its commands. Before, Kitewake also waited while Codex asked the model a second time to end its turn. On one Windows laptop, a step that clicked a button took 2.3–2.9 seconds instead of 4.4–5.1 seconds.
- That second request could repeat a click, which in Drive could turn a switch on and off again. It no longer runs.
- Kitewake starts Codex while you hold the talk shortcut, or when you open the panel from the tray, the **Open Kitewake** shortcut or a second launch. When Codex was not running yet, the first request waited about 0.2 seconds instead of about 2 seconds. Opening Settings or the setup window does not start Codex.
- With Codex 0.140 or earlier, steps end the way they did before.

## See what each step does

While a task runs, the pill beside the kite names the current step: "Clicking Save", "Pressing Ctrl+L", "Opening example.com" or "Scrolling down". A Dry run adds "Dry run:" in front. The pill never shows what is typed. Keys that type characters show as "Typing", a link shows only its site, and a name that could hold an address, a path or a token is left out.

## Dictation

- After dictation on your PC, the activity says how long transcription took.
- If Whisper takes more than 2 seconds and Parakeet v3 supports your language, Kitewake suggests Parakeet v3 once per session. When the panel is hidden, the tray shows the tip after the task ends. On one laptop, Parakeet v3 transcribed short commands in 0.5–1.3 seconds and Whisper Small took 3.2–5.1 seconds.
- **Settings > Voice** explains why Whisper is slower on short requests.
- A recording ends as soon as you release the talk shortcut.

## Guide drawings

- An answer card moves above its target when the space below is taken, stays clear of targets at the bottom edge of the screen and wraps long words.
- A click on a box dismisses that box, not a neighbor whose margin overlaps it.
- Drawings that are not moving stop redrawing until they fade, which saves CPU.

## Other fixes

- History no longer stores text typed with `write`, `Type` or another spelling of the type command.
- Updated dependencies for the Python brain, the Rust worker and the build.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.7.0-x64.msi` to upgrade, or extract `Kitewake-0.7.0-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
