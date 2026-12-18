//! `open "name"`: what a name means on Windows, decided without the OS.
//!
//! In order: an existing folder by path (`C:\...` or `~\...`), a link (http,
//! https or a mailto draft, by the macOS client's `OpenTarget.linkURL`
//! rules), a known folder by name ("downloads"), then an app from Start > All
//! apps (shell:AppsFolder) by its display name. `OpenEnv` supplies the
//! folders and the app list; the id that gets launched always comes from that
//! list, never from the name. `win::open` launches the result.

use std::net::Ipv6Addr;
use std::path::{Path, PathBuf};

use freefall_client_core::backend::Opened;

use crate::winlist::{self, RawWindow};

/// The brain's wording (`freefall/open_links.py`).
pub const REFUSED: &str = "open_scheme_refused: use an HTTP or HTTPS link or a mailto draft";
pub const INVALID: &str = "open_invalid_url: check the address and encode spaces as %20";
pub const NOT_FOUND: &str = "open_not_found: no Start menu app or folder has that name";

/// The longest link accepted, as on macOS.
const MAX_LINK_CHARS: usize = 200;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OpenTarget {
    /// An http, https or mailto link, exactly as written.
    Link(String),
    /// A checked web link to open in Brave instead of the default browser.
    Brave(String),
    /// Activate a running app only. Never fall back to launching a program.
    Switch(String),
    /// An existing folder.
    Folder(PathBuf),
    /// A Start menu app: its display name and its AppsFolder parsing name.
    App { display: String, id: String },
}

impl OpenTarget {
    /// What the session reports: the kind, and an app's display name.
    pub fn opened(self) -> Opened {
        match self {
            OpenTarget::App { display, .. } | OpenTarget::Switch(display) => Opened::App(display),
            OpenTarget::Folder(_) => Opened::Folder,
            OpenTarget::Link(url) if url.get(..7).is_some_and(|s| s.eq_ignore_ascii_case("mailto:")) => Opened::Draft,
            OpenTarget::Link(_) | OpenTarget::Brave(_) => Opened::Url,
        }
    }
}

/// The per-user folders Windows tracks (SHGetKnownFolderPath), so a
/// Documents or Desktop moved to OneDrive still resolves.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KnownFolder {
    Profile,
    Desktop,
    Documents,
    Downloads,
    Pictures,
    Music,
    Videos,
}

const FOLDERS: [(&str, KnownFolder); 8] = [
    ("home", KnownFolder::Profile),
    ("desktop", KnownFolder::Desktop),
    ("documents", KnownFolder::Documents),
    ("downloads", KnownFolder::Downloads),
    ("pictures", KnownFolder::Pictures),
    ("music", KnownFolder::Music),
    ("videos", KnownFolder::Videos),
    ("movies", KnownFolder::Videos),
];

/// The system apps the client opened by program name before it read the
/// Start menu, found by their AppsFolder ids (the Store app, else the program
/// in System32 or the Windows folder), so they open in any display language.
const SYSTEM: [(&[&str], &[&str]); 5] = [
    (
        &["notepad"],
        &[
            "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
            r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\notepad.exe",
        ],
    ),
    (
        &["calculator", "calc"],
        &[
            "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
            r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\calc.exe",
        ],
    ),
    (
        &["paint", "mspaint"],
        &[
            "Microsoft.Paint_8wekyb3d8bbwe!App",
            r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\mspaint.exe",
        ],
    ),
    (
        &["file explorer", "explorer"],
        &[
            "Microsoft.Windows.Explorer",
            r"{F38BF404-1D43-42F2-9305-67DE0B28FC23}\explorer.exe",
        ],
    ),
    (
        &["snipping tool", "snippingtool"],
        &[
            "Microsoft.ScreenSketch_8wekyb3d8bbwe!App",
            r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\SnippingTool.exe",
        ],
    ),
];

pub trait OpenEnv {
    fn known_folder(&self, folder: KnownFolder) -> Option<PathBuf>;
    /// An existing directory: never a file, a shortcut or a program.
    fn is_dir(&self, path: &Path) -> bool;
    /// Start > All apps: (display name, AppsFolder parsing name).
    fn apps(&self) -> Vec<(String, String)>;
}

