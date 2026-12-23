//! Element tables on the bound target only: ElementFromHandleBuildCache on each
//! of the target's top-level windows with one cache request (control view,
//! subtree), then `uia::to_ax`. Field values are read afterwards for plain
//! text fields only; a password field, and anything under one, is never read.
//!
//! A Store app is read from its CoreWindow (winlist::owner), never from the
//! frame host that draws every Store app.
//! Drive also checks the foreground window's focused field for the safety
//! gate. That check never reads a field value or builds an element table.
//!
//! Acting never touches the pointer: InvokePattern, TogglePattern,
//! SelectionItemPattern, ExpandCollapsePattern, ValuePattern.SetValue and
//! SetFocus on the element the session picked from the table, and as the last
//! press choice LegacyIAccessible DoDefaultAction (classic Win32 controls with
//! none of those patterns). One action is chosen in `uia::plan_act`; never a
//! password field.
//!
//! `type #N` writes the field's whole value once, with the text at the caret
//! of a focused field or after the old value, reads it back, and puts the
//! caret after the text (`write`). The caret comes from the TextPattern, or
//! for a classic edit control, which has none, from EM_GETSEL (`Caret`).

use std::time::{Duration, Instant};

use freefall_client_core::backend::{APP_BUSY, Accessibility, AxAction};
use freefall_client_core::privacy::{AxNode, TargetBinding};
use freefall_client_core::protocol::AxElement;
use windows::Win32::Foundation::{HWND, LPARAM, WPARAM};
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
use windows::Win32::UI::Accessibility::{
    CUIAutomation8, IUIAutomation, IUIAutomation2, IUIAutomationCacheRequest, IUIAutomationElement,
    IUIAutomationExpandCollapsePattern, IUIAutomationInvokePattern, IUIAutomationLegacyIAccessiblePattern,
    IUIAutomationSelectionItemPattern, IUIAutomationTextPattern, IUIAutomationTogglePattern, IUIAutomationValuePattern,
    TextPatternRangeEndpoint_End, TextPatternRangeEndpoint_Start, TextUnit_Character, TreeScope_Element,
    TreeScope_Subtree, UIA_AutomationIdPropertyId, UIA_BoundingRectanglePropertyId, UIA_ClassNamePropertyId,
    UIA_ControlTypePropertyId, UIA_ExpandCollapsePatternId, UIA_HasKeyboardFocusPropertyId, UIA_HelpTextPropertyId,
    UIA_InvokePatternId, UIA_IsDialogPropertyId, UIA_IsEnabledPropertyId, UIA_IsPasswordPropertyId,
    UIA_LegacyIAccessiblePatternId, UIA_NamePropertyId, UIA_NativeWindowHandlePropertyId, UIA_PROPERTY_ID,
    UIA_ProcessIdPropertyId, UIA_SelectionItemPatternId, UIA_TextPatternId, UIA_TogglePatternId, UIA_ValuePatternId,
    UIA_WindowIsModalPropertyId,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GUITHREADINFO, GetForegroundWindow, GetGUIThreadInfo, SMTO_ABORTIFHUNG, SMTO_BLOCK, SendMessageTimeoutW,
};
use windows::core::{BSTR, Interface};

use super::probe;
use crate::uia::{self, Patterns, UiaAct, UiaElement, property};
use crate::winlist;

// The pure module's ids are the SDK's: checked when this compiles for Windows.
const _: () = {
    assert!(UIA_BoundingRectanglePropertyId.0 == property::BOUNDING_RECTANGLE);
    assert!(UIA_ProcessIdPropertyId.0 == property::PROCESS_ID);
    assert!(UIA_ControlTypePropertyId.0 == property::CONTROL_TYPE);
    assert!(UIA_NamePropertyId.0 == property::NAME);
    assert!(UIA_IsEnabledPropertyId.0 == property::IS_ENABLED);
    assert!(UIA_AutomationIdPropertyId.0 == property::AUTOMATION_ID);
    assert!(UIA_HelpTextPropertyId.0 == property::HELP_TEXT);
    assert!(UIA_IsPasswordPropertyId.0 == property::IS_PASSWORD);
    assert!(UIA_ClassNamePropertyId.0 == property::CLASS_NAME);
    assert!(UIA_WindowIsModalPropertyId.0 == property::WINDOW_IS_MODAL);
    assert!(UIA_IsDialogPropertyId.0 == property::IS_DIALOG);
};

