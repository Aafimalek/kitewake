//! End to end on a real Windows desktop (the windows-latest runner): the real
//! backends against the Win32 fixture app and the real brain with a scripted
//! fake model. Private mode, background mode: the client reads the fixture's
//! UI Automation tree, the scripted planner types into the Name field and
//! presses the button by element number, and the fixture reports the press.
//! Also: a full-screen frame, and the hooks seeing Esc twice.
//!
//! These inject input and capture the screen, so they only run when
//! FREEFALL_WINDOWS_E2E=1 (CI sets it); elsewhere they return at once. With
//! it set, the Private-mode test needs FREEFALL_PYTHON pointing at a Python
//! with the brain installed, and fails without it rather than skipping.
#![cfg(windows)]

use std::cell::RefCell;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::rc::Rc;
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Accessibility, AxAction, Capture, Frame};
use freefall_client_core::privacy::{self, AxNode, CapturePlan, CaptureScope, TargetBinding, WindowInfo};
use freefall_client_core::protocol::{AxElement, BrainEvent, DisplayInfo, Mode};
use freefall_client_core::safety::{Decision, InputArbiter};
use freefall_client_core::transport::WsTransport;
use freefall_client_core::{Client, ClientConfig};
use freefall_windows::{CLIENT_NAME, win};

const SECRET: &str = "fixture-secret-7f3a";

fn enabled() -> bool {
    if std::env::var("FREEFALL_WINDOWS_E2E").as_deref() != Ok("1") {
        eprintln!("skipped: set FREEFALL_WINDOWS_E2E=1 on a Windows desktop you can give to the test");
        return false;
    }
    true
}

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

struct Proc(Child);

impl Drop for Proc {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn lines(child: &mut Child) -> Receiver<String> {
    let (tx, rx) = channel();
    let out = child.stdout.take().unwrap();
    std::thread::spawn(move || {
        for line in BufReader::new(out).lines().map_while(Result::ok) {
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    rx
}

/// The real brain with the scripted fake model, reading its replies from `script`.
/// Only called once `enabled()`: with FREEFALL_WINDOWS_E2E=1 a missing
/// FREEFALL_PYTHON fails the test, so a CI step without it cannot pass by
/// skipping.
fn brain(script: &PathBuf) -> (Proc, String) {
    let python = std::env::var("FREEFALL_PYTHON")
        .expect("FREEFALL_WINDOWS_E2E=1 needs FREEFALL_PYTHON: a Python with the brain installed");
    let root = repo();
    let data = root.join(".scratch").join("fake-brain-windows");
    std::fs::create_dir_all(&data).unwrap();
    let mut child = Command::new(python)
        .arg(root.join("clients").join("scripts").join("fake_brain.py"))
        .args(["--provider", "fake:scripted", "--data-dir"])
        .arg(&data)
        .current_dir(&root)
        .env("FREEFALL_FAKE_SCRIPT_FILE", script)
        .env_remove("OPENAI_API_KEY")
        .env_remove("ANTHROPIC_API_KEY")
        .env_remove("GEMINI_API_KEY")
        .env_remove("OPENROUTER_API_KEY")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("start the fake brain");
    let rx = lines(&mut child);
    let line = rx
        .recv_timeout(Duration::from_secs(30))
        .expect("fake brain printed no port");
    let port = line
        .trim()
        .strip_prefix("PORT ")
        .unwrap_or_else(|| panic!("fake brain said {line:?}"))
        .to_string();
    (Proc(child), format!("ws://127.0.0.1:{port}/v1/session"))
}

struct Fixture {
    _proc: Proc,
    pid: u32,
    out: Receiver<String>,
}

fn fixture() -> Fixture {
    let mut child = Command::new(env!("CARGO_BIN_EXE_freefall-fixture"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("start the fixture");
    let out = lines(&mut child);
    let ready = out.recv_timeout(Duration::from_secs(10)).expect("fixture not ready");
    let pid = ready
        .strip_prefix("ready pid=")
        .and_then(|p| p.parse().ok())
        .unwrap_or_else(|| panic!("{ready:?}"));
    Fixture {
        _proc: Proc(child),
        pid,
        out,
    }
}

/// Records every tree the real backend returns.
struct RecordingAx {
    inner: Box<dyn Accessibility>,
    trees: Rc<RefCell<Vec<Vec<AxNode>>>>,
    reads: Rc<RefCell<Vec<TargetBinding>>>,
}

impl Accessibility for RecordingAx {
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.reads.borrow_mut().push(target);
        let t = self.inner.tree(target, region, frame)?;
        self.trees.borrow_mut().push(t.clone());
        Ok(t)
    }
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        self.inner.act(target, element, action)
    }
}

/// Owner, width and height of one captured frame, and the region it shows.
type FrameRecord = (Option<TargetBinding>, u32, u32, [f64; 4]);

/// Records the owner, size and region of every frame.
struct RecordingCapture {
    inner: Box<dyn Capture>,
    frames: Rc<RefCell<Vec<FrameRecord>>>,
}

impl Capture for RecordingCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.inner.displays()
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        self.inner.display_bounds(display)
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.inner.windows()
    }
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let f = self.inner.grab(display, plan)?;
        assert_eq!(&f.jpeg[..2], &[0xFF, 0xD8], "a JPEG");
        self.frames.borrow_mut().push((f.owner, f.width, f.height, plan.region));
        Ok(f)
    }
}

fn values(nodes: &[AxNode], out: &mut Vec<String>) {
    for n in nodes {
        out.extend(n.value.clone());
        out.extend(n.title.clone());
        out.extend(n.label.clone());
        values(&n.children, out);
    }
}

#[test]
fn private_background_session_types_and_presses_through_ui_automation() {
    if !enabled() {
        return;
    }
    let script = repo().join(".scratch").join("windows-e2e-script.txt");
    std::fs::create_dir_all(script.parent().unwrap()).unwrap();
    std::fs::write(&script, "done \"nothing yet\"\n").unwrap();
    let (_brain, url) = brain(&script);
    win::init().unwrap();
    let fx = fixture();

    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);