pub fn resolve(name: &str, env: &impl OpenEnv) -> Result<OpenTarget, String> {
    let name = name.trim();
    if let Some((prefix, app)) = name.split_at_checked("@switch".len())
        && prefix.eq_ignore_ascii_case("@switch")
    {
        let Some(app) = app.strip_prefix(' ').map(str::trim) else {
            return Err("switch_invalid: name a running app".into());
        };
        if !app.starts_with(char::is_alphanumeric) || !app.chars().all(|c| c.is_alphanumeric() || " ._+-&'".contains(c))
        {
            return Err("switch_invalid: name a running app".into());
        }
        return Ok(OpenTarget::Switch(app.into()));
    }
    if is_path(name) {
        return folder_path(name, env)
            .filter(|p| env.is_dir(p))
            .map(OpenTarget::Folder)
            .ok_or_else(|| NOT_FOUND.into());
    }
    if let Some(url) = link(name)? {
        return Ok(OpenTarget::Link(url));
    }
    if let Some(address) = name.strip_prefix("Brave ")
        && let Some(colon) = scheme_end(address)
    {
        if !matches!(address[..colon].to_ascii_lowercase().as_str(), "http" | "https") {
            return Err(REFUSED.into());
        }
        return link(address)?.map(OpenTarget::Brave).ok_or_else(|| INVALID.into());
    }
    let low = name.to_lowercase();
    if let Some((_, folder)) = FOLDERS.iter().find(|(n, _)| *n == low)
        && let Some(path) = env.known_folder(*folder)
        && env.is_dir(&path)
    {
        return Ok(OpenTarget::Folder(path));
    }
    app(&low, env.apps())
}

/// `X:\...`, `X:/...`, `~`, `~\...` or `~/...`. A UNC or device path
/// (`\\server`, `\\?\`) is none of these, so it is never probed.
fn is_path(name: &str) -> bool {
    let b = name.as_bytes();
    let drive = b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && matches!(b[2], b'\\' | b'/');
    drive || name == "~" || name.starts_with("~\\") || name.starts_with("~/")
}

/// The path with `\` separators. None when a part is `.` or `..` or holds a
/// character Windows refuses in a name (`:` would name a stream).
fn folder_path(name: &str, env: &impl OpenEnv) -> Option<PathBuf> {
    let (root, rest) = match name.strip_prefix('~') {
        Some(rest) => (env.known_folder(KnownFolder::Profile)?.to_str()?.to_owned(), rest),
        None => (name[..2].to_owned(), &name[2..]),
    };
    let mut path = root.trim_end_matches(['\\', '/']).to_owned();
    for part in rest.split(['\\', '/']).filter(|p| !p.is_empty()) {
        if matches!(part, "." | "..") || part.contains(['<', '>', ':', '"', '|', '?', '*']) {
            return None;
        }
        path.push('\\');
        path.push_str(part);
    }
    if path.ends_with(':') {
        path.push('\\');
    }
    Some(PathBuf::from(path))
}

/// The macOS client's `OpenTarget.linkURL`: None when `name` has no scheme;
/// a refused scheme never falls through to a folder or an app.
pub fn link(name: &str) -> Result<Option<String>, String> {
    let Some(colon) = scheme_end(name) else {
        return Ok(None);
    };
    let scheme = name[..colon].to_ascii_lowercase();
    if !matches!(scheme.as_str(), "http" | "https" | "mailto") {
        return Err(REFUSED.into());
    }
    let rest = &name[colon + 1..];
    let ok = name.len() <= MAX_LINK_CHARS
        && name.bytes().all(url_byte)
        && decoded_ok(name)
        && if scheme == "mailto" {
            mailto_ok(rest)
        } else {
            web_ok(rest)
        };
    if ok {
        Ok(Some(name.to_owned()))
    } else {
        Err(INVALID.into())
    }
}

/// `^[a-zA-Z][a-zA-Z0-9+.-]*:`: the index of the colon.
fn scheme_end(name: &str) -> Option<usize> {
    let b = name.as_bytes();
    if !b.first()?.is_ascii_alphabetic() {
        return None;
    }
    let i = 1 + b[1..]
        .iter()
        .take_while(|c| c.is_ascii_alphanumeric() || matches!(c, b'+' | b'.' | b'-'))
        .count();
    (b.get(i) == Some(&b':')).then_some(i)
}

/// A character a URL may hold unencoded (RFC 3986). Spaces, quotes, `\`,
/// `<>`, `{|}`, `^`, backquote, controls and non-ASCII are not.
fn url_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b"-._~:/?#[]@!$&'()*+,;=%".contains(&b)
}

