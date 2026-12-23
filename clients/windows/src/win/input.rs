//! Input. Background mode: window messages posted to the bound target only
//! (the window under the point, or the target's focused window), checked
//! against the target's pid and start time; the pointer never moves.
//! Drive mode: SendInput records tagged with EVENT_TAG in dwExtraInfo,
//! refused while the user holds a modifier (keys the agent holds aside), kept
//! on the target's window in Private mode; what the agent holds is tracked
//! and released (`keys::drive`, `Input::release_all`).

use std::time::{Duration, Instant};

use freefall_client_core::backend::{Input, Opened};
use freefall_client_core::plan::{Held, PlannedEvent};
use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::protocol::Mode;
use windows::Win32::Foundation::{HWND, LPARAM, POINT, WPARAM};
use windows::Win32::Graphics::Gdi::ScreenToClient;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, GetKeyboardLayout, HKL, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBD_EVENT_FLAGS,
    KEYBDINPUT, MAPVK_VK_TO_VSC, MOUSE_EVENT_FLAGS, MOUSEINPUT, MapVirtualKeyW, SendInput, VIRTUAL_KEY, VkKeyScanExW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GUITHREADINFO, GetCursorPos, GetForegroundWindow, GetGUIThreadInfo, GetSystemMetrics, GetWindowThreadProcessId,
    PostMessageW, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, WindowFromPoint,
};

use super::{monitor, probe};
use crate::background::{self, Msg};
use crate::keys::{self, EXTRA_INFO, Record};
use crate::open::OpenTarget;
use crate::winlist;

/// Holds what the agent holds down in drive mode, so the modifier guard
/// skips it and `release_all` lets go of it.
#[derive(Default)]
pub struct WinInput {
    held: Held,
    /// The layout the keys in `held` went down with (public #1561).
    held_layout: keys::HeldLayout<HKL>,
}

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("input: {what}: {e}")
}

/// The window is the bound instance's (same pid, same start time).
fn owned_by(h: HWND, target: TargetBinding) -> bool {
    !h.0.is_null() && probe::pid_of(h) == target.pid && probe::start_time(target.pid) == Some(target.start_time)
}

/// The window under the point is the bound instance's.
fn point_on_target(x: f64, y: f64, target: TargetBinding) -> bool {
    let point = POINT {
        x: x.floor() as i32,
        y: y.floor() as i32,
    };
    // SAFETY: a plain query; the window is checked against the target.
    owned_by(unsafe { WindowFromPoint(point) }, target)
}

/// The target's control that takes keys: the thread's focus window; when
/// that is null (the app is in the background, so Windows reports no
/// focus), the caret's window, then the thread's active window, then the
/// topmost window. Each candidate must belong to the target.
fn focus_window(target: TargetBinding) -> Result<HWND, String> {
    let windows = probe::windows();
    let top = winlist::paint_order(&windows, target)
        .last()
        .map(|(h, _)| probe::hwnd(*h))
        .ok_or("off_target_window")?;
    // A Store app's input thread is its CoreWindow's, not the frame host's.
    let top = probe::hwnd(probe::owner_of(top).1);
    // SAFETY: plain queries on a window of the target.
    unsafe {
        let thread = GetWindowThreadProcessId(top, None);
        let mut gui = GUITHREADINFO {
            cbSize: size_of::<GUITHREADINFO>() as u32,
            ..Default::default()
        };
        let candidates = if GetGUIThreadInfo(thread, &mut gui).is_ok() {
            [gui.hwndFocus, gui.hwndCaret, gui.hwndActive].map(|h| h.0 as isize)
        } else {
            [0; 3]
        };
        let h = probe::hwnd(winlist::first_window(&candidates, top.0 as isize));
        if !owned_by(h, target) {
            return Err("off_target_window".into());
        }
        Ok(h)
    }
}

fn post(h: HWND, msg: u32, wparam: usize, lparam: isize) -> Result<(), String> {
    // SAFETY: PostMessageW copies the values; the window was checked to be the target's.
    unsafe { PostMessageW(Some(h), msg, WPARAM(wparam), LPARAM(lparam)) }.map_err(err("post"))
}

fn background(events: &[PlannedEvent], target: TargetBinding) -> Result<&'static str, String> {
    let msgs = background::messages(events)?;
    let mut focus: Option<HWND> = None;
    background::deliver(&msgs, |m, window| post_one(m, window, target, &mut focus))?;
    Ok("pid-events")
}

