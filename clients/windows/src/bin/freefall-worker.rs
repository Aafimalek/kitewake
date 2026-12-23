//! One desktop task. No TCP listener. Stdin is newline-delimited brain JSON.
//! Stdout carries a type byte, little-endian length and JSON or binary payload.
//! Closing stdin stops the session even if the UI dies during a model call.
use freefall_client_core::plan::Speed;
use freefall_client_core::protocol::{CommandResult, Mode};
use freefall_client_core::safety::{Decision, PointerTolerance, TalkChord};
use freefall_client_core::transport::{Incoming, Transport};
use freefall_client_core::{Client, ClientConfig, fakes, session::UserMonitor};
use std::io::{self, BufRead, Write};
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
    mpsc,
};
use std::time::{Duration, Instant};

struct Pipe(mpsc::Receiver<String>);

fn packet(tag: u8, bytes: &[u8]) -> Result<(), String> {
    let mut out = io::stdout().lock();
    let len = u32::try_from(bytes.len()).map_err(|_| "frame too large")?;
    out.write_all(&[tag])
        .and_then(|_| out.write_all(&len.to_le_bytes()))
        .and_then(|_| out.write_all(bytes))
        .and_then(|_| out.flush())
        .map_err(|e| e.to_string())
}

impl Transport for Pipe {
    fn send_text(&mut self, text: String) -> Result<(), String> {
        packet(b'J', text.as_bytes())
    }
    fn send_binary(&mut self, bytes: Vec<u8>) -> Result<(), String> {
        packet(b'B', &bytes)
    }
    fn recv(&mut self, timeout: Duration) -> Result<Option<Incoming>, String> {
        match self.0.recv_timeout(timeout) {
            Ok(text) => Ok(Some(Incoming::Text(text))),
            Err(mpsc::RecvTimeoutError::Timeout) => Ok(None),
            Err(_) => Ok(Some(Incoming::Closed)),
        }
    }
}

#[cfg(any(windows, test))]
fn granted(requested: Option<&str>, saved: Option<&str>) -> bool {
    matches!(requested, Some("Open commands only" | "All tasks")) && saved == requested
}

#[cfg(windows)]
fn saved_access() -> Option<String> {
    use windows::Win32::System::Registry::{HKEY_CURRENT_USER, RRF_RT_REG_SZ, RegGetValueW};
    use windows::core::w;

    // Read the same per-user QSettings value as Settings > Safety. A worker
    // launch alone cannot grant access, and a missing or invalid value asks.
    let mut value = [0u16; 32];
    let mut bytes = size_of_val(&value) as u32;
    // SAFETY: bytes is the writable size of value. RegGetValueW includes the terminator.
    unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            w!(r"Software\FreefallWindows\Desktop"),
            w!("task_access"),
            RRF_RT_REG_SZ,
            None,
            Some(value.as_mut_ptr().cast()),
            Some(&mut bytes),
        )
        .ok()
        .ok()?;
    }
    String::from_utf16(value[..bytes as usize / 2].strip_suffix(&[0])?).ok()
}