/// Bounds of one read, so a huge app cannot stall the session.
const MAX_NODES: usize = 3000;
const MAX_DEPTH: usize = 40;

/// How long one call waits for an app that stopped answering in the middle
/// of a read (20 s by default, and a read makes several).
const CALL_TIMEOUT_MS: u32 = 5000;
/// A read that took longer is asked about again: after a timeout UI
/// Automation returns what it has, without the rest (a password field).
const SLOW_READ: Duration = Duration::from_secs(1);

/// Bounds that could not be read. Not the same as empty bounds, UI
/// Automation's answer for an element that shows nothing: a password field
/// with these is somewhere in the picture, so no frame is sent
/// (`capture::mask_nodes`).
const UNKNOWN_RECT: [i64; 4] = [0, 0, -1, -1];

/// UI Automation text as a `String`. An unpaired surrogate becomes U+FFFD, as `BSTR`'s `Display` did
/// before windows 0.101 dropped it.
fn bstr_string(s: BSTR) -> String {
    String::from_utf16_lossy(&s)
}

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("uia: {what}: {e}")
}

/// A cached boolean property; false when it is not cached, not supported or
/// not a boolean.
unsafe fn cached_bool(e: &IUIAutomationElement, id: i32) -> bool {
    // SAFETY: a cached read on an element from this thread's UIA client.
    unsafe { e.GetCachedPropertyValue(UIA_PROPERTY_ID(id)) }
        .ok()
        .and_then(|v| bool::try_from(&v).ok())
        .unwrap_or(false)
}

pub struct WinAx {
    /// Background mode (#747): focus-stealing UIA actions are refused.
    background: bool,
    uia: IUIAutomation,
    cache: IUIAutomationCacheRequest,
    /// Live elements of the last read, indexed by `UiaElement::handle`.
    store: Vec<IUIAutomationElement>,
    last: Vec<UiaElement>,
}

