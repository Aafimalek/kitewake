# Freefall Desktop for Windows

A Windows tray app for [Freefall](https://github.com/walidboulanouar/freefall). Type a task or dictate it, choose what the planner can see, then review its steps. This independent MIT-licensed fork builds on upstream [0.3.0 at 8fc22dd](https://github.com/walidboulanouar/freefall/tree/8fc22dd0255aebf05d1aa777dd2920ebdcdd472a). Upstream already provides a Windows command-line preview. This fork adds the graphical desktop client, offline Windows dictation and a separate installer.

**Preview 0.3.1 · Windows x64.** Tested on Windows 11. Targets Windows 10 22H2 and Windows 11 on Intel and AMD laptops and desktops. Windows on ARM, 32-bit Windows, remote sessions and Windows Server are unverified. Use an interactive, non-elevated desktop with a working graphics driver.

![Freefall Desktop on Windows](desktop/preview.png)

## Try it

Use the **Windows desktop** workflow artifact or [build locally](#build-locally). Check the package against `SHA256SUMS.txt` from a trusted build. Preview packages are unsigned.

- **Installer** — Open `Freefall-Desktop-0.3.1-x64.msi` and launch **Freefall Desktop** from Start. It installs under `%LOCALAPPDATA%\FreefallDesktop` for this account.
- **Portable** — Extract the entire ZIP and run `Freefall\Freefall.exe`. Keep `_internal` beside it. Both packages include Python, Qt, the native worker and the speech helper.
- Click **Try demo**. It uses a fixed test image, runs a scripted sequence, and sends no input or external requests. A typed question does not change the script.
- For real tasks, open the gear. Choose a vision-capable planner and edit the model ID to match your account or local server. Select the matching key provider, paste your key if required, then save. The local decision engine is the default. **Start in Dry-run.**
- To use a local planner, run an Ollama vision model on `localhost:11434` and enter `ollama:` followed by the installed model tag. LM Studio and vLLM use ports 1234 and 8000. A local planner and local decisions keep planning on your PC. Cloud voice and Live are separate choices.
- To try private capture, open a blank Notepad document and choose **Notepad** from the target list. Ask “What app is shown?” An empty target shares the primary display. Windows asks before the first real capture and names the recipients.
- Hold the microphone button, release, review the transcript and press Enter. **Windows offline** uses an installed Windows desktop speech recognizer. Whisper needs a local transcription server on port 8178. Cloud dictation sends audio to the selected speech service. Optional **Ctrl + Space** works globally when enabled and available.
- **Start Live** streams microphone audio and the selected screen scope to Gemini Live or OpenAI Realtime until stopped. It needs the corresponding key, audio input and output, and a supported model. Delegated tasks can also use the planner and decision model.

| Mode | What happens |
| --- | --- |
| Dry-run | Plans without posting input. Real planners still receive the chosen screen scope. |
| Guide | Answers and points to targets. You perform the actions. |
| Background | Uses Windows UI Automation and window messages on one visible app. Some controls and shortcuts require Drive. |
| Drive | Can move the real cursor, click and type after explicit approval. Private Drive only acts on its bound app. Full-screen Drive can directly open Notepad, Calculator, Paint, File Explorer and Snipping Tool when available. |

**Stop** from the app or its tray menu. Press **Esc twice within one second** during a real task. Elevated windows may block keyboard hooks. Close the panel to cancel and hide it, click the tray icon to reopen, or choose **Quit** to end the process. Uninstall via Windows Settings. Remove saved keys separately in the app or Windows Credential Manager.

## Privacy and limitations

- Private mode selects the topmost matching executable and binds to its process and creation time. It may share multiple windows belonging to that process. Keep the window visible. Do not use a shared browser process for unrelated sensitive work. Windows Terminal and ApplicationFrameHost are refused as ambiguous targets.
- The native client omits password values from its accessibility table. **Visible secrets can still appear in screenshots.** Hide private content first. Confirmations can miss risky actions. Supervise acting modes, especially on untrusted pages. See [Security](SECURITY.md).
- History holds up to 30 tasks in memory until cleared or quit. Each request starts a new session. Model choices and shortcut settings use `HKCU\Software\FreefallWindows\Desktop`. Keys use Windows Credential Manager or provider environment variables. No account is needed for the demo.
- The Mac onboarding, rich drawing tools, persistent memory and routines, ChatGPT subscription login, automatic updates and full multi-display controls are absent. The desktop app does not host an MCP server. The upstream CLI, Mac and Linux sources remain available. See the [original manual](UPSTREAM.md). Its releases and setup instructions refer to upstream builds.

## Build locally

Use PowerShell 7, 64-bit CPython 3.13, Rust MSVC, Visual Studio C++ Build Tools with the Windows SDK, and .NET Framework 4.8. The MSI build also uses the .NET 8 SDK and WiX 5.0.2. Clone to a short path and leave `CARGO_TARGET_DIR` unset.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r desktop\requirements.txt -e ".[voice,dev]"
.\desktop\build.ps1
.\dist\Freefall\Freefall.exe
```

Use `.\desktop\build.ps1 -PortableOnly` to skip WiX. The script runs the frozen demo before packaging. See [Contributing](CONTRIBUTING.md) for the faster development loop, test matrix and review rules. [MIT license](LICENSE) © Freefall contributors. The build ships dependency notices and dynamically linked Qt libraries.
