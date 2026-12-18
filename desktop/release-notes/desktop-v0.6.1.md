Kitewake 0.6.1 adds on-device dictation, a ChatGPT model picker and more control over Drive confirmations.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Dictate on your PC

On the first-run Voice page or in **Settings > Voice**, choose Parakeet v3, Whisper Small, Whisper Turbo or Canary 180M Flash under **Hold to talk**. Select **Download**, wait for the file checks to finish, then save. Models download separately from Hugging Face. If you have older Canary files, download Canary again.

Kitewake keeps your saved choice. With no saved choice, it prefers a downloaded model, starting with Parakeet. Windows offline is the fallback. These recognizers keep audio on your PC. Your planner receives the transcript when you submit it. Cloud dictation and Live voice still send audio to the service you choose.

## Choose a ChatGPT model

Sign in to Codex from the Microsoft Store. In **Settings > Models**, select `chatgpt:default` under **Planner**. Choose an available vision model under **ChatGPT model**, or leave **Codex default** selected. If your plan refuses a model, switch back to the default.

## Control Drive confirmations

Drive uses Windows UI Automation to recognize a focused text field and avoid unnecessary prompts. **Ask before sending, deleting, paying or entering a password** stays on by default in **Settings > Safety**.

Turning it off lets Kitewake perform those actions without another prompt. You still approve each task and shortcuts that close a window or tab or quit an app. Only you can approve a confirmation. Move the mouse to take over or press Esc twice to stop.

## Other fixes

- When a click refers to a discarded frame, Kitewake asks the planner to check the current screen again.
- The worker reports which part of the screen changed. Background drags now include intermediate pointer moves.
- Stopping a task with Esc twice returns **Stopped** without a cancellation error.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.6.1-x64.msi` to upgrade, or extract `Kitewake-0.6.1-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