    // A Background session: focus-stealing UIA actions are refused (#747);
    // typing (SetValue) and pressing (Invoke) still run.
    let mut b = win::backends(Some(target), true).unwrap();
    let trees = Rc::new(RefCell::new(Vec::new()));
    let reads = Rc::new(RefCell::new(Vec::new()));
    let frames = Rc::new(RefCell::new(Vec::new()));
    b.ax = Box::new(RecordingAx {
        inner: b.ax,
        trees: trees.clone(),
        reads: reads.clone(),
    });
    b.capture = Box::new(RecordingCapture {
        inner: b.capture,
        frames: frames.clone(),
    });

    let mut cfg = ClientConfig::new(CLIENT_NAME);
    cfg.mode = Mode::Background;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: target,
        name: "freefall-fixture".into(),
    };
    assert_eq!(cfg.platform.as_deref(), Some("windows"));
    let t = WsTransport::connect(&url, Duration::from_secs(5)).unwrap();
    let mut c = Client::new(cfg, t, b);
    c.start(Duration::from_secs(10)).unwrap();
    assert!(c.capture_once().unwrap(), "first Private-mode frame: {:?}", c.log);

    // Number the elements exactly as the client did, then script the planner.
    let (owner, w, h, _) = *frames.borrow().last().unwrap();
    assert_eq!(owner, Some(target), "Private-mode frames come from the target only");
    let tree = trees.borrow().last().unwrap().clone();
    let (table, _) = privacy::element_table(&tree, target, [w, h]);
    let field = table
        .iter()
        .find(|e| e.role == "field")
        .unwrap_or_else(|| panic!("no field in {table:?}"));
    let button = table
        .iter()
        .find(|e| e.title.as_deref() == Some("Press me"))
        .unwrap_or_else(|| panic!("no button in {table:?}"));
    assert_eq!(
        table.iter().filter(|e| e.role == "field").count(),
        1,
        "the password field is never listed: {table:?}"
    );
    std::fs::write(
        &script,
        format!(
            "type #{} \"hello from freefall\"\npress #{}\ndone \"typed and pressed\"\n",
            field.n.unwrap(),
            button.n.unwrap()
        ),
    )
    .unwrap();

    c.send_text("fill in the name and press the button").unwrap();
    let deadline = Instant::now() + Duration::from_secs(40);
    let mut last = Instant::now();
    loop {
        assert!(
            Instant::now() < deadline,
            "task did not finish: {:?} {:?}",
            c.results,
            c.log
        );
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(100)).unwrap()
            && t.state == "done"
        {
            break;
        }
        if last.elapsed() > Duration::from_millis(500) {
            c.capture_once().unwrap();
            last = Instant::now();
        }
    }
    let via: Vec<String> = c
        .results
        .iter()
        .map(|r| r.observed.as_ref().map(|o| o["via"].to_string()).unwrap_or_default())
        .collect();
    assert!(c.results.iter().all(|r| r.ok), "{:?}", c.results);
    assert!(via.iter().any(|v| v.contains("ax-value")), "{via:?}");
    assert!(via.iter().any(|v| v.contains("ax-press")), "{via:?}");
    // The press read the real field again and found the typed text there.
    let result = |via: &str| {
        let mut found = c
            .results
            .iter()
            .filter_map(|r| r.observed.as_ref().map(|o| (&r.cmd_id, o)));
        found.find(|(_, o)| o["via"] == via).unwrap()
    };
    let (typed, _) = result("ax-value");
    let shown = result("ax-press").1["typed_shown"].as_array().cloned();
    assert_eq!(shown.unwrap_or_default(), [typed.as_str()], "{:?}", c.results);
    let pressed = fx
        .out
        .recv_timeout(Duration::from_secs(5))
        .expect("the fixture saw no press");
    assert_eq!(pressed, "pressed name=hello from freefall");

    // Privacy: the secret never left the client, nothing else was read.
    let mut seen = Vec::new();
    for t in trees.borrow().iter() {
        values(t, &mut seen);
    }
    assert!(
        !seen.iter().any(|v| v.contains(SECRET)),
        "the password field was read: {seen:?}"
    );
    assert!(reads.borrow().iter().all(|r| *r == target));
    assert!(frames.borrow().iter().all(|(o, ..)| *o == Some(target)));
}