impl WinAx {
    pub fn new(background: bool) -> Result<WinAx, String> {
        // SAFETY: COM is initialized (MTA) by win::init.
        unsafe {
            let uia: IUIAutomation2 =
                CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER).map_err(err("CUIAutomation8"))?;
            uia.SetTransactionTimeout(CALL_TIMEOUT_MS).map_err(err("timeout"))?;
            let uia: IUIAutomation = uia.cast().map_err(err("IUIAutomation"))?;
            let cache = uia.CreateCacheRequest().map_err(err("cache request"))?;
            for id in property::CACHED {
                cache.AddProperty(UIA_PROPERTY_ID(id)).map_err(err("cache property"))?;
            }
            for id in property::DIALOG {
                // An older system refuses IsDialog: the others still tell a dialog.
                let _ = cache.AddProperty(UIA_PROPERTY_ID(id));
            }
            cache.SetTreeScope(TreeScope_Subtree).map_err(err("tree scope"))?;
            cache
                .SetTreeFilter(&uia.ControlViewCondition().map_err(err("control view"))?)
                .map_err(err("tree filter"))?;
            Ok(WinAx {
                background,
                uia,
                cache,
                store: Vec::new(),
                last: Vec::new(),
            })
        }
    }

    fn cached(e: &IUIAutomationElement) -> UiaElement {
        // SAFETY: cached reads on an element from this thread's UIA client.
        unsafe {
            let control_type = e.CachedControlType().map(|c| c.0).unwrap_or(0); // unknown: "group", never listed as a control
            let is_password = e.CachedIsPassword().map(|b| b.as_bool()).unwrap_or(true); // unknown: treat as secret
            // Screen rect for now; mapped to frame pixels by `tree`.
            let rect = match e.CachedBoundingRectangle() {
                Ok(r) => [
                    r.left as i64,
                    r.top as i64,
                    r.right as i64 - r.left as i64,
                    r.bottom as i64 - r.top as i64,
                ],
                Err(_) if is_password => UNKNOWN_RECT,
                Err(_) => [0; 4],
            };
            UiaElement {
                control_type,
                name: e.CachedName().map(bstr_string).unwrap_or_default(),
                automation_id: e.CachedAutomationId().map(bstr_string).unwrap_or_default(),
                help_text: e.CachedHelpText().map(bstr_string).unwrap_or_default(),
                is_enabled: e.CachedIsEnabled().map(|b| b.as_bool()).unwrap_or(false),
                is_password,
                process_id: e.CachedProcessId().unwrap_or(0) as u32,
                class_name: e.CachedClassName().map(bstr_string).unwrap_or_default(),
                is_dialog: cached_bool(e, property::IS_DIALOG),
                is_modal: cached_bool(e, property::WINDOW_IS_MODAL),
                rect,
                ..Default::default()
            }
        }
    }

    /// `window`: the one the read started from, asked before every call that
    /// waits for the app.
    fn read(
        &mut self,
        e: &IUIAutomationElement,
        window: HWND,
        under_password: bool,
        depth: usize,
    ) -> Result<UiaElement, String> {
        // SAFETY: elements of the bound target from this thread's UIA client.
        unsafe {
            let mut out = Self::cached(e);
            out.handle = self.store.len();
            self.store.push(e.clone());
            if uia::reads_value(out.control_type, out.is_password, under_password)
                && let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            {
                if probe::not_responding(window) {
                    return Err(APP_BUSY.into());
                }
                if let Ok(v) = p.CurrentValue() {
                    out.value = Some(uia::clip_value(&bstr_string(v)));
                }
            }
            if depth < MAX_DEPTH
                && self.store.len() < MAX_NODES
                && let Ok(children) = e.GetCachedChildren()
            {
                let n = children.Length().unwrap_or(0);
                for i in 0..n {
                    if self.store.len() >= MAX_NODES {
                        break;
                    }
                    if let Ok(c) = children.GetElement(i) {
                        let child = self.read(&c, window, under_password || out.is_password, depth + 1)?;
                        out.children.push(child);
                    }
                }
            }
            Ok(out)
        }
    }

    fn patterns(e: &IUIAutomationElement) -> Patterns {
        // SAFETY: pattern queries on a live element; failures mean "not supported".
        unsafe {
            Patterns {
                invoke: e
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .is_ok(),
                toggle: e
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .is_ok(),
                selection_item: e
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .is_ok(),
                expand_collapse: e
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .is_ok(),
                value: e
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .is_ok(),
                default_action: e
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.CurrentDefaultAction())
                    .is_ok_and(|a| !a.is_empty()),
            }
        }
    }
}

fn map_rects(e: &mut UiaElement, region: [f64; 4], frame: [u32; 2]) {
    let r = e.rect;
    e.rect = uia::frame_rect([r[0] as f64, r[1] as f64, r[2] as f64, r[3] as f64], region, frame);
    for c in &mut e.children {
        map_rects(c, region, frame);
    }
}

