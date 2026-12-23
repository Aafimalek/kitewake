Kitewake 0.9.4 no longer fills in and saves the same form twice, and makes ChatGPT requests smaller.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Forms are saved once

After a form was saved, it was empty again. ChatGPT sometimes took it for a form that it still had to fill, and saved the same entry again.

- The planner now reads what its last step did, with the names of the fields and buttons, and is told to look for the result first.
- When it still sends the same text with the same button, click or Return as in an earlier step, Kitewake holds that line back once and asks it to look at the screen. If it writes the line again after that, the line runs.
- You can still ask for the same entry once more while a task runs.

In our test with real ChatGPT answers and simulated apps, a form that 0.9.3 saved 4 times was saved once in each of 4 runs. The task took 3.5 to 4.9 seconds. With 0.9.3 it took 13.5 seconds in one run.

## Smaller ChatGPT requests

The Codex app added its own tools and instructions to each request, although Kitewake uses none of them. Kitewake now starts Codex without them.

- A request for the first step of a form had 4,289 input tokens. With 0.9.3 it had 7,839.
- `gpt-6-luna`, which the Fast and Fastest speeds use, wrote its first line after about 1.1 seconds. With 0.9.3 it needed about 2.1 seconds. The default model did not start sooner.
- If your version of Codex does not accept these settings, Kitewake starts it as 0.9.3 did.

## Also changed

- When you start to talk or open the panel, Kitewake prepares the ChatGPT connection for the first step as the last task used it. No screenshot is sent for this.
- A character that Windows could not read in your Codex settings no longer stops ChatGPT tasks from starting.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.9.4-x64.msi` to upgrade, or extract `Kitewake-0.9.4-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
