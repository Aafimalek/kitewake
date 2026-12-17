//! One desktop task. No TCP listener. Stdin is newline-delimited brain JSON.
//! Stdout carries a type byte, little-endian length and JSON or binary payload.
//! Closing stdin stops the session even if the UI dies during a model call.
use freefall_client_core::transport::{Incoming, Transport};
use freefall_client_core::{Client, ClientConfig, fakes, protocol::Mode, session::UserMonitor};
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
    let message = HSTRING::from(format!(
        "Share {scope} with {model} for this task?\n\n{effect}\n\nHide sensitive information first. Press Esc twice to stop. Esc may not work in administrator windows."
    ));
    // SAFETY: constant caption and owned UTF-16 text live through this modal call.
    let answer = unsafe {
        MessageBoxW(
            None,
            &message,
            w!("Freefall • Allow this task?"),
            MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING | MB_SETFOREGROUND | MB_TOPMOST,
        )
    };
    if answer != IDYES {
        return Err("Permission declined.".into());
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

fn run() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [mode, target, model, screen @ ..] = args.as_slice() else {
        return Err("Start from Freefall.".into());
    };
    let mut cfg = ClientConfig::new(freefall_windows::CLIENT_NAME);
    cfg.mode = Mode::parse(mode).ok_or("Unknown mode")?;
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
    let mut frame = None;
    while !closed.load(Ordering::Acquire) {
        client.poll_user()?;
        if client.stopped() {
            break;
        }
        if frame.is_none_or(|t: Instant| t.elapsed() >= Duration::from_millis(350)) {
            if !client.capture_once()? {
                return Err("Capture stopped. Check that the selected app is still visible.".into());
            }
            frame = Some(Instant::now());
        }
        client.pump(Duration::from_millis(40))?;
    }
    Ok(()) // Client::drop releases held keys and buttons on every exit.
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
