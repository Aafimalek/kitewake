# Freefall Desktop security

Report sensitive findings through the Windows fork's private vulnerability reporting channel when available. If it is unavailable, ask a repository maintainer for a private contact without including exploit details. Report issues in unchanged upstream code through [upstream's policy](https://github.com/walidboulanouar/freefall/security/policy). Do not open public issues containing sensitive reports. Include the commit, Windows build, scope, reproduction with synthetic data, impact and any mitigation. Preview builds are experimental. Only the latest Windows branch receives fixes.

## Trust boundary

- A real task asks before capturing. The dialog shows the app or primary screen, mode and selected providers. Live includes the microphone. Push to talk sends audio on release to the selected recognizer. Read the voice label before recording.
- Windows Graphics Capture can include visible passwords, notifications, shared browser windows and content drawn in custom controls. UI Automation omits password values, but screenshots lack macOS's secure-field masking. Use a clean account and an empty test document. Do not run as administrator.
- A planner can misinterpret instructions or follow adversarial text on a page. Treat model output as untrusted. Dismiss unexpected confirmations. The default action is denial and the approval expires after 60 seconds. No classifier catches every risky action.
- The desktop uses private child-process pipes and the native input worker enforces mode and target restrictions. Background may change app state without moving the pointer. Esc twice stops real sessions where the hooks can receive the keys. Elevated or secure desktops can block hooks. Use the tray Stop command or quit when needed.
- Settings use the Windows registry. Generic credentials under `FreefallWindows/` are accessible to programs running as your Windows user. They are loaded into the app's process environment during operations. The worker receives a restricted environment. Keep local model servers trusted. A malicious local process with the same user rights is outside the protection boundary.
- Keep the installer and portable folder under your control. The application and MSI are unsigned. Do not disable security protections to run a download. Remove saved credentials separately before uninstalling if they are no longer needed.
