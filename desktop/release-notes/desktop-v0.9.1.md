Kitewake 0.9.1 blocks more destructive commands and fixes how tasks pause, stop and recover.

**This Windows x64 preview is unsigned.** Verify the package against `SHA256SUMS.txt` and the GitHub build provenance attestation before installing.

## Safety

- Kitewake always refuses to type destructive shell commands. It now also recognizes them when they are written in the other forms that Windows shells accept. Before, Kitewake asked first while confirmations were on, but ran some of these commands when you had turned confirmations off. Update if you use Kitewake with confirmations off.
- No list recognizes every way to write a command. Keep confirmations on for the strongest protection.
- When ChatGPT writes sentences among its commands, Kitewake runs no command that comes after them.

## Fixes

- A spoken update that arrives just before a typed one no longer leaves the task paused.
- When the connection to ChatGPT breaks after part of an answer ran, the task looks at the screen again and goes on. Before, the task failed.
- When every command is refused three steps in a row, the task stops and says why. Before, it used up all its steps.
- **Got your update** no longer hides **Waiting for you** or **Paused: you have control**.
- When Kitewake cannot read the ChatGPT model list, it says so. Before, it said that your account lacks the fast model.
- A damaged **Speed** setting no longer keeps a task from starting. The task runs on **Balanced**.

## Install

Quit any running copy of Kitewake. Run `Kitewake-0.9.1-x64.msi` to upgrade, or extract `Kitewake-0.9.1-x64.zip` and open `Kitewake\Kitewake.exe`. Keep the `_internal` folder beside the executable.
