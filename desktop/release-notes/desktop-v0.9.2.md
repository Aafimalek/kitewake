Kitewake 0.9.2 ends many ChatGPT tasks sooner.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Faster end of a task

When ChatGPT acts and says that the task is done, Kitewake looks at the screen before it believes it. Until now, only the planner took that look. Now a faster model, `gpt-6-luna`, looks at the same time, and the first of the two that can decide ends the task.

- In simulated tasks, four of seven kinds finished 0.5 to 1.3 seconds sooner. A fifth, two clicks, gained 0.1 seconds in one comparison and 0.8 seconds in another. The two kinds where the task was not done yet took as long as before.
- With real ChatGPT answers on one Windows laptop, the faster look answered after a median of 1.4 seconds, 1.3 seconds before the planner. Its answers were right in 8 of 8 tries. We did not compare whole real tasks with 0.9.1.
- Kitewake does not accept that a task is done until it has looked at a screen from after the last action.
- The faster look makes one more ChatGPT request when ChatGPT says that a task is done in the same answer as an action. Without `gpt-6-luna` in your account, Kitewake works as in 0.9.1.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.9.2-x64.msi` to upgrade, or extract `Kitewake-0.9.2-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