#[test]
fn full_screen_capture_sends_the_primary_display() {
    if !enabled() {
        return;
    }
    // Each step is logged first, so a crash in native code names its call.
    eprintln!("capture e2e: backends");
    win::init().unwrap();
    let mut b = win::backends(None, false).unwrap();
    let bounds = b.capture.display_bounds(1).unwrap();
    eprintln!("capture e2e: display 1 is {bounds:?}, grabbing");
    let plan = privacy::plan_capture(&CaptureScope::FullScreen { display: 1 }, bounds, &[]).unwrap();
    let f = b.capture.grab(1, &plan).unwrap();
    eprintln!("capture e2e: frame {}x{}", f.width, f.height);
    assert_eq!(&f.jpeg[..2], &[0xFF, 0xD8]);
    assert_eq!(f.owner, None);
    assert!(f.width as f64 <= bounds[2] && f.width <= 1920 && f.height > 0);
}

#[test]
fn the_hooks_see_the_users_escape_twice_and_ignore_the_agents() {
    if !enabled() {
        return;
    }
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_KEYUP, SendInput, VK_ESCAPE,
    };
    let monitor = win::monitor::Monitor::start().unwrap();
    let esc = |extra: usize| {
        let key = |flags| INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VK_ESCAPE,
                    wScan: 0,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: extra,
                },
            },
        };
        let inputs = [key(KEYBD_EVENT_FLAGS(0)), key(KEYEVENTF_KEYUP)];
        // SAFETY: two initialized keyboard records.
        unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) };
        std::thread::sleep(Duration::from_millis(50));
    };
    // The agent's own Esc (tagged) twice: ignored.
    esc(freefall_windows::keys::EXTRA_INFO);
    esc(freefall_windows::keys::EXTRA_INFO);
    std::thread::sleep(Duration::from_millis(200));
    let mut a = InputArbiter::new();
    let decisions: Vec<Decision> = monitor.drain().into_iter().map(|e| a.observe(e, true)).collect();
    assert!(!decisions.is_empty(), "the hooks saw nothing");
    assert!(decisions.iter().all(|d| *d == Decision::Ignore), "{decisions:?}");
    // The same keys untagged (as if the user pressed them): Esc twice stops everything.
    esc(0);
    esc(0);
    std::thread::sleep(Duration::from_millis(200));
    let decisions: Vec<Decision> = monitor.drain().into_iter().map(|e| a.observe(e, true)).collect();
    assert!(decisions.contains(&Decision::KillAll), "{decisions:?}");
}

