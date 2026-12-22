//! Client-side safety: Esc twice stops everything, user input interrupts the
//! agent, the session mode gates every command, and confirmations default to
//! deny. Mirrors `KillSwitch` and `InputArbiter` in the Swift client.

use crate::protocol::Mode;

/// Tag put on every input event the agent posts, so the monitor can tell agent
/// input from the user's. Same value as the Python core and the Swift client.
pub const EVENT_TAG: i64 = 0x05C7_D1FE;

#[derive(Debug, Clone, Default)]
pub struct KillSwitch {
    window_s: f64,
    last_escape: Option<f64>,
    reason: Option<String>,
}

impl KillSwitch {
    pub fn new() -> Self {
        KillSwitch {
            window_s: 1.0,
            last_escape: None,
            reason: None,
        }
    }
    pub fn stopped(&self) -> bool {
        self.reason.is_some()
    }
    pub fn reason(&self) -> Option<&str> {
        self.reason.as_deref()
    }
    /// Returns true when this Esc is the second within the window.
    pub fn on_escape(&mut self, t: f64) -> bool {
        if let Some(last) = self.last_escape
            && t - last >= 0.0
            && t - last <= self.window_s
        {
            self.trigger("Esc pressed twice");
            self.last_escape = None;
            return true;
        }
        self.last_escape = Some(t);
        false
    }
    pub fn trigger(&mut self, why: &str) {
        if self.reason.is_none() {
            self.reason = Some(why.to_string());
        }
    }
    pub fn reset(&mut self) {
        self.reason = None;
        self.last_escape = None;
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UserEventKind {
    /// `key`: which key, when the monitor says (Windows), for the talk
    /// shortcut ([`TalkChord`]).
    KeyDown {
        escape: bool,
        key: Option<Key>,
    },
    KeyUp {
        key: Option<Key>,
    },
    MouseDown,
    MouseUp,
    /// `at`: where the pointer went (screen pixels), when the OS says.
    /// The Assistive tolerance measures travel with it.
    MouseMove {
        at: Option<[i32; 2]>,
    },
    Scroll,
}

/// A key the user pressed or let go, as the Windows hooks see it, with
/// Windows' own key state from just before the event: the hooks run before
/// Windows records the event, so a held key reads down and a key going down
/// for the first time reads up.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Key {
    /// The virtual key (`VK_LCONTROL`, `VK_SPACE`, ...).
    pub vk: u16,
    /// The modifiers Windows held, as [`TalkChord::mods`] bits. Windows
    /// counts the agent's held keys too.
    pub mods: u8,
    /// Windows already held this key: an auto-repeat.
    pub repeat: bool,
}

/// RegisterHotKey's modifier bits.
pub const MOD_ALT: u8 = 0x1;
pub const MOD_CONTROL: u8 = 0x2;
pub const MOD_SHIFT: u8 = 0x4;
pub const MOD_WIN: u8 = 0x8;

/// The modifier bit of a virtual key, either side or neither; 0 for a key
/// that is no modifier.
pub fn modifier(vk: u16) -> u8 {
    match vk {
        0x10 | 0xA0 | 0xA1 => MOD_SHIFT,
        0x11 | 0xA2 | 0xA3 => MOD_CONTROL,
        0x12 | 0xA4 | 0xA5 => MOD_ALT,
        0x5B | 0x5C => MOD_WIN,
        _ => 0,
    }
}

/// The desktop's push-to-talk shortcut, as it registers it with Windows
/// (RegisterHotKey's modifiers and virtual key). Holding it to speak an
/// update is no takeover: the chord's own key events are exempt while the
/// chord is held and until its keys are let go. Every other key, a click, a
/// scroll and pointer motion past the tolerance still take over, and Esc
/// twice still stops.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TalkChord {
    /// [`MOD_ALT`], [`MOD_CONTROL`], [`MOD_SHIFT`] and [`MOD_WIN`] bits.
    pub mods: u8,
    /// The key that is no modifier (Space, F9, ...).
    pub vk: u16,
}

