Kitewake 0.9.0 starts acting on ChatGPT's answer sooner, adds a speed choice, and shows what happens during a task.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Faster ChatGPT steps

Kitewake now reads ChatGPT's commands while the model writes them, so typing, keys and named controls can start before the answer ends. On one Windows laptop, the first command arrived after a median of 2.9 seconds instead of 3.3 seconds, and the whole answer after 3.0 seconds instead of 3.3 seconds. From the first command that aims at a position on the screenshot, Kitewake waits for the whole answer, so each click still matches what the model saw. Tasks made only of such clicks gain about 0.3 seconds per step. [See the measurements](https://github.com/Aafimalek/kitewake/blob/desktop-v0.9.0/desktop/performance/streamed-commands.md).

Kitewake also keeps more recent screenshots, so it no longer waits up to 1.5 seconds at the end of a task for a change it has already seen. We measured this with simulated answers, not with real tasks.

## Choose your ChatGPT speed

In **Settings > Models**, choose a **Speed** for the ChatGPT planner. Kitewake keeps **Balanced** until you change it.

- **Balanced** uses the same model as before.
- **Fast** uses `gpt-6-luna`. In tests on one-click steps, it answered about 1.5 seconds sooner per step. It may need more tries on hard tasks.
- **Fastest** also asks for priority service, which uses more of your ChatGPT plan.

If you picked a ChatGPT model yourself, Kitewake keeps that model. If your account does not list the fast model, the task runs on **Balanced** and the panel says so.

## See what happens

- The companion says **Transcribing** as soon as you release the talk shortcut, then **Thinking**, with no gap or old text in between.
- While the model plans, the companion shows the step number and, after 2 seconds, the seconds so far.
- The activity lists each step with the time it took, and counts the current wait.
- While Windows asks **Allow this task?**, the companion says **Waiting for you**.
- The first time Drive acts after you open Kitewake, the companion says how to take over and how to stop.

## Fixes

- When you take over, the kite stops at once, so **Resume** does not move.
- The companion's buttons stay on the screen when the kite is near an edge.
- **Stop** does not move while the seconds count.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.9.0-x64.msi` to upgrade, or extract `Kitewake-0.9.0-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