/// `open` in full-screen Drive on the runner's desktop: a folder and Notepad
/// (found in the Start menu list) come up; a typed program path runs nothing.
#[test]
fn drive_opens_a_folder_and_notepad_from_the_start_menu() {
    if !enabled() {
        return;
    }
    use freefall_client_core::backend::Opened;
    use freefall_windows::winlist::RawWindow;
    use windows::Win32::Foundation::{LPARAM, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{PostMessageW, WM_CLOSE};
    win::init().unwrap();
    let b = win::backends(None, false).unwrap();
    // Waits for a visible window `pick` accepts, then closes it.
    let close_when_shown = |what: &str, pick: &dyn Fn(&RawWindow) -> bool| {
        let deadline = Instant::now() + Duration::from_secs(15);
        loop {
            if let Some(w) = win::probe::raw_windows().into_iter().find(|w| w.visible && pick(w)) {
                // SAFETY: a window just listed; a stale handle only fails the post.
                let _ = unsafe { PostMessageW(Some(win::probe::hwnd(w.hwnd)), WM_CLOSE, WPARAM(0), LPARAM(0)) };
                return;
            }
            assert!(Instant::now() < deadline, "{what} showed no window");
            std::thread::sleep(Duration::from_millis(200));
        }
    };

    let name = format!("freefall-open-{}", std::process::id());
    let dir = std::env::temp_dir().join(&name);
    std::fs::create_dir_all(&dir).unwrap();
    assert_eq!(b.input.open(dir.to_str().unwrap()), Ok(Opened::Folder));
    close_when_shown("the folder", &|w| win::probe::title(w.hwnd).contains(&name));
    let _ = std::fs::remove_dir(&dir);

    let opened = b.input.open("Notepad").unwrap();
    assert!(matches!(opened, Opened::App(_)), "{opened:?}");
    close_when_shown("Notepad", &|w| {
        win::probe::image_path(w.pid).is_some_and(|p| p.to_lowercase().ends_with("notepad.exe"))
    });

    let typed = b.input.open(r"C:\Windows\System32\cmd.exe").unwrap_err();
    assert!(typed.starts_with("open_not_found"), "{typed}");
}

/// Drive mode is not reachable from the binary yet (runner.rs refuses it);
/// this drives the real input backend directly on the runner's desktop.
#[test]
fn drive_holds_are_tracked_released_and_kept_on_the_target() {
    if !enabled() {
        return;
    }
    use freefall_client_core::plan::PlannedEvent;
    use windows::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
    win::init().unwrap();
    let fx = fixture();
    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);
    let mut b = win::backends(Some(target), false).unwrap();
    // SAFETY: reads key state only.
    let lshift_down = || unsafe { GetAsyncKeyState(0xA0) } < 0;

    // Full screen drive: hold shift, then a second post is not blocked by
    // the agent's own shift (the modifier guard leaves it out).
    let hold = [PlannedEvent::KeyDown { key: "shift".into() }];
    assert_eq!(b.input.post(&hold, Mode::Drive, None).unwrap(), "hid-events");
    assert!(lshift_down());
    assert_eq!(b.input.held(), ["shift"]);
    assert!(
        b.input
            .post(&[PlannedEvent::Sleep { ms: 1 }], Mode::Drive, None)
            .is_ok(),
        "own hold is not the user's"
    );
    // Esc twice, takeover and exit all go through release_all.
    assert_eq!(b.input.release_all().unwrap(), ["shift"]);
    assert!(!lshift_down(), "shift is up again");
    assert!(b.input.held().is_empty());

    // Private mode drive: a point far outside the fixture's window is refused
    // before anything is sent (the fixture sits at 120,120, 440x200).
    let away = [
        PlannedEvent::MouseMove { x: 5.0, y: 5.0 },
        PlannedEvent::MouseDown {
            button: freefall_client_core::lines::Button::Left,
        },
    ];
    assert!(
        b.input
            .post(&away, Mode::Drive, Some(target))
            .unwrap_err()
            .contains("off_target_window")
    );
    assert!(b.input.held().is_empty(), "nothing went down");
}

/// A Drive drag goes out in steps the hooks see as the agent's own moves,
/// every step on the target, and leaves no button down.
#[test]
fn drive_drags_in_steps_over_the_target() {
    if !enabled() {
        return;
    }
    use freefall_client_core::plan::{self, Mapping};
    use freefall_client_core::safety::{EVENT_TAG, UserEventKind};
    use windows::Win32::Foundation::POINT;
    use windows::Win32::UI::WindowsAndMessaging::GetCursorPos;
    win::init().unwrap();
    let fx = fixture();
    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);
    let mut b = win::backends(Some(target), false).unwrap();
    let monitor = win::monitor::Monitor::start().unwrap();
    // Frame pixels are screen pixels here. The fixture sits at 120,120,
    // 440x200 and has no control below y 270: drag along that strip.
    let map = Mapping {
        region: [0.0, 0.0, 4000.0, 4000.0],
        frame: [4000, 4000],
    };
    let drag = |line: &str| plan::plan(&freefall_client_core::lines::parse(line).unwrap(), &map).unwrap();
    let events = drag("drag 140 295 540 295");
    assert_eq!(b.input.post(&events, Mode::Drive, Some(target)).unwrap(), "hid-events");
    assert!(b.input.held().is_empty(), "the button is up");
    std::thread::sleep(Duration::from_millis(200));
    let moves: Vec<[i32; 2]> = monitor
        .drain()
        .into_iter()
        .filter(|e| e.tag == EVENT_TAG)
        .filter_map(|e| match e.kind {
            UserEventKind::MouseMove { at } => at,
            _ => None,
        })
        .collect();
    assert!(moves.len() >= 9, "start and eight steps: {moves:?}");
    assert!(moves.windows(2).all(|p| p[1][0] >= p[0][0]), "{moves:?}");
    assert!(moves.iter().all(|p| (p[1] - 295).abs() <= 1), "{moves:?}");
    let mut cursor = POINT::default();
    // SAFETY: a plain read into a local.
    unsafe { GetCursorPos(&mut cursor) }.unwrap();
    assert!((cursor.x - 540).abs() <= 1 && (cursor.y - 295).abs() <= 1, "{cursor:?}");

    // A drag whose end leaves the fixture is refused before anything is sent.
    assert!(
        b.input
            .post(&drag("drag 140 295 900 295"), Mode::Drive, Some(target))
            .unwrap_err()
            .contains("off_target_window")
    );
    assert!(b.input.held().is_empty());
}

