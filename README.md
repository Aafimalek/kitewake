# Kitewake for Windows

Kitewake is a Windows tray app for desktop tasks. Type or dictate a request, choose what the planner can see, then review its steps.

Kitewake is an independent fork of [Freefall](https://github.com/walidboulanouar/freefall). Thanks to [walidboulanouar](https://github.com/walidboulanouar) and the Freefall contributors for the original project. The [Freefall 0.3.0 source](https://github.com/walidboulanouar/freefall/tree/8fc22dd0255aebf05d1aa777dd2920ebdcdd472a) provides the planner, safety checks, and native Windows client. Kitewake adds the desktop interface, offline Windows dictation, and a separate installer. See the [credits](CREDITS.md) and [MIT license](LICENSE).

**Preview 0.9.6 · Windows x64.** Tested on Windows 11. Targets Windows 10 22H2 and Windows 11 on Intel and AMD laptops and desktops. Windows on ARM, 32-bit Windows, remote sessions and Windows Server are unverified. Use an interactive, non-elevated desktop with a working graphics driver.

<img src="desktop/preview.png" width="420" alt="Kitewake showing the offline demo and Built on Freefall button">

Select **Built on Freefall** beside the app name or choose [**About Kitewake**](desktop/about.png) in the tray menu to see the credits and open the original project.

## Try it

Download the `Kitewake-Windows-x64` artifact from the **Windows desktop** workflow or [build locally](#build-locally). Check the package against `SHA256SUMS.txt` from a trusted build. Preview packages are unsigned.

Choose one package. Both include Python, Qt, the native worker, and the speech helper.

- **Installer**. Open `Kitewake-0.9.6-x64.msi` and launch **Kitewake** from Start. Windows installs it under `%LOCALAPPDATA%\Kitewake` for your account.
- **Portable**. Extract all of `Kitewake-0.9.6-x64.zip` and run `Kitewake\Kitewake.exe`. Keep `_internal` beside the executable.

If you installed this fork's **Freefall Desktop** MSI, quit the old app before you run the Kitewake installer. The MSI upgrades that installation and preserves your settings, saved keys, and library. The upstream Freefall command-line client has a separate installer and remains unchanged.

## Run your first task

- The first launch opens a short setup window: **Agent** (pick a planner and check its key, or select **Show me** to watch “scroll down” planned on a sample screen; when Claude Code or the Antigravity CLI is installed, it explains that their sign-ins cannot plan and offers the Anthropic or Gemini key that can), **What is sent** (who receives your screen, voice and request, which you accept before going on), **Permissions** (the Windows microphone switches), **Voice**, and an optional practice dry run on your own screen. Close it at any time. The next launch resumes on the same page. **Settings > Setup > Run onboarding again** walks through it later. An install from before this window does not see it.
- Click **Try demo**. It uses a fixed test image, runs a scripted sequence, and sends no input or external requests. A typed question does not change the script. An instant command such as “scroll down” runs on the test image instead.
- At launch, Kitewake selects the first planner that works on your PC. It tries a saved OpenAI or OpenRouter key, your ChatGPT plan in the Store version of Codex, a saved Anthropic or DeepSeek key, and then a vision model already pulled in Ollama. With none of these, it stays on the demo. It never replaces a planner you chose.
- When the demo or a planner without a key is selected, a card above the command box offers one click to a planner that works, or opens **Models**.
- For real tasks, open the gear. Choose a vision-capable planner and edit the model ID to match your account or local server. Select the matching key provider, paste your key and select **Check and save**. Kitewake asks the provider about the key with one free request before it saves the key. If the provider refuses the key or does not answer, you can select **Save without checking**. The local decision engine is the default. **Start in Dry-run.**
- Instant commands such as “scroll down”, “next tab” and “zoom in” run without a model, so they work before you save a key. Hover over **Instant** under the command box to see examples.
- To use a local planner, run an Ollama vision model on `localhost:11434` and enter `ollama:` followed by the installed model tag. LM Studio and vLLM use ports 1234 and 8000. A local planner and local decisions keep planning on your PC. Cloud voice and Live are separate choices.
- To try private capture, open a blank Notepad document and choose **Notepad** from the target list. Ask “What app is shown?” An empty target shares the selected display. The primary display is selected initially. By default, Kitewake asks before capture and names the recipients.
- For dictation on your PC, open **Voice** during setup or in **Settings**. Under **Hold to talk**, choose `parakeet:v3`, `whisper:small`, `whisper:turbo` or `canary:180m-flash`. Select **Download** and wait for the model to finish, then save your choice. Kitewake verifies each file from Hugging Face. It stores the files in `~/.freefall/models` unless you set `FREEFALL_MODELS_DIR`. If you haven't picked a recognizer, Kitewake prefers a downloaded model, starting with Parakeet.
- Hold the mic while you speak. Release it, review the transcript and press Enter. Downloaded models and the **Windows offline** fallback keep audio on this PC. The transcript goes to your planner when you submit it. Cloud dictation sends audio to the service you choose. The separate `whisper-local` option needs a server on port 8178. If you unplug a microphone, Kitewake uses the system default. **Voice** also lets you choose a Windows voice and reading speed and **Play a test reply**.
- To change a task while it runs, type in the command box and press Enter or **Send**, or hold the mic or the talk shortcut and speak. The planner follows your update from its next step. Steps it had planned but not yet sent are dropped. The mode, app, display and safety settings stay as they were. In Drive and Dry-run, holding the talk shortcut does not pause the task when **Submit dictation as soon as I release the shortcut** is on, so a spoken update applies while the task keeps running. While you hold a shortcut that includes Ctrl, Alt, Shift or Win, Kitewake sends no clicks or keys. With that setting off, or when you type, you use the panel, so the task pauses first. While it is paused, the button reads **Send and resume**: it sends your update and resumes the task in one step. The activity and History keep your update. While the task works, the companion only says **Got your update**.
- While a task runs, the activity lists each step and how long it took. While the model plans the next step, the last row counts the seconds of the wait.
- **Start Live** streams microphone audio and the selected screen scope to Gemini Live or OpenAI Realtime until stopped. It needs the corresponding key, audio input and output, and a supported model. Delegated tasks can also use the planner and decision model.

| Mode | What happens |
| --- | --- |
| Dry-run | Plans without posting input. Real planners still receive the chosen screen scope. |
| Guide | Answers and points to targets. You perform the actions. |
| Background | Uses Windows UI Automation and window messages on one visible app. Some controls and shortcuts require Drive. |
| Drive | Can move the real cursor, click and type with your approval or saved task access. Private Drive only acts on its bound app. Full-screen Drive can directly open any Start menu app ("open Chrome"), a folder ("open Downloads") or a web or mailto link ("open youtube.com"). Say “open Brave open youtube.com” to send the URL directly to Brave installed in Program Files. |

**Stop** from the app or its tray menu. Press **Esc twice within one second** during a real task. Elevated windows may block keyboard hooks. Close the panel to cancel and hide it, click the tray icon to reopen, or choose **Quit** to end the process. Uninstall via Windows Settings. Remove saved keys separately in the app or Windows Credential Manager.

## What affects response time

After a successful ChatGPT task, Kitewake keeps the local Codex process available for 90 seconds of inactivity. It checks the account and disabled tools again before reuse. Each task has its own conversation, screen scope and safety checks. Network and model generation times still depend on your provider.

When you hold the talk shortcut, or open the panel from the tray or the **Open Kitewake** shortcut, Kitewake starts Codex while you speak or type. Kitewake runs ChatGPT's commands as the model writes them, and prepares the next step while one runs. [See the 0.9.0 measurements](desktop/performance/streamed-commands.md). [See the 0.8.0 timing measurements](desktop/performance/0.8.0.md).

With global push to talk enabled, your local speech model starts loading in the background. This uses memory before you record. It does not turn on the microphone. After each dictation on your PC, the activity says how long transcription took. Parakeet v3 is usually several times faster than Whisper on short requests. [See the 0.6.3 timing measurements](desktop/performance/0.6.3.md).

## Speak from another app

1. In **Settings > Personalize**, enable **global push to talk** and **Allow Drive**. Check the talk shortcut (Ctrl + Space by default).
2. In **Voice**, choose a downloaded model and turn on **Submit dictation as soon as I release the shortcut**. Save. Leave this off if you want to review each transcript.
3. Choose **Drive** and the display with your app. For a task confined to one app, select it as the private target instead. Kitewake starts in Dry-run each time you launch it.
4. Put the app in front. Hold the shortcut, speak, then release it. Kitewake leaves your app in front. Double-tap Esc to stop.

| Say | Result |
| --- | --- |
| “Open Brave, open YouTube dot com” | Opens the site directly in Brave in full-screen Drive. |
| “Switch to Notepad” | Brings an existing window forward in full-screen Drive. If several windows match, choose one yourself. |
| “Dictate, the meeting is at four.” | Types the transcript after “dictate” into the focused field, including punctuation, without pressing Enter. |
| “Click” or “scroll down” | Uses the pointer position when you released the talk shortcut. A click outside the selected scope stops. |
| “Find the most recent invoice and summarize it” | The selected planner uses the screen to work through the steps. |

The local decision engine can handle direct commands without a planner. Memory leaves literal typing and dictation out of future planner requests. Optional history can still store the request. Windows may refuse a focus change. Use Alt + Tab if that happens. Administrator prompts and secure desktops are outside normal Drive access.

## Working with Kitewake

- To use your ChatGPT plan, sign in to Codex from the Microsoft Store. In **Settings > Models**, choose `chatgpt:default` under **Planner**. Under **ChatGPT model**, leave **Codex default** selected or pick a model that accepts screenshots. Codex supplies the list for your account. If your plan refuses a model, choose another or return to the default. **Speed** starts on **Balanced**; **Fast** uses a faster model that may need more tries on hard tasks, **Fastest** also uses more of your ChatGPT plan, and a ChatGPT model you pick yourself is always kept.
- **Setup** lets you repeat the first steps. **Copy diagnostic report** puts versions, settings, the planner name and recent log lines on the clipboard. Kitewake keeps a rotating, redacted log in `%LOCALAPPDATA%\Kitewake\logs`.
- **Guide** can mark the screen with circles, arrows, boxes, steps, freehand strokes, labels and answer cards. Use **Clear ink** or the tray menu to dismiss marks. **Copy reply** copies the last spoken or written answer, and **Insert reply** types it into the field you were in, as one line through the safety checks in the current mode (Dry-run only plans it). Insert asks no model. Picture copy commands in acting modes require separate confirmation.
- **Personalize** selects the light, dark or system theme, records the global shortcuts, enables optional saved history and unlocks Drive. Push to talk (hold) is off until you enable it. **Open Kitewake** (Ctrl + Alt + Space by default) brings the panel forward from any app, except during Drive, and **Also stop with** adds a stop shortcut to Esc twice. Select **Change** and press the keys. Kitewake refuses Esc and shortcuts Windows already uses, such as Alt + Tab or Ctrl + C. The installed or portable app can also open in the tray when you sign in to Windows. Once a day it checks GitHub for a newer Kitewake. The request says nothing about you, your PC or your tasks, and nothing is downloaded or installed. Clear the box to turn it off. An off setting saved by an earlier version stays off. In the panel use Ctrl+L to focus the prompt, Ctrl+H for history, Ctrl+comma for Settings and Ctrl+Shift+X to stop.
- **Safety > Task access** controls the “Allow this task?” prompt. **Ask every time** is the default. **Open commands only** skips it for direct Open requests with the local decision engine. **All tasks** allows the selected mode to run and share the chosen display or app and saved notes with your providers without a prompt. Live voice always asks. Select **Save** to apply a change.
- **Safety** sets pointer speed, takeover sensitivity and the confirmation timeout. **Careful** glides the pointer to each target. Drive uses Windows UI Automation to recognize a focused text field. **Ask before sending, deleting, paying or entering a password** is on by default. If you turn it off, Kitewake can perform those actions without asking again. You still approve shortcuts that quit an app or close a window or tab. Move the mouse or press a key to take over: the task pauses, the kite turns amber, and **Resume** on the companion or in the panel hands it back. A task paused for 10 minutes stops. Press Esc twice to stop.
- The tray icon shows an orange dot while a task runs or the microphone is open, and its menu opens Settings or checks for updates.
- **Companion** controls the kite that follows your pointer and flies to each target. Its pill says Listening, Transcribing the moment you let go of the talk key, Starting, Thinking (from the second step on with its number, and after 2 s with the seconds so far: "Thinking · step 3 · 4 s"), Waiting for you, Done or Error, names each step while a task works ("Clicking Save", "Pressing Ctrl+L", or only "Typing", never the text), and offers **Stop** (in Drive, press Esc twice: the agent's own pointer could land on the pill). The first time Drive acts after you open Kitewake, the pill says for a few seconds how to take over and stop. One Esc clears Guide drawings and a click dismisses one. Off by default, the model may also see the drawings, or Kitewake's own windows, in its screenshots.
- **Memory** remembers your recent tasks and stated preferences ("I prefer the keyboard", "remember that I use Arc") and sends them with your next requests, so "do that again" works. It is on by default, kept encrypted on this PC, leaves out anything that looks like a password or key, and **Forget them** clears it. Memory also stores general and per-app notes. Write up to 990 characters per scope. The planner receives general notes on real tasks and matching app notes only on private tasks. Blank notes are removed on Save. Never put credentials in notes.
- **Routines** reuse eligible private tasks. Select **Save routine** after a successful task, give it a name, then preview it from Routines. Review the selected target and choose Background to run the same prompt. Enter `run NAME` in the same app to repeat it later. Each step is resolved against the current controls and passes through the safety gate. If controls change, the planner may take over. Raw typing, dictation and sensitive fields restrict what can be recorded.
- **History** searches recent tasks and can put a prompt back in the input for review. Entries include prompts, activity and replies, which may contain private content. Clear individual entries or all history at any time.

## Privacy and limitations

- Private mode selects the topmost matching executable and binds to its process and creation time. It may share multiple windows belonging to that process. Keep the window visible. Do not use a shared browser process for unrelated sensitive work. Windows Terminal and ApplicationFrameHost are refused as ambiguous targets.
- The native client omits password values from its accessibility table. It covers password fields identified by UI Automation in Private mode and focused standard Win32 password edits on a shared display before JPEG encoding. **Visible secrets can still appear in screenshots.** Hide private content first. Confirmations can miss risky actions. Supervise acting modes, especially on untrusted pages. See [Security](SECURITY.md).
- Kitewake keeps the original `FreefallWindows` storage names so upgrades can use existing data. History holds up to 50 tasks in memory by default. Saved history, notes and routines use Windows user-scoped DPAPI encryption in `%LOCALAPPDATA%\FreefallWindows\library.dat`. Removing the app leaves user data in place. Quit before deleting the library file to reset all saved content. Each request starts a new session. Model choices and shortcut settings use `HKCU\Software\FreefallWindows\Desktop`. Keys use Windows Credential Manager or provider environment variables. No account is needed for the demo.
- Choose one display or private app per task. Overlay positions use frame geometry and do not continuously track moving elements. Guide cards show plain text. Windows speech replaces the bundled Mac speech engines. Kitewake can tell you about a newer release but never installs one: it opens the release page and you run the MSI. This build embeds the brain and does not connect to remote brains. The desktop app does not host an MCP server. The upstream CLI, Mac and Linux sources remain available. See the [original manual](UPSTREAM.md). Its releases and setup instructions refer to upstream builds.

## Verification

The Windows test suite covers the offline demo, simulated audio at 44.1 and 48 kHz, native Windows speech from synthetic PCM, DPAPI storage, Credential Manager, annotation painting, target scope and routine validation. An opt-in interactive fixture exercises capture, password masking, Background input, routine replay and Guide with a scripted planner. Run it only on a dedicated test desktop. See [Contributing](CONTRIBUTING.md#required-checks). [Parity with Freefall for Mac](desktop/PARITY.md) lists each Mac feature, its Windows verdict and the test that proves it.

Before releasing a build, verify real planner and Live accounts, audio devices, mixed-DPI displays and takeover on the intended Windows versions. A passing offline demo only checks the local pipeline. Use the unsigned preview with test data.

## Build locally

Use PowerShell 7, 64-bit CPython 3.13, Rust MSVC, Visual Studio C++ Build Tools with the Windows SDK, and .NET Framework 4.8. The MSI build also uses the .NET 8 SDK and WiX 5.0.2. Clone to a short path and leave `CARGO_TARGET_DIR` unset.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r desktop\requirements.txt -e ".[voice,dev,local-stt]"
.\desktop\build.ps1
.\dist\0.9.6\Kitewake\Kitewake.exe
```

Use `.\desktop\build.ps1 -PortableOnly` to skip WiX. The script runs the frozen demo before packaging. See [Contributing](CONTRIBUTING.md) for the faster development loop, test matrix and review rules. [MIT license](LICENSE) © Freefall contributors. The build ships dependency notices and dynamically linked Qt libraries.
