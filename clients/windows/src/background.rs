//! Background mode for raw lines (click X Y, type, press): window messages
//! posted to the bound target only, pure. The user's pointer never moves and
//! nothing goes to the foreground app: each message is posted to a window
//! the real backend has checked belongs to the target instance (the window
//! under the point for mouse messages, the target's focused window for keys).
//!
//! Element lines (press #N, type #N, focus #N) do not come here: they go
//! through UI Automation patterns ([`crate::uia`]), which is the preferred
//! path. Posted messages do not change the keyboard state, so shortcuts with
//! modifiers (ctrl+s) are refused here: they need drive mode.

use freefall_client_core::lines::Button;
use freefall_client_core::plan::PlannedEvent;

use crate::keys::{self, Vk};

pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_KEYUP: u32 = 0x0101;
pub const WM_CHAR: u32 = 0x0102;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_RBUTTONDOWN: u32 = 0x0204;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MBUTTONDOWN: u32 = 0x0207;
pub const WM_MBUTTONUP: u32 = 0x0208;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_MOUSEHWHEEL: u32 = 0x020E;
pub const MK_LBUTTON: usize = 0x0001;
pub const MK_RBUTTON: usize = 0x0002;
pub const MK_MBUTTON: usize = 0x0010;

/// One message to post. Mouse messages carry the global point; the backend
/// finds the window under it, checks its owner and converts to client
/// coordinates (wheel messages keep screen coordinates, as Windows does).
#[derive(Debug, Clone, PartialEq)]
pub enum Msg {
    Mouse { msg: u32, x: f64, y: f64, wparam: usize },
    Wheel { msg: u32, x: f64, y: f64, delta: i16 },
    Key { msg: u32, vk: u16 },
    Char { unit: u16 },
    Sleep { ms: u64 },
}

