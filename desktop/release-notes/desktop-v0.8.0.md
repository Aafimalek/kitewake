Kitewake 0.8.0 lets you take over and hand a task back, change a task while it runs, and shortens each ChatGPT step.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Take over, then hand it back

- When you move the mouse, click or press a key during a task in Drive, the task now pauses. Before, it stopped.
- While it is paused, the kite turns amber and stays still. Kitewake sends nothing to the planner, and the time limit stops counting.
- Select **Resume** on the companion or in the panel to continue. Kitewake takes a new screenshot first and tells the planner that you had control.
- Press Esc twice or select **Stop** to end the task. A task paused for 10 minutes stops.
- Routine replays, instant commands, **Insert reply** and Live voice still stop when you take over.

## Change a task while it runs

- Type in the command box and select **Send**, or hold the talk shortcut and speak. The planner follows your update from its next step. Steps it planned but had not sent are dropped.
- In Drive, you can speak an update without pausing the task when **Submit dictation as soon as I release the shortcut** is on in **Settings > Voice**. While you hold a shortcut that includes Ctrl, Alt, Shift or Win, Kitewake sends no clicks or keys.
- With that setting off, or when you type an update, the task pauses first. The button then reads **Send and resume**.
- An update changes only what the task does. The mode, app, display and safety settings stay as they were.
- The companion says **Got your update** and never shows its text. The activity and History keep it.

## Faster ChatGPT steps

Kitewake prepares the next step's Codex conversation while the current step runs. On one Windows laptop, the median step took 2.95 seconds instead of 3.55 seconds, with the same click accuracy. [See the measurements](https://github.com/Aafimalek/kitewake/blob/desktop-v0.8.0/desktop/performance/0.8.0.md).

## Kite and drawings

- The kite flies along a curve, turns toward its target and follows your pointer with a light spring.
- In **Guide**, the kite visits each drawing and each point. A point's label types itself out beside the kite.
- Boxes, circles and arrows draw themselves in. Cards and step numbers pop in. Everything fades out smoothly.
- The kite uses no timer while it rests. If Windows animations are off, the kite and drawings appear without motion.

## Other fixes

- Text that a model or another app wrote cannot pass for your update.
- A task that you changed with an update is not offered as a routine.
- An error while Kitewake draws the kite, a label or a mark no longer crashes the app.

## Known limits

- Automated tests on a Windows desktop cover taking over with the keyboard, resuming and stopping. Taking over with the mouse and updating a task with a live model have not been tested by hand.
- An update sent during a task's last allowed step is not applied.
- If you take over while the kite is flying, it lands before it stays still, so **Resume** can move once.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.8.0-x64.msi` to upgrade, or extract `Kitewake-0.8.0-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
