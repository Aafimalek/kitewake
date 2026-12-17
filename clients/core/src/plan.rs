//! Frame pixels to global points, and a parsed line to the OS-neutral events
//! an input backend posts. Dry-run reports these as `observed.planned`.

use std::fmt;

use crate::lines::{Button, Line};

/// How the pixels of one frame map to global points.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Mapping {
    /// Area the frame shows, `[x, y, w, h]` in global points.
    pub region: [f64; 4],
    /// `[width, height]` of the frame in pixels.
    pub frame: [u32; 2],
}

impl Mapping {
    pub fn to_global(&self, px: i64, py: i64) -> Result<(f64, f64), String> {
        let [w, h] = self.frame;
        if px < 0 || py < 0 || px >= w as i64 || py >= h as i64 {
            return Err("bad_command: point outside the frame".into());
        }
        let sx = self.region[2] / w as f64;
        let sy = self.region[3] / h as f64;
        Ok((
            self.region[0] + (px as f64 + 0.5) * sx,
            self.region[1] + (py as f64 + 0.5) * sy,
        ))
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum PlannedEvent {
    MouseMove {
        x: f64,
        y: f64,
    },
    MouseDown {
        button: Button,
    },
    MouseUp {
        button: Button,
    },
    /// Wheel lines, positive up and left (CGEvent's sign, as the macOS
    /// client and the Python planner): `plan` turns the protocol's screenshot
    /// pixels (DY > 0 down, DX > 0 right) into these with [`scroll_lines`].
    Scroll {
        dx: i64,
        dy: i64,
    },
    KeyDown {
        key: String,
    },
    KeyUp {
        key: String,
    },
    /// Text typed as Unicode (no clipboard, no layout dependence).
    Unicode {
        text: String,
    },
    Sleep {
        ms: u64,
    },
}

impl fmt::Display for PlannedEvent {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let b = |b: &Button| match b {
            Button::Left => "left",
            Button::Right => "right",
            Button::Middle => "middle",
        };
        match self {
            PlannedEvent::MouseMove { x, y } => write!(f, "mouse_move {x:.1} {y:.1}"),
            PlannedEvent::MouseDown { button } => write!(f, "mouse_down {}", b(button)),
            PlannedEvent::MouseUp { button } => write!(f, "mouse_up {}", b(button)),
            PlannedEvent::Scroll { dx, dy } => write!(f, "scroll {dx} {dy}"),
            PlannedEvent::KeyDown { key } => write!(f, "key_down {key}"),
            PlannedEvent::KeyUp { key } => write!(f, "key_up {key}"),
            PlannedEvent::Unicode { text } => write!(f, "unicode {} chars", text.chars().count()),
            PlannedEvent::Sleep { ms } => write!(f, "sleep {ms}"),
        }
    }
}

/// What the agent holds down after the events it posted (drive mode): keys
/// pressed and not released (`hold control`), and mouse buttons. Input
/// backends keep one, leave these out of the "user holds a modifier" check,
/// and let go of all of them on Esc twice, takeover, a failed post and exit.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Held {
    keys: Vec<String>,
    buttons: Vec<Button>,
    /// Where the last posted move went, and where the first held button went
    /// down (global points): a stop lets go there.
    pointer: Option<(f64, f64)>,
    pressed_at: Option<(f64, f64)>,
}

/// `hold mouse right` parses to the key `mouse_right`: that button.
pub fn mouse_button(key: &str) -> Option<Button> {
    match key {
        "mouse_left" => Some(Button::Left),
        "mouse_right" => Some(Button::Right),
        "mouse_middle" => Some(Button::Middle),
        _ => None,
    }
}

fn button_name(b: Button) -> &'static str {
    match b {
        Button::Left => "mouse_left",
        Button::Right => "mouse_right",
        Button::Middle => "mouse_middle",
    }
}

