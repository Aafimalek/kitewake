//! Low-level keyboard and mouse hook data to the core's user events, pure.
//! The real monitor (`win::monitor`) installs WH_KEYBOARD_LL and WH_MOUSE_LL
//! on a thread of its own, never swallows an event (always CallNextHookEx),
//! and feeds these to the session: Esc twice stops everything, other user
//! input while the agent works takes over.
//!
//! The agent's own SendInput records carry `EVENT_TAG` in dwExtraInfo, so the
//! arbiter ignores them. Input injected by any other program has another tag
//! and counts as the user's, which is the safe side. Background mode posts
//! window messages that never pass through these hooks.

use freefall_client_core::safety::{Key, MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, UserEvent, UserEventKind};

pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_KEYUP: u32 = 0x0101;
pub const WM_SYSKEYDOWN: u32 = 0x0104;
pub const WM_SYSKEYUP: u32 = 0x0105;
pub const WM_MOUSEMOVE: u32 = 0x0200;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_RBUTTONDOWN: u32 = 0x0204;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MBUTTONDOWN: u32 = 0x0207;
pub const WM_MBUTTONUP: u32 = 0x0208;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_XBUTTONDOWN: u32 = 0x020B;
pub const WM_XBUTTONUP: u32 = 0x020C;
pub const WM_MOUSEHWHEEL: u32 = 0x020E;
pub const VK_ESCAPE: u32 = 0x1B;

/// What a GetMessageW return value means for a message loop: a message to
/// dispatch (non-zero), WM_QUIT (0), or an error (-1). Treating -1 as a
/// message, as `BOOL::as_bool` does, spins the loop forever.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pumped {
    Message,
    Quit,
    Failed,
}

pub fn pumped(get_message: i32) -> Pumped {
    match get_message {
        0 => Pumped::Quit,
        -1 => Pumped::Failed,
        _ => Pumped::Message,
    }
}

/// When the hook thread dies, Esc twice can no longer be seen: the session
/// stops as if the user pressed it (fail-safe), and the run ends.
pub fn hooks_lost(t: f64) -> [UserEvent; 2] {
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown {
            escape: true,
            key: None,
        },
        tag: 0,
        t,
    };
    [esc(t), esc(t + 0.01)]
}

/// Input that stops a typed line in drive mode: a key or button press or a
/// scroll by the user, not the agent's own tagged input. Releases and plain
/// pointer moves do not count.
pub fn counts_as_user_input(e: &UserEvent) -> bool {
    e.tag != freefall_client_core::safety::EVENT_TAG
        && matches!(
            e.kind,
            UserEventKind::KeyDown { .. } | UserEventKind::MouseDown | UserEventKind::Scroll
        )
}

/// KBDLLHOOKSTRUCT fields to an event. `extra` is dwExtraInfo. `down` is
/// GetAsyncKeyState's high bit for a virtual key: in the hook it is still
/// the state before this event, for the talk chord ([`Key`]).
pub fn keyboard(wparam: u32, vk: u32, extra: usize, t: f64, down: &dyn Fn(u16) -> bool) -> Option<UserEvent> {
    let held = [
        (0x10, MOD_SHIFT),
        (0x11, MOD_CONTROL),
        (0x12, MOD_ALT),
        (0x5B, MOD_WIN),
        (0x5C, MOD_WIN),
    ];
    let key = Some(Key {
        vk: vk as u16,
        mods: held.iter().filter(|(k, _)| down(*k)).fold(0, |m, (_, bit)| m | bit),
        repeat: down(vk as u16),
    });
    let kind = match wparam {
        WM_KEYDOWN | WM_SYSKEYDOWN => UserEventKind::KeyDown {
            escape: vk == VK_ESCAPE,
            key,
        },
        WM_KEYUP | WM_SYSKEYUP => UserEventKind::KeyUp { key },
        _ => return None,
    };
    Some(UserEvent {
        kind,
        tag: extra as i64,
        t,
    })
}