/// Posts one message to `window`, else to the target's window it belongs to
/// (none for a pause), and returns that window.
fn post_one(m: &Msg, window: Option<isize>, target: TargetBinding, focus: &mut Option<HWND>) -> Result<isize, String> {
    let under = |screen: POINT| {
        // SAFETY: plain queries; the window is checked before use.
        let h = window.map_or_else(|| unsafe { WindowFromPoint(screen) }, probe::hwnd);
        if owned_by(h, target) {
            Ok(h)
        } else {
            Err("off_target_window".to_string())
        }
    };
    let h = match *m {
        Msg::Mouse { msg, x, y, wparam } => {
            let screen = POINT {
                x: x.floor() as i32,
                y: y.floor() as i32,
            };
            let h = under(screen)?;
            let mut client = screen;
            // SAFETY: valid window and out pointer.
            unsafe {
                let _ = ScreenToClient(h, &mut client);
            }
            post(h, msg, wparam, background::point_lparam(client.x, client.y))?;
            h
        }
        Msg::Wheel { msg, x, y, delta } => {
            let screen = POINT {
                x: x.floor() as i32,
                y: y.floor() as i32,
            };
            let h = under(screen)?;
            post(
                h,
                msg,
                ((delta as u16) as usize) << 16,
                background::point_lparam(screen.x, screen.y),
            )?;
            h
        }
        Msg::Key { msg, vk } => {
            let h = match *focus {
                Some(h) => h,
                None => *focus.insert(focus_window(target)?),
            };
            // SAFETY: a pure mapping call.
            let scan = unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) };
            let extended = keys::EXTENDED_VKS.contains(&vk);
            post(h, msg, vk as usize, background::key_lparam(msg, scan, extended))?;
            h
        }
        Msg::Char { unit } => {
            let h = match *focus {
                Some(h) => h,
                None => *focus.insert(focus_window(target)?),
            };
            post(h, background::WM_CHAR, unit as usize, 1)?;
            h
        }
        Msg::Sleep { ms } => {
            std::thread::sleep(Duration::from_millis(ms));
            HWND::default()
        }
    };
    Ok(h.0 as isize)
}

fn input(r: &Record) -> Option<INPUT> {
    Some(match *r {
        Record::Mouse { dx, dy, data, flags } => INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dx,
                    dy,
                    mouseData: data as u32,
                    dwFlags: MOUSE_EVENT_FLAGS(flags),
                    time: 0,
                    dwExtraInfo: EXTRA_INFO,
                },
            },
        },
        Record::Key { vk, scan, flags } => INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(vk),
                    wScan: scan,
                    dwFlags: KEYBD_EVENT_FLAGS(flags),
                    time: 0,
                    dwExtraInfo: EXTRA_INFO,
                },
            },
        },
        Record::Sleep { .. } => return None,
    })
}

/// One SendInput call; returns how many records Windows accepted.
fn send(records: &[Record]) -> usize {
    let inputs: Vec<INPUT> = records.iter().filter_map(input).collect();
    if inputs.is_empty() {
        return records.len();
    }
    // SAFETY: a slice of fully initialized INPUT records.
    unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) as usize }
}

/// The virtual screen and the foreground thread's keyboard layout.
fn screen_and_layout() -> (keys::VirtualScreen, HKL) {
    // SAFETY: system metrics and the foreground thread's layout are plain reads.
    unsafe {
        let screen = [
            GetSystemMetrics(SM_XVIRTUALSCREEN),
            GetSystemMetrics(SM_YVIRTUALSCREEN),
            GetSystemMetrics(SM_CXVIRTUALSCREEN),
            GetSystemMetrics(SM_CYVIRTUALSCREEN),
        ];
        let thread = GetWindowThreadProcessId(GetForegroundWindow(), None);
        (screen, GetKeyboardLayout(thread))
    }
}

fn layout_fn(layout: HKL) -> impl Fn(char) -> Option<i16> {
    move |c| {
        let mut units = [0u16; 2];
        // SAFETY: VkKeyScanExW is a pure lookup in the layout.
        (c.encode_utf16(&mut units).len() == 1).then(|| unsafe { VkKeyScanExW(units[0], layout) })
    }
}