impl TalkChord {
    /// `MODS,VK` in decimal, as the desktop passes `--talk`: "2,32" is
    /// Ctrl + Space. None for anything else, and for a modifier or Esc as
    /// the key.
    pub fn parse(s: &str) -> Option<TalkChord> {
        let (mods, vk) = s.split_once(',')?;
        let digits = |t: &str| !t.is_empty() && t.bytes().all(|b| b.is_ascii_digit());
        if !digits(mods) || !digits(vk) {
            return None;
        }
        let (mods, vk) = (mods.parse::<u8>().ok()?, vk.parse::<u16>().ok()?);
        let key = (1..=0xFE).contains(&vk) && vk != 0x1B && modifier(vk) == 0;
        (mods <= 0xF && key).then_some(TalkChord { mods, vk })
    }
}

/// What the user holds of the talk chord, from their own key events.
#[derive(Debug, Clone, Copy, Default)]
struct Talk {
    /// Modifiers the user holds.
    mods: u8,
    /// The user holds the chord's key.
    key: bool,
    /// The chord went down whole: its keys are exempt until all are up.
    talking: bool,
    /// A chord modifier went down while the agent worked and the chord's
    /// key has not followed: a takeover once it goes up without it.
    deferred: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct UserEvent {
    pub kind: UserEventKind,
    /// The tag the OS reports for the event (`EVENT_TAG` for agent input).
    pub tag: i64,
    pub t: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decision {
    Ignore,
    /// The user took over: NACK pending commands, release held input.
    Interrupt,
    /// Esc twice: stop everything, end Live, release everything.
    KillAll,
}

/// How much pointer motion counts as "you took control", as in the macOS
/// app (Settings > Safety). Gamepad, head and eye pointers drift and jitter
/// by themselves, which Standard reads as a takeover.
///
/// Only motion changes: a key, click or scroll by the user takes over in
/// every tolerance, and Esc twice always stops everything.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum PointerTolerance {
    /// 2 moves within 0.25 s.
    Sensitive,
    /// 3 moves within 0.25 s, any distance.
    #[default]
    Standard,
    /// 3 moves within 0.5 s that also travel 48 px in a straight line, so
    /// drift in place never stops a task and a deliberate move still does.
    Assistive,
}

/// Motion that takes over: `moves` events within `window_s` seconds whose
/// oldest and newest positions are at least `min_travel` px apart.
#[derive(Debug, Clone, Copy, PartialEq)]
struct MotionRule {
    moves: usize,
    window_s: f64,
    min_travel: f64,
}

impl PointerTolerance {
    pub fn parse(s: &str) -> Option<PointerTolerance> {
        match s {
            "sensitive" => Some(PointerTolerance::Sensitive),
            "standard" => Some(PointerTolerance::Standard),
            "assistive" => Some(PointerTolerance::Assistive),
            _ => None,
        }
    }