impl Held {
    /// One event that went out (all of its OS records were accepted).
    pub fn apply(&mut self, e: &PlannedEvent) {
        match e {
            PlannedEvent::KeyDown { key } if !self.keys.contains(key) => self.keys.push(key.clone()),
            PlannedEvent::KeyUp { key } => self.keys.retain(|k| k != key),
            PlannedEvent::MouseMove { x, y } => self.pointer = Some((*x, *y)),
            PlannedEvent::MouseDown { button } if !self.buttons.contains(button) => {
                if self.buttons.is_empty() {
                    self.pressed_at = self.pointer;
                }
                self.buttons.push(*button)
            }
            PlannedEvent::MouseUp { button } => {
                self.buttons.retain(|b| b != button);
                if self.buttons.is_empty() {
                    self.pressed_at = None;
                }
            }
            _ => {}
        }
    }
    pub fn is_empty(&self) -> bool {
        self.keys.is_empty() && self.buttons.is_empty()
    }
    pub fn keys(&self) -> &[String] {
        &self.keys
    }
    /// Names for `computer.input.nack` `released` and `client.state` `held`
    /// (the macOS client's names: keys, then mouse_left and friends).
    pub fn names(&self) -> Vec<String> {
        self.keys
            .iter()
            .cloned()
            .chain(self.buttons.iter().map(|b| button_name(*b).to_string()))
            .collect()
    }
    /// Events that let go of everything: buttons up first, then keys up in
    /// the reverse order they went down.
    pub fn release_events(&self) -> Vec<PlannedEvent> {
        self.buttons
            .iter()
            .map(|b| PlannedEvent::MouseUp { button: *b })
            .chain(self.keys.iter().rev().map(|k| PlannedEvent::KeyUp { key: k.clone() }))
            .collect()
    }
    /// What a stop (Esc twice, takeover, a failed post, exit) lets go with:
    /// a held button first moves back to where it went down, since a button
    /// fires where it is released, then everything goes up as in
    /// `release_events`. A `release all` line uses `release_events`: it ends
    /// a drag where the pointer is.
    pub fn let_go_events(&self) -> Vec<PlannedEvent> {
        let back = match self.pressed_at {
            Some((x, y)) if !self.buttons.is_empty() => Some(PlannedEvent::MouseMove { x, y }),
            _ => None,
        };
        back.into_iter().chain(self.release_events()).collect()
    }
    pub fn clear(&mut self) {
        self.keys.clear();
        self.buttons.clear();
        self.pressed_at = None;
    }
}

/// Screenshot pixels per scroll line: the macOS client's
/// `EventPlan.scrollPxPerLine` and the Python planner's `SCROLL_PX_PER_LINE`.
pub const SCROLL_PX_PER_LINE: i64 = 40;
/// Lines per wheel notch (detent): the brain's `NOTCH_PX` of 120 px is three
/// lines of 40 px, and Windows and the X11 toolkits scroll three lines a notch.
pub const LINES_PER_NOTCH: i64 = 3;

/// Wheel lines for a scroll of `pixels` screenshot pixels, the planners' rule:
/// `-round(pixels / 40)` with Python's half-to-even rounding, and one line the
/// right way for any small non-zero distance. Positive lines move up or left.
pub fn scroll_lines(pixels: i64) -> i64 {
    let lines = (pixels as f64 / SCROLL_PX_PER_LINE as f64).round_ties_even() as i64;
    if lines == 0 { -pixels.signum() } else { -lines }
}

/// A drag as the macOS client posts it (`EventPlan`): press at `a`, wait
/// `DRAG_PRESS_MS` so the app sees a press and not a click, then
/// `DRAG_STEPS` moves along the line `DRAG_STEP_MS` apart, the last one on
/// `b`, and release there. Apps that track the pointer between press and
/// release (sliders, list reordering, selections) see a real drag instead
/// of one jump.
pub const DRAG_STEPS: u32 = 8;
pub const DRAG_STEP_MS: u64 = 12;
pub const DRAG_PRESS_MS: u64 = 50;

fn drag(a: (f64, f64), b: (f64, f64)) -> Vec<PlannedEvent> {
    use PlannedEvent::*;
    let left = Button::Left;
    let mut events = vec![
        MouseMove { x: a.0, y: a.1 },
        MouseDown { button: left },
        Sleep { ms: DRAG_PRESS_MS },
    ];
    for i in 1..=DRAG_STEPS {
        // The last step lands on `b` exactly, not on a rounded sum.
        let (x, y) = if i == DRAG_STEPS {
            b
        } else {
            let t = f64::from(i) / f64::from(DRAG_STEPS);
            (a.0 + (b.0 - a.0) * t, a.1 + (b.1 - a.1) * t)
        };
        events.extend([MouseMove { x, y }, Sleep { ms: DRAG_STEP_MS }]);
    }
    events.push(MouseUp { button: left });
    events
}

/// Settings > Speed, the three stops of the macOS slider (Careful, the
/// middle, Fast). The Mac stores the value and nothing reads it; its caption
/// says Careful waits for the screen to settle after every step. Here
/// Careful makes the real pointer glide to each target in Drive ([`glide`]),
/// so the user can follow it and take over before it clicks. Normal (the
/// Mac's default) and Fast jump, as the pointer always did.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Speed {
    Careful,
    #[default]
    Normal,
    Fast,
}