impl Accessibility for WinAx {
    fn focused_field(&self, target: Option<TargetBinding>, region: [f64; 4]) -> Option<String> {
        let mut gui = GUITHREADINFO {
            cbSize: size_of::<GUITHREADINFO>() as u32,
            ..Default::default()
        };
        // SAFETY: check the foreground and focused window handles before
        // asking UIA. Walk only from the focused control up to its window.
        unsafe {
            GetGUIThreadInfo(0, &mut gui).ok()?;
            let front = gui.hwndActive;
            let pid = probe::pid_of(front);
            let start = probe::start_time(pid)?;
            if target.is_some_and(|t| t.pid != pid || t.start_time != start)
                || probe::pid_of(gui.hwndFocus) != pid
                || front != GetForegroundWindow()
                || probe::not_responding(gui.hwndFocus)
            {
                return None;
            }
            let cache = self.cache.Clone().ok()?;
            cache.SetTreeScope(TreeScope_Element).ok()?;
            cache.AddProperty(UIA_NativeWindowHandlePropertyId).ok()?;
            let root = self.uia.ElementFromHandle(gui.hwndFocus).ok()?;
            let focused = self
                .uia
                .CreatePropertyCondition(UIA_HasKeyboardFocusPropertyId, &true.into())
                .ok()?;
            let field = root.FindFirstBuildCache(TreeScope_Subtree, &focused, &cache).ok()?;
            if field.CachedControlType().ok()?.0 != uia::control::EDIT || field.CurrentIsOffscreen().ok()?.as_bool() {
                return None;
            }
            let walker = self.uia.RawViewWalker().ok()?;
            let mut node = field.clone();
            let mut path = Vec::new();
            for _ in 0..MAX_DEPTH {
                if node.CachedProcessId().ok()? as u32 != pid {
                    return None;
                }
                path.push(Self::cached(&node));
                if node.CachedNativeWindowHandle().ok() == Some(front) {
                    let title = uia::focused_field(&path, pid, region)?;
                    return (field.CurrentHasKeyboardFocus().ok()?.as_bool()
                        && GetForegroundWindow() == front
                        && probe::start_time(pid) == Some(start))
                    .then_some(title);
                }
                node = walker.GetParentElementBuildCache(&node, &cache).ok()?;
            }
            None
        }
    }

    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.store.clear();
        self.last.clear();
        if probe::start_time(target.pid) != Some(target.start_time) {
            return Err("uia: the target app exited".into());
        }
        // Only the target's own top-level windows: no other process is read.
        // File Explorer's desktop and taskbars are left out (winlist::ax_windows).
        let windows = probe::windows();
        let classes: Vec<(isize, String)> = winlist::paint_order(&windows, target)
            .into_iter()
            .rev()
            .map(|(hwnd, _)| (hwnd, probe::class_name(probe::hwnd(hwnd))))
            .collect();
        let classes: Vec<(isize, &str)> = classes.iter().map(|(h, c)| (*h, c.as_str())).collect();
        for hwnd in winlist::ax_windows(&classes) {
            // A Store app is read from its CoreWindow: the frame around it
            // belongs to the frame host, and to_ax drops other processes' nodes.
            let (pid, root) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid {
                continue; // changed owner between the list and the read
            }
            let window = probe::hwnd(root);
            let started = Instant::now();
            if probe::not_responding(window) {
                return Err(APP_BUSY.into());
            }
            // SAFETY: a window of the target, checked just above.
            let root = match unsafe { self.uia.ElementFromHandleBuildCache(window, &self.cache) } {
                Ok(r) => r,
                Err(_) if probe::not_responding(window) => return Err(APP_BUSY.into()),
                Err(_) => continue, // closed between the list and the read
            };
            let mut e = self.read(&root, window, false, 0)?;
            if started.elapsed() > SLOW_READ && probe::not_responding(window) {
                return Err(APP_BUSY.into());
            }
            map_rects(&mut e, region, frame);
            self.last.push(e);
        }
        let start = probe::memo_start_time();
        Ok(self.last.iter().map(|e| uia::to_ax(e, &start)).collect())
    }

    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let start = probe::memo_start_time();
        let found = uia::locate(&self.last, element, &start, target)
            .ok_or("stale_target")?
            .clone();
        let live = self.store.get(found.handle).ok_or("stale_target")?.clone();
        let mut e = found;
        e.patterns = Self::patterns(&live);
        // The field as it is now (never read for a password field: plan_act
        // refuses those before anything is read or written).
        let (field, caret) = match action {
            // SAFETY: patterns of a live, non-password element of the target.
            AxAction::Insert(_) if !e.is_password => unsafe { field(&live, target)? },
            _ => (None, None),
        };
        let act = uia::plan_act(&e, action, field.as_ref(), self.background)?;
        // SAFETY: pattern calls on a live element of the bound target.
        unsafe {
            match &act {
                UiaAct::Invoke => live
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .and_then(|p| p.Invoke()),
                UiaAct::Toggle => live
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .and_then(|p| p.Toggle()),
                UiaAct::Select => live
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .and_then(|p| p.Select()),
                UiaAct::Expand => live
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .and_then(|p| p.Expand()),
                UiaAct::DefaultAction => live
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.DoDefaultAction()),
                UiaAct::Focus => live.SetFocus(),
                UiaAct::Insert(insert) => return write(&live, insert, caret.as_ref()).map(|()| act.via()),
            }
        }
        .map_err(err("act"))?;
        Ok(act.via())
    }
}

