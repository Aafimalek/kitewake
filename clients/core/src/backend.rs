//! The OS seams. Each client implements these for its platform; `fakes`
//! implements them for tests on any OS.

use crate::frames::LumaGrid;
use crate::plan::PlannedEvent;
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode};

/// One encoded frame.
#[derive(Debug, Clone)]
pub struct Frame {
    pub jpeg: Vec<u8>,
    pub width: u32,
    pub height: u32,
    /// The process the pixels came from: Some(binding) for a Private-mode
    /// frame built only from that process's windows, None for full screen.
    pub owner: Option<TargetBinding>,
    /// The frame's luma grid, sampled from the pixels that were encoded
    /// (after masking and scaling). None: this backend does not sample one,
    /// and the session cannot tell where the screen changed.
    pub luma: Option<LumaGrid>,
}

pub trait Capture {
    /// Re-read the display layout before bounds are used for a frame
    /// (#748). Default: no-op for backends that already read live
    /// coordinates (X11) or cannot change (portal snapshots). The session
    /// calls this at the top of every capture cycle.
    fn refresh(&mut self) {}
    fn displays(&self) -> Vec<DisplayInfo>;
    /// `[x, y, w, h]` of a display in global points.
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]>;
    /// Top-level windows with their owning process (for Private mode).
    fn windows(&self) -> Vec<WindowInfo>;
    /// Capture what `plan` allows: its region, masked to `plan.keep` when set.
    /// Windows: Windows.Graphics.Capture (per window in Private mode).
    /// Linux: X11 per-window capture, or the ScreenCast portal on Wayland.
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String>;
}

#[derive(Debug, Clone, PartialEq)]
pub enum AxAction {
    Press,
    Focus,
    Insert(String),
}

/// `Accessibility::act`'s error for a press on an element that offers no
/// action to press it with. The session then clicks the element's centre,
/// checked like any click. No other refusal ever turns into a click.
pub const NO_PRESS_ACTION: &str = "bad_command: element has no press action";

pub trait Accessibility {
    /// Name of the focused edit field inside the shared region. Never its value.
    fn focused_field(&self, _target: Option<TargetBinding>, _region: [f64; 4]) -> Option<String> {
        None
    }

    /// The bound target's accessibility tree, rects in pixels of the frame
    /// that shows `region` at `frame` size. Reads only that process.
    /// Windows: UI Automation. Linux: AT-SPI.
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String>;
    /// Act on an element without the pointer (invoke, focus, set value).
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<Acted, String>;
}

/// How an element action was done, reported in `observed`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Acted {
    /// ax-press, ax-focus, ax-insert or ax-value.
    pub via: &'static str,
    /// The typed text was read back from the field after it was written, and
    /// matched. The brain takes this for proof that the text landed, so a
    /// backend that only saw no error leaves it false.
    pub verified: bool,
}

impl Acted {
    /// Done, and nothing was read back.
    pub fn by(via: &'static str) -> Acted {
        Acted { via, verified: false }
    }
}

/// What `open` started, reported in `observed` (`open`, `opened_app`) so the
/// brain can check the screen against it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Opened {
    /// An app, by the name the system shows for it.
    App(String),
    Folder,
    Url,
    /// A mailto draft.
    Draft,
}

impl Opened {
    pub fn kind(&self) -> &'static str {
        match self {
            Opened::App(_) => "app",
            Opened::Folder => "folder",
            Opened::Url => "url",
            Opened::Draft => "draft",
        }
    }
}

pub trait Input {
    /// `input_backend` in session.create.
    fn name(&self) -> &'static str;
    /// Post events. Background mode delivers to `target` only (no pointer
    /// takeover); drive mode posts system input. Returns `observed.via`.
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String>;
    /// `open "name"`, called only from a consented, full-screen Drive
    /// session. The backend resolves the name against what the system lists
    /// (apps, folders) or a checked link, and never runs a model string as a
    /// program.
    fn open(&self, _name: &str) -> Result<Opened, String> {
        Err("bad_command: this client cannot open apps or folders yet".into())
    }
    /// Where the pointer is now, in global points: where a Careful glide
    /// starts. None (the default): this backend cannot say, so the pointer
    /// jumps.
    fn pointer(&self) -> Option<(f64, f64)> {
        None
    }
    /// Private mode: whether a pointer at `x`, `y` is over the bound app's
    /// own window, the check drive mode makes before every move. A Careful
    /// glide checks its whole path with it before the first step. False
    /// (the default): this backend cannot tell, so the pointer jumps.
    fn on_target(&self, _x: f64, _y: f64, _target: TargetBinding) -> bool {
        false
    }
    /// Keys and buttons the agent holds down now (`plan::Held::names`). A
    /// backend that posts system input tracks them, leaves them out of its
    /// "user holds a modifier" check, and lets go of them in `release_all`.
    fn held(&self) -> Vec<String> {
        Vec::new()
    }
    /// Let go of everything the agent holds; returns what was released. The
    /// session calls it on Esc twice, user takeover, a failed post, `release
    /// all` and exit. A backend whose post fails part way through also
    /// releases before returning the error.
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        Ok(Vec::new())
    }
    /// Let go as a stop does (Esc twice, takeover, a failed post, exit): a
    /// held mouse button first goes back to where it went down
    /// (`Held::let_go_events`), so the control it was dragged onto does not
    /// fire. Backends that hold a button override it.
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_all()
    }
}

/// Every OS seam a client needs, boxed so the session is OS-neutral.
pub struct Backends {
    pub capture: Box<dyn Capture>,
    pub ax: Box<dyn Accessibility>,
    pub input: Box<dyn Input>,
    pub probe: Box<dyn ProcessProbe>,
}