impl Speed {
    pub fn parse(s: &str) -> Option<Speed> {
        match s {
            "careful" => Some(Speed::Careful),
            "normal" => Some(Speed::Normal),
            "fast" => Some(Speed::Fast),
            _ => None,
        }
    }
}

/// One glide step: a move, then this pause.
pub const GLIDE_STEP_MS: u64 = 15;
/// Shorter moves jump: there is nothing to follow.
pub const GLIDE_MIN_POINTS: f64 = 24.0;

/// `Flight.easeInOutCubic` of the macOS companion.
fn ease_in_out_cubic(u: f64) -> f64 {
    if u < 0.5 {
        4.0 * u * u * u
    } else {
        1.0 - (-2.0 * u + 2.0).powi(3) / 2.0
    }
}

/// The points a glide from `from` to `to` passes through, `to` excluded (the
/// line's own move lands there), one every GLIDE_STEP_MS. Its length is the
/// macOS companion's flight (`Theme.Buddy.flightDuration`: distance / 900
/// per second, 0.55 to 1.2 s) at the companion's Fast pace (x1.6), so
/// 0.34 to 0.75 s, eased in and out along a straight line. The companion
/// arcs; a straight line stays on the target app's window more often.
pub fn glide(from: (f64, f64), to: (f64, f64)) -> Vec<(f64, f64)> {
    let distance = (to.0 - from.0).hypot(to.1 - from.1);
    if !distance.is_finite() || distance < GLIDE_MIN_POINTS {
        return Vec::new();
    }
    let seconds = (distance / 900.0).clamp(0.55, 1.2) / 1.6;
    let steps = (seconds * 1000.0 / GLIDE_STEP_MS as f64).round() as u32;
    (1..steps)
        .map(|i| {
            let e = ease_in_out_cubic(f64::from(i) / f64::from(steps));
            (from.0 + (to.0 - from.0) * e, from.1 + (to.1 - from.1) * e)
        })
        .collect()
}

