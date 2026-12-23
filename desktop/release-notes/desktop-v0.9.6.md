Kitewake 0.9.6 is about stability: less memory, no stuck keys, and tasks that survive a small problem or say what went wrong.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Kitewake itself

- **Memory.** Kitewake kept the screenshots and the session of every task until you quit it. In a test of 500 tasks it grew from 68 MB to 306 MB. Now it stays near 92 MB.
- Answered confirmations no longer keep using the processor in the background.
- Signing out of Windows during a task no longer crashes Kitewake.
- Kitewake starts when another program locks its log file. A full disk no longer leaves partial files behind.
- When a monitor sleeps, wakes or changes its resolution, the display that you share stays the same one.

## Mouse, keyboard and screen

- When a UAC prompt or the lock screen appeared in the middle of an action, Ctrl or a mouse button could stay down. Kitewake now keeps trying to let go.
- Stop and Esc twice work while the app that Kitewake uses does not respond. After a minute without a response, the task ends with a message.
- A drag in Background mode is always finished, also when another window covers its path.
- A menu or tooltip that closes at the wrong moment, or a hidden password field, no longer ends the task.

## Tasks

- **A refused step no longer ends the task** when nothing was sent and the planner can go on. Examples are a covered button, a read-only field, or a modifier key that you hold down to say an update.
- When a task does end, you read why and what to do. Before, many cases said "command failed or denied" or only "Stopped".
- A reply that breaks off, or a "done" for steps that were skipped, is no longer taken as the end of the task.
- Resume works at once after you take over. When you take over or change the task on its last step, it gets one more step.

## ChatGPT and other models

- When the connection dies, Kitewake asks again after 30 seconds without an answer. Before, the task waited 90 seconds and then failed. When Codex reports that there is no connection, you see it at once.
- One lost connection, a busy service, or a Codex that restarts or updates no longer ends the task, if no step of that reply has run.
- A line that arrives half-written never runs.
- A damaged speech model is offered for download again.

## News of updates

Kitewake now checks GitHub once a day for a newer version and tells you about it. It never downloads or installs one. The request contains nothing about you, your PC or your tasks. **If you saved Settings in an earlier version, the check stays off**: turn it on in **Settings > Personalize**. You can turn it off there at any time.

## For reports

The log now has the reason of a failed task. It still has no request, no typed text and nothing from your screen.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.9.6-x64.msi` to upgrade, or extract `Kitewake-0.9.6-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
