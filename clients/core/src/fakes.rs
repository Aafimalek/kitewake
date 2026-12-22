//! Fake OS backends: a fixture frame, a scripted accessibility tree, an input
//! recorder. They run on any OS and never touch the real screen, pointer or
//! keyboard, so the whole client is testable on a Mac.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

use crate::backend::{Accessibility, Acted, AxAction, Backends, Capture, Frame, Input, NO_PRESS_ACTION, Opened};
use crate::frames::LumaGrid;
use crate::plan::{Held, PlannedEvent};
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode};

/// 1280x800 JPEG: white, a blue button-sized block in the middle.
pub const FIXTURE_JPEG: &[u8] = include_bytes!("../fixtures/frame.jpg");
pub const FIXTURE_SIZE: [u32; 2] = [1280, 800];

pub struct FakeCapture {
    pub display: DisplayInfo,
    pub windows: Vec<WindowInfo>,
    /// The owner the next frames report (Private mode). None = full screen.
    pub owner: Option<TargetBinding>,
    pub grabs: Rc<RefCell<u32>>,
    /// The luma grid the next frames carry. None (the default): the fake
    /// samples nothing, like a backend that cannot tell what changed.
    pub luma: Rc<RefCell<Option<LumaGrid>>>,
}

impl FakeCapture {
    pub fn new() -> Self {
        FakeCapture {
            display: DisplayInfo {
                id: 1,
                width_pt: 1280.0,
                height_pt: 800.0,
                scale: 1.0,
                origin: [0.0, 0.0],
            },
            windows: Vec::new(),
            owner: None,
            grabs: Rc::new(RefCell::new(0)),
            luma: Rc::new(RefCell::new(None)),
        }
    }
}

impl Default for FakeCapture {
    fn default() -> Self {
        Self::new()
    }
}

impl Capture for FakeCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        vec![self.display.clone()]
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == self.display.id).then_some([
            self.display.origin[0],
            self.display.origin[1],
            self.display.width_pt,
            self.display.height_pt,
        ])
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.windows.clone()
    }
    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        *self.grabs.borrow_mut() += 1;
        // The fixture stands in for whatever the plan allows; Private-mode
        // frames report the owner the test set.
        let owner = if plan.keep.is_some() { self.owner } else { None };
        Ok(Frame {
            jpeg: FIXTURE_JPEG.to_vec(),
            width: FIXTURE_SIZE[0],
            height: FIXTURE_SIZE[1],
            owner,
            luma: self.luma.borrow().clone(),
        })
    }
}

#[derive(Default)]
pub struct FakeAccessibility {
    pub focused_field: Rc<RefCell<Option<String>>>,
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub reads: Rc<RefCell<Vec<TargetBinding>>>,
    /// Titles of elements with no action to press them with.
    pub no_press: Rc<RefCell<Vec<String>>>,
    /// The backend reads typed text back from the field, as the Windows one does.
    pub reads_back: Rc<RefCell<bool>>,
}

impl Accessibility for FakeAccessibility {
    fn focused_field(&self, _target: Option<TargetBinding>, _region: [f64; 4]) -> Option<String> {
        self.focused_field.borrow().clone()
    }
    fn tree(&mut self, target: TargetBinding, _region: [f64; 4], _frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.reads.borrow_mut().push(target);
        Ok(self.tree.borrow().clone())
    }
    fn act(&mut self, _target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<Acted, String> {
        let name = element.title.clone().or(element.label.clone()).unwrap_or_default();
        if *action == AxAction::Press && self.no_press.borrow().contains(&name) {
            return Err(NO_PRESS_ACTION.into());
        }
        self.acted.borrow_mut().push((name, action.clone()));
        Ok(match action {
            AxAction::Press => Acted::by("ax-press"),
            AxAction::Focus => Acted::by("ax-focus"),
            AxAction::Insert(_) => Acted {
                via: "ax-insert",
                verified: *self.reads_back.borrow(),
            },
        })
    }
}

/// Records what would be posted and what the agent would hold. `fail_after`
/// makes the next post stop after that many events, like a SendInput call
/// that Windows cuts short; the fake then releases, as a real backend must.
#[derive(Default)]
pub struct FakeInput {
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    /// Every release, with what it let go of.
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    /// Every name `open` was given; each opens as an app of that name.
    pub opened: Rc<RefCell<Vec<String>>>,
    /// Where the pointer is: None until a test puts it somewhere or a move
    /// is posted.
    pub pointer: Rc<RefCell<Option<(f64, f64)>>>,
    /// The bound app's window, `[x, y, w, h]` in global points (`on_target`).
    pub window: Rc<RefCell<Option<[f64; 4]>>>,
}

impl Input for FakeInput {
    fn name(&self) -> &'static str {
        "fake"
    }
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        assert!(
            !mode.posts_nothing(),
            "dry-run and guide must never reach an input backend"
        );
        let cut = self.fail_after.borrow_mut().take();
        for e in events.iter().take(cut.unwrap_or(usize::MAX)) {
            self.posted.borrow_mut().push((mode, e.clone()));
            self.held.borrow_mut().apply(e);
            if let PlannedEvent::MouseMove { x, y } = e {
                *self.pointer.borrow_mut() = Some((*x, *y));
            }
        }
        if cut.is_some_and(|n| n < events.len()) {
            self.release_all()?;
            return Err("input: blocked part way (fake)".into());
        }
        Ok(if mode == Mode::Background && target.is_some() {
            "pid-events"
        } else {
            "hid-events"
        })
    }
    fn open(&self, name: &str) -> Result<Opened, String> {
        self.opened.borrow_mut().push(name.into());
        Ok(Opened::App(name.into()))
    }
    fn pointer(&self) -> Option<(f64, f64)> {
        *self.pointer.borrow()
    }
    fn on_target(&self, x: f64, y: f64, _target: TargetBinding) -> bool {
        self.window
            .borrow()
            .is_some_and(|[wx, wy, w, h]| (wx..wx + w).contains(&x) && (wy..wy + h).contains(&y))
    }
    fn held(&self) -> Vec<String> {
        self.held.borrow().names()
    }
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().release_events();
        self.release_with(ups)
    }
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().let_go_events();
        self.release_with(ups)
    }
}