/// Every `%` starts an escape, and the decoded text is UTF-8 with no
/// control or invisible formatting character.
fn decoded_ok(s: &str) -> bool {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' {
            let Some(byte) = s.get(i + 1..i + 3).and_then(|h| u8::from_str_radix(h, 16).ok()) else {
                return false;
            };
            out.push(byte);
            i += 3;
        } else {
            out.push(b[i]);
            i += 1;
        }
    }
    String::from_utf8(out).is_ok_and(|t| !t.chars().any(hidden))
}

/// Unicode Cc, and the Cf characters that hide or reorder text.
fn hidden(c: char) -> bool {
    c.is_control()
        || matches!(c, '\u{AD}' | '\u{61C}' | '\u{180E}' | '\u{FEFF}')
        || ('\u{200B}'..='\u{200F}').contains(&c)
        || ('\u{2028}'..='\u{202E}').contains(&c)
        || ('\u{2060}'..='\u{206F}').contains(&c)
        || ('\u{FFF9}'..='\u{FFFB}').contains(&c)
}

/// `//host[:port]` then the path, no user info, at most one `#`, and brackets
/// only around an IPv6 host.
fn web_ok(rest: &str) -> bool {
    let Some(rest) = rest.strip_prefix("//") else {
        return false;
    };
    let (authority, tail) = rest.split_at(rest.find(['/', '?', '#']).unwrap_or(rest.len()));
    if authority.contains('@') || tail.contains(['[', ']']) || tail.matches('#').count() > 1 {
        return false;
    }
    let port = match authority.strip_prefix('[') {
        Some(bracketed) => match bracketed.split_once(']') {
            Some((ip, port)) if ip.parse::<Ipv6Addr>().is_ok() => port,
            _ => return false,
        },
        None => {
            let (host, port) = authority.split_at(authority.find(':').unwrap_or(authority.len()));
            if host.is_empty() || !host.bytes().all(|b| b.is_ascii_alphanumeric() || b"-._~".contains(&b)) {
                return false;
            }
            port
        }
    };
    port.is_empty()
        || port
            .strip_prefix(':')
            .filter(|d| (1..=5).contains(&d.len()) && d.bytes().all(|b| b.is_ascii_digit()))
            .and_then(|d| d.parse::<u32>().ok())
            .is_some_and(|n| (1..=65_535).contains(&n))
}

/// A single address (`[^@/:,;?&%]+@[\w.-]+`) and only subject and body
/// fields: never a mail client option, never a fragment.
fn mailto_ok(rest: &str) -> bool {
    if rest.contains(['#', '[', ']']) {
        return false;
    }
    let (address, query) = rest.split_once('?').unwrap_or((rest, ""));
    let Some((user, domain)) = address.split_once('@') else {
        return false;
    };
    let field_ok = |f: &str| {
        f.split_once('=')
            .is_some_and(|(k, _)| matches!(k.to_ascii_lowercase().as_str(), "subject" | "body"))
    };
    !user.is_empty()
        && !user.contains(['/', ':', ',', ';', '&', '%'])
        && !domain.is_empty()
        && domain.bytes().all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
        && (query.is_empty() || query.split('&').all(field_ok))
}

/// `name` (lowercased) against Start: a system app by its id, else an exact
/// display name (the first listed when several share it), else one
/// whole-word suffix ("chrome" for "Google Chrome"), else one whole-word
/// prefix ("adobe photoshop" for "Adobe Photoshop 2025").
fn app(name: &str, apps: Vec<(String, String)>) -> Result<OpenTarget, String> {
    if name.contains(['\\', '/']) {
        return Err(NOT_FOUND.into());
    }
    let name = name.strip_suffix(".exe").unwrap_or(name);
    let system = SYSTEM.iter().find(|(names, _)| names.contains(&name));
    if let Some((_, ids)) = system
        && let Some((display, id)) = apps
            .iter()
            .find(|(_, id)| ids.iter().any(|i| i.eq_ignore_ascii_case(id)))
    {
        return Ok(OpenTarget::App {
            display: display.clone(),
            id: id.clone(),
        });
    }
    let want = words(system.map_or(name, |(names, _)| names[0]));
    if want.is_empty() {
        return Err(NOT_FOUND.into());
    }
    let listed: Vec<(Vec<String>, (String, String))> = apps.into_iter().map(|a| (words(&a.0), a)).collect();
    let pick = |(display, id): &(String, String)| OpenTarget::App {
        display: display.clone(),
        id: id.clone(),
    };
    if let Some((_, a)) = listed.iter().find(|(w, _)| *w == want) {
        return Ok(pick(a));
    }
    // One app per display name, so a name listed twice is not ambiguous.
    let tier = |fits: &dyn Fn(&[String]) -> bool| -> Result<Option<OpenTarget>, String> {
        let mut hits: Vec<&(String, String)> = listed
            .iter()
            .filter(|(w, _)| w.len() > want.len() && fits(w))
            .map(|(_, a)| a)
            .collect();
        hits.sort_by_key(|a| a.0.to_lowercase());
        hits.dedup_by_key(|a| a.0.to_lowercase());
        match hits.as_slice() {
            [] => Ok(None),
            [one] => Ok(Some(pick(one))),
            many => {
                let names: Vec<&str> = many.iter().take(3).map(|a| a.0.as_str()).collect();
                Err(format!("open_ambiguous: {}", names.join(", ")))
            }
        }
    };
    if let Some(target) = tier(&|w| w.ends_with(&want))? {
        return Ok(target);
    }
    tier(&|w| w.starts_with(&want))?.ok_or_else(|| NOT_FOUND.into())
}

