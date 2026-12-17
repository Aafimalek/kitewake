# Contributing to Kitewake

Use this guide for Kitewake, the independent Windows fork of [Freefall](https://github.com/walidboulanouar/freefall). [Upstream's guide](UPSTREAM-CONTRIBUTING.md) covers the original project and other platforms. Changes here are contributed under the [MIT license](LICENSE). Retain the Freefall attribution in [the credits](CREDITS.md) and [license](LICENSE), describe reused work, and only submit material you have permission to redistribute.

## Before coding

Search issues for the same behavior. File a minimal reproduction with your Windows build, CPU architecture, display scale, mode and capture scope. For design changes, new dependencies, network services or new permissions, open a proposal first. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md). Never post keys, customer content, desktop recordings, window lists or raw logs. Discuss the code respectfully. Maintainers may close abusive or unsafe submissions.

## Run from source

The upstream installer tests need Git for Windows and its POSIX tools. If PowerShell cannot find `sh`, add the Git `usr\bin` directory to this test session's PATH.

Install the prerequisites in [README](README.md#build-locally) and create the virtual environment there. Use a topic branch from main. From the repository root in PowerShell run

```powershell
cargo build --locked --release --manifest-path clients/Cargo.toml -p freefall-windows --bin freefall-worker
.\desktop\compile-speech.ps1
.venv\Scripts\python desktop\main.py
```

The PySide6 panel owns a worker thread for each request. `desktop/engine.py` hosts the existing Python `Session`. The native worker in `clients/windows/src/bin/freefall-worker.rs` uses the shared Rust client and Windows backends. It opens no server. Commands arrive as newline-delimited JSON through stdin. Each stdout packet has a type byte (J for JSON, B for media), a little-endian 32-bit size and a payload. A closed pipe stops the worker. Confirmations resolve a single pending request in the brain, never a session-wide approval.

## Required checks

```powershell
.venv\Scripts\python -m pytest desktop
.venv\Scripts\python -m pytest tests
.venv\Scripts\python desktop\main.py --self-test
cargo test --locked --manifest-path clients/Cargo.toml -p freefall-client-core -p freefall-windows --lib
cargo fmt --manifest-path clients/Cargo.toml --all -- --check
uvx ruff@0.17.6 check desktop
uvx ruff@0.17.6 format --check desktop
.venv\Scripts\python scripts\ci\gate.py workflows
```

The Windows desktop workflow builds a disposable fixture window and runs the opt-in tests in `desktop/test_fixture.py`. It verifies masked password pixels, Background typing and presses, Guide drawings, and recording and replay of a Windows button routine. It uses a scripted model and checks the consent dialog's process, mode, provider and unique target before simulating Yes. Only set `FREEFALL_DESKTOP_FIXTURE=1` on an isolated test desktop. The fixture uses `--background-only` to avoid activation. The consent dialog still appears, so do not type, paste, or use that desktop during a test. Confirm the fixture name, mode and owner PID before any automated consent, and keep field contents out of exceptions.

For the optional Windows dictation round trip, install the English desktop speech pack, set `FREEFALL_SPEECH_FIXTURE=1` for the test process and run `python -m pytest desktop/test_windows_services.py` from the virtual environment. This test routes a synthesized sentence through a memory stream to the speech helper. It never records microphone audio or plays audio through speakers.

Use mock providers and fixture frames for automated regressions. The default suite must never require real credentials, act on the developer's apps, or send screen or audio data to providers. For native changes, run the opt-in `e2e_windows` tests in the existing CI job or on a disposable Windows desktop. Those tests capture and inject real input. Never enable them on a desktop someone is using. Run each case in a separate process as in `.github/workflows/ci.yml`.

For UI changes check 100%, 150% and 200% scaling, keyboard navigation, small screens and mixed-DPI displays. Check cancellation during planning, typing, permission prompts and microphone use. Check an unplugged mic, a closed target and missing keys. Record which cases and devices you actually tested.

## Review and releases

- Keep each pull request focused and include the problem, user-visible effect, tests and remaining limitations. Add a failing regression before a bug fix. Update docs with behavior changes.
- Default to Dry-run. Keep demo data synthetic. Never silently broaden a private capture, bypass the safety gate, weaken Esc/takeover, or treat timeout or dismissal as approval. Avoid shell-based launchers. Do not log prompts, credentials, frames, recordings or element values.
- Pin dependencies, include license notices, explain why the dependency is needed, and review lockfile changes. Keep workflow tokens read-only and pin third-party actions by full SHA.
- Require a maintainer review and passing checks before merging. Request independent review of changes to permissions, input, storage, updates, workflows or network destinations. Resolve review comments, then squash with a descriptive subject and preserve co-author credit.
- Repository administrators should configure protected main, required Windows desktop and upstream CI checks, private vulnerability reporting and actual maintainer handles in CODEOWNERS when publishing. These settings require a hosted repository.
- Bump the desktop version in the build and installer tests together. Run `.\desktop\build.ps1` and `.\desktop\check-install.ps1` on a clean Windows account. The latter installs and removes the MSI. Inspect notices, verify the ZIP on a clean machine and disclose signature status. Desktop CI builds artifacts for review. It does not publish releases. Keep upstream's version and installer identity separate.