    fn rule(self) -> MotionRule {
        match self {
            PointerTolerance::Sensitive => MotionRule {
                moves: 2,
                window_s: 0.25,
                min_travel: 0.0,
            },
            PointerTolerance::Standard => MotionRule {
                moves: 3,
                window_s: 0.25,
                min_travel: 0.0,
            },
            PointerTolerance::Assistive => MotionRule {
                moves: 3,
                window_s: 0.5,
                min_travel: 48.0,
            },
        }
    }
}

#[derive(Debug, Clone)]
pub struct InputArbiter {
    pub kill: KillSwitch,
    rule: MotionRule,
    moves: Vec<(f64, Option<[i32; 2]>)>,
    /// The push-to-talk shortcut, when the desktop registered one.
    pub talk: Option<TalkChord>,
    held: Talk,
}

impl Default for InputArbiter {
    fn default() -> Self {
        Self::new()
    }
}

impl InputArbiter {
    /// The Standard tolerance.
    pub fn new() -> Self {
        Self::with_tolerance(PointerTolerance::Standard)
    }
    pub fn with_tolerance(tolerance: PointerTolerance) -> Self {
        InputArbiter {
            kill: KillSwitch::new(),
            rule: tolerance.rule(),
            moves: Vec::new(),
            talk: None,
            held: Talk::default(),
        }
    }
    pub fn observe(&mut self, e: UserEvent, agent_busy: bool) -> Decision {
        if e.tag == EVENT_TAG {
            return Decision::Ignore;
        }
        if let Some(d) = self.talking(e.kind, agent_busy) {
            return d;
        }
        if let UserEventKind::KeyDown { escape: true, .. } = e.kind {
            if self.kill.on_escape(e.t) {
                return Decision::KillAll;
            }
            return if agent_busy {
                Decision::Interrupt
            } else {
                Decision::Ignore
            };
        }
        if !agent_busy {
            return Decision::Ignore;
        }
        match e.kind {
            UserEventKind::KeyDown { .. } | UserEventKind::MouseDown | UserEventKind::Scroll => Decision::Interrupt,
            UserEventKind::MouseMove { at } => {
                let rule = self.rule;
                self.moves.retain(|(t, _)| e.t - t <= rule.window_s);
                self.moves.push((e.t, at));
                if self.moves.len() < rule.moves {
                    return Decision::Ignore;
                }
                // Without positions the count alone decides.
                let (Some([ax, ay]), Some([bx, by])) = (self.moves[0].1, at) else {
                    return Decision::Interrupt;
                };
                let travel = (f64::from(bx) - f64::from(ax)).hypot(f64::from(by) - f64::from(ay));
                if travel >= rule.min_travel {
                    Decision::Interrupt
                } else {
                    Decision::Ignore
                }
            }
            UserEventKind::KeyUp { .. } | UserEventKind::MouseUp => Decision::Ignore,
        }
    }

    /// The talk chord's part: Some when a key event of the user's is the
    /// chord's, None for the usual rules. The chord counts only when its key
    /// goes down while the user holds exactly its modifiers, by their own
    /// key events and by Windows, so neither a key-up the hooks missed nor a
    /// modifier the agent holds makes a lone key the chord. Its modifiers
    /// going down before the key wait for it: while one is held, Drive
    /// refuses the agent's input anyway (`keys::modifier_guard`).
    fn talking(&mut self, kind: UserEventKind, busy: bool) -> Option<Decision> {
        let chord = self.talk?;
        let (down, key) = match kind {
            UserEventKind::KeyDown { key: Some(k), .. } => (true, k),
            UserEventKind::KeyUp { key: Some(k) } => (false, k),
            _ => return None,
        };
        let h = &mut self.held;
        let (held_mods, bit) = (h.mods, modifier(key.vk));
        if bit != 0 {
            h.mods = if down { h.mods | bit } else { h.mods & !bit };
        } else if key.vk == chord.vk {
            h.key = down;
        }
        let ours = if bit != 0 {
            chord.mods & bit != 0
        } else {
            key.vk == chord.vk
        };
        if !ours {
            if down {
                // Another key, while talking or before the chord's key: the usual rules.
                h.talking = false;
                h.deferred = false;
            }
            return None;
        }
        if !down {
            if h.talking {
                h.talking = h.key || h.mods & chord.mods != 0;
                return Some(Decision::Ignore);
            }
            if bit != 0 && h.deferred {
                // A chord modifier let go before the chord's key: a key press after all.
                h.deferred = false;
                return Some(if busy { Decision::Interrupt } else { Decision::Ignore });
            }
            return None;
        }
        if key.vk == chord.vk && !key.repeat && held_mods == chord.mods && key.mods == chord.mods {
            h.talking = true;
            h.deferred = false;
            return Some(Decision::Ignore);
        }
        if h.talking && key.repeat {
            return Some(Decision::Ignore); // the chord, held: auto-repeat
        }
        if bit != 0 && !h.talking && !h.key && h.mods & !chord.mods == 0 {
            h.deferred |= busy;
            return Some(Decision::Ignore);
        }
        h.talking = false;
        None
    }
}

/// What a client without UI answers to `confirm.request`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum ConfirmPolicy {
    #[default]
    Deny,
    Approve,
}