/// The real hooks feed the session: an untagged key while the model is
/// thinking (no command yet) takes over; the agent's own tagged key does not.
#[test]
fn a_key_while_the_model_thinks_takes_over_through_the_hooks() {
    if !enabled() {
        return;
    }
    use freefall_client_core::fakes;
    use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_KEYUP, SendInput, VK_F24,
    };
    win::init().unwrap();
    let monitor = win::monitor::Monitor::start().unwrap();
    // F24: a key no app on the runner acts on.
    let f24 = |extra: usize| {
        let key = |flags| INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VK_F24,
                    wScan: 0,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: extra,
                },
            },
        };
        let inputs = [key(KEYBD_EVENT_FLAGS(0)), key(KEYEVENTF_KEYUP)];
        // SAFETY: two initialized keyboard records.
        unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) };
        std::thread::sleep(Duration::from_millis(200));
    };
    let say = |brain: &mut MemTransport, kind: &str, data: &str| {
        let env = format!(r#"{{"type":"{kind}","id":"evt_b","session":"s_1","ts":1.0,"data":{data}}}"#);
        brain.send_text(env).unwrap();
    };
    let (client_end, mut brain) = mem_pair();
    say(
        &mut brain,
        "session.created",
        r#"{"session":"s_1","brain":"freefall/0.2"}"#,
    );
    let mut cfg = ClientConfig::new(CLIENT_NAME);
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    let mut c = Client::new(cfg, client_end, fakes::backends(None).0);
    c.set_user_monitor(Box::new(move || monitor.drain()));
    c.start(Duration::from_secs(5)).unwrap();
    say(&mut brain, "computer.label.updated", r#"{"label":"Thinking"}"#);
    c.pump(Duration::from_millis(200)).unwrap();
    f24(freefall_windows::keys::EXTRA_INFO);
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore, "the agent's own key");
    f24(0);
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt, "the user's key");
    let nack = loop {
        match brain.recv(Duration::from_secs(2)).unwrap().expect("no NACK") {
            Incoming::Text(t) if t.contains("computer.input.nack") => break t,
            _ => continue,
        }
    };
    for part in [r#""scope":"user-input""#, r#""cmd_ids":[]"#, r#""released":[]"#] {
        assert!(nack.contains(part), "{nack}");
    }
}

/// The focused element as UI Automation and its own window show it: its
/// value, its selection (EM_GETSEL), and a line about both for failure
/// messages.
fn focused() -> (Option<String>, Option<(usize, usize)>, String) {
    use windows::Win32::Foundation::{LPARAM, WPARAM};
    use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
    use windows::Win32::UI::Accessibility::{
        CUIAutomation, IUIAutomation, IUIAutomationTextPattern, IUIAutomationValuePattern, UIA_TextPatternId,
        UIA_ValuePatternId,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindowThreadProcessId, SMTO_ABORTIFHUNG, SendMessageTimeoutW,
    };
    // SAFETY: reads only; COM is initialized by win::init.
    unsafe {
        let mut front = 0;
        GetWindowThreadProcessId(GetForegroundWindow(), Some(&mut front));
        let uia: IUIAutomation = match CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) {
            Ok(u) => u,
            Err(e) => return (None, None, format!("foreground pid {front}; no UIA: {e}")),
        };
        let e = match uia.GetFocusedElement() {
            Ok(e) => e,
            Err(err) => return (None, None, format!("foreground pid {front}; nothing focused: {err}")),
        };
        let value = e
            .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            .and_then(|p| p.CurrentValue())
            .map(|v| String::from_utf16_lossy(&v))
            .ok();
        let mut packed = 0;
        let sel = e.CurrentNativeWindowHandle().ok().and_then(|hwnd| {
            let sent = SendMessageTimeoutW(
                hwnd,
                0x00B0,
                WPARAM(0),
                LPARAM(0),
                SMTO_ABORTIFHUNG,
                500,
                Some(&mut packed),
            );
            (sent.0 != 0).then_some((packed & 0xFFFF, (packed >> 16) & 0xFFFF))
        });
        let report = format!(
            "foreground pid {front}; focus pid {:?} class {:?} keyboard {:?}; text pattern {}; value of {:?} characters; selection {sel:?}",
            e.CurrentProcessId(),
            e.CurrentClassName().map(|s| String::from_utf16_lossy(&s)),
            e.CurrentHasKeyboardFocus().map(|b| b.as_bool()),
            e.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                .is_ok(),
            value.as_ref().map(|v| v.chars().count()),
        );
        (value, sel, report)
    }
}

