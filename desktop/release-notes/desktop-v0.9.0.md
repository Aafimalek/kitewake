Kitewake 0.9.0 adds a speed choice for ChatGPT and shows what happens at every moment of a task.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Choose your ChatGPT speed

In **Settings > Models**, choose a **Speed** for the ChatGPT planner. Kitewake keeps **Balanced** until you change it.

- **Balanced** works as before.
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
