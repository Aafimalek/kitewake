//! Opens what `crate::open` resolved, with ShellExecuteExW on a short-lived
//! single-threaded COM apartment: shell extensions expect one, and the
//! session thread is multithreaded (`win::init`). An app opens as
//! `shell:AppsFolder\<id>` with the id Windows listed, a folder with a
//! trailing backslash so a program beside it with the same name is never
//! chosen, and a link as written.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::time::Duration;

use windows::Win32::System::Com::{
    COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE, CoInitializeEx, CoTaskMemFree, CoUninitialize, IBindCtx,
};
use windows::Win32::UI::Shell::{
    BHID_EnumItems, FOLDERID_AppsFolder, FOLDERID_Desktop, FOLDERID_Documents, FOLDERID_Downloads, FOLDERID_Music,
    FOLDERID_Pictures, FOLDERID_Profile, FOLDERID_ProgramFiles, FOLDERID_ProgramFilesX86, FOLDERID_Videos,
    IEnumShellItems, IShellItem, KF_FLAG_DEFAULT, SEE_MASK_FLAG_NO_UI, SEE_MASK_NOASYNC, SHELLEXECUTEINFOW,
    SHGetKnownFolderItem, SHGetKnownFolderPath, SIGDN, SIGDN_NORMALDISPLAY, SIGDN_PARENTRELATIVEPARSING,
    ShellExecuteExW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetForegroundWindow, IsIconic, SW_RESTORE, SW_SHOWNORMAL, SetForegroundWindow, ShowWindowAsync,
};
use windows::core::{GUID, HSTRING, PCWSTR, PWSTR};

use super::probe;
use crate::open::{KnownFolder, OpenEnv, OpenTarget, resolve, switch_window};

/// How long `open` waits for Windows; a launch still running then may finish later.
const WAIT: Duration = Duration::from_secs(10);

/// More entries than any Start menu holds: the enumeration always ends.
const MAX_APPS: usize = 10_000;

/// Resolves `name` against this user's folders and Start menu, then opens it.
pub fn open(name: &str) -> Result<OpenTarget, String> {
    let name = name.to_owned();
    on_sta(move || {
        let target = resolve(&name, &Shell)?;
        launch(&target)?;
        Ok(target)
    })?
}

struct Shell;

impl OpenEnv for Shell {
    fn known_folder(&self, folder: KnownFolder) -> Option<PathBuf> {
        let id = match folder {
            KnownFolder::Profile => &FOLDERID_Profile,
            KnownFolder::Desktop => &FOLDERID_Desktop,
            KnownFolder::Documents => &FOLDERID_Documents,
            KnownFolder::Downloads => &FOLDERID_Downloads,
            KnownFolder::Pictures => &FOLDERID_Pictures,
            KnownFolder::Music => &FOLDERID_Music,
            KnownFolder::Videos => &FOLDERID_Videos,
        };
        known_path(id)
    }

    fn is_dir(&self, path: &Path) -> bool {
        std::fs::metadata(path).is_ok_and(|m| m.is_dir())
    }

    fn apps(&self) -> Vec<(String, String)> {
        apps().unwrap_or_default()
    }
}

fn known_path(id: &GUID) -> Option<PathBuf> {
    // SAFETY: a plain query; the returned string is copied, then freed.
    let path = unsafe { SHGetKnownFolderPath(id, KF_FLAG_DEFAULT, None) }.ok()?;
    taken(path).map(PathBuf::from)
}

/// Copies a string Windows allocated with CoTaskMemAlloc, then frees it.
fn taken(text: PWSTR) -> Option<String> {
    // SAFETY: `text` is a NUL-terminated string this call now owns.
    unsafe {
        let copy = text.to_string().ok();
        CoTaskMemFree(Some(text.0 as *const _));
        copy
    }
}

fn name_of(item: &IShellItem, kind: SIGDN) -> Option<String> {
    // SAFETY: a query on a live item; the string is freed by `taken`.
    taken(unsafe { item.GetDisplayName(kind) }.ok()?)
}