/// Events for a pixel line. Element lines go through accessibility instead.
pub fn plan(line: &Line, map: &Mapping) -> Result<Vec<PlannedEvent>, String> {
    use PlannedEvent::*;
    let at = |x, y| map.to_global(x, y).map(|(x, y)| MouseMove { x, y });
    let click = |button: Button, n: u32| (0..n).flat_map(move |_| [MouseDown { button }, MouseUp { button }]);
    Ok(match line {
        Line::Move { x, y } => vec![at(*x, *y)?],
        Line::Click { x, y, button, count } => std::iter::once(at(*x, *y)?).chain(click(*button, *count)).collect(),
        Line::Double { x, y } => std::iter::once(at(*x, *y)?).chain(click(Button::Left, 2)).collect(),
        Line::Drag { x1, y1, x2, y2 } => drag(map.to_global(*x1, *y1)?, map.to_global(*x2, *y2)?),
        Line::Scroll { x, y, dx, dy } => vec![
            at(*x, *y)?,
            Scroll {
                dx: scroll_lines(*dx),
                dy: scroll_lines(*dy),
            },
        ],
        Line::Type { text } => vec![Unicode { text: text.clone() }],
        Line::Press { keys } => keys
            .iter()
            .map(|k| KeyDown { key: k.clone() })
            .chain(keys.iter().rev().map(|k| KeyUp { key: k.clone() }))
            .collect(),
        Line::Hold { key } => vec![match mouse_button(key) {
            Some(button) => MouseDown { button },
            None => KeyDown { key: key.clone() },
        }],
        // `release all` lets go of what the input backend holds (session).
        Line::Release { key } if key == "all" => vec![],
        Line::Release { key } => vec![match mouse_button(key) {
            Some(button) => MouseUp { button },
            None => KeyUp { key: key.clone() },
        }],
        Line::Wait { ms } => vec![Sleep { ms: *ms }],
        Line::PressElement { .. }
        | Line::TypeElement { .. }
        | Line::FocusElement { .. }
        | Line::Open { .. }
        | Line::NoInput { .. } => vec![],
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::parse;

    const MAP: Mapping = Mapping {
        region: [100.0, 50.0, 640.0, 400.0],
        frame: [1280, 800],
    };

    #[test]
    fn maps_frame_pixels_into_the_region() {
        assert_eq!(MAP.to_global(0, 0).unwrap(), (100.25, 50.25));
        assert_eq!(MAP.to_global(1279, 799).unwrap(), (739.75, 449.75));
        assert!(MAP.to_global(1280, 0).is_err());
        assert!(MAP.to_global(-1, 0).is_err());
    }

    #[test]
    fn a_stop_lets_go_where_the_button_went_down() {
        let mut h = Held::default();
        for line in ["move 10 72", "hold mouse", "move 70 74"] {
            for e in plan(&parse(line).unwrap(), &MAP).unwrap() {
                h.apply(&e);
            }
        }
        let back = MAP.to_global(10, 72).unwrap();
        assert_eq!(
            h.let_go_events(),
            [
                PlannedEvent::MouseMove { x: back.0, y: back.1 },
                PlannedEvent::MouseUp { button: Button::Left }
            ]
        );
        // A `release all` line ends the drag where the pointer is.
        assert_eq!(h.release_events(), [PlannedEvent::MouseUp { button: Button::Left }]);
        h.apply(&PlannedEvent::MouseUp { button: Button::Left });
        assert!(h.let_go_events().is_empty());
    }

    #[test]
    fn a_drag_presses_steps_along_the_line_and_releases_on_the_end() {
        use PlannedEvent::*;
        let events = plan(&parse("drag 0 0 1279 799").unwrap(), &MAP).unwrap();
        let shape: Vec<String> = events
            .iter()
            .map(|e| e.to_string().split(' ').next().unwrap().to_string())
            .collect();
        let mut want = vec!["mouse_move", "mouse_down", "sleep"];
        want.extend(["mouse_move", "sleep"].repeat(8));
        want.push("mouse_up");
        assert_eq!(shape, want);
        let sleeps: Vec<u64> = events
            .iter()
            .filter_map(|e| match e {
                Sleep { ms } => Some(*ms),
                _ => None,
            })
            .collect();
        assert_eq!(
            sleeps,
            [vec![50], vec![12; 8]].concat(),
            "a 50 ms press, then moves 12 ms apart"
        );
        let points: Vec<(f64, f64)> = events
            .iter()
            .filter_map(|e| match e {
                MouseMove { x, y } => Some((*x, *y)),
                _ => None,
            })
            .collect();
        // Press on the start, eight even steps, the last exactly on the end.
        assert_eq!(points[0], (100.25, 50.25));
        assert_eq!(*points.last().unwrap(), (739.75, 449.75));
        for pair in points.windows(2) {
            let step = (pair[1].0 - pair[0].0, pair[1].1 - pair[0].1);
            assert!(
                (step.0 - 639.5 / 8.0).abs() < 1e-9 && (step.1 - 399.5 / 8.0).abs() < 1e-9,
                "{step:?}"
            );
        }
        assert!(matches!(events[1], MouseDown { button: Button::Left }));
        assert!(matches!(events.last(), Some(MouseUp { button: Button::Left })));

        // A stop before the release lets go where the button went down.
        let mut h = Held::default();
        for e in &events[..events.len() - 1] {
            h.apply(e);
        }
        assert_eq!(h.names(), ["mouse_left"]);
        assert_eq!(
            h.let_go_events(),
            [MouseMove { x: 100.25, y: 50.25 }, MouseUp { button: Button::Left }]
        );
        for e in &events {
            h.apply(e);
        }
        assert!(h.is_empty(), "the drag holds nothing once it is done");
        assert!(
            plan(&parse("drag 0 0 1280 0").unwrap(), &MAP).is_err(),
            "the end is checked too"
        );
    }

    #[test]
    fn a_glide_eases_along_the_line_for_a_third_to_three_quarters_of_a_second() {
        let steps = |from, to| glide(from, to).len() as u64 + 1;
        // The macOS companion's flight at its Fast pace, one step every 15 ms.
        assert_eq!(
            steps((0.0, 0.0), (300.0, 0.0)) * GLIDE_STEP_MS,
            345,
            "0.55 s / 1.6 for short moves"
        );
        assert_eq!(steps((0.0, 0.0), (900.0, 0.0)) * GLIDE_STEP_MS, 630, "1 s / 1.6 at 900");
        assert_eq!(
            steps((0.0, 0.0), (5000.0, 0.0)) * GLIDE_STEP_MS,
            750,
            "1.2 s / 1.6 for long moves"
        );
        // Too short to follow: a jump. A point that is not finite never glides.
        assert!(glide((10.0, 10.0), (20.0, 20.0)).is_empty());
        assert!(glide((f64::NAN, 0.0), (500.0, 0.0)).is_empty());
        assert!(glide((f64::INFINITY, 0.0), (500.0, 0.0)).is_empty());

        let (from, to) = ((100.0, 700.0), (1100.0, 200.0));
        let path = glide(from, to);
        // On the line between the two, every step further on, never on either end.
        let t: Vec<f64> = path.iter().map(|p| (p.0 - from.0) / (to.0 - from.0)).collect();
        for (p, t) in path.iter().zip(&t) {
            assert!(
                (p.1 - (from.1 + (to.1 - from.1) * t)).abs() < 1e-9,
                "{p:?} is off the line"
            );
        }
        assert!(t.windows(2).all(|w| w[1] > w[0]));
        assert!(t[0] > 0.0 && *t.last().unwrap() < 1.0);
        // Eased: slow away from the start, fast in the middle, slow into the target.
        let step = |i: usize| t[i + 1] - t[i];
        let mid = t.len() / 2;
        assert!(step(0) < step(mid) / 4.0 && step(t.len() - 2) < step(mid) / 4.0);
    }

    #[test]
    fn speed_reads_the_three_stops_and_nothing_else() {
        assert_eq!(Speed::parse("careful"), Some(Speed::Careful));
        assert_eq!(Speed::parse("normal"), Some(Speed::Normal));
        assert_eq!(Speed::parse("fast"), Some(Speed::Fast));
        for bad in ["", "Careful", "0.5", "slow", " fast"] {
            assert_eq!(Speed::parse(bad), None, "{bad:?}");
        }
        assert_eq!(Speed::default(), Speed::Normal, "the Mac's default, which jumps");
    }

    #[test]
    fn scroll_pixels_become_signed_lines_like_the_other_planners() {
        // Public #322: the protocol's DX/DY are screenshot pixels (DY > 0
        // down), and every client wants wheel lines, positive up and left.
        for (dx, dy, lines_x, lines_y) in [
            (0, 360, 0, -9), // "scroll down": three notches of 120 px
            (120, -5, -3, 1),
            (-1, 0, 1, 0),
            (59, -60, -1, 2),
            (100, -100, -2, 2), // half lines round to even, as in the Python planner
        ] {
            let line = Line::Scroll { x: 0, y: 0, dx, dy };
            assert_eq!(
                plan(&line, &MAP).unwrap(),
                [
                    PlannedEvent::MouseMove { x: 100.25, y: 50.25 },
                    PlannedEvent::Scroll {
                        dx: lines_x,
                        dy: lines_y
                    },
                ]
            );
        }
        // The frame scale does not change the distance: lines, not pixels.
        assert_eq!(scroll_lines(0), 0);
        assert!(scroll_lines(i64::MIN) > 0);
        assert!(scroll_lines(i64::MAX) < 0);
    }

    #[test]
    fn plans_clicks_combos_and_text() {
        let click = plan(&parse("click 640 360").unwrap(), &MAP).unwrap();
        assert_eq!(
            click.iter().map(ToString::to_string).collect::<Vec<_>>(),
            ["mouse_move 420.2 230.2", "mouse_down left", "mouse_up left"]
        );
        let combo = plan(&parse("press cmd+shift+t").unwrap(), &MAP).unwrap();
        assert_eq!(
            combo.iter().map(ToString::to_string).collect::<Vec<_>>(),
            [
                "key_down cmd",
                "key_down shift",
                "key_down t",
                "key_up t",
                "key_up shift",
                "key_up cmd"
            ]
        );
        // The plan never carries typed text into logs, only its length.
        let typed = plan(&parse(r#"type "secret words""#).unwrap(), &MAP).unwrap();
        assert_eq!(typed[0].to_string(), "unicode 12 chars");
        assert!(plan(&parse("click 5000 5").unwrap(), &MAP).is_err());
    }

    #[test]
    fn held_tracks_holds_and_releases_in_reverse() {
        let mut h = Held::default();
        for line in [
            "hold control",
            "hold shift",
            "press a",
            "hold mouse",
            "hold mouse right",
            "release mouse right",
        ] {
            for e in plan(&parse(line).unwrap(), &MAP).unwrap() {
                h.apply(&e);
            }
        }
        assert_eq!(h.names(), ["control", "shift", "mouse_left"]);
        assert!(
            plan(&parse("release all").unwrap(), &MAP).unwrap().is_empty(),
            "the session releases all"
        );
        assert_eq!(
            h.release_events(),
            vec![
                PlannedEvent::MouseUp { button: Button::Left },
                PlannedEvent::KeyUp { key: "shift".into() },
                PlannedEvent::KeyUp { key: "control".into() },
            ]
        );
        h.apply(&PlannedEvent::KeyUp { key: "control".into() });
        assert_eq!(h.keys(), ["shift"]);
        h.clear();
        assert!(h.is_empty() && h.release_events().is_empty());
    }
}