/// MSLLHOOKSTRUCT fields to an event. `pt` is where the pointer is (per
/// monitor DPI aware screen pixels), `extra` is dwExtraInfo.
pub fn mouse(wparam: u32, pt: [i32; 2], extra: usize, t: f64) -> Option<UserEvent> {
    let kind = match wparam {
        WM_MOUSEMOVE => UserEventKind::MouseMove { at: Some(pt) },
        WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN => UserEventKind::MouseDown,
        WM_LBUTTONUP | WM_RBUTTONUP | WM_MBUTTONUP | WM_XBUTTONUP => UserEventKind::MouseUp,
        WM_MOUSEWHEEL | WM_MOUSEHWHEEL => UserEventKind::Scroll,
        _ => return None,
    };
    Some(UserEvent {
        kind,
        tag: extra as i64,
        t,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::keys::EXTRA_INFO;
    use freefall_client_core::safety::{Decision, InputArbiter, TalkChord};

    /// No key held, as GetAsyncKeyState says.
    fn up(_: u16) -> bool {
        false
    }

    #[test]
    fn a_key_carries_what_windows_held_before_it_for_the_talk_chord() {
        // Right Ctrl and Space held: either Ctrl reads as Ctrl, Space repeats.
        let held = |vk: u16| [0x11, 0xA3, 0x20].contains(&vk);
        let key = |vk| match keyboard(WM_KEYDOWN, vk, 0, 0.0, &held).unwrap().kind {
            UserEventKind::KeyDown { key, .. } => key.unwrap(),
            other => panic!("{other:?}"),
        };
        assert_eq!((key(0x20).mods, key(0x20).repeat), (MOD_CONTROL, true));
        assert!(!key(0x41).repeat);
        let up_key = keyboard(WM_KEYUP, 0xA3, 0, 0.0, &held).unwrap().kind;
        assert!(matches!(
            up_key,
            UserEventKind::KeyUp {
                key: Some(Key { vk: 0xA3, .. })
            }
        ));
        // Right Ctrl + Space through the hooks is the chord Ctrl + Space.
        let mut a = InputArbiter::new();
        a.talk = TalkChord::parse("2,32");
        let rctrl = keyboard(WM_KEYDOWN, 0xA3, 0, 0.0, &up).unwrap();
        let space = keyboard(WM_KEYDOWN, 0x20, 0, 0.1, &|vk| [0x11, 0xA3].contains(&vk)).unwrap();
        assert_eq!(a.observe(rctrl, true), Decision::Ignore);
        assert_eq!(a.observe(space, true), Decision::Ignore);
    }

    #[test]
    fn user_escape_twice_kills_and_agent_input_is_ignored() {
        let mut a = InputArbiter::new();
        let esc = |t| keyboard(WM_KEYDOWN, VK_ESCAPE, 0, t, &up).unwrap();
        assert_eq!(a.observe(esc(0.0), true), Decision::Interrupt);
        assert_eq!(a.observe(esc(0.4), true), Decision::KillAll);
        // The agent's own Esc (tagged) never counts toward Esc twice.
        let mut a = InputArbiter::new();
        let ours = |t| keyboard(WM_KEYDOWN, VK_ESCAPE, EXTRA_INFO, t, &up).unwrap();
        assert_eq!(a.observe(ours(0.0), true), Decision::Ignore);
        assert_eq!(a.observe(ours(0.1), true), Decision::Ignore);
        assert!(!a.kill.stopped());
    }

    #[test]
    fn a_failed_message_loop_stops_instead_of_spinning() {
        assert_eq!(pumped(1), Pumped::Message);
        assert_eq!(pumped(0), Pumped::Quit);
        assert_eq!(pumped(-1), Pumped::Failed, "-1 is an error, not a message");
        let mut a = InputArbiter::new();
        let d: Vec<Decision> = hooks_lost(5.0).into_iter().map(|e| a.observe(e, false)).collect();
        assert_eq!(d.last(), Some(&Decision::KillAll), "losing the hooks stops the session");
    }

    #[test]
    fn user_clicks_take_over_and_unknown_messages_are_skipped() {
        let mut a = InputArbiter::new();
        assert_eq!(
            a.observe(mouse(WM_LBUTTONDOWN, [0, 0], 0, 1.0).unwrap(), true),
            Decision::Interrupt
        );
        assert_eq!(
            a.observe(mouse(WM_LBUTTONDOWN, [0, 0], EXTRA_INFO, 1.1).unwrap(), true),
            Decision::Ignore
        );
        assert_eq!(
            keyboard(WM_SYSKEYDOWN, 0x12, 0, 0.0, &up).unwrap().kind,
            UserEventKind::KeyDown {
                escape: false,
                key: Some(Key {
                    vk: 0x12,
                    mods: 0,
                    repeat: false
                })
            }
        );
        assert_eq!(
            mouse(WM_MOUSEHWHEEL, [0, 0], 0, 0.0).unwrap().kind,
            UserEventKind::Scroll
        );
        // A move keeps where the pointer went, for the Assistive tolerance.
        assert_eq!(
            mouse(WM_MOUSEMOVE, [-1280, 360], 0, 0.0).unwrap().kind,
            UserEventKind::MouseMove { at: Some([-1280, 360]) }
        );
        assert!(mouse(0x0999, [0, 0], 0, 0.0).is_none());
        assert!(keyboard(0x0999, VK_ESCAPE, 0, 0.0, &up).is_none());
    }

    #[test]
    fn only_the_users_presses_and_scrolls_stop_a_typed_line() {
        let user = |e: Option<UserEvent>| counts_as_user_input(&e.unwrap());
        assert!(user(keyboard(WM_KEYDOWN, VK_ESCAPE, 0, 0.0, &up)));
        assert!(user(keyboard(WM_SYSKEYDOWN, 0x12, 0, 0.0, &up)));
        assert!(user(mouse(WM_RBUTTONDOWN, [0, 0], 0, 0.0)));
        assert!(user(mouse(WM_MOUSEWHEEL, [0, 0], 0, 0.0)));
        // The agent's own typing is tagged and never stops itself.
        assert!(!user(keyboard(WM_KEYDOWN, 0x41, EXTRA_INFO, 0.0, &up)));
        assert!(!user(mouse(WM_LBUTTONDOWN, [0, 0], EXTRA_INFO, 0.0)));
        // Releases and a bumped mouse do not count.
        assert!(!user(keyboard(WM_KEYUP, 0x10, 0, 0.0, &up)));
        assert!(!user(mouse(WM_LBUTTONUP, [0, 0], 0, 0.0)));
        assert!(!user(mouse(WM_MOUSEMOVE, [0, 0], 0, 0.0)));
    }
}