impl WinInput {
    fn drive(&mut self, events: &[PlannedEvent], target: Option<TargetBinding>) -> Result<&'static str, String> {
        // SAFETY: GetAsyncKeyState only reads key state.
        keys::modifier_guard(
            &|vk| unsafe { GetAsyncKeyState(vk as i32) } < 0,
            &keys::held_vks(&self.held),
        )?;
        if let Some(target) = target {
            // Private mode: the pointer and the keys stay on the bound app,
            // as in background mode. Checked before anything is sent.
            let mut cursor = POINT::default();
            // SAFETY: plain reads; results are checked before use.
            let (cursor, front) = unsafe {
                let _ = GetCursorPos(&mut cursor);
                (cursor, GetForegroundWindow())
            };
            let on_target = |x: f64, y: f64| point_on_target(x, y, target);
            keys::require_on_target(
                events,
                (cursor.x as f64, cursor.y as f64),
                &on_target,
                owned_by(front, target),
            )?;
        }
        let (screen, front_layout) = screen_and_layout();
        let layout = self.held_layout.for_batch(front_layout);
        // Checked again before each typed character after the first (#939
        // review): Esc, a takeover, a held modifier or another window in
        // front stops the line within one pause.
        let user_input = monitor::user_input_count;
        // SAFETY: GetAsyncKeyState only reads key state.
        let modifiers =
            |held: &Held| keys::modifier_guard(&|vk| unsafe { GetAsyncKeyState(vk as i32) } < 0, &keys::held_vks(held));
        // SAFETY: a plain read.
        let front = || unsafe { GetForegroundWindow() }.0 as isize;
        let on_target = |w: isize| target.is_none_or(|t| owned_by(HWND(w as *mut _), t));
        let mut watch = keys::TypingWatch::new(&user_input, &modifiers, &front, &on_target);
        let driven = keys::drive(
            events,
            screen,
            &layout_fn(layout),
            &mut self.held,
            &mut send,
            &mut |ms| std::thread::sleep(Duration::from_millis(ms)),
            &mut |ms, held| {
                std::thread::sleep(Duration::from_millis(ms));
                watch.check(held)
            },
        );
        self.held_layout.after_batch(&self.held, layout);
        driven?;
        Ok("hid-events")
    }
}

impl Input for WinInput {
    fn open(&self, name: &str) -> Result<Opened, String> {
        super::open::open(name).map(OpenTarget::opened)
    }

    fn name(&self) -> &'static str {
        "win32"
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => background(events, target.ok_or("no_target_app")?),
            Mode::Drive => self.drive(events, target),
            Mode::DryRun | Mode::Guide => Err("bad_command: nothing is posted in this mode".into()),
        }
    }

    fn pointer(&self) -> Option<(f64, f64)> {
        let mut p = POINT::default();
        // SAFETY: a plain read into a local.
        unsafe { GetCursorPos(&mut p) }.ok()?;
        Some((f64::from(p.x), f64::from(p.y)))
    }

    fn on_target(&self, x: f64, y: f64, target: TargetBinding) -> bool {
        point_on_target(x, y, target)
    }

    fn held(&self) -> Vec<String> {
        self.held.names()
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.release_with(keys::release_records, &mut send)
    }

    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_with(keys::let_go_records, &mut send)
    }
}

type Records = fn(&Held, keys::VirtualScreen, &dyn Fn(char) -> Option<i16>) -> Vec<keys::Record>;

impl WinInput {
    fn release_with(
        &mut self,
        records_for: Records,
        send: &mut dyn FnMut(&[Record]) -> usize,
    ) -> Result<Vec<String>, String> {
        if self.held.is_empty() {
            return Ok(Vec::new());
        }
        let names = self.held.names();
        let (screen, front_layout) = screen_and_layout();
        let layout = self.held_layout.for_release(front_layout);
        let records = records_for(&self.held, screen, &layout_fn(layout));
        if send(&records) < records.len() {
            // Still down (a secure desktop is in front): kept, with their
            // layout, for the next release.
            self.held_layout.after_batch(&self.held, layout);
            return Err(format!("input: Windows blocked releasing {}", names.join(", ")));
        }
        self.held.clear();
        Ok(names)
    }
}

/// How long the end of a task waits for the user's desktop to come back when
/// a secure one (UAC, the lock screen) blocked its release. Less than the
/// 20 s the desktop app gives the worker to end (`desktop/engine.py`).
const LAST_RELEASE_WAIT: Duration = Duration::from_secs(15);
const LAST_RELEASE_STEP: Duration = Duration::from_millis(100);

/// The last chance to let go: once the worker is gone nothing else knows
/// what it holds. The session has already tried, so nothing is held here
/// unless Windows blocked that.
impl Drop for WinInput {
    fn drop(&mut self) {
        let deadline = Instant::now() + LAST_RELEASE_WAIT;
        while self.let_go().is_err() && Instant::now() < deadline {
            std::thread::sleep(LAST_RELEASE_STEP);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_blocked_release_is_tried_again_by_the_next_one() {
        // Never dropped: its Drop would send a real key up if this fails.
        let mut input = std::mem::ManuallyDrop::new(WinInput::default());
        input.held.apply(&PlannedEvent::KeyDown { key: "control".into() });
        let blocked = input.release_with(keys::let_go_records, &mut |_| 0);
        assert_eq!(blocked.unwrap_err(), "input: Windows blocked releasing control");
        assert_eq!(input.held(), ["control"]);
        let mut sent = Vec::new();
        let released = input.release_with(keys::let_go_records, &mut |r| {
            sent.extend_from_slice(r);
            r.len()
        });
        assert_eq!(released.unwrap(), ["control"]);
        assert_eq!(sent.len(), 1, "Ctrl goes up");
        assert!(input.held().is_empty());
    }
}