/// Waits up to 5 s for the focused field to show `done`: typed keys reach it
/// after SendInput returns.
fn wait_for(what: &str, done: impl Fn(&Option<String>, Option<(usize, usize)>) -> bool) {
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        let (value, sel, report) = focused();
        if done(&value, sel) {
            return;
        }
        assert!(Instant::now() < deadline, "{what}: {report}");
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// The window of the focused element, a message to it, and the test's own
/// setup of a classic edit control's text.
mod edit {
    use windows::Win32::Foundation::{HWND, LPARAM, WPARAM};
    use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
    use windows::Win32::UI::Accessibility::{CUIAutomation, IUIAutomation};
    use windows::Win32::UI::WindowsAndMessaging::{SMTO_ABORTIFHUNG, SendMessageTimeoutW};

    pub fn focused() -> HWND {
        // SAFETY: reads only; COM is initialized by win::init.
        unsafe {
            let uia: IUIAutomation = CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).unwrap();
            uia.GetFocusedElement().unwrap().CurrentNativeWindowHandle().unwrap()
        }
    }

    fn send(hwnd: HWND, msg: u32, lparam: isize) -> usize {
        let mut result = 0;
        // SAFETY: WM_SETTEXT's string outlives the call and is copied across
        // processes by the system; the other messages carry no pointers.
        let sent = unsafe {
            SendMessageTimeoutW(
                hwnd,
                msg,
                WPARAM(0),
                LPARAM(lparam),
                SMTO_ABORTIFHUNG,
                2000,
                Some(&mut result),
            )
        };
        assert_ne!(sent.0, 0, "message {msg:#x} timed out");
        result
    }

    /// WM_SETTEXT, as the test's setup, not through Freefall.
    pub fn set(hwnd: HWND, text: &str) {
        let wide: Vec<u16> = text.encode_utf16().chain([0]).collect();
        send(hwnd, 0x000C, wide.as_ptr() as isize);
    }

    /// WM_GETTEXTLENGTH.
    pub fn len(hwnd: HWND) -> usize {
        send(hwnd, 0x000E, 0)
    }
}