/// How long an insert reads the value back after SetValue, polling every
/// READ_BACK_STEP: the macOS client's `axTypeSettleTimeout`.
const READ_BACK: Duration = Duration::from_millis(200);
const READ_BACK_STEP: Duration = Duration::from_millis(10);

/// The field `type #N` writes to: its whole value and, when it has the
/// keyboard focus, the selection the text replaces and where that caret is
/// read. None when it has no value to read. Never called for a password
/// field.
unsafe fn field(
    live: &IUIAutomationElement,
    target: TargetBinding,
) -> Result<(Option<uia::Field>, Option<Caret>), String> {
    // SAFETY: pattern reads on a live element of the bound target.
    unsafe {
        let Ok(p) = live.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) else {
            return Ok((None, None));
        };
        if p.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true) {
            return Err("bad_command: the field is read-only".into());
        }
        let Ok(value) = p.CurrentValue().map(bstr_string) else {
            return Ok((None, None));
        };
        // UI Automation reads a classic edit control's value only up to
        // 4,096 characters. Writing back a cut value would drop the rest of
        // the user's text, so a field that holds more is refused.
        let edit = edit_window(live, target);
        if let Some(units) = edit.and_then(|hwnd| send(hwnd, WM_GETTEXTLENGTH, 0, 0))
            && units != value.encode_utf16().count()
        {
            return Err(format!(
                "bad_command: the field holds {units} characters and UI Automation reads {}; nothing was written",
                value.encode_utf16().count()
            ));
        }
        // Without the keyboard focus a field shows no caret; the text then
        // follows the value, as it did before carets were read.
        let caret = if live.CurrentHasKeyboardFocus().is_ok_and(|b| b.as_bool()) {
            Caret::of(live, edit)
        } else {
            None
        };
        let selection = caret.as_ref().and_then(|c| c.selection(&value));
        Ok((Some(uia::Field { value, selection }), caret))
    }
}

/// Where a focused field's caret is read and put back.
enum Caret {
    Text(IUIAutomationTextPattern),
    /// A classic edit control's own window: UI Automation gives it a value
    /// but no TextPattern, and the control answers EM_GETSEL and EM_SETSEL.
    Edit(HWND),
}

const WM_GETTEXTLENGTH: u32 = 0x000E;
const EM_GETSEL: u32 = 0x00B0;
const EM_SETSEL: u32 = 0x00B1;

/// The window of a classic edit control of the bound target.
unsafe fn edit_window(live: &IUIAutomationElement, target: TargetBinding) -> Option<HWND> {
    // SAFETY: a read on a live element of the bound target.
    let hwnd = unsafe { live.CurrentNativeWindowHandle() }.ok()?;
    (!hwnd.0.is_null() && probe::pid_of(hwnd) == target.pid && uia::is_edit_class(&probe::class_name(hwnd)))
        .then_some(hwnd)
}

/// A message to a field's window that a hung app cannot stall.
unsafe fn send(hwnd: HWND, msg: u32, wparam: usize, lparam: isize) -> Option<usize> {
    let mut result = 0;
    // SAFETY: a message with no pointers to a window of the bound target.
    let sent = unsafe {
        SendMessageTimeoutW(
            hwnd,
            msg,
            WPARAM(wparam),
            LPARAM(lparam),
            SMTO_ABORTIFHUNG | SMTO_BLOCK,
            200,
            Some(&mut result),
        )
    };
    (sent.0 != 0).then_some(result)
}

