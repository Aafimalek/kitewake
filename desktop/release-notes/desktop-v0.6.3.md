Kitewake 0.6.3 cuts the wait between ChatGPT tasks and checks the screen sooner after an action.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Faster follow-ups

After a successful ChatGPT task, Kitewake keeps the local Codex connection ready for 90 seconds of inactivity. Each request still starts a fresh conversation. Kitewake rechecks the account and disabled tools before reuse and drops the connection after a stop or failure. The first task still needs to start Codex. Your selected model and confirmation settings stay the same.

## Screen and voice

- Drive and Background look for a response sooner after successful input. The regular capture rate stays the same when idle.
- With global push to talk enabled, Kitewake prepares your selected local speech model in the background. This can use memory before your first recording. The microphone stays off until you ask to record.
- The ChatGPT command examples no longer suggest Mac shortcuts on Windows.

## Install

Quit any running copy. Run `Kitewake-0.6.3-x64.msi` to upgrade or extract `Kitewake-0.6.3-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