#[cfg(windows)]
fn desktop(
    cfg: &mut ClientConfig,
    name: &str,
    model: &str,
    screen: &str,
) -> Result<(freefall_client_core::backend::Backends, UserMonitor), String> {
    use freefall_client_core::privacy;
    use freefall_windows::win;
    use windows::Win32::UI::WindowsAndMessaging::*;
    use windows::core::{HSTRING, w};

    win::init()?;
    let effect = match cfg.mode {
        Mode::Drive => "DRIVE will move your real pointer, click and type. Keep the intended app in front.",
        Mode::Background if name.is_empty() => return Err("Choose an app for Background.".into()),
        Mode::Background => "BACKGROUND can change this app without moving your pointer.",
        Mode::Guide | Mode::DryRun => "No mouse or keyboard input will be posted.",
    };
    let scope = if name.is_empty() {
        if screen.is_empty() {
            "the primary screen".to_owned()
        } else {
            format!("display {screen} (left, top, width, height)")
        }
    } else {
        format!("the visible windows and accessibility information of {name}")
    };
    let access = std::env::var("KITEWAKE_TASK_ACCESS").ok();
    if !granted(access.as_deref(), saved_access().as_deref()) {
        let message = HSTRING::from(format!(
            "Share {scope} with {model} for this task?\n\n{effect}\n\nHide sensitive information first. Press Esc twice to stop. Esc may not work in administrator windows.\n\nChange task access in Settings > Safety."
        ));
        // SAFETY: constant caption and owned UTF-16 text live through this modal call.
        let answer = unsafe {
            MessageBoxW(
                None,
                &message,
                w!("Kitewake • Allow this task?"),
                MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING | MB_SETFOREGROUND | MB_TOPMOST,
            )
        };
        if answer != IDYES {
            return Err("Permission declined.".into());
        }
    }
    cfg.drive_consent = cfg.mode == Mode::Drive;
    let target = if name.is_empty() {
        None
    } else {
        Some(win::find_target(name).map_err(|_| "App unavailable. Choose a visible, non-minimized app.")?)
    };
    let b = win::backends(target, cfg.mode == Mode::Background)?;
    if let Some(binding) = target {
        let display = privacy::private_display(binding, &b.capture.displays(), &b.capture.windows())
            .ok_or("No visible window for that app.")?;
        cfg.scope = privacy::CaptureScope::Private {
            display,
            binding,
            name: name.to_owned(),
        };
    }
    if target.is_none() && !screen.is_empty() {
        let display = b
            .capture
            .displays()
            .into_iter()
            .find(|d| format!("{},{},{},{}", d.origin[0], d.origin[1], d.width_pt, d.height_pt) == screen)
            .ok_or("Display layout changed. Select the screen again.")?;
        cfg.scope = privacy::CaptureScope::FullScreen { display: display.id };
    }
    let monitor = win::monitor::Monitor::start()?;
    Ok((b, Box::new(move || monitor.drain())))
}

#[cfg(not(windows))]
fn desktop(
    _: &mut ClientConfig,
    _: &str,
    _: &str,
    _: &str,
) -> Result<(freefall_client_core::backend::Backends, UserMonitor), String> {
    Err("Windows required".into())
}

/// The task's settings, from optional flags anywhere among the positional
/// arguments: `--pointer sensitive|standard|assistive` (how much pointer
/// motion takes over), `--speed careful|normal|fast` (Careful glides the
/// pointer) and `--talk MODS,VK` (the push-to-talk shortcut the desktop
/// registered, whose keys are no takeover; [`TalkChord`]). Absent, they are
/// Standard, Normal and none, as before the flags. An unknown flag, a
/// missing or unknown value, or a flag given twice refuses to start.
/// Returns the positional arguments.
fn options(args: Vec<String>) -> Result<Options, String> {
    fn set<T>(
        slot: &mut Option<T>,
        flag: &str,
        value: Option<String>,
        parse: fn(&str) -> Option<T>,
    ) -> Result<(), String> {
        if slot.is_some() {
            return Err(format!("{flag} given twice"));
        }
        let value = value.ok_or_else(|| format!("{flag} needs a value"))?;
        *slot = Some(parse(&value).ok_or_else(|| format!("Unknown {flag} value {value:?}"))?);
        Ok(())
    }
    let (mut pointer, mut speed, mut talk, mut positional) = (None, None, None, Vec::new());
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--pointer" => set(&mut pointer, "--pointer", args.next(), PointerTolerance::parse)?,
            "--speed" => set(&mut speed, "--speed", args.next(), Speed::parse)?,
            "--talk" => set(&mut talk, "--talk", args.next(), TalkChord::parse)?,
            // Everything after `--` is positional: a target app may be named like a flag.
            "--" => positional.extend(args.by_ref()),
            flag if flag.starts_with("--") => return Err(format!("Unknown option {flag}")),
            _ => positional.push(arg),
        }
    }
    Ok((positional, pointer.unwrap_or_default(), speed.unwrap_or_default(), talk))
}

/// The positional arguments, pointer tolerance, speed and talk chord.
type Options = (Vec<String>, PointerTolerance, Speed, Option<TalkChord>);

const POLL: Duration = Duration::from_millis(40);

struct FrameSchedule {
    regular: Instant,
    next: Instant,
    expedited: bool,
}

impl FrameSchedule {
    fn new(now: Instant) -> Self {
        Self {
            regular: now,
            next: now,
            expedited: false,
        }
    }

    fn due(&self, now: Instant) -> bool {
        now >= self.next
    }