fn button_msgs(b: Button) -> (u32, u32, usize) {
    match b {
        Button::Left => (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
        Button::Right => (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
        Button::Middle => (WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
    }
}

const MODIFIER_NAMES: [&str; 12] = [
    "cmd",
    "win",
    "rightcmd",
    "shift",
    "rightshift",
    "control",
    "ctrl",
    "rightcontrol",
    "option",
    "alt",
    "rightoption",
    "fn",
];

/// The messages for planned events. Mouse events need a point first (every
/// planned click starts with a move); modifier keys are refused.
pub fn messages(events: &[PlannedEvent]) -> Result<Vec<Msg>, String> {
    let mut out = Vec::new();
    let mut at: Option<(f64, f64)> = None;
    let mut buttons = 0usize;
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => {
                at = Some((*x, *y));
                if buttons != 0 {
                    out.push(Msg::Mouse {
                        msg: crate::hooks::WM_MOUSEMOVE,
                        x: *x,
                        y: *y,
                        wparam: buttons,
                    });
                }
            }
            PlannedEvent::MouseDown { button } | PlannedEvent::MouseUp { button } => {
                let (x, y) = at.ok_or("bad_command: no point for the click")?;
                let (down, up, mk) = button_msgs(*button);
                let msg = if matches!(e, PlannedEvent::MouseDown { .. }) {
                    buttons |= mk;
                    down
                } else {
                    buttons &= !mk;
                    up
                };
                out.push(Msg::Mouse {
                    msg,
                    x,
                    y,
                    wparam: buttons,
                });
            }
            PlannedEvent::Scroll { dx, dy } => {
                let (x, y) = at.ok_or("bad_command: no point for the scroll")?;
                // Same units and signs as drive mode's SendInput records (keys::records).
                let (Some(up), Some(left)) = (keys::wheel_units(*dy), keys::wheel_units(*dx)) else {
                    return Err("scroll distance exceeds the Windows wheel range".into());
                };
                // i16::MIN has no positive twin: refused like any distance out of range.
                let right = left
                    .checked_neg()
                    .ok_or("scroll distance exceeds the Windows wheel range")?;
                for (msg, delta) in [(WM_MOUSEWHEEL, up), (WM_MOUSEHWHEEL, right)] {
                    if delta != 0 {
                        out.push(Msg::Wheel { msg, x, y, delta });
                    }
                }
            }
            PlannedEvent::KeyDown { key } | PlannedEvent::KeyUp { key } => {
                if MODIFIER_NAMES.contains(&key.to_ascii_lowercase().as_str()) {
                    return Err("bad_command: shortcuts with modifiers need drive mode on Windows".into());
                }
                let vk = match keys::virtual_key(key)? {
                    Vk::Code(vk) => vk,
                    Vk::NeedsLayout(c) => {
                        // A punctuation key in background: its character, typed.
                        if matches!(e, PlannedEvent::KeyDown { .. }) {
                            out.extend(
                                keys::utf16_units(&c.to_string())
                                    .into_iter()
                                    .map(|unit| Msg::Char { unit }),
                            );
                        }
                        continue;
                    }
                };
                let msg = if matches!(e, PlannedEvent::KeyDown { .. }) {
                    WM_KEYDOWN
                } else {
                    WM_KEYUP
                };
                out.push(Msg::Key { msg, vk });
            }
            PlannedEvent::Unicode { text } => {
                for piece in keys::typed(text) {
                    match piece {
                        keys::Typed::Key(vk) => {
                            out.push(Msg::Key { msg: WM_KEYDOWN, vk });
                            out.push(Msg::Key { msg: WM_KEYUP, vk });
                        }
                        keys::Typed::Unit(unit) => out.push(Msg::Char { unit }),
                    }
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Msg::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

/// Posts `msgs` in order. `post` finds the window for a message, or takes
/// the one given, posts it there and returns that window. When a message is
/// refused while a button is down (another window came over a drag's path),
/// the window that got the press gets the button back up, where it went
/// down: with only a press the app stays in the drag, and follows the user's
/// own pointer until they click it. (`Held::let_go_events` does the same in
/// drive mode.)
pub fn deliver(msgs: &[Msg], mut post: impl FnMut(&Msg, Option<isize>) -> Result<isize, String>) -> Result<(), String> {
    let mut pressed: Vec<(u32, usize, isize, (f64, f64))> = Vec::new();
    for m in msgs {
        let window = match post(m, None) {
            Ok(window) => window,
            Err(e) => {
                let mut wparam = pressed.iter().fold(0, |all, (_, mk, ..)| all | mk);
                for (up, mk, window, (x, y)) in pressed.into_iter().rev() {
                    // Best effort: the refusal is what the caller reports.
                    let back = Msg::Mouse {
                        msg: crate::hooks::WM_MOUSEMOVE,
                        x,
                        y,
                        wparam,
                    };
                    let _ = post(&back, Some(window));
                    wparam &= !mk;
                    let _ = post(&Msg::Mouse { msg: up, x, y, wparam }, Some(window));
                }
                return Err(e);
            }
        };
        if let Msg::Mouse { msg, x, y, .. } = *m {
            for button in [Button::Left, Button::Right, Button::Middle] {
                let (down, up, mk) = button_msgs(button);
                if msg == down {
                    pressed.push((up, mk, window, (x, y)));
                } else if msg == up {
                    pressed.retain(|(u, ..)| *u != up);
                }
            }
        }
    }
    Ok(())
}

/// lParam of a WM_KEYDOWN or WM_KEYUP: repeat count 1, the scan code, and
/// for key up the previous-state and transition bits.
pub fn key_lparam(msg: u32, scan: u32, extended: bool) -> isize {
    let mut l = 1u32 | ((scan & 0xFF) << 16);
    if extended {
        l |= 1 << 24;
    }
    if msg == WM_KEYUP {
        l |= (1 << 30) | (1 << 31);
    }
    l as i32 as isize
}

/// lParam with a point: x in the low word, y in the high word, both signed.
pub fn point_lparam(x: i32, y: i32) -> isize {
    (((y as u16 as u32) << 16) | (x as u16 as u32)) as i32 as isize
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_drag_posts_moves_with_the_button_held_until_release() {
        let events = [
            PlannedEvent::MouseMove { x: 1., y: 2. },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseMove { x: 5., y: 6. },
            PlannedEvent::MouseMove { x: 7., y: 8. },
            PlannedEvent::MouseUp { button: Button::Left },
            PlannedEvent::MouseMove { x: 9., y: 10. },
        ];
        let mouse = |msg, x, y, wparam| Msg::Mouse { msg, x, y, wparam };
        assert_eq!(
            messages(&events).unwrap(),
            [
                mouse(WM_LBUTTONDOWN, 1., 2., MK_LBUTTON),
                mouse(crate::hooks::WM_MOUSEMOVE, 5., 6., MK_LBUTTON),
                mouse(crate::hooks::WM_MOUSEMOVE, 7., 8., MK_LBUTTON),
                mouse(WM_LBUTTONUP, 7., 8., 0),
            ]
        );
    }

    #[test]
    fn a_drag_cut_short_lets_the_button_go_where_it_went_down() {
        let events = [
            PlannedEvent::MouseMove { x: 1., y: 2. },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseMove { x: 5., y: 6. },
            PlannedEvent::MouseMove { x: 7., y: 8. },
            PlannedEvent::MouseUp { button: Button::Left },
        ];
        let msgs = messages(&events).unwrap();
        // Window 40 is the target's; from x = 7 on another app covers it.
        let mut posted = Vec::new();
        let mut post = |m: &Msg, window: Option<isize>| {
            let Msg::Mouse { msg, x, wparam, .. } = *m else {
                panic!("{m:?}")
            };
            if window.is_none() && x >= 7. {
                return Err("off_target_window".to_string());
            }
            posted.push((msg, x, wparam));
            Ok(window.unwrap_or(40))
        };
        assert_eq!(deliver(&msgs, &mut post).unwrap_err(), "off_target_window");
        assert_eq!(
            posted,
            [
                (WM_LBUTTONDOWN, 1., MK_LBUTTON),
                (crate::hooks::WM_MOUSEMOVE, 5., MK_LBUTTON),
                (crate::hooks::WM_MOUSEMOVE, 1., MK_LBUTTON),
                (WM_LBUTTONUP, 1., 0),
            ]
        );
        // A drag that ends, and a refusal with no button down, add nothing.
        for (events, refuse) in [(&events[..], ""), (&events[..2], "press")] {
            let mut count = 0;
            let mut post = |_: &Msg, _: Option<isize>| {
                if refuse == "press" {
                    return Err("off_target_window".to_string());
                }
                count += 1;
                Ok(40)
            };
            assert_eq!(
                deliver(&messages(events).unwrap(), &mut post).is_ok(),
                refuse.is_empty()
            );
            assert_eq!(count, if refuse.is_empty() { 4 } else { 0 });
        }
    }

    #[test]
    fn a_click_is_down_and_up_at_the_planned_point() {
        let ev = [
            PlannedEvent::MouseMove { x: 120.5, y: 40.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
        ];
        assert_eq!(
            messages(&ev).unwrap(),
            vec![
                Msg::Mouse {
                    msg: WM_LBUTTONDOWN,
                    x: 120.5,
                    y: 40.5,
                    wparam: MK_LBUTTON
                },
                Msg::Mouse {
                    msg: WM_LBUTTONUP,
                    x: 120.5,
                    y: 40.5,
                    wparam: 0
                },
            ]
        );
        assert!(
            messages(&[PlannedEvent::MouseDown { button: Button::Left }]).is_err(),
            "no point"
        );
    }

    #[test]
    fn text_is_chars_and_named_keys_are_key_messages() {
        let ev = [
            PlannedEvent::Unicode { text: "é😀".into() },
            PlannedEvent::KeyDown { key: "return".into() },
            PlannedEvent::KeyUp { key: "return".into() },
            PlannedEvent::KeyDown { key: ";".into() },
            PlannedEvent::KeyUp { key: ";".into() },
        ];
        let m = messages(&ev).unwrap();
        assert_eq!(m.len(), 3 + 2 + 1);
        assert_eq!(
            m[3],
            Msg::Key {
                msg: WM_KEYDOWN,
                vk: 0x0D
            }
        );
        assert_eq!(m[5], Msg::Char { unit: ';' as u16 });
    }

    #[test]
    fn modifier_shortcuts_are_refused_in_background() {
        let ev = [
            PlannedEvent::KeyDown { key: "control".into() },
            PlannedEvent::KeyDown { key: "s".into() },
        ];
        assert!(messages(&ev).unwrap_err().contains("drive mode"));
    }

    #[test]
    fn wheel_deltas_match_drive_mode() {
        let ev = [
            PlannedEvent::MouseMove { x: 1.0, y: 2.0 },
            PlannedEvent::Scroll { dx: -1, dy: -2 },
        ];
        // Lines, positive up and left: 2 lines down, 1 line right.
        assert_eq!(
            messages(&ev).unwrap(),
            vec![
                Msg::Wheel {
                    msg: WM_MOUSEWHEEL,
                    x: 1.0,
                    y: 2.0,
                    delta: -80
                },
                Msg::Wheel {
                    msg: WM_MOUSEHWHEEL,
                    x: 1.0,
                    y: 2.0,
                    delta: 40
                },
            ]
        );
        // The same numbers drive mode sends through SendInput.
        let drive = keys::records(&ev, [0, 0, 100, 100]).unwrap();
        assert_eq!(
            drive[1],
            keys::Record::Mouse {
                dx: 0,
                dy: 0,
                data: -80,
                flags: keys::MOUSEEVENTF_WHEEL
            }
        );
        assert_eq!(
            drive[2],
            keys::Record::Mouse {
                dx: 0,
                dy: 0,
                data: 40,
                flags: keys::MOUSEEVENTF_HWHEEL
            }
        );
    }

    #[test]
    fn lparams_pack_like_win32() {
        assert_eq!(point_lparam(10, 20), 0x0014_000A);
        assert_eq!(point_lparam(-1, 0), 0x0000_FFFF);
        assert_eq!(key_lparam(WM_KEYDOWN, 0x1C, false), 0x001C_0001);
        assert_eq!(key_lparam(WM_KEYUP, 0x1C, false) as u32, 0xC01C_0001);
    }

    #[test]
    fn unicode_newlines_and_tabs_emit_key_messages() {
        let got = messages(&[PlannedEvent::Unicode {
            text: "a\r\nb\tc".into(),
        }])
        .unwrap();
        let key = |msg, vk| Msg::Key { msg, vk };
        assert_eq!(
            got,
            vec![
                Msg::Char { unit: b'a' as u16 },
                key(WM_KEYDOWN, keys::VK_RETURN),
                key(WM_KEYUP, keys::VK_RETURN),
                Msg::Char { unit: b'b' as u16 },
                key(WM_KEYDOWN, keys::VK_TAB),
                key(WM_KEYUP, keys::VK_TAB),
                Msg::Char { unit: b'c' as u16 },
            ]
        );
    }
}
