//! The frames the session sent, and where each one changed since the frame
//! before it, so a pixel command written against an old frame is dropped
//! when the screen changed near its point (the macOS client's `FrameGate`
//! and `FrameHistory`; PROTOCOL.md "Ordering and freshness"). Pure.

use std::collections::VecDeque;

use crate::plan::Mapping;

/// A luma sample grid of one frame: `GRID_COLS` x `GRID_ROWS` points at
/// cell centres, about one every 5 px of a 1280 px frame. A coarser grid
/// missed a few typed characters on macOS.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LumaGrid {
    width: u32,
    height: u32,
    cells: Vec<u8>,
}

pub const GRID_COLS: u32 = 256;
pub const GRID_ROWS: u32 = 160;

impl LumaGrid {
    /// Sample a `width` x `height` frame; `rgb(x, y)` reads one pixel.
    pub fn sample(width: u32, height: u32, rgb: impl Fn(u32, u32) -> [u8; 3]) -> LumaGrid {
        let mut cells = Vec::with_capacity((GRID_COLS * GRID_ROWS) as usize);
        if width > 0 && height > 0 {
            let at = |i: u32, n: u32, size: u32| {
                ((u64::from(i) * u64::from(size) + u64::from(size) / 2) / u64::from(n)) as u32
            };
            for r in 0..GRID_ROWS {
                let y = at(r, GRID_ROWS, height).min(height - 1);
                for c in 0..GRID_COLS {
                    let [red, green, blue] = rgb(at(c, GRID_COLS, width).min(width - 1), y);
                    let luma = (u32::from(red) * 77 + u32::from(green) * 150 + u32::from(blue) * 29) >> 8;
                    cells.push(luma as u8);
                }
            }
        }
        LumaGrid { width, height, cells }
    }
}

/// Where a frame changed since the frame sent before it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Changed {
    /// The capture backend sampled no grid (the Linux backends today).
    Unknown,
    /// Nothing moved by more than the threshold anywhere.
    Nothing,
    /// `[x, y, w, h]` in frame pixels around everything that changed.
    Area([i64; 4]),
}

/// Compares each frame with the last one that changed (`FrameGate.swift`).
/// The baseline stays until a change shows, so small updates that each stay
/// under the threshold add up instead of passing one by one.
#[derive(Debug, Clone, Default)]
pub struct ChangeGate {
    last: Option<(LumaGrid, [f64; 4])>,
}

/// A grid point counts as changed past this luma difference (of 255).
const THRESHOLD: u8 = 6;

impl ChangeGate {
    /// Feed the grid of the frame that shows `region` (global points). A new
    /// size or region is a change of the whole frame: the same pixels then
    /// map to other places on screen.
    pub fn feed(&mut self, grid: Option<LumaGrid>, region: [f64; 4]) -> Changed {
        let Some(grid) = grid else {
            self.last = None;
            return Changed::Unknown;
        };
        let whole = Changed::Area([0, 0, i64::from(grid.width), i64::from(grid.height)]);
        let Some((prev, prev_region)) = &self.last else {
            self.last = Some((grid, region));
            return whole;
        };
        if (prev.width, prev.height, prev.cells.len(), *prev_region)
            != (grid.width, grid.height, grid.cells.len(), region)
        {
            self.last = Some((grid, region));
            return whole;
        }
        let (mut min_c, mut min_r, mut max_c, mut max_r) = (u32::MAX, u32::MAX, 0, 0);
        let mut any = false;
        for (i, (a, b)) in prev.cells.iter().zip(&grid.cells).enumerate() {
            if a.abs_diff(*b) > THRESHOLD {
                let (r, c) = (i as u32 / GRID_COLS, i as u32 % GRID_COLS);
                (min_c, max_c, min_r, max_r) = (min_c.min(c), max_c.max(c), min_r.min(r), max_r.max(r));
                any = true;
            }
        }
        if !any {
            return Changed::Nothing;
        }
        let cell_w = f64::from(grid.width) / f64::from(GRID_COLS);
        let cell_h = f64::from(grid.height) / f64::from(GRID_ROWS);
        let (x, y) = ((f64::from(min_c) * cell_w) as i64, (f64::from(min_r) * cell_h) as i64);
        let w = (f64::from(max_c + 1) * cell_w) as i64 - x;
        let h = (f64::from(max_r + 1) * cell_h) as i64 - y;
        self.last = Some((grid, region));
        Changed::Area([x, y, w, h])
    }
}

