Kitewake 0.6.2 lets you skip the task prompt, opens sites directly in Brave and reduces startup work for ChatGPT tasks.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Choose when Kitewake asks

In **Settings > Safety > Task access**, choose an option and select **Save**.

- **Ask every time** keeps the existing prompt and is the default.
- **Open commands only** skips the prompt for direct requests like “open Notepad” or “open youtube.com” when the decision engine is local.
- **All tasks** lets tasks start in the selected mode without a prompt. This can share the selected screen or app and saved notes with your providers and lets Drive control your mouse and keyboard. Live voice still asks.

You can change this setting at any time. The separate switch for risky actions stays on by default. Only you can approve a confirmation. Move the mouse to take over in Drive or press Esc twice to stop.

## Speak from another app

Enable **global push to talk** and **Allow Drive** in **Settings > Personalize**. Under **Voice**, turn on **Submit dictation as soon as I release the shortcut**. Select **Save**, choose **Drive** and the display with your app, then return to that app. Hold Ctrl + Space or your chosen shortcut, speak and release.

- “Switch to Notepad” brings an existing window forward. Choose the window yourself if several match or Windows blocks the switch.
- “Dictate, the meeting is at four.” types one line in the focused field. It never adds Enter. Literal dictation stays out of future planner memory. Optional history can still include it.
- “Click” and “scroll down” use the pointer position at release.

Kitewake starts loading your downloaded model while you speak. Automatic submission leaves the other app in front. Stopping a recording cancels its command.

## Open a site in Brave

In full-screen Drive, try “open Brave open youtube.com” or “open youtube.com in Brave.” Kitewake passes the web address directly to Brave. This requires Brave in Program Files.

## Faster startup

Local commands and Insert reply skip Codex startup. For ChatGPT tasks, Kitewake starts the local Codex process while the Windows worker gets ready and reuses it for the first turn.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.6.2-x64.msi` to upgrade, or extract `Kitewake-0.6.2-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
