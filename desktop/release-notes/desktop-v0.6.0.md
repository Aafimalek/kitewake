Kitewake 0.6.0 brings the Windows app level with Freefall for Mac. No Mac feature is left planned in `desktop/PARITY.md`: each one is ported, has a Windows equivalent, or is recorded as macOS-only or divergent with the reason.

**This is an unsigned preview.** Check the files against `SHA256SUMS.txt` and the build provenance attestation before you install.

## Highlights

- **Open anything.** "Open Brave", "open Downloads" or "open youtube.com" runs in one step, with no model. It opens any Start menu app, folder, or web or mailto link.
- **A first-run window.** It covers your planner and key, what is sent to whom, the Windows microphone switches, voice, and a practice dry run. Kitewake picks a planner that already works on your PC: a saved key, your ChatGPT plan through the Microsoft Store Codex, or a local Ollama model.
- **Drive you can follow.** The **Careful** speed glides the real pointer to each target. **Pointer tolerance** has Sensitive, Standard and Assistive settings for gamepad and head pointers. Confirmations count down and refuse when time runs out. Text goes in through UI Automation and is checked after it lands.
- **A companion.** A kite follows your pointer and flies to each target. Its pill shows Listening, Thinking, Working or Waiting, with Stop. One Esc clears Guide drawings, and a click dismisses one.
- **History.** Each action is listed with its timings and waited time. Recent tasks show on the panel, History groups them by day, and **Copy log** copies one.
- **Memory.** Recent tasks and stated preferences go with your next requests. They are encrypted on this PC and cleared with **Forget them**.
- **Insert reply** types an answer into the field you were in, through the safety checks.
- **Shortcuts.** Record any shortcut for push to talk, **Open Kitewake** and an extra stop. Shortcuts Windows already uses are refused.
- **Voice.** An unplugged microphone falls back to the default one, and a failed cloud transcription is retried on this PC. A silent microphone is noticed. Replies can be read in a voice and speed you choose.
- **Tray and startup.** The tray icon shows a dot while a task or the microphone is active, and its menu opens Settings. Kitewake can open in the tray when you sign in.
- **Updates and support.** An optional daily update check only tells you about a new version. A rotating, redacted log and **Copy diagnostic report** help with bug reports.

## Planners

Kitewake can plan with a ChatGPT plan, through the Microsoft Store version of Codex signed in with ChatGPT, or with an API key from OpenAI, OpenRouter, Anthropic, Gemini, DeepSeek or Vercel. It also works with a local Ollama, LM Studio or vLLM vision model. A Claude subscription or an Antigravity sign-in cannot plan; the first run points you to the API key that works.

## Install

- **Installer:** run `Kitewake-0.6.0-x64.msi`. It upgrades 0.5.0 in place and keeps your settings, keys and library.
- **Portable:** extract `Kitewake-0.6.0-x64.zip` and run `Kitewake\Kitewake.exe`.