/// One frame the session sent.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SentFrame {
    pub seq: u32,
    pub map: Mapping,
    /// When its pixels were captured, on the session clock (seconds).
    pub at: f64,
    pub changed: Changed,
}

/// A command written against a frame older than this, when the screen
/// changed near its point since, is dropped (`stale_target`).
pub const STALE_AFTER_S: f64 = 1.5;
/// How close to a command's point a change counts, in frame pixels.
pub const NEAR_PX: i64 = 48;
/// Frames kept: commands name one of these, or get `no_frame_mapping`.
const KEEP: usize = 16;

#[derive(Debug, Clone, Default)]
pub struct FrameHistory {
    frames: VecDeque<SentFrame>,
}

impl FrameHistory {
    pub fn push(&mut self, f: SentFrame) {
        self.frames.push_back(f);
        while self.frames.len() > KEEP {
            self.frames.pop_front();
        }
    }

    pub fn get(&self, seq: u32) -> Option<&SentFrame> {
        self.frames.iter().find(|f| f.seq == seq)
    }

    pub fn latest(&self) -> Option<&SentFrame> {
        self.frames.back()
    }

    /// True when a command written against frame `seq` at `points` (its
    /// frame pixels) should be dropped at `now`: the frame is older than
    /// `STALE_AFTER_S` and a later frame changed within `NEAR_PX` of a point.
    /// A frame whose change is `Unknown` is no evidence either way; the
    /// brain's own pixel check still ran before it sent the command.
    pub fn is_stale(&self, seq: u32, now: f64, points: &[(i64, i64)]) -> bool {
        let Some(base) = self.get(seq) else {
            return false;
        };
        if now - base.at <= STALE_AFTER_S {
            return false;
        }
        self.frames.iter().filter(|f| f.seq > seq).any(|f| match f.changed {
            Changed::Area([x, y, w, h]) => points.iter().any(|&(px, py)| {
                px + NEAR_PX >= x && px - NEAR_PX <= x + w && py + NEAR_PX >= y && py - NEAR_PX <= y + h
            }),
            Changed::Nothing | Changed::Unknown => false,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const REGION: [f64; 4] = [0.0, 0.0, 1280.0, 800.0];

    /// A 1280x800 grey frame with white `[x, y, w, h]` blocks.
    fn frame(blocks: &[[u32; 4]]) -> LumaGrid {
        let blocks = blocks.to_vec();
        LumaGrid::sample(1280, 800, move |px, py| {
            let inside = |&[x, y, w, h]: &[u32; 4]| (x..x + w).contains(&px) && (y..y + h).contains(&py);
            if blocks.iter().any(inside) { [255; 3] } else { [128; 3] }
        })
    }

    /// Whether `[x, y, w, h]` covers `want` and reaches at most `slack` px past it.
    fn around(got: Changed, want: [i64; 4], slack: i64) -> bool {
        let Changed::Area([x, y, w, h]) = got else {
            return false;
        };
        let [wx, wy, ww, wh] = want;
        (x <= wx && y <= wy && x + w >= wx + ww && y + h >= wy + wh)
            && (x >= wx - slack && y >= wy - slack && x + w <= wx + ww + slack && y + h <= wy + wh + slack)
    }

    #[test]
    fn the_gate_reports_where_a_frame_changed() {
        let mut g = ChangeGate::default();
        assert_eq!(
            g.feed(Some(frame(&[])), REGION),
            Changed::Area([0, 0, 1280, 800]),
            "first frame"
        );
        assert_eq!(g.feed(Some(frame(&[])), REGION), Changed::Nothing);
        // A 30 px block at 600,400 changes only the cells around it.
        let block = [600, 400, 30, 30];
        let got = g.feed(Some(frame(&[block])), REGION);
        assert!(around(got, [600, 400, 30, 30], 10), "{got:?}");
        assert_eq!(g.feed(Some(frame(&[block])), REGION), Changed::Nothing);
        // One typed character, 8x14 px, shows too.
        let got = g.feed(Some(frame(&[block, [200, 200, 8, 14]])), REGION);
        assert!(around(got, [200, 200, 8, 14], 10), "{got:?}");
        // Another size or another region is a change everywhere.
        let small = LumaGrid::sample(640, 400, |_, _| [128; 3]);
        assert_eq!(g.feed(Some(small.clone()), REGION), Changed::Area([0, 0, 640, 400]));
        assert_eq!(
            g.feed(Some(small), [10.0, 0.0, 1280.0, 800.0]),
            Changed::Area([0, 0, 640, 400]),
            "the window moved"
        );
        // No grid: nothing known, and the next grid starts over.
        assert_eq!(g.feed(None, REGION), Changed::Unknown);
        assert_eq!(g.feed(Some(frame(&[])), REGION), Changed::Area([0, 0, 1280, 800]));
    }

    #[test]
    fn small_changes_add_up_against_the_last_changed_frame() {
        let shade = |v: u8| LumaGrid::sample(1280, 800, move |px, _| if px < 100 { [v; 3] } else { [128; 3] });
        let mut g = ChangeGate::default();
        g.feed(Some(shade(128)), REGION);
        assert_eq!(
            g.feed(Some(shade(132)), REGION),
            Changed::Nothing,
            "4 is under the threshold"
        );
        let Changed::Area([x, _, w, _]) = g.feed(Some(shade(136)), REGION) else {
            panic!("8 since the baseline is over it");
        };
        assert!(x == 0 && w <= 105, "{x} {w}");
    }

    fn sent(seq: u32, at: f64, changed: Changed) -> SentFrame {
        SentFrame {
            seq,
            map: Mapping {
                region: REGION,
                frame: [1280, 800],
            },
            at,
            changed,
        }
    }

    #[test]
    fn a_command_on_an_old_frame_is_stale_only_when_its_point_changed_since() {
        let mut h = FrameHistory::default();
        h.push(sent(1, 10.0, Changed::Area([0, 0, 1280, 800])));
        h.push(sent(2, 10.4, Changed::Nothing));
        h.push(sent(3, 10.8, Changed::Area([600, 400, 30, 30])));
        h.push(sent(4, 11.2, Changed::Unknown));
        let near = [(650, 420)]; // 20 px right of the change
        let far = [(100, 100)];
        assert!(!h.is_stale(1, 11.5, &near), "1.5 s old is not stale yet");
        assert!(h.is_stale(1, 11.6, &near));
        assert!(!h.is_stale(1, 11.6, &far), "the change is far from the point");
        assert!(!h.is_stale(1, 11.6, &[(690, 420)]), "49 px away");
        assert!(
            h.is_stale(1, 11.6, &[(100, 100), (620, 470)]),
            "a drag that ends near it"
        );
        assert!(!h.is_stale(3, 20.0, &near), "nothing known changed after frame 3");
        assert!(!h.is_stale(4, 20.0, &near), "the newest frame");
        assert!(!h.is_stale(9, 20.0, &near), "a frame not kept");
        assert_eq!(h.latest().map(|f| f.seq), Some(4));
        for seq in 5..30 {
            h.push(sent(seq, 12.0, Changed::Nothing));
        }
        assert!(h.get(1).is_none() && h.get(14).is_some(), "the last 16 are kept");
    }
}