/// `type #N` of a 1,000-character line through UI Automation against the
/// same line typed as keys, on the fixture's focused Name field in Private
/// Drive: each insert lands at the caret and leaves the caret after it, and
/// a field longer than UI Automation reads is never written. Prints the
/// times (CI runs with --nocapture).
#[test]
fn drive_inserts_a_long_line_at_the_caret_much_faster_than_typing_it() {
    if !enabled() {
        return;
    }
    use freefall_client_core::backend::Backends;
    use freefall_client_core::lines::Button;
    use freefall_client_core::plan::PlannedEvent;
    win::init().unwrap();
    let fx = fixture();
    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);
    let mut b = win::backends(Some(target), false).unwrap();
    // Frame pixels are screen pixels here.
    let frame = [4000, 4000];
    let tree = b.ax.tree(target, [0.0, 0.0, 4000.0, 4000.0], frame).unwrap();
    let (table, _) = privacy::element_table(&tree, target, frame);
    let field = table.iter().find(|e| e.role == "field").cloned().unwrap();
    let button = table
        .iter()
        .find(|e| e.title.as_deref() == Some("Press me"))
        .cloned()
        .unwrap();
    let insert = |b: &mut Backends, text: &str| {
        let t = Instant::now();
        let via =
            b.ax.act(target, &field, &AxAction::Insert(text.into()))
                .unwrap_or_else(|e| panic!("insert of {} characters: {e}; {}", text.len(), focused().2));
        (via, t.elapsed())
    };
    let key = |b: &mut Backends, k: &str| {
        let events = [
            PlannedEvent::KeyDown { key: k.into() },
            PlannedEvent::KeyUp { key: k.into() },
        ];
        b.input.post(&events, Mode::Drive, Some(target)).unwrap();
    };

    // Click into the field: the fixture comes to the front with a caret there.
    let (x, y) = ((field.x + field.w / 2) as f64, (field.y + field.h / 2) as f64);
    let click = [
        PlannedEvent::MouseMove { x, y },
        PlannedEvent::MouseDown { button: Button::Left },
        PlannedEvent::MouseUp { button: Button::Left },
    ];
    b.input.post(&click, Mode::Drive, Some(target)).unwrap();
    wait_for("the click focuses the Name field", |_, sel| sel == Some((0, 0)));

    let window = edit::focused();

    // Five runs, each into the emptied field, so each writes 1,000 characters.
    let line: String = "0123456789".repeat(100);
    let mut uia = Vec::new();
    for _ in 0..5 {
        edit::set(window, "");
        let (via, took) = insert(&mut b, &line);
        assert_eq!(via, "ax-insert", "the focused field took the line at its caret");
        uia.push(took.as_millis());
    }
    // Three characters: what an insert costs apart from its length. The
    // caret went back after the line, so they follow it.
    let (via, short) = insert(&mut b, "XYZ");
    assert_eq!(via, "ax-insert");
    // One run of keys: 999 pauses of TYPE_GAP_MS set its floor at 14,985 ms.
    let keys = Instant::now();
    let typed = [PlannedEvent::Unicode { text: line.clone() }];
    b.input.post(&typed, Mode::Drive, Some(target)).unwrap();
    let keys = keys.elapsed();
    wait_for("the typed line reaches the field", |value, _| {
        value.as_ref().is_some_and(|v| v.len() == 2003)
    });
    // A caret moved by keys: the insert goes there, not to the end.
    key(&mut b, "home");
    for _ in 0..5 {
        key(&mut b, "right");
    }
    wait_for("the caret moves after five characters", |_, sel| sel == Some((5, 5)));
    let (via, comma) = insert(&mut b, ",");
    assert_eq!(via, "ax-insert");
    eprintln!(
        "typing e2e: 1,000 characters through UI Automation in {uia:?} ms (3 characters in {} ms, 1 in {} ms); \
         as keys in {} ms, {:.1} ms a pause",
        short.as_millis(),
        comma.as_millis(),
        keys.as_millis(),
        keys.as_secs_f64() * 1000.0 / 999.0
    );

    assert_eq!(b.ax.act(target, &button, &AxAction::Press).unwrap(), "ax-press");
    let pressed = fx
        .out
        .recv_timeout(Duration::from_secs(5))
        .expect("the fixture saw no press");
    let want = format!("{},{}XYZ{line}", &line[..5], &line[5..]);
    assert_eq!(pressed, format!("pressed name={want}"));
    assert!(uia.iter().all(|ms| *ms < 2000), "{uia:?}");

    // UI Automation reads a classic edit control's value only up to 4,096
    // characters: a longer field is refused before anything is written.
    let long = "x".repeat(5000);
    edit::set(window, &long);
    let refused = b.ax.act(target, &field, &AxAction::Insert("y".into())).unwrap_err();
    eprintln!("typing e2e: into a 5,000-character field: {refused}");
    assert!(
        refused.starts_with("bad_command: the field holds 5000 characters"),
        "{refused}"
    );
    assert_eq!(edit::len(window), 5000, "nothing was written");
    // A write past what UI Automation reads back cannot be confirmed.
    edit::set(window, "");
    let wrote = b.ax.act(target, &field, &AxAction::Insert(long.clone()));
    eprintln!(
        "typing e2e: writing 5,000 characters: {wrote:?}; the field holds {}",
        edit::len(window)
    );
    assert!(wrote.unwrap_err().starts_with("insert_unverified"));
}