    fn captured(&mut self, now: Instant) {
        // Keep the regular deadline for apps that paint too late for the early frame.
        if now >= self.regular {
            self.regular = now + Duration::from_millis(350);
            self.expedited = false;
        }
        self.next = self.regular;
    }

    fn after_pump(&mut self, at: Instant, results: &[CommandResult]) {
        // Give the app one poll to paint. At most one extra frame per interval.
        let acted = |r: &CommandResult| {
            let via = r.observed.as_ref().and_then(|v| v["via"].as_str());
            r.ok && !matches!(via, None | Some("noop" | "dry-run"))
        };
        if !self.expedited && at + POLL * 2 < self.regular && results.iter().any(acted) {
            self.next = at + POLL;
            self.expedited = true;
        }
    }
}

fn run() -> Result<(), String> {
    let (args, pointer, speed, talk) = options(std::env::args().skip(1).collect())?;
    let [mode, target, model, screen @ ..] = args.as_slice() else {
        return Err("Start from Kitewake.".into());
    };
    let mut cfg = ClientConfig::new(freefall_windows::CLIENT_NAME);
    cfg.mode = Mode::parse(mode).ok_or("Unknown mode")?;
    cfg.pointer = pointer;
    cfg.speed = speed;
    cfg.talk = talk;
    let (backends, monitor): (_, UserMonitor) = if model == "fake:demo" {
        if cfg.mode != Mode::DryRun {
            return Err("Demo requires Dry-run".into());
        }
        (fakes::backends(None).0, Box::new(Vec::new))
    } else {
        desktop(&mut cfg, target, model, screen.first().map_or("", String::as_str))?
    };
    let (tx, rx) = mpsc::sync_channel(32);
    let closed = Arc::new(AtomicBool::new(false));
    let eof = closed.clone();
    std::thread::spawn(move || {
        for line in io::stdin().lock().lines().map_while(Result::ok) {
            if tx.send(line).is_err() {
                break;
            }
        }
        #[cfg(windows)]
        freefall_windows::win::monitor::disconnected();
        eof.store(true, Ordering::Release);
    });
    let mut client = Client::new(cfg, Pipe(rx), backends);
    client.set_user_monitor(monitor);
    client.start(Duration::from_secs(10))?;
    let mut frames = FrameSchedule::new(Instant::now());
    while !closed.load(Ordering::Acquire) {
        if client.poll_user()? != Decision::Ignore {
            frames.next = frames.regular;
        }
        if client.stopped() {
            break;
        }
        if frames.due(Instant::now()) {
            // An app that does not respond may again; the session gives it a minute.
            if !client.capture_once()? && !client.app_busy() {
                return Err("Capture stopped. Check that the selected app is still visible.".into());
            }
            frames.captured(Instant::now());
        }
        let before = client.results.len();
        client.pump(POLL)?;
        if client.results.len() > before {
            frames.after_pump(Instant::now(), &client.results[before..]);
        }
    }
    Ok(()) // Client::drop releases held keys and buttons on every exit.
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_posted_input_gets_one_extra_frame_before_the_regular_capture() {
        use freefall_client_core::privacy::{CaptureScope, TargetBinding};
        use freefall_client_core::transport::mem_pair;

        for mode in [Mode::Drive, Mode::Background, Mode::DryRun, Mode::Guide] {
            let (worker, mut brain) = mem_pair();
            let binding = TargetBinding { pid: 42, start_time: 1 };
            let (backends, fake) = fakes::backends(Some(binding));
            let mut cfg = ClientConfig::new("test");
            cfg.mode = mode;
            cfg.drive_consent = mode == Mode::Drive;
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding,
                name: "Fixture".into(),
            };
            let mut client = Client::new(cfg, worker, backends);
            let start = Instant::now();
            let mut frames = FrameSchedule::new(start);
            assert!(frames.due(start));
            assert!(client.capture_once().unwrap());
            frames.captured(start);
            brain
                .send_text(
                    r#"{"type":"computer.commands","data":{"cmds":[
            {"cmd_id":"stale","line":"click 80 60","frame_seq":99},
            {"cmd_id":"wait","line":"wait 0"},
            {"cmd_id":"1","line":"click 80 60","frame_seq":1},
            {"cmd_id":"2","line":"press tab","frame_seq":1}
        ]}}"#
                        .into(),
                )
                .unwrap();
            client.pump(Duration::ZERO).unwrap();
            assert_eq!(client.results.len(), 4);
            assert!(!client.results[0].ok && client.results[1].ok);
            frames.after_pump(start, &client.results[..2]);
            let acted = start + Duration::from_millis(100);
            frames.after_pump(acted, &client.results[2..3]);
            assert!(!frames.due(acted));
            assert_eq!(fake.posted.borrow().is_empty(), mode.posts_nothing());
            assert_eq!(frames.due(acted + POLL), !mode.posts_nothing());
            if !mode.posts_nothing() {
                frames.captured(acted + POLL);
            }
            frames.after_pump(acted + POLL * 2, &client.results[3..]);
            assert!(!frames.due(acted + POLL * 3));
            assert!(frames.due(start + Duration::from_millis(350)));
        }
    }

    #[test]
    fn only_a_matching_saved_grant_can_replace_the_task_dialog() {
        for access in ["Open commands only", "All tasks"] {
            assert!(granted(Some(access), Some(access)));
            assert!(!granted(Some(access), None));
            assert!(!granted(None, Some(access)));
            assert!(!granted(Some(access), Some("Ask every time")));
        }
        assert!(!granted(Some("All tasks"), Some("Open commands only")));
        assert!(!granted(Some("unknown"), Some("unknown")));
        assert!(!granted(None, None));
    }

    fn parse(args: &[&str]) -> Result<Options, String> {
        options(args.iter().map(|a| a.to_string()).collect())
    }

    #[test]
    fn without_flags_the_worker_keeps_its_settings_and_arguments() {
        let (rest, pointer, speed, talk) = parse(&["drive", "", "gpt", ""]).unwrap();
        assert_eq!(rest, ["drive", "", "gpt", ""]);
        assert_eq!(
            (pointer, speed, talk),
            (PointerTolerance::Standard, Speed::Normal, None)
        );
    }

    #[test]
    fn the_flags_go_anywhere_among_the_arguments() {
        let args = [
            "--speed",
            "careful",
            "drive",
            "Notepad",
            "gpt",
            "--pointer",
            "assistive",
            "0,0,1920,1080",
            "--talk",
            "2,32",
        ];
        let (rest, pointer, speed, talk) = parse(&args).unwrap();
        assert_eq!(rest, ["drive", "Notepad", "gpt", "0,0,1920,1080"]);
        assert_eq!((pointer, speed), (PointerTolerance::Assistive, Speed::Careful));
        assert_eq!(talk, TalkChord::parse("2,32"));
        assert!(talk.is_some());
        // A screen left of the primary display starts with one dash only.
        let (rest, ..) = parse(&["drive", "", "gpt", "-1920,0,1920,1080", "--speed", "fast"]).unwrap();
        assert_eq!(rest[3], "-1920,0,1920,1080");
    }

    #[test]
    fn after_a_double_dash_every_argument_is_positional() {
        let args = ["--speed", "fast", "--", "drive", "--pointer", "gpt", ""];
        let (rest, pointer, speed, _) = parse(&args).unwrap();
        assert_eq!(rest, ["drive", "--pointer", "gpt", ""]);
        assert_eq!((pointer, speed), (PointerTolerance::Standard, Speed::Fast));
    }

    #[test]
    fn an_unknown_flag_or_value_refuses_to_start() {
        for (args, error) in [
            (&["drive", "--speed", "slow"][..], r#"Unknown --speed value "slow""#),
            (
                &["--pointer", "Standard", "drive"],
                r#"Unknown --pointer value "Standard""#,
            ),
            (&["drive", "--speed"], "--speed needs a value"),
            (&["--speed", "fast", "--speed", "careful"], "--speed given twice"),
            (&["drive", "--glide", "on"], "Unknown option --glide"),
            (
                &["--talk", "Ctrl + Space", "drive"],
                r#"Unknown --talk value "Ctrl + Space""#,
            ),
            (&["--talk", "2,27", "drive"], r#"Unknown --talk value "2,27""#),
            (&["--talk", "2,32", "--talk", "0,120"], "--talk given twice"),
        ] {
            assert_eq!(parse(args).unwrap_err(), error, "{args:?}");
        }
    }
}