impl FakeInput {
    fn release_with(&mut self, ups: Vec<PlannedEvent>) -> Result<Vec<String>, String> {
        let names = self.held.borrow().names();
        let mode = self.posted.borrow().last().map(|(m, _)| *m).unwrap_or(Mode::Drive);
        self.posted.borrow_mut().extend(ups.into_iter().map(|e| (mode, e)));
        self.held.borrow_mut().clear();
        self.released.borrow_mut().push(names.clone());
        Ok(names)
    }
}

#[derive(Default, Clone)]
pub struct FakeProbe {
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
}

impl ProcessProbe for FakeProbe {
    fn start_time(&self, pid: u32) -> Option<u64> {
        self.alive.borrow().get(&pid).copied()
    }
}

/// Handles to inspect the fakes after they are boxed into `Backends`.
pub struct FakeHandles {
    pub focused_field: Rc<RefCell<Option<String>>>,
    pub grabs: Rc<RefCell<u32>>,
    pub luma: Rc<RefCell<Option<LumaGrid>>>,
    pub no_press: Rc<RefCell<Vec<String>>>,
    /// The backend reads typed text back from the field, as the Windows one does.
    pub reads_back: Rc<RefCell<bool>>,
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub ax_reads: Rc<RefCell<Vec<TargetBinding>>>,
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    pub opened: Rc<RefCell<Vec<String>>>,
    pub pointer: Rc<RefCell<Option<(f64, f64)>>>,
    pub window: Rc<RefCell<Option<[f64; 4]>>>,
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
}

/// Fake backends. `target` makes the fake capture report frames from that
/// app instance and lists one window for it; it is also alive in the probe.
pub fn backends(target: Option<TargetBinding>) -> (Backends, FakeHandles) {
    let mut capture = FakeCapture::new();
    let probe = FakeProbe::default();
    let input = FakeInput::default();
    if let Some(t) = target {
        let rect = [100.0, 100.0, 800.0, 500.0];
        capture.owner = Some(t);
        capture.windows.push(WindowInfo {
            owner: t,
            rect,
            on_screen: true,
        });
        probe.alive.borrow_mut().insert(t.pid, t.start_time);
        *input.window.borrow_mut() = Some(rect);
    }
    let ax = FakeAccessibility::default();
    let handles = FakeHandles {
        focused_field: ax.focused_field.clone(),
        grabs: capture.grabs.clone(),
        luma: capture.luma.clone(),
        no_press: ax.no_press.clone(),
        reads_back: ax.reads_back.clone(),
        tree: ax.tree.clone(),
        acted: ax.acted.clone(),
        ax_reads: ax.reads.clone(),
        posted: input.posted.clone(),
        held: input.held.clone(),
        released: input.released.clone(),
        fail_after: input.fail_after.clone(),
        opened: input.opened.clone(),
        pointer: input.pointer.clone(),
        window: input.window.clone(),
        alive: probe.alive.clone(),
    };
    (
        Backends {
            capture: Box::new(capture),
            ax: Box::new(ax),
            input: Box::new(input),
            probe: Box::new(probe),
        },
        handles,
    )
}
