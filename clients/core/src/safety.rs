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
    KeyDown {
        escape: bool,
    },
    KeyUp,
    MouseDown,
    MouseUp,
    /// `at`: where the pointer went (screen pixels), when the OS says.
    /// The Assistive tolerance measures travel with it.
    MouseMove {
        at: Option<[i32; 2]>,
    },
    Scroll,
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
        }
    }
    pub fn observe(&mut self, e: UserEvent, agent_busy: bool) -> Decision {
        if e.tag == EVENT_TAG {
            return Decision::Ignore;
        }
        if let UserEventKind::KeyDown { escape: true } = e.kind {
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
            UserEventKind::KeyUp | UserEventKind::MouseUp => Decision::Ignore,
        }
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
            kind: UserEventKind::KeyDown { escape },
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
                UserEventKind::KeyDown { escape: false },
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