/// Start > All apps (FOLDERID_AppsFolder): desktop and Store apps as
/// (display name, parsing name). Call on a COM apartment (`on_sta`).
fn apps() -> windows::core::Result<Vec<(String, String)>> {
    // SAFETY: COM calls on this thread's apartment; each item is released on drop.
    let items: IEnumShellItems = unsafe {
        let folder: IShellItem = SHGetKnownFolderItem(&FOLDERID_AppsFolder, KF_FLAG_DEFAULT, None)?;
        folder.BindToHandler(None::<&IBindCtx>, &BHID_EnumItems)?
    };
    let mut out = Vec::new();
    while out.len() < MAX_APPS {
        let mut item = [None];
        // SAFETY: room for one item; S_FALSE with nothing fetched ends the list.
        unsafe { items.Next(&mut item, None) }?;
        let [Some(item)] = item else { break };
        if let (Some(display), Some(id)) = (
            name_of(&item, SIGDN_NORMALDISPLAY),
            name_of(&item, SIGDN_PARENTRELATIVEPARSING),
        ) {
            out.push((display, id));
        }
    }
    Ok(out)
}

fn launch_brave(url: &str) -> Result<(), String> {
    // Never search PATH or the working directory for a browser.
    let exe = [&FOLDERID_ProgramFiles, &FOLDERID_ProgramFilesX86]
        .into_iter()
        .filter_map(known_path)
        .map(|root| root.join("BraveSoftware/Brave-Browser/Application/brave.exe"))
        .find(|path| path.is_file())
        .ok_or("open_not_found: Brave is not installed in Program Files")?;
    Command::new(exe)
        .arg(url)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("open_failed: {e}"))
}

fn activate(name: &str) -> Result<(), String> {
    let (raw, pid) = switch_window(name, &probe::raw_windows(), &probe::image_path)?;
    let hwnd = probe::hwnd(raw);
    if probe::owner_of(hwnd).0 != pid {
        return Err("stale_target".into());
    }
    // SAFETY: these calls use only the enumerated window handle. Windows can
    // refuse foreground activation. Never synthesize input to force it.
    unsafe {
        if IsIconic(hwnd).as_bool() {
            let _ = ShowWindowAsync(hwnd, SW_RESTORE);
        }
        let _ = SetForegroundWindow(hwnd);
        for _ in 0..25 {
            if GetForegroundWindow() == hwnd && !IsIconic(hwnd).as_bool() && probe::owner_of(hwnd).0 == pid {
                return Ok(());
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }
    Err("switch_failed: Windows did not bring the window forward. Choose it with Alt+Tab.".into())
}

fn launch(target: &OpenTarget) -> Result<(), String> {
    let file = HSTRING::from(match target {
        OpenTarget::Switch(name) => return activate(name),
        OpenTarget::Brave(url) => return launch_brave(url),
        OpenTarget::Link(url) => url.clone(),
        OpenTarget::Folder(path) => format!("{}\\", path.to_string_lossy().trim_end_matches('\\')),
        OpenTarget::App { id, .. } => format!("shell:AppsFolder\\{id}"),
    });
    let mut info = SHELLEXECUTEINFOW {
        cbSize: size_of::<SHELLEXECUTEINFOW>() as u32,
        fMask: SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI,
        lpFile: PCWSTR(file.as_ptr()),
        nShow: SW_SHOWNORMAL.0,
        ..Default::default()
    };
    // SAFETY: `info` and the string it points to outlive the call.
    unsafe { ShellExecuteExW(&mut info) }.map_err(|e| format!("open_failed: {}", e.message()))
}

/// Runs `f` on a new thread with its own single-threaded apartment, and waits
/// for it at most WAIT.
fn on_sta<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> Result<T, String> {
    let (tx, rx) = mpsc::channel();
    std::thread::Builder::new()
        .name("freefall-open".into())
        .spawn(move || {
            // SAFETY: this thread's own apartment, left before the thread ends;
            // `f` drops every COM object it made before it returns.
            let com = unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE) };
            let result = f();
            if com.is_ok() {
                // SAFETY: balances the successful CoInitializeEx above.
                unsafe { CoUninitialize() };
            }
            let _ = tx.send(result);
        })
        .map_err(|e| format!("open_failed: {e}"))?;
    rx.recv_timeout(WAIT).map_err(|_| "open_timeout".to_string())
}

#[cfg(test)]
mod tests {
    /// Reads Start > All apps and launches nothing. The ids do not depend on
    /// the display language.
    #[test]
    fn start_lists_notepad_or_calculator() {
        let apps = super::on_sta(super::apps).unwrap().unwrap();
        assert!(
            apps.iter().any(|(_, id)| {
                let id = id.to_lowercase();
                id.contains("notepad") || id.contains("calculator")
            }),
            "{} apps listed",
            apps.len()
        );
    }
}