/// May a command with `cmd_mode` run in a session in `session_mode`?
/// Err is the `bad_command` reason sent back.
pub fn check_mode(session_mode: Mode, cmd_mode: Option<Mode>, drive_consent: bool, bound: bool) -> Result<(), String> {
    if let Some(m) = cmd_mode
        && m != session_mode
    {
        return Err(format!(
            "bad_command: mode {} in a {} session",
            m.as_str(),
            session_mode.as_str()
        ));
    }
    match session_mode {
        Mode::DryRun => Ok(()),
        // Defense in depth: the brain never sends acting lines in guide, and
        // the client refuses them anyway (like the Swift Executor).
        Mode::Guide => Err("bad_command: guide mode never acts".into()),
        Mode::Background if !bound => Err("no_target_app".into()),
        Mode::Background => Ok(()),
        Mode::Drive if !drive_consent => Err("bad_command: drive needs consent".into()),
        Mode::Drive => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn key(escape: bool, t: f64) -> UserEvent {
        UserEvent {
            kind: UserEventKind::KeyDown { escape, key: None },
            tag: 0,
            t,
        }
    }

    #[test]
    fn escape_twice_within_a_second_kills() {
        let mut a = InputArbiter::new();
        assert_eq!(a.observe(key(true, 0.0), false), Decision::Ignore);
        assert_eq!(a.observe(key(true, 1.5), false), Decision::Ignore); // too slow: starts again
        assert_eq!(a.observe(key(true, 2.2), true), Decision::KillAll);
        assert!(a.kill.stopped());
    }

    #[test]
    fn agent_input_is_ignored_and_user_input_interrupts() {
        let mut a = InputArbiter::new();
        let ours = UserEvent {
            kind: UserEventKind::MouseDown,
            tag: EVENT_TAG,
            t: 0.0,
        };
        assert_eq!(a.observe(ours, true), Decision::Ignore);
        assert_eq!(
            a.observe(
                UserEvent {
                    kind: UserEventKind::MouseDown,
                    tag: 0,
                    t: 0.1
                },
                true
            ),
            Decision::Interrupt
        );
        assert_eq!(a.observe(key(false, 0.2), false), Decision::Ignore);
        let mv = |t| UserEvent {
            kind: UserEventKind::MouseMove { at: None },
            tag: 0,
            t,
        };
        assert_eq!(a.observe(mv(1.0), true), Decision::Ignore);
        assert_eq!(a.observe(mv(1.1), true), Decision::Ignore);
        assert_eq!(a.observe(mv(1.2), true), Decision::Interrupt);
    }

    fn mv(t: f64, x: i32) -> UserEvent {
        UserEvent {
            kind: UserEventKind::MouseMove { at: Some([x, 100]) },
            tag: 0,
            t,
        }
    }

    /// The decision for the last of `moves`, fed in order while the agent works.
    fn after(tolerance: PointerTolerance, moves: &[UserEvent]) -> Decision {
        let mut a = InputArbiter::with_tolerance(tolerance);
        moves.iter().map(|e| a.observe(*e, true)).last().unwrap()
    }

    #[test]
    fn a_pointer_tolerance_parses_from_its_name_only() {
        use PointerTolerance::*;
        for (name, t) in [
            ("sensitive", Sensitive),
            ("standard", Standard),
            ("assistive", Assistive),
        ] {
            assert_eq!(PointerTolerance::parse(name), Some(t));
        }
        for bad in ["", "Standard", "loose", "standard "] {
            assert_eq!(PointerTolerance::parse(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn each_pointer_tolerance_counts_motion_its_own_way() {
        use PointerTolerance::*;
        let two = [mv(0.0, 0), mv(0.1, 5)];
        let three = [mv(0.0, 0), mv(0.1, 5), mv(0.2, 10)];
        assert_eq!(after(Sensitive, &two), Decision::Interrupt);
        assert_eq!(after(Standard, &two), Decision::Ignore);
        assert_eq!(after(Standard, &three), Decision::Interrupt);
        assert_eq!(PointerTolerance::default(), Standard);
        // Standard and Sensitive forget moves older than 0.25 s.
        let slow = [mv(0.0, 0), mv(0.3, 300), mv(0.6, 600)];
        assert_eq!(after(Sensitive, &slow), Decision::Ignore);
        assert_eq!(after(Standard, &slow), Decision::Ignore);
        // Assistive: drift in place never takes over, however long it goes on.
        let jitter: Vec<UserEvent> = (0..40).map(|i| mv(f64::from(i) * 0.05, (i % 2) * 30)).collect();
        let mut a = InputArbiter::with_tolerance(Assistive);
        assert!(jitter.iter().all(|e| a.observe(*e, true) == Decision::Ignore));
        // A deliberate move of 48 px within 0.5 s does, and 47 px does not.
        assert_eq!(
            after(Assistive, &[mv(0.0, 0), mv(0.2, 20), mv(0.45, 48)]),
            Decision::Interrupt
        );
        assert_eq!(
            after(Assistive, &[mv(0.0, 0), mv(0.2, 20), mv(0.45, 47)]),
            Decision::Ignore
        );
        // Three moves over 0.4 s are one motion only for Assistive (0.5 s window).
        let spread = [mv(0.0, 0), mv(0.2, 100), mv(0.4, 200)];
        assert_eq!(after(Assistive, &spread), Decision::Interrupt);
        assert_eq!(after(Standard, &spread), Decision::Ignore);
        // Without positions (Linux raw motion) the count alone decides.
        let blind = |t| UserEvent {
            kind: UserEventKind::MouseMove { at: None },
            tag: 0,
            t,
        };
        assert_eq!(
            after(Assistive, &[blind(0.0), blind(0.1), blind(0.2)]),
            Decision::Interrupt
        );
    }

    #[test]
    fn keys_clicks_scrolls_and_escape_twice_ignore_the_tolerance() {
        for tolerance in [
            PointerTolerance::Sensitive,
            PointerTolerance::Standard,
            PointerTolerance::Assistive,
        ] {
            for kind in [
                UserEventKind::KeyDown {
                    escape: false,
                    key: None,
                },
                UserEventKind::MouseDown,
                UserEventKind::Scroll,
            ] {
                let e = UserEvent { kind, tag: 0, t: 1.0 };
                assert_eq!(after(tolerance, &[e]), Decision::Interrupt, "{tolerance:?} {kind:?}");
            }
            let mut a = InputArbiter::with_tolerance(tolerance);
            assert_eq!(a.observe(key(true, 0.0), false), Decision::Ignore);
            assert_eq!(a.observe(key(true, 0.5), false), Decision::KillAll, "{tolerance:?}");
            // The agent's own moves never count.
            let ours = UserEvent {
                kind: UserEventKind::MouseMove { at: Some([500, 500]) },
                tag: EVENT_TAG,
                t: 2.0,
            };
            let mut a = InputArbiter::with_tolerance(tolerance);
            assert!((0..5).all(|_| a.observe(ours, true) == Decision::Ignore));
        }
    }

    const CTRL: u16 = 0xA2; // VK_LCONTROL, as the hooks report the left Ctrl
    const SHIFT: u16 = 0xA0;
    const SPACE: u16 = 0x20;
    const ESC: u16 = 0x1B;
    const CTRL_SPACE: TalkChord = TalkChord {
        mods: MOD_CONTROL,
        vk: SPACE,
    };

    /// The user's key `vk` going down (`down`) or up, with Windows holding
    /// the modifiers `mods` just before; `repeat` when Windows held it too.
    fn k(down: bool, vk: u16, mods: u8, repeat: bool, t: f64) -> UserEvent {
        let key = Some(Key { vk, mods, repeat });
        let kind = if down {
            UserEventKind::KeyDown { escape: vk == ESC, key }
        } else {
            UserEventKind::KeyUp { key }
        };
        UserEvent { kind, tag: 0, t }
    }

    fn talking(chord: Option<TalkChord>) -> InputArbiter {
        let mut a = InputArbiter::new();
        a.talk = chord;
        a
    }

    /// Each decision, the agent working throughout.
    fn decisions(a: &mut InputArbiter, events: &[UserEvent]) -> Vec<Decision> {
        events.iter().map(|e| a.observe(*e, true)).collect()
    }

    /// Ctrl + Space pressed, held (auto-repeat) and let go, Space first or Ctrl first.
    fn chord(space_first: bool) -> Vec<UserEvent> {
        let mut events = vec![
            k(true, CTRL, 0, false, 0.0),
            k(true, CTRL, MOD_CONTROL, true, 0.3), // Ctrl alone repeats before Space
            k(true, SPACE, MOD_CONTROL, false, 0.4),
            k(true, SPACE, MOD_CONTROL, true, 0.9),
            k(true, SPACE, MOD_CONTROL, true, 1.0),
        ];
        if space_first {
            events.extend([
                k(false, SPACE, MOD_CONTROL, true, 3.0),
                k(false, CTRL, MOD_CONTROL, true, 3.1),
            ]);
        } else {
            events.extend([
                k(false, CTRL, MOD_CONTROL, true, 3.0),
                k(true, SPACE, 0, true, 3.05), // Space repeats on after Ctrl is up
                k(false, SPACE, 0, true, 3.1),
            ]);
        }
        events
    }

    #[test]
    fn a_talk_chord_parses_from_its_modifiers_and_key() {
        assert_eq!(TalkChord::parse("2,32"), Some(CTRL_SPACE));
        assert_eq!(
            TalkChord::parse("0,120"),
            Some(TalkChord { mods: 0, vk: 0x78 }),
            "F9 alone"
        );
        assert_eq!(TalkChord::parse("15,65"), Some(TalkChord { mods: 0xF, vk: 0x41 }));
        for bad in [
            "", "2", "2,", ",32", "2, 32", " 2,32", "+2,32", "16,32", "2,0", "2,255", "2,27", "2,17", "2,162", "2,91",
            "2,32,1", "0x2,32", "2;32",
        ] {
            assert_eq!(TalkChord::parse(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn the_talk_chord_held_and_let_go_in_either_order_never_takes_over() {
        for space_first in [true, false] {
            let mut a = talking(Some(CTRL_SPACE));
            let events = chord(space_first);
            assert!(
                decisions(&mut a, &events).iter().all(|d| *d == Decision::Ignore),
                "space first: {space_first}"
            );
            // Afterwards a key is a takeover again, Space alone too.
            assert_eq!(a.observe(k(true, SPACE, 0, false, 4.0), true), Decision::Interrupt);
            // The same events without the chord: its first key takes over.
            let mut a = talking(None);
            assert_eq!(decisions(&mut a, &events)[0], Decision::Interrupt);
        }
    }

    #[test]
    fn any_other_key_extra_modifier_or_lone_part_still_takes_over() {
        let first_takeover = |events: &[UserEvent]| {
            let mut a = talking(Some(CTRL_SPACE));
            decisions(&mut a, events).iter().position(|d| *d == Decision::Interrupt)
        };
        let ctrl = k(true, CTRL, 0, false, 0.0);
        // Ctrl + C, Ctrl + Shift + Space, Space alone, Shift + Space, Space then Ctrl.
        assert_eq!(first_takeover(&[ctrl, k(true, 0x43, MOD_CONTROL, false, 0.1)]), Some(1));
        let shift = k(true, SHIFT, MOD_CONTROL, false, 0.1);
        assert_eq!(first_takeover(&[ctrl, shift, k(true, SPACE, 6, false, 0.2)]), Some(1));
        assert_eq!(first_takeover(&[k(true, SPACE, 0, false, 0.0)]), Some(0));
        assert_eq!(
            first_takeover(&[k(true, SHIFT, 0, false, 0.0), k(true, SPACE, MOD_SHIFT, false, 0.1)]),
            Some(0)
        );
        assert_eq!(
            first_takeover(&[k(true, SPACE, 0, false, 0.0), k(true, CTRL, 0, false, 0.1)]),
            Some(0)
        );
        // Ctrl alone, let go: a takeover once it is up.
        assert_eq!(first_takeover(&[ctrl, k(false, CTRL, MOD_CONTROL, true, 0.5)]), Some(1));
        // While talking: another key, or Ctrl let go and pressed again.
        let held = &chord(true)[..5];
        assert_eq!(
            first_takeover(&[held, &[k(true, 0x41, MOD_CONTROL, false, 2.0)]].concat()),
            Some(5)
        );
        let again = [k(false, CTRL, MOD_CONTROL, true, 2.0), k(true, CTRL, 0, false, 2.1)];
        assert_eq!(first_takeover(&[held, &again].concat()), Some(6));
        // A click, a scroll and motion are untouched by the chord.
        for kind in [UserEventKind::MouseDown, UserEventKind::Scroll] {
            assert_eq!(
                first_takeover(&[held, &[UserEvent { kind, tag: 0, t: 2.0 }]].concat()),
                Some(5)
            );
        }
        let mv = |t| UserEvent {
            kind: UserEventKind::MouseMove { at: None },
            tag: 0,
            t,
        };
        assert_eq!(first_takeover(&[held, &[mv(2.0), mv(2.05), mv(2.1)]].concat()), Some(7));
    }

    #[test]
    fn the_chord_needs_its_modifiers_held_by_the_user_and_by_windows() {
        let space = k(true, SPACE, MOD_CONTROL, false, 1.0);
        // Windows holds Ctrl, but the user's own Ctrl went down unseen or is
        // the agent's (tagged): Space alone takes over.
        let mut a = talking(Some(CTRL_SPACE));
        let ours = UserEvent {
            tag: EVENT_TAG,
            ..k(true, CTRL, 0, false, 0.0)
        };
        assert_eq!(a.observe(ours, true), Decision::Ignore);
        assert_eq!(a.observe(space, true), Decision::Interrupt);
        // The user's Ctrl went up where the hooks did not see it: Windows
        // says it is not held, so Space alone takes over.
        let mut a = talking(Some(CTRL_SPACE));
        a.observe(k(true, CTRL, 0, false, 0.0), false);
        assert_eq!(a.observe(k(true, SPACE, 0, false, 9.0), true), Decision::Interrupt);
        // A repeat with no chord press before it is no chord.
        let mut a = talking(Some(CTRL_SPACE));
        a.observe(k(true, CTRL, 0, false, 0.0), false);
        assert_eq!(
            a.observe(k(true, SPACE, MOD_CONTROL, true, 1.0), true),
            Decision::Interrupt
        );
    }

    #[test]
    fn esc_twice_stops_while_the_chord_is_held() {
        let mut a = talking(Some(CTRL_SPACE));
        let held = &chord(true)[..5];
        assert!(decisions(&mut a, held).iter().all(|d| *d == Decision::Ignore));
        assert_eq!(
            a.observe(k(true, ESC, MOD_CONTROL, false, 2.0), true),
            Decision::Interrupt
        );
        assert_eq!(
            a.observe(k(true, ESC, MOD_CONTROL, false, 2.3), false),
            Decision::KillAll
        );
    }

    #[test]
    fn modes_gate_commands() {
        assert!(check_mode(Mode::DryRun, Some(Mode::DryRun), false, false).is_ok());
        assert!(check_mode(Mode::DryRun, Some(Mode::Drive), true, true).is_err());
        assert_eq!(
            check_mode(Mode::Background, None, false, false),
            Err("no_target_app".into())
        );
        assert!(check_mode(Mode::Drive, None, false, true).is_err());
        assert!(check_mode(Mode::Drive, None, true, false).is_ok());
        assert!(
            check_mode(Mode::Guide, None, true, true).is_err(),
            "guide never acts, even bound and consented"
        );
        assert!(check_mode(Mode::Guide, Some(Mode::Guide), true, true).is_err());
        assert_eq!(ConfirmPolicy::default(), ConfirmPolicy::Deny);
    }
}