/// Match an executable, never arbitrary text in a document or browser title.
pub fn switch_window(
    name: &str,
    windows: &[RawWindow],
    image: &dyn Fn(u32) -> Option<String>,
) -> Result<(isize, u32), String> {
    let name = words(name).join(" ");
    let exe = match name.as_str() {
        "word" | "microsoft word" => "winword",
        "microsoft excel" => "excel",
        "powerpoint" | "power point" | "microsoft powerpoint" => "powerpnt",
        "microsoft outlook" => "outlook",
        "teams" | "microsoft teams" => "ms-teams",
        "edge" | "microsoft edge" => "msedge",
        "google chrome" => "chrome",
        "brave browser" => "brave",
        "mozilla firefox" => "firefox",
        "visual studio code" | "vs code" => "code",
        "file explorer" => "explorer",
        "calculator" | "calc" => "calculatorapp",
        "paint" => "mspaint",
        "windows terminal" => "windowsterminal",
        _ => &name,
    };
    let mut found = None;
    for w in windows {
        if !w.visible || w.cloaked || w.tool || (!w.iconic && !w.on_screen()) || winlist::is_shell_window(&w.class) {
            continue;
        }
        let pid = winlist::owner(w).0;
        let Some(path) = image(pid) else { continue };
        if !winlist::exe_matches(&path, exe)
            || winlist::is_frame_host_image(&path)
            || winlist::exe_matches(&path, "Kitewake")
            || winlist::exe_matches(&path, "KitewakeWorker")
        {
            continue;
        }
        if found.is_some() {
            return Err("switch_ambiguous: multiple windows match. Choose one with Alt+Tab.".into());
        }
        found = Some((w.hwnd, pid));
    }
    found.ok_or_else(|| "switch_not_found: no matching window. Open the app first.".into())
}