impl Caret {
    /// The TextPattern, else the classic edit control's window (`edit`).
    unsafe fn of(live: &IUIAutomationElement, edit: Option<HWND>) -> Option<Caret> {
        // SAFETY: a pattern query on a live element of the bound target.
        match unsafe { live.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId) } {
            Ok(text) => Some(Caret::Text(text)),
            Err(_) => edit.map(Caret::Edit),
        }
    }

    /// The one selection, as a byte range of `value`.
    unsafe fn selection(&self, value: &str) -> Option<std::ops::Range<usize>> {
        // SAFETY: reads on a live element, or its window, of the bound target.
        unsafe {
            match self {
                Caret::Text(text) => {
                    let ranges = text.GetSelection().ok()?;
                    if ranges.Length().ok()? != 1 {
                        return None;
                    }
                    let selected = ranges.GetElement(0).ok()?;
                    let before = text.DocumentRange().ok()?;
                    before
                        .MoveEndpointByRange(TextPatternRangeEndpoint_End, &selected, TextPatternRangeEndpoint_Start)
                        .ok()?;
                    uia::selection_in(
                        value,
                        &bstr_string(before.GetText(-1).ok()?),
                        &bstr_string(selected.GetText(-1).ok()?),
                    )
                }
                Caret::Edit(hwnd) => {
                    let packed = send(*hwnd, EM_GETSEL, 0, 0)?;
                    uia::utf16_selection(value, (packed & 0xFFFF)..((packed >> 16) & 0xFFFF))
                }
            }
        }
    }

    /// Put the caret after the inserted text: SetValue leaves it at the
    /// start in Win32, WPF and WinUI text boxes, where the next `type #N`
    /// would land. `before` is the value up to there. A TextPattern caret
    /// moves by UTF-16 units and is selected only when the pattern then reads
    /// `before` ahead of it; otherwise it stays where SetValue left it.
    unsafe fn place(&self, before: &str) -> windows::core::Result<()> {
        let units = before.encode_utf16().count();
        // SAFETY: calls on a live element, or its window, of the bound target.
        unsafe {
            match self {
                Caret::Text(text) => {
                    let doc = text.DocumentRange()?;
                    let caret = doc.Clone()?;
                    caret.MoveEndpointByRange(TextPatternRangeEndpoint_End, &caret, TextPatternRangeEndpoint_Start)?;
                    caret.Move(TextUnit_Character, units as i32)?;
                    let head = doc.Clone()?;
                    head.MoveEndpointByRange(TextPatternRangeEndpoint_End, &caret, TextPatternRangeEndpoint_Start)?;
                    if uia::normalize(&bstr_string(head.GetText(-1)?)) == uia::normalize(before) {
                        caret.Select()?;
                    }
                }
                Caret::Edit(hwnd) => {
                    send(*hwnd, EM_SETSEL, units, units as isize);
                }
            }
            Ok(())
        }
    }
}

/// One SetValue, then the value is read back until `Insert::landed` confirms
/// the text, for up to READ_BACK. Unconfirmed, it is an `insert_unverified`
/// error: never a second write and never typed keys. Confirmed at the caret,
/// the caret goes back after the text.
unsafe fn write(live: &IUIAutomationElement, insert: &uia::Insert, caret: Option<&Caret>) -> Result<(), String> {
    // SAFETY: ValuePattern on a live, non-password element of the target.
    unsafe {
        let p = live
            .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            .map_err(err("value pattern"))?;
        // Read back after a failed call too: a provider can time out after writing.
        let wrote = p.SetValue(&BSTR::from(insert.value.as_str()));
        let deadline = Instant::now() + READ_BACK;
        loop {
            if p.CurrentValue().is_ok_and(|now| insert.landed(&bstr_string(now))) {
                break;
            }
            if Instant::now() >= deadline {
                return Err(match wrote {
                    Ok(()) => uia::unverified("the field did not show the text within 200 ms of the write"),
                    Err(e) => uia::unverified(&format!("the write failed ({e})")),
                });
            }
            std::thread::sleep(READ_BACK_STEP);
        }
        if let (Some(end), Some(caret)) = (insert.caret, caret) {
            // Best effort: the text is confirmed either way.
            let _ = caret.place(&insert.value[..end]);
        }
        Ok(())
    }
}
