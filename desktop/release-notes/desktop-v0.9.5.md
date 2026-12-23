Kitewake 0.9.5 works with menus in Background mode.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Menus in Background mode

- **Menus stay open.** After a click, Kitewake sometimes took its next look when only the name of the menu was lit up and the menu was not open yet. The planner then clicked the name again, which closed the menu. When a click in a shared app changes only a small area and none of the app's elements, Kitewake now waits for one more picture.
- **A shortcut no longer ends the task.** Background mode cannot send keys with Alt, Ctrl, Shift or Win. The planner did not know this, and one try, such as Ctrl+S, stopped the whole task. The planner is now told so at the start. If it tries one anyway, it gets an explanation and continues with the menu or the button.

In our test with real ChatGPT answers and a simulated app, the task "set the font size to 18 in the Style menu" succeeded in each of 4 runs, in 7.5 to 8.1 seconds. Before this change it did not finish in 6 steps in 2 of 2 runs. Part of those failures came from the simulated app, which ignored the Alt key.

The extra picture can add up to half a second to a click that changes little. In other simulated tasks the time stayed within about 0.3 seconds.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.9.5-x64.msi` to upgrade, or extract `Kitewake-0.9.5-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