/// Careful Drive through the session, in Private mode on the fixture: a
/// move from off its window jumps and says why, the next click glides in
/// steps the hooks see as the agent's own moves, every one on the fixture,
/// and a key from the user mid-glide takes over before the click.
#[test]
fn careful_drive_glides_on_the_target_and_a_user_key_takes_over_mid_glide() {
    if !enabled() {
        return;
    }
    use freefall_client_core::plan::{PlannedEvent, Speed};
    use freefall_client_core::safety::{EVENT_TAG, UserEventKind};
    use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
    use windows::Win32::Foundation::POINT;
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_KEYUP, SendInput, VK_F24,
    };
    use windows::Win32::UI::WindowsAndMessaging::GetCursorPos;
    win::init().unwrap();
    let fx = fixture();
    let deadline = Instant::now() + Duration::from_secs(10);
    let target = loop {
        match win::find_target("freefall-fixture") {
            Ok(t) => break t,
            Err(e) if Instant::now() > deadline => panic!("{e}"),
            Err(_) => std::thread::sleep(Duration::from_millis(100)),
        }
    };
    assert_eq!(target.pid, fx.pid);
    // Park the pointer off the fixture (at 120,120, 440x200) with the agent's own tag.
    let park = [PlannedEvent::MouseMove { x: 5.0, y: 5.0 }];
    let mut parker = win::backends(None, false).unwrap();
    parker.input.post(&park, Mode::Drive, None).unwrap();

    let monitor = win::monitor::Monitor::start().unwrap();
    let ours = Rc::new(RefCell::new(Vec::<[i32; 2]>::new()));
    let seen = ours.clone();
    let mut b = win::backends(Some(target), false).unwrap();
    let frames = Rc::new(RefCell::new(Vec::new()));
    b.capture = Box::new(RecordingCapture {
        inner: b.capture,
        frames: frames.clone(),
    });
    let (client_end, mut brain) = mem_pair();
    let say = |brain: &mut MemTransport, kind: &str, data: String| {
        let env = format!(r#"{{"type":"{kind}","id":"evt_b","session":"s_1","ts":1.0,"data":{data}}}"#);
        brain.send_text(env).unwrap();
    };
    say(
        &mut brain,
        "session.created",
        r#"{"session":"s_1","brain":"freefall/0.2"}"#.into(),
    );
    let mut cfg = ClientConfig::new(CLIENT_NAME);
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.speed = Speed::Careful;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: target,
        name: "freefall-fixture".into(),
    };
    let mut c = Client::new(cfg, client_end, b);
    c.set_user_monitor(Box::new(move || {
        let events = monitor.drain();
        seen.borrow_mut().extend(
            events
                .iter()
                .filter(|e| e.tag == EVENT_TAG)
                .filter_map(|e| match e.kind {
                    UserEventKind::MouseMove { at } => at,
                    _ => None,
                }),
        );
        events
    }));
    c.start(Duration::from_secs(5)).unwrap();
    assert!(c.capture_once().unwrap(), "{:?}", c.log);
    let (_, w, h, region) = *frames.borrow().last().unwrap();
    // Screen pixels to frame pixels. The fixture has no control below y 270.
    let px = |x: f64, y: f64| {
        (
            ((x - region[0]) * f64::from(w) / region[2]) as i64,
            ((y - region[1]) * f64::from(h) / region[3]) as i64,
        )
    };
    let (start, end) = (px(150.0, 295.0), px(540.0, 295.0));
    let run = |c: &mut Client<MemTransport>, brain: &mut MemTransport, id: &str, line: String| {
        let cmd = format!(r#"{{"cmd_id":"{id}","line":"{line}","frame_seq":1,"mode":"drive"}}"#);
        say(brain, "computer.commands", format!(r#"{{"cmds":[{cmd}]}}"#));
        c.pump(Duration::from_secs(2)).unwrap();
        // Everything the client said until it went quiet; frames are skipped.
        let mut out = Vec::new();
        loop {
            match brain.recv(Duration::from_millis(300)) {
                Ok(Some(Incoming::Text(t))) => out.push(t),
                Ok(Some(Incoming::Binary(_))) => continue,
                _ => break,
            }
        }
        out.join("\n")
    };

    let first = run(&mut c, &mut brain, "c1", format!("move {} {}", start.0, start.1));
    assert!(
        first.contains("jump: the glide would leave the target app's window"),
        "{first}"
    );
    ours.borrow_mut().clear();
    let second = run(&mut c, &mut brain, "c2", format!("click {} {}", end.0, end.1));
    assert!(second.contains(r#""ok":true"#) && !second.contains("glide"), "{second}");
    std::thread::sleep(Duration::from_millis(200));
    c.poll_user().unwrap();
    let moves = ours.borrow().clone();
    eprintln!(
        "glide e2e: {} moves from {:?} to {:?}",
        moves.len(),
        moves.first(),
        moves.last()
    );
    // 22 glide steps and the click's own move; the eased ends move less
    // than a pixel, so some of them may land on one point.
    assert!(moves.len() >= 10, "{moves:?}");
    assert!(moves.windows(2).all(|p| p[1][0] >= p[0][0]), "{moves:?}");
    assert!(
        moves
            .iter()
            .all(|p| (120..560).contains(&p[0]) && (120..320).contains(&p[1])),
        "{moves:?}"
    );

    // F24, a key no app on the runner acts on, pressed by the user mid-glide.
    let user_key = std::thread::spawn(|| {
        std::thread::sleep(Duration::from_millis(150));
        let key = |flags| INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VK_F24,
                    wScan: 0,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        };
        // SAFETY: two initialized keyboard records.
        unsafe {
            SendInput(
                &[key(KEYBD_EVENT_FLAGS(0)), key(KEYEVENTF_KEYUP)],
                size_of::<INPUT>() as i32,
            )
        };
    });
    let third = run(&mut c, &mut brain, "c3", format!("click {} {}", start.0, start.1));
    user_key.join().unwrap();
    assert!(
        third.contains("computer.input.nack") && third.contains(r#""cmd_ids":["c3"]"#),
        "{third}"
    );
    assert!(third.contains("interrupted by the user"), "{third}");
    let mut cursor = POINT::default();
    // SAFETY: a plain read into a local.
    unsafe { GetCursorPos(&mut cursor) }.unwrap();
    assert!(cursor.x > 160, "stopped before reaching the click: {cursor:?}");
}