fn words(name: &str) -> Vec<String> {
    name.to_lowercase().split_whitespace().map(str::to_owned).collect()
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;

    use super::*;

    /// A user whose Desktop and Documents live in OneDrive.
    struct Fake {
        dirs: Vec<&'static str>,
        apps: Vec<(&'static str, &'static str)>,
        probed: RefCell<Vec<String>>,
    }

    impl Fake {
        fn new(apps: &[(&'static str, &'static str)]) -> Self {
            Fake {
                dirs: vec![
                    r"C:\",
                    r"C:\Home\ada",
                    r"C:\Home\ada\OneDrive\Desktop",
                    r"C:\Home\ada\OneDrive\Documents",
                    r"C:\Home\ada\OneDrive\Documents\Work",
                    r"C:\Home\ada\Downloads",
                    r"C:\Home\ada\Videos",
                    r"D:\Projects\kite",
                ],
                apps: apps.to_vec(),
                probed: RefCell::new(Vec::new()),
            }
        }
    }

    impl OpenEnv for Fake {
        fn known_folder(&self, folder: KnownFolder) -> Option<PathBuf> {
            let path = match folder {
                KnownFolder::Profile => r"C:\Home\ada",
                KnownFolder::Desktop => r"C:\Home\ada\OneDrive\Desktop",
                KnownFolder::Documents => r"C:\Home\ada\OneDrive\Documents",
                KnownFolder::Downloads => r"C:\Home\ada\Downloads",
                KnownFolder::Pictures => r"C:\Home\ada\Pictures",
                KnownFolder::Music => return None,
                KnownFolder::Videos => r"C:\Home\ada\Videos",
            };
            Some(PathBuf::from(path))
        }
        fn is_dir(&self, path: &Path) -> bool {
            let path = path.to_str().unwrap();
            self.probed.borrow_mut().push(path.into());
            self.dirs.contains(&path)
        }
        fn apps(&self) -> Vec<(String, String)> {
            self.apps.iter().map(|(d, i)| (d.to_string(), i.to_string())).collect()
        }
    }

    const START: [(&str, &str); 12] = [
        ("Notepad", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
        ("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
        ("Paint", "Microsoft.Paint_8wekyb3d8bbwe!App"),
        ("File Explorer", "Microsoft.Windows.Explorer"),
        ("Snipping Tool", "Microsoft.ScreenSketch_8wekyb3d8bbwe!App"),
        ("Google Chrome", "Chrome"),
        ("Chrome Remote Desktop", "chrome-remote-desktop"),
        ("Microsoft Edge", "MSEdge"),
        ("Microsoft Edge Beta", "MSEdgeBeta"),
        ("Visual Studio Code", "Microsoft.VisualStudioCode"),
        (
            "Adobe Photoshop 2025",
            r"{6D809377-6AF0-444B-8957-A3773F02200E}\Adobe\Photoshop.exe",
        ),
        (
            "Google Drive",
            r"{6D809377-6AF0-444B-8957-A3773F02200E}\Google\Drive\launch.exe",
        ),
    ];

    fn open(name: &str) -> Result<OpenTarget, String> {
        resolve(name, &Fake::new(&START))
    }

    fn app(display: &str) -> OpenTarget {
        let id = START.iter().find(|(d, _)| *d == display).unwrap().1;
        OpenTarget::App {
            display: display.into(),
            id: id.into(),
        }
    }

    fn folder(path: &str) -> Result<OpenTarget, String> {
        Ok(OpenTarget::Folder(PathBuf::from(path)))
    }

    const LINKS: [&str; 9] = [
        "https://www.youtube.com",
        "https://Example.com/Watch?v=AbC&t=1#Top",
        "HTTP://example.org:8080",
        "https://[::1]/",
        "https://[::ffff:1.2.3.4]:443/x",
        "https://example.org/%C3%A9",
        "mailto:a@example.com",
        "mailto:a@example.com?subject=Hi%20there&body=x",
        "mailto:a@example.com?Subject=",
    ];

    #[test]
    fn switching_never_launches_a_link_folder_or_start_menu_app() {
        assert_eq!(open("@switch Notepad"), Ok(OpenTarget::Switch("Notepad".into())));
        assert_eq!(open("@SWITCH Notepad"), Ok(OpenTarget::Switch("Notepad".into())));
        for name in [
            "@switch",
            "@switch https://example.com",
            "@switch --extra",
            "@switch C:/music",
        ] {
            let listed = [(name, "ignored")];
            assert!(resolve(name, &Fake::new(&listed)).is_err(), "{name}");
        }
    }

    #[test]
    fn switching_matches_only_one_normal_window_of_the_named_process() {
        let window = RawWindow {
            hwnd: 42,
            pid: 7,
            visible: true,
            bounds: [1, 2, 300, 400],
            ..Default::default()
        };
        let hidden = RawWindow {
            visible: false,
            ..window.clone()
        };
        let tool = RawWindow {
            tool: true,
            ..window.clone()
        };
        let cloaked = RawWindow {
            cloaked: true,
            ..window.clone()
        };
        let other = RawWindow {
            hwnd: 43,
            iconic: true,
            ..window.clone()
        };
        let image = |_| Some("C:/App/WINWORD.EXE".to_string());
        assert_eq!(
            switch_window("Microsoft Word", &[hidden, tool, cloaked, other.clone()], &image),
            Ok((43, 7))
        );
        assert!(
            switch_window("Word", &[window.clone(), other], &image)
                .unwrap_err()
                .contains("multiple")
        );
        let one = &[window];
        for (name, exe) in [
            ("Edge", "msedge"),
            ("Brave", "brave"),
            ("PowerPoint", "powerpnt"),
            ("Microsoft Teams", "ms-teams"),
            ("VS Code", "Code"),
            ("My App", "My App"),
        ] {
            assert_eq!(
                switch_window(name, one, &|_| Some(format!("C:/App/{exe}.exe"))),
                Ok((42, 7))
            );
        }
        assert!(switch_window("Word", one, &|_| Some("C:/App/WordPad.exe".into())).is_err());
        assert!(switch_window("Kitewake.exe", one, &|_| Some("C:/App/Kitewake.exe".into())).is_err());
    }

    #[test]
    fn brave_keeps_one_web_address_and_refuses_options_or_other_schemes() {
        let url = "https://example.com/Watch?v=AbC&t=1#Top";
        let site = open(&format!("Brave {url}")).unwrap();
        assert_eq!(site, OpenTarget::Brave(url.into()));
        assert_eq!(site.opened(), Opened::Url);
        for other in [
            "https://example.com --extra",
            "https://a@example.com",
            "https://example.com/%00",
        ] {
            assert_eq!(open(&format!("Brave {other}")), Err(INVALID.into()));
        }
        for other in ["mailto:user@example.com", "file:///path", "custom:foo"] {
            assert_eq!(open(&format!("Brave {other}")), Err(REFUSED.into()));
        }
    }

    #[test]
    fn links_open_exactly_as_written() {
        for url in LINKS {
            assert_eq!(open(url), Ok(OpenTarget::Link(url.into())), "{url}");
        }
    }

    #[test]
    fn the_session_hears_what_opened() {
        let kind = |name: &str| open(name).unwrap().opened();
        assert_eq!(kind("chrome"), Opened::App("Google Chrome".into()));
        assert_eq!(kind("Downloads"), Opened::Folder);
        assert_eq!(kind("https://Example.com/A"), Opened::Url);
        assert_eq!(kind("MAILTO:a@example.com"), Opened::Draft);
    }

    #[test]
    fn other_schemes_are_refused_before_any_lookup() {
        for url in [
            "file:///C:/Windows/System32/calc.exe",
            "FILE:///etc/passwd",
            "javascript:alert(1)",
            "vbscript:msgbox(1)",
            "data:text/html,hello",
            "ftp://example.com",
            r"shell:AppsFolder\Chrome",
            "shell:startup",
            "ms-settings:display",
            "search-ms:query=x",
            "microsoft-edge:https://example.com",
            "smb://server/share",
            "c:notepad",
        ] {
            assert_eq!(open(url), Err(REFUSED.into()), "{url}");
        }
    }

    const INVALID_LINKS: [&str; 39] = [
        "https:///missing",
        "https:example.org",
        "https://",
        "http://user@example.com",
        "https://user:secret@example.org",
        "https://a b",
        "https://example.org/\"x\"",
        r"https://example.org/a\b",
        "https://example.org/<x>",
        "https://example.org/{x}",
        "https://ex\u{ff0f}ample.org",
        "https://exämple.org",
        "https://example.org/%zz",
        "https://example.org/%4",
        "https://example.com/%00",
        "https://example.org/%E2%80%AEfdp.exe",
        "https://example.org/%C3",
        "https://example.org:0",
        "https://example.org:65536",
        "https://example.org:",
        "https://example.org:8a",
        "https://[1.2.3.4]/",
        "https://[::1/",
        "https://x[::1]/",
        "https://[01::02:003:0004:00005]/",
        "https://example.org/a#b#c",
        "https://example.org/[x]",
        "mailto://a@example.org",
        "mailto:a@example.org#x",
        "mailto:a@example.org?cc=b@example.org",
        "mailto:a@example.com?attach=example",
        "mailto:a@example.org?subject",
        "mailto:a@example.org?subject=x&&body=y",
        "mailto:a@example.com?subject=x%0Aheader",
        "mailto:a,b@example.org",
        "mailto:a@example.org,b@example.org",
        "mailto:@example.org",
        "mailto:a@",
        "mailto:a",
    ];

    #[test]
    fn malformed_links_are_invalid() {
        for url in INVALID_LINKS {
            assert_eq!(open(url), Err(INVALID.into()), "{url}");
        }
        let long = format!("https://example.com/{}", "a".repeat(181));
        assert_eq!(open(&long), Err(INVALID.into()));
        assert!(open(&long[..long.len() - 1]).is_ok(), "200 characters is the limit");
    }

    /// The brain checks every `open` line first (`link_error`): the client
    /// takes a subset of what it accepts, worded the same.
    #[test]
    fn links_are_never_looser_than_the_brains() {
        use freefall_lines::links::{self as brain, link_error};
        assert_eq!((REFUSED, INVALID), (brain::REFUSED, brain::INVALID));
        for url in LINKS {
            assert_eq!(link_error(url), None, "{url}");
        }
        let templates = [
            "https://ex{}ample.org/x",
            "https://example.org/a{}b",
            "https://example.org/a?q={}",
            "https://example.org:8{}/",
            "https://[::{}1]/",
            "{}ttps://example.org",
            "mailto:a{}b@example.org?subject=x",
            "mailto:a@exam{}ple.org",
            "mailto:a@example.org?{}ubject=x",
            "mailto:a@example.org?subject=x{}y",
        ];
        let probes = (0..0x3100u32).chain(0xFE00..0x10000).filter_map(char::from_u32);
        for c in probes {
            for t in templates {
                let url = t.replace("{}", &c.to_string());
                if matches!(link(&url), Ok(Some(_))) {
                    assert_eq!(link_error(&url), None, "{url:?} opens here but not in the brain");
                }
            }
        }
    }

    #[test]
    fn spoken_folder_names_use_the_folders_windows_keeps() {
        assert_eq!(open("Downloads"), folder(r"C:\Home\ada\Downloads"));
        assert_eq!(open("  DESKTOP "), folder(r"C:\Home\ada\OneDrive\Desktop"));
        assert_eq!(open("documents"), folder(r"C:\Home\ada\OneDrive\Documents"));
        assert_eq!(open("home"), folder(r"C:\Home\ada"));
        assert_eq!(open("Videos"), folder(r"C:\Home\ada\Videos"));
        assert_eq!(open("movies"), folder(r"C:\Home\ada\Videos"));
        // No Music folder known and Pictures missing: an app by that name, else nothing.
        assert_eq!(open("Music"), Err(NOT_FOUND.into()));
        assert_eq!(open("Pictures"), Err(NOT_FOUND.into()));
        let photos = [("Pictures", "Microsoft.Photos")];
        assert!(matches!(
            resolve("pictures", &Fake::new(&photos)),
            Ok(OpenTarget::App { .. })
        ));
    }

    #[test]
    fn paths_open_only_existing_folders() {
        assert_eq!(open("~"), folder(r"C:\Home\ada"));
        assert_eq!(
            open(r"~\OneDrive\Documents\Work"),
            folder(r"C:\Home\ada\OneDrive\Documents\Work")
        );
        assert_eq!(open("~/Downloads/"), folder(r"C:\Home\ada\Downloads"));
        assert_eq!(open(r"D:\Projects\kite"), folder(r"D:\Projects\kite"));
        assert_eq!(open("D:/Projects//kite/"), folder(r"D:\Projects\kite"));
        assert_eq!(open(r"C:\"), folder(r"C:\"));
        for name in [
            r"D:\Projects\kite\run.exe",
            r"C:\Windows\System32\cmd.exe",
            r"C:\Home\ada\Desktop\Chrome.lnk",
            r"D:\Projects\..\Projects\kite",
            r"D:\Projects\.\kite",
            r"D:\Projects\kite:stream",
            r"D:\Projects\k?te",
            r"~\..\..",
        ] {
            assert_eq!(open(name), Err(NOT_FOUND.into()), "{name}");
        }
    }

    #[test]
    fn network_and_device_paths_are_never_probed() {
        let env = Fake::new(&START);
        for name in [
            r"\\server\share",
            "//server/share",
            r"\\?\C:\Users",
            r"\\.\PhysicalDrive0",
            r"server\share",
            r"Program Files\Google",
        ] {
            assert_eq!(resolve(name, &env), Err(NOT_FOUND.into()), "{name}");
        }
        assert!(env.probed.borrow().is_empty(), "{:?}", env.probed.borrow());
    }

    #[test]
    fn apps_match_their_start_menu_names() {
        assert_eq!(open("Notepad"), Ok(app("Notepad")));
        assert_eq!(open("google chrome"), Ok(app("Google Chrome")));
        assert_eq!(open("Google  Chrome"), Ok(app("Google Chrome")));
        assert_eq!(open("notepad.exe"), Ok(app("Notepad")));
        // A whole last word first, then a whole first word.
        assert_eq!(open("Chrome"), Ok(app("Google Chrome")), "not Chrome Remote Desktop");
        assert_eq!(
            open("edge"),
            Ok(app("Microsoft Edge")),
            "Microsoft Edge Beta ends in Beta"
        );
        assert_eq!(open("adobe photoshop"), Ok(app("Adobe Photoshop 2025")));
        // Never part of a word or a middle word.
        assert_eq!(open("note"), Err(NOT_FOUND.into()));
        assert_eq!(open("Photoshop"), Err(NOT_FOUND.into()));
        assert_eq!(open("Word"), Err(NOT_FOUND.into()));
    }

    #[test]
    fn the_five_system_apps_still_open_by_their_old_names() {
        for (name, display) in [
            ("notepad", "Notepad"),
            ("calculator", "Calculator"),
            ("calc", "Calculator"),
            ("paint", "Paint"),
            ("mspaint", "Paint"),
            ("file explorer", "File Explorer"),
            ("explorer", "File Explorer"),
            ("snipping tool", "Snipping Tool"),
            ("snippingtool", "Snipping Tool"),
            ("SnippingTool.exe", "Snipping Tool"),
        ] {
            assert_eq!(open(name), Ok(app(display)), "{name}");
        }
    }

    #[test]
    fn system_apps_open_in_any_display_language_and_on_older_windows() {
        let german = [
            ("Editor", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
            ("Rechner", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
            ("Datei-Explorer", "Microsoft.Windows.Explorer"),
        ];
        let env = Fake::new(&german);
        for (name, display) in [
            ("Notepad", "Editor"),
            ("calc", "Rechner"),
            ("explorer", "Datei-Explorer"),
        ] {
            assert!(
                matches!(resolve(name, &env), Ok(OpenTarget::App { display: d, .. }) if d == display),
                "{name}"
            );
        }
        let classic = [
            ("Notepad", r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\notepad.exe"),
            ("Paint", r"{1ac14e77-02e7-4e5d-b744-2eb1ae5198b7}\MSPAINT.EXE"),
        ];
        let env = Fake::new(&classic);
        assert!(matches!(resolve("notepad.exe", &env), Ok(OpenTarget::App { id, .. }) if id.ends_with("notepad.exe")));
        assert!(matches!(resolve("mspaint", &env), Ok(OpenTarget::App { id, .. }) if id.ends_with("MSPAINT.EXE")));
        // Listed under another id: the Start menu name still finds it.
        let other = [("Calculator", "Vendor.Calculator!App")];
        assert!(
            matches!(resolve("calc", &Fake::new(&other)), Ok(OpenTarget::App { id, .. }) if id == "Vendor.Calculator!App")
        );
    }

    #[test]
    fn several_matches_name_up_to_three() {
        assert_eq!(
            open("google"),
            Err("open_ambiguous: Google Chrome, Google Drive".into())
        );
        assert_eq!(
            open("microsoft"),
            Err("open_ambiguous: Microsoft Edge, Microsoft Edge Beta".into())
        );
        let code = [("Visual Studio Code", "a"), ("Claude Code", "b"), ("Code", "c")];
        let exact = OpenTarget::App {
            display: "Code".into(),
            id: "c".into(),
        };
        assert_eq!(resolve("Code", &Fake::new(&code)), Ok(exact), "an exact name wins");
        assert_eq!(
            resolve("code", &Fake::new(&code[..2])),
            Err("open_ambiguous: Claude Code, Visual Studio Code".into())
        );
        let kites = [("Kite D", "4"), ("Kite B", "2"), ("Kite C", "3"), ("Kite A", "1")];
        assert_eq!(
            resolve("kite", &Fake::new(&kites)),
            Err("open_ambiguous: Kite A, Kite B, Kite C".into())
        );
    }

    #[test]
    fn a_name_listed_twice_opens_the_first() {
        let apps = [
            ("Notepad", "first"),
            ("Notepad", "second"),
            ("Google Chrome", "c1"),
            ("Google Chrome", "c2"),
        ];
        let env = Fake::new(&apps);
        let first = OpenTarget::App {
            display: "Notepad".into(),
            id: "first".into(),
        };
        assert_eq!(resolve("notepad", &env), Ok(first));
        assert!(matches!(resolve("chrome", &env), Ok(OpenTarget::App { id, .. }) if id == "c1"));
    }

    #[test]
    fn nothing_listed_is_not_found() {
        let env = Fake::new(&[]);
        for name in ["Notepad", "", "   ", ".exe", "Kite\0"] {
            assert_eq!(resolve(name, &env), Err(NOT_FOUND.into()), "{name:?}");
        }
    }
}
