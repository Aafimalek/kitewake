//! A whole client session against a scripted brain in memory, with the fake
//! OS backends. Nothing on this machine is captured or touched.

use std::time::{Duration, Instant};

use freefall_client_core::backend::{AxAction, Input};
use freefall_client_core::fakes::{self, FakeHandles};
use freefall_client_core::media;
use freefall_client_core::plan::{GLIDE_STEP_MS, PlannedEvent, Speed};
use freefall_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use freefall_client_core::protocol::*;
use freefall_client_core::safety::{ConfirmPolicy, Decision, PointerTolerance, UserEvent, UserEventKind};
use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    /// The next text event from the client (binary frames are returned as `media`).
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (kind, ts, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({"kind": kind as u8, "ts": ts, "seq": seq}))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    fn idle(&mut self) -> bool {
        self.0.recv(Duration::from_millis(20)).unwrap().is_none()
    }
}

fn session(mode: Mode, private: bool) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(private.then_some(APP));
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = mode;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert_eq!(create["mode"], json!(mode.as_str()));
    (c, brain, handles)
}

fn command(brain: &mut Brain, c: &mut Client<MemTransport>, cmds: Value) -> Vec<Value> {
    brain.say("computer.commands", json!({ "cmds": cmds }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone()
}

fn button(title: &str, rect: [i64; 4], enabled: bool) -> AxNode {
    AxNode {
        role: "button".into(),
        title: Some(title.into()),
        enabled,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

#[test]
fn frames_say_they_were_captured_after_the_inputs_before_them() {
    // The brain's settle counts a frame captured after a command's `at` as
    // showing that command, even when the frame beats the acknowledgement.
    let (mut c, mut brain, _h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let first = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"}]),
    );
    let at = r[0]["at"].as_f64().unwrap();
    assert!(first <= at);
    std::thread::sleep(Duration::from_millis(2));
    assert!(c.capture_once().unwrap());
    let ts = brain.expect("media")["ts"].as_f64().unwrap();
    let captured = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    assert!(at < captured && captured <= ts, "{at} < {captured} <= {ts}");
}

#[test]
fn commands_inherit_the_batch_frame_unless_they_name_their_own() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], 1);
    brain.expect(ev::FRAME_META);
    let mut send = |batch| {
        brain.say(ev::COMMANDS, batch);
        c.pump(T).unwrap();
        brain.expect(ev::COMMAND_RESULTS)["results"].take()
    };

    let results = send(json!({"frame_seq": 1, "cmds": [
        {"cmd_id": "batch", "line": "click 10 20"},
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 99},
        {"cmd_id": "own", "line": "click 10 20", "frame_seq": 0, "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true, "{results}");
    assert_eq!(results[0]["observed"]["planned"][0], "mouse_move 10.5 20.5");
    assert_eq!(results[1]["ok"], true);
    assert_eq!(results[2]["error"], "no_frame_mapping");

    let results = send(json!({"frame_seq": 99, "cmds": [
        {"cmd_id": "override", "line": "click 10 20", "frame_seq": 1},
        {"cmd_id": "unavailable", "line": "click 10 20", "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");

    let results = send(json!({"cmds": [
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 1},
        {"cmd_id": "missing", "line": "click 10 20"}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn full_screen_dry_run_plans_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    let meta = brain.expect("media.frame.meta");
    assert_eq!((meta["width"].clone(), meta.get("region")), (json!(1280), None));
    assert!(brain.idle(), "no element table without a bound target");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "say \"hi\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c4", "line": "click 640 360", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c5", "line": "click 640 360", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c6", "line": "press #1", "frame_seq": 1, "mode": "dry-run", "element": {"table": "t1", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert_eq!(
        r[0]["observed"]["planned"],
        json!(["mouse_move 640.5 360.5", "mouse_down left", "mouse_up left"])
    );
    assert_eq!(r[1]["observed"]["planned"], json!(["unicode 5 chars"]));
    assert_eq!(r[2]["observed"]["via"], json!("noop"));
    assert_eq!(r[3]["error"], json!("no_frame_mapping"));
    assert!(r[4]["error"].as_str().unwrap().starts_with("bad_command: mode drive"));
    assert_eq!(r[5]["error"], json!("no_target_app"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
    assert!(h.ax_reads.borrow().is_empty(), "no app is read without a target");
}

#[test]
fn confirmations_are_denied_and_queries_never_read_other_apps() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert_eq!(c.cfg.confirm, ConfirmPolicy::Deny);
    brain.say(
        "confirm.request",
        json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": false})
    );
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("ax.result"),
        json!({"query_id": "q1", "app": null, "elements": []})
    );
    assert!(h.ax_reads.borrow().is_empty());
}

#[test]
fn private_background_session_acts_on_the_target_without_the_pointer() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend([
        button("Search", [600, 300, 80, 30], true),
        button("Later", [100, 100, 80, 30], false),
    ]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["region"], json!([92.0, 92.0, 816.0, 516.0]));
    assert_eq!(meta["windows"], json!(1));
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["enabled"], json!(false));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert_eq!(brain.expect("ax.elements")["unchanged"], json!(true));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "type #1 \"Jev\"", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c3", "line": "press #2", "frame_seq": 2, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 2, "mode": "background", "element": {"table": "t9", "n": 1}},
            {"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[1]["observed"]["via"], json!("ax-insert"));
    assert_eq!(r[2]["error"], json!("element_disabled"));
    assert_eq!(r[3]["error"], json!("stale_target"));
    assert_eq!(r[4]["observed"]["via"], json!("pid-events"));
    assert_eq!(h.acted.borrow().len(), 2);
    assert!(h.posted.borrow().iter().all(|(m, _)| *m == Mode::Background));

    // The element moved and nothing else is like it: it is found again.
    h.tree.borrow_mut()[0].rect = [10, 10, 80, 30];
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c6", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)}]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"), "{r:?}");
    assert_eq!(h.acted.borrow().last().unwrap().0, "Search");
    // Queries answer with the target's elements only.
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!("FixtureApp"));
    assert_eq!(res["elements"].as_array().unwrap().len(), 2);
    assert!(h.ax_reads.borrow().iter().all(|b| *b == APP));
}

/// A Background session on the fixture app with `tree`, one frame sent;
/// returns the element numbers by title.
fn element_session(tree: Vec<AxNode>) -> (Client<MemTransport>, Brain, FakeHandles, Vec<(String, u64)>) {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend(tree);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let table = brain.expect("ax.elements");
    let numbers = table["elements"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| (e["title"].as_str().unwrap_or("").to_string(), e["n"].as_u64().unwrap()))
        .collect();
    (c, brain, h, numbers)
}

fn press(n: u64) -> Value {
    json!({"cmd_id": format!("p{n}"), "line": format!("press #{n}"), "frame_seq": 1, "mode": "background",
           "element": {"table": "t1", "n": n}})
}

fn field(title: &str, y: i64) -> AxNode {
    AxNode {
        role: "field".into(),
        value: Some(String::new()),
        ..button(title, [100, y, 200, 30], true)
    }
}

/// Type these texts by element title, let the app `react`, press Save, and
/// return what the press result says of the typed lines (`t0`, `t1`, ...).
fn typed_then_pressed(tree: Vec<AxNode>, typed: &[(&str, &str)], react: impl FnOnce(&mut Vec<AxNode>)) -> Value {
    let (mut c, mut brain, h, numbers) = element_session(tree);
    let n = |title: &str| numbers.iter().find(|(t, _)| t == title).unwrap().1;
    let cmds: Vec<Value> = typed
        .iter()
        .enumerate()
        .map(|(i, (title, text))| {
            json!({"cmd_id": format!("t{i}"), "line": format!("type #{} {}", n(title), json!(text)), "frame_seq": 1,
                   "mode": "background", "element": {"table": "t1", "n": n(title)}})
        })
        .collect();
    let results = if cmds.is_empty() {
        cmds
    } else {
        command(&mut brain, &mut c, json!(cmds))
    };
    for r in results {
        assert_eq!(r["observed"]["via"], json!("ax-insert"), "{r}");
        assert!(
            r["observed"].get("typed_shown").is_none(),
            "only a press reads the fields again: {r}"
        );
    }
    react(&mut h.tree.borrow_mut());
    let r = command(&mut brain, &mut c, json!([press(n("Save"))]));
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"), "{r:?}");
    r[0]["observed"].get("typed_shown").cloned().unwrap_or(Value::Null)
}

#[test]
fn a_press_names_the_typed_lines_whose_field_still_shows_exactly_their_text() {
    let form = || {
        vec![
            field("Name", 100),
            field("City", 200),
            button("Save", [100, 300, 80, 30], true),
        ]
    };
    let shown = |text: &str, value: &str| {
        let got = typed_then_pressed(form(), &[("Name", text)], |t| t[0].value = Some(value.into()));
        got == json!(["t0"])
    };
    let long = "x".repeat(200);
    for (text, value, exact) in [
        ("Ada", "Ada", true),
        ("a\nb", "a\r\nb", true), // only line endings may differ
        ("2", "12", false),       // put after what the field held
        ("Report", "UntitledReport", false),
        ("Report", "Report.txt", false),
        ("5", "15", false), // raised by the app
        ("Ada", "ADA", false),
        ("Ada", "Ada ", false),
        ("Ada", "", false),
        ("Ada", "\u{2022}\u{2022}\u{2022}", false),
        (" ", " ", false),     // nobody can see it there
        (&long, &long, false), // the value may go on where the backend cut it
        (&long[1..], &long[1..], true),
    ] {
        assert_eq!(shown(text, value), exact, "typed {text:?}, the field shows {value:?}");
    }
}

#[test]
fn a_press_names_no_typed_line_whose_field_changed_since() {
    let form = || {
        vec![
            field("City", 100),
            field("Country", 200),
            button("Save", [100, 300, 80, 30], true),
        ]
    };
    let both = [("City", "Arlington"), ("Country", "France")];
    let press_after = |react: fn(&mut Vec<AxNode>)| {
        typed_then_pressed(form(), &both, |t| {
            t[0].value = Some("Arlington".into());
            t[1].value = Some("France".into());
            react(t);
        })
    };
    assert_eq!(press_after(|_| ()), json!(["t0", "t1"]));
    // Choosing the country clears the city.
    assert_eq!(press_after(|t| t[0].value = Some(String::new())), json!(["t1"]));
    assert_eq!(press_after(|t| t[0].value = None), json!(["t1"]));
    assert_eq!(press_after(|t| t[0].title = Some("Town".into())), json!(["t1"]));
    assert_eq!(press_after(|t| t[0].rect[1] = 140), json!(["t1"]));
    assert_eq!(press_after(|t| t[0].role = "document".into()), json!(["t1"]));
    assert_eq!(press_after(|t| drop(t.remove(0))), json!(["t1"]));
    // Typed twice into one field: it holds one of the texts at most.
    let twice = [("City", "Paris"), ("City", "Arlington"), ("Country", "France")];
    let got = typed_then_pressed(form(), &twice, |t| {
        t[0].value = Some("Arlington".into());
        t[1].value = Some("France".into());
    });
    assert_eq!(got, json!(["t1", "t2"]));
}

#[test]
fn a_document_proves_no_typed_text_and_a_press_alone_says_nothing_of_any() {
    let page = AxNode {
        role: "document".into(),
        ..field("Page", 100)
    };
    let tree = vec![page, button("Save", [100, 300, 80, 30], true)];
    let got = typed_then_pressed(tree.clone(), &[("Page", "Ada")], |t| t[0].value = Some("Ada".into()));
    assert_eq!(got, Value::Null);
    assert_eq!(typed_then_pressed(tree, &[], |_| ()), Value::Null);
}

#[test]
fn a_moved_element_is_found_again_only_when_nothing_else_could_be_it() {
    let unnamed = AxNode {
        title: None,
        ..button("", [100, 600, 40, 40], true)
    };
    let tree = vec![
        button("Save", [600, 300, 80, 30], true),
        button("Copy", [100, 100, 80, 30], true),
        button("Copy", [300, 100, 80, 30], true),
        unnamed,
    ];
    let (mut c, mut brain, h, numbers) = element_session(tree);
    let n = |title: &str, i: usize| numbers.iter().filter(|(t, _)| t == title).nth(i).unwrap().1;
    // Everything moves 40 px down.
    for node in h.tree.borrow_mut().iter_mut() {
        node.rect[1] += 40;
    }
    let r = command(
        &mut brain,
        &mut c,
        json!([press(n("Save", 0)), press(n("Copy", 0)), press(n("", 0))]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"), "one Save: {r:?}");
    assert_eq!(r[1]["error"], json!("stale_target"), "the model saw two Copy buttons");
    assert_eq!(r[2]["error"], json!("stale_target"), "a role alone names nothing");
    // A second Save appears: the moved one could be either.
    h.tree.borrow_mut().push(button("Save", [900, 500, 80, 30], true));
    let r = command(&mut brain, &mut c, json!([press(n("Save", 0))]));
    assert_eq!(r[0]["error"], json!("stale_target"));
    assert_eq!(
        h.acted.borrow().iter().map(|(t, _)| t.as_str()).collect::<Vec<_>>(),
        ["Save"]
    );
}

#[test]
fn a_moved_button_is_never_found_again_in_another_dialog() {
    let dialog = |text: &str, ok: [i64; 4]| AxNode {
        role: "window".into(),
        title: Some(text.into()),
        enabled: true,
        owner: Some(APP),
        rect: [0, 0, 1280, 800],
        dialog: true,
        children: vec![button("OK", ok, true)],
        ..Default::default()
    };
    let (mut c, mut brain, h, numbers) = element_session(vec![dialog("Delete all files?", [600, 300, 80, 30])]);
    let ok = numbers.iter().find(|(t, _)| t == "OK").unwrap().1;
    // That dialog closed and another opened, with its own OK elsewhere.
    *h.tree.borrow_mut() = vec![dialog("Keep the files?", [600, 400, 80, 30])];
    let r = command(&mut brain, &mut c, json!([press(ok)]));
    assert_eq!(r[0]["error"], json!("stale_target"), "{r:?}");
    // The same dialog, its OK moved: found again.
    *h.tree.borrow_mut() = vec![dialog("Delete all files?", [600, 400, 80, 30])];
    let r = command(&mut brain, &mut c, json!([press(ok)]));
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"), "{r:?}");
}

#[test]
fn an_element_with_nothing_to_press_is_clicked_at_its_centre() {
    let (mut c, mut brain, h, numbers) = element_session(vec![
        button("Icon", [600, 300, 80, 30], true),
        button("Off", [100, 100, 80, 30], false),
    ]);
    h.no_press.borrow_mut().extend(["Icon".to_string(), "Off".to_string()]);
    let n = |title: &str| numbers.iter().find(|(t, _)| t == title).unwrap().1;
    let r = command(&mut brain, &mut c, json!([press(n("Icon")), press(n("Off"))]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    assert_eq!(
        r[0]["observed"]["via"],
        json!("pid-events"),
        "a click, not an AX action"
    );
    assert_eq!(
        r[1]["error"],
        json!("element_disabled"),
        "a disabled element is never clicked"
    );
    assert!(h.acted.borrow().is_empty());
    // The click lands on the element's centre, 640,315 in frame pixels.
    let centre = freefall_client_core::plan::Mapping {
        region: [92.0, 92.0, 816.0, 516.0],
        frame: [1280, 800],
    }
    .to_global(640, 315)
    .unwrap();
    let posted: Vec<PlannedEvent> = h.posted.borrow().iter().map(|(_, e)| e.clone()).collect();
    assert_eq!(
        posted,
        [
            PlannedEvent::MouseMove {
                x: centre.0,
                y: centre.1
            },
            PlannedEvent::MouseDown {
                button: freefall_client_core::lines::Button::Left
            },
            PlannedEvent::MouseUp {
                button: freefall_client_core::lines::Button::Left
            },
        ]
    );
}

#[test]
fn the_brain_can_distinguish_a_changed_area_from_still_and_unsampled_frames() {
    use freefall_client_core::frames::LumaGrid;
    let (mut c, mut brain, h) = drive_session();
    let mut capture = |grid| {
        *h.luma.borrow_mut() = grid;
        assert!(c.capture_once().unwrap());
        brain.expect("media");
        brain.expect("media.frame.meta")
    };
    let screen = |light| {
        LumaGrid::sample(
            1280,
            800,
            move |x, y| {
                if light && x < 10 && y < 15 { [255; 3] } else { [0; 3] }
            },
        )
    };
    assert_eq!(capture(Some(screen(false)))["changed_rect"], json!([0, 0, 1280, 800]));
    assert_eq!(capture(Some(screen(true)))["changed_rect"], json!([0, 0, 10, 15]));
    assert_eq!(capture(Some(screen(true)))["changed_rect"], json!([]));
    assert!(capture(None).get("changed_rect").is_none());
}

#[test]
fn a_pixel_command_on_an_old_frame_is_dropped_when_its_point_changed() {
    use freefall_client_core::frames::LumaGrid;
    use std::cell::Cell;
    use std::rc::Rc;
    let (mut c, mut brain, h) = drive_session();
    let clock = Rc::new(Cell::new(10.0));
    let now = clock.clone();
    c.set_clock(Box::new(move || now.get()));
    let screen = |block: bool| {
        LumaGrid::sample(1280, 800, move |x, y| {
            if block && (600..640).contains(&x) && (400..440).contains(&y) {
                [255; 3]
            } else {
                [90; 3]
            }
        })
    };
    // Frame 2 at 10 s; frame 3 at 11 s, where a 40 px block appeared at 600,400.
    *h.luma.borrow_mut() = Some(screen(false));
    assert!(c.capture_once().unwrap());
    clock.set(11.0);
    *h.luma.borrow_mut() = Some(screen(true));
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    clock.set(12.0);
    let on = |id: &str, seq: u32, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": seq, "mode": "drive"});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            on("near", 2, "click 660 420"),
            on("far", 2, "click 100 100"),
            on("drag", 2, "drag 100 100 590 420"),
            on("fresh", 3, "click 620 420"),
            // Frame 1 had no grid, so frame 2 counts as changed everywhere.
            on("before", 1, "click 100 100"),
        ]),
    );
    let errors: Vec<&Value> = r.iter().map(|r| &r["error"]).collect();
    let stale = json!("stale_target");
    assert_eq!(errors, [&stale, &Value::Null, &stale, &Value::Null, &stale], "{r:?}");
    let downs = |h: &FakeHandles| {
        h.posted
            .borrow()
            .iter()
            .filter(|(_, e)| matches!(e, PlannedEvent::MouseDown { .. }))
            .count()
    };
    assert_eq!(downs(&h), 2, "only the far and the fresh click were posted");

    // A backend that samples no grid gives no evidence: nothing is dropped.
    let (mut c, mut brain, h) = drive_session();
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    c.set_clock(Box::new(|| 60.0));
    let r = command(&mut brain, &mut c, json!([on("blind", 1, "click 620 420")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    assert_eq!(downs(&h), 1);
}

#[test]
fn background_refuses_focus_stealing_element_lines_and_says_why() {
    // #747: in Background mode a focus line, or a press on a text field (which
    // focuses it), would pull the target to the front. The client refuses it
    // before the backend is called, and the refusal goes back to the brain as
    // a failed result with a reason, never dropped.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let field = AxNode {
        role: "field".into(),
        title: Some("Name".into()),
        enabled: true,
        owner: Some(APP),
        rect: [300, 400, 200, 30],
        ..Default::default()
    };
    h.tree
        .borrow_mut()
        .extend([button("Search", [600, 300, 80, 30], true), field]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let table = brain.expect("ax.elements");
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["role"], json!("field"));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "focus #1", "frame_seq": 1, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "press #2", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c3", "line": "focus #2", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "background", "element": el(1)},
            {"cmd_id": "c5", "line": "type #2 \"Ada\"", "frame_seq": 1, "mode": "background", "element": el(2)},
        ]),
    );
    assert_eq!(r.len(), 5, "every line gets a result: {r:?}");
    for (i, id) in ["c1", "c2", "c3"].iter().enumerate() {
        assert_eq!(r[i]["cmd_id"], json!(id));
        assert_eq!(r[i]["ok"], json!(false), "{id} is refused: {}", r[i]);
        let why = r[i]["error"].as_str().expect("a refusal carries its reason");
        assert!(why.starts_with("background_focus: "), "{why}");
        assert!(why.contains("Drive mode"), "the reason says what to do instead: {why}");
    }
    // Pressing a button and typing into a field still run in Background.
    assert_eq!(r[3]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[4]["observed"]["via"], json!("ax-insert"));
    let acted = h.acted.borrow();
    assert_eq!(acted.len(), 2, "the refused lines never reached the backend: {acted:?}");
    assert!(acted.iter().all(|(_, a)| *a != AxAction::Focus));
}

#[test]
fn private_capture_stops_for_good_when_the_pid_is_reused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // same pid, another process
    assert!(!c.capture_once().unwrap());
    h.alive.borrow_mut().insert(APP.pid, APP.start_time);
    assert!(!c.capture_once().unwrap(), "latched");
    assert!(brain.idle(), "nothing sent after the guard tripped");
    assert_eq!(*h.grabs.borrow(), 2);
    assert!(c.log.iter().any(|l| l.contains("pid was reused")));
}

#[test]
fn escape_twice_nacks_and_stops_every_later_command() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown {
            escape: true,
            key: None,
        },
        tag: 0,
        t,
    };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": [], "released": []})
    );
    assert!(c.stopped());
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"}]),
    );
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.posted.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}

#[test]
fn guide_mode_refuses_every_acting_command_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::Guide, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let el = json!({"table": "t1", "n": 1});
    // A brain (buggy or compromised) sending acting lines in guide: every one refused here.
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c2", "line": "press return", "frame_seq": 1},
            {"cmd_id": "c3", "line": "type \"hi\"", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c5", "line": "focus #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c6", "line": "scroll 10 10 0 3", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c7", "line": "say \"It is the blue button\"", "frame_seq": 1, "mode": "guide"},
        ]),
    );
    for res in &r[..6] {
        assert_eq!(res["ok"], json!(false), "{res}");
        assert_eq!(res["error"], json!("bad_command: guide mode never acts"), "{res}");
    }
    assert_eq!(r[6]["observed"]["via"], json!("noop"), "say is not input");
    assert!(h.posted.borrow().is_empty(), "nothing posted in guide");
    assert!(h.acted.borrow().is_empty(), "no accessibility action in guide");
}

#[test]
fn windows_private_session_announces_the_selected_display_before_the_first_frame() {
    use freefall_client_core::backend::{Capture, Frame};
    use freefall_client_core::privacy::{CapturePlan, WindowInfo};

    struct Screens(fakes::FakeCapture);

    impl Capture for Screens {
        fn displays(&self) -> Vec<DisplayInfo> {
            let screen = |id, origin| DisplayInfo {
                id,
                origin,
                ..self.0.display.clone()
            };
            vec![
                screen(1, [0.0, 0.0]),
                screen(3, [1280.0, 0.0]),
                screen(7, [-1280.0, -200.0]),
            ]
        }
        fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
            let d = self.displays().into_iter().find(|d| d.id == display)?;
            Some([d.origin[0], d.origin[1], d.width_pt, d.height_pt])
        }
        fn windows(&self) -> Vec<WindowInfo> {
            vec![WindowInfo {
                owner: APP,
                rect: [-1280.0, -200.0, 1280.0, 800.0],
                on_screen: true,
            }]
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.0.grab(display, plan)
        }
    }

    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, h) = fakes::backends(Some(APP));
    backends.capture = Box::new(Screens(fakes::FakeCapture {
        owner: Some(APP),
        ..Default::default()
    }));
    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.scope = CaptureScope::Private {
        display: 7,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    let create: SessionCreate = serde_json::from_value(brain.expect("session.create")).unwrap();
    assert_eq!(create.displays.iter().map(|d| d.id).collect::<Vec<_>>(), [7, 1, 3]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["display"], 7);
    assert_eq!(meta["region"], json!([-1280.0, -200.0, 1280.0, 800.0]));
    brain.expect("ax.elements");
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "p", "line": "click 10 10", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert_eq!(r[0]["observed"]["planned"][0], "mouse_move -1269.5 -189.5");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn each_capture_cycle_reads_the_live_display_layout() {
    // Public #748: a monitor moved after startup. The session refreshes the
    // layout before it reads bounds, so the frame's region follows the
    // monitor instead of the startup coordinates (Private mode found no
    // target window there before).
    use freefall_client_core::backend::{Capture, Frame};
    use freefall_client_core::privacy::{CapturePlan, WindowInfo};
    use std::cell::Cell;
    use std::rc::Rc;

    struct Moving {
        inner: fakes::FakeCapture,
        /// Where the OS has the monitor now; `live` catches up on refresh.
        os: Rc<Cell<[f64; 2]>>,
        live: [f64; 2],
    }

    impl Capture for Moving {
        fn refresh(&mut self) {
            self.live = self.os.get();
        }
        fn displays(&self) -> Vec<DisplayInfo> {
            vec![DisplayInfo {
                origin: self.live,
                ..self.inner.display.clone()
            }]
        }
        fn display_bounds(&self, _display: u32) -> Option<[f64; 4]> {
            let d = &self.inner.display;
            Some([self.live[0], self.live[1], d.width_pt, d.height_pt])
        }
        fn windows(&self) -> Vec<WindowInfo> {
            // Windows are always read live, as on Windows.
            let o = self.os.get();
            vec![WindowInfo {
                owner: APP,
                rect: [o[0] + 10.0, o[1] + 10.0, 400.0, 300.0],
                on_screen: true,
            }]
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.inner.grab(display, plan)
        }
    }

    let os = Rc::new(Cell::new([0.0, 0.0]));
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, _h) = fakes::backends(Some(APP));
    backends.capture = Box::new(Moving {
        inner: fakes::FakeCapture {
            owner: Some(APP),
            ..Default::default()
        },
        os: os.clone(),
        live: [0.0, 0.0],
    });
    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert_eq!(
        brain.expect("media.frame.meta")["region"],
        json!([2.0, 2.0, 416.0, 316.0])
    );
    brain.expect("ax.elements");

    // The user moves the monitor 1280 points right and 200 down. The
    // window keeps its place on it; the region (8 points of padding)
    // follows.
    os.set([1280.0, 200.0]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert_eq!(
        brain.expect("media.frame.meta")["region"],
        json!([1282.0, 202.0, 416.0, 316.0])
    );
}

#[test]
fn session_create_carries_the_platform() {
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(
        ClientConfig::new("freefall-windows/0.1"),
        client_end,
        fakes::backends(None).0,
    );
    c.start(Duration::from_secs(1)).unwrap();
    assert_eq!(brain.expect("session.create")["platform"], json!("windows"));
    let (_, mut brain2) = {
        let (client_end, brain_end) = mem_pair();
        let mut b = Brain(brain_end);
        b.say("session.created", json!({"session": "s_2", "brain": "freefall/0.2"}));
        let mut c = Client::new(
            ClientConfig::new("freefall-test/0.1"),
            client_end,
            fakes::backends(None).0,
        );
        c.start(Duration::from_secs(1)).unwrap();
        (c, b)
    };
    assert_eq!(
        brain2.expect("session.create").get("platform"),
        None,
        "absent means macos"
    );
}

fn drive_session() -> (Client<MemTransport>, Brain, FakeHandles) {
    drive_session_with(PointerTolerance::Standard)
}

fn drive_session_with(pointer: PointerTolerance) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    cfg.pointer = pointer;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, handles)
}

fn cmd(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "drive"})
}

/// A monitor that hands out one batch of user events per poll, in order.
fn monitor(polls: Vec<Vec<UserEvent>>) -> Box<dyn FnMut() -> Vec<UserEvent>> {
    let mut polls = polls.into_iter();
    Box::new(move || polls.next().unwrap_or_default())
}

const CLICK: UserEvent = UserEvent {
    kind: UserEventKind::MouseDown,
    tag: 0,
    t: 1.0,
};

fn esc(t: f64) -> UserEvent {
    UserEvent {
        kind: UserEventKind::KeyDown {
            escape: true,
            key: None,
        },
        tag: 0,
        t,
    }
}

#[test]
fn escape_twice_releases_what_the_agent_holds() {
    let (mut c, mut brain, h) = drive_session();
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "hold control"), cmd("c2", "hold mouse")]),
    );
    assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
    assert_eq!(h.held.borrow().names(), ["control", "mouse_left"]);
    c.on_user_event(esc(1.0)).unwrap();
    // The first Esc while the agent holds keys is already a takeover: it lets go.
    let first = brain.expect("computer.input.nack");
    assert_eq!(first["scope"], json!("user-input"));
    assert_eq!(first["released"], json!(["control", "mouse_left"]));
    assert_eq!(c.on_user_event(esc(1.3)).unwrap(), Decision::KillAll);
    assert_eq!(brain.expect("computer.input.nack")["scope"], json!("escape"));
    assert!(h.held.borrow().is_empty());
    let posted = h.posted.borrow();
    let tail: Vec<String> = posted.iter().rev().take(2).map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        tail,
        ["key_up control", "mouse_up left"],
        "button up, then the key, actually posted"
    );
}

#[test]
fn a_stop_mid_drag_lets_go_where_the_button_went_down() {
    // Esc twice, a takeover or exit while the agent drags: letting go over
    // whatever the pointer was dragged onto would fire it.
    let lines = ["move 10 72", "hold mouse", "move 640 360"];
    for stop in ["esc", "exit"] {
        let (mut c, mut brain, h) = drive_session();
        let batch: Vec<Value> = lines
            .iter()
            .enumerate()
            .map(|(i, l)| cmd(&format!("c{i}"), l))
            .collect();
        let r = command(&mut brain, &mut c, json!(batch));
        assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
        let down = h.posted.borrow()[0].1.to_string(); // the move before the button went down
        if stop == "esc" {
            c.on_user_event(esc(1.0)).unwrap();
        } else {
            drop(c);
        }
        let posted = h.posted.borrow();
        let tail: Vec<String> = posted.iter().rev().take(2).rev().map(|(_, e)| e.to_string()).collect();
        assert_eq!(tail, [down.as_str(), "mouse_up left"], "{stop}");
        assert!(h.held.borrow().is_empty());
    }
    // The brain's own `release all` ends the drag where the pointer is.
    let (mut c, mut brain, h) = drive_session();
    let mut batch: Vec<Value> = lines
        .iter()
        .enumerate()
        .map(|(i, l)| cmd(&format!("c{i}"), l))
        .collect();
    batch.push(cmd("c9", "release all"));
    command(&mut brain, &mut c, json!(batch));
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(posted.len(), 4, "{posted:?}"); // no move back
    assert_eq!(posted[3], "mouse_up left");
}

#[test]
fn takeover_fires_while_a_batch_runs_and_the_rest_never_runs() {
    let (mut c, mut brain, h) = drive_session();
    // Nothing before c1; the user clicks before c2.
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK]]));
    brain.say(
        "computer.commands",
        json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "press a"), cmd("c3", "press b")]}),
    );
    c.pump(T).unwrap();
    let nack = brain.expect("computer.input.nack");
    assert_eq!(
        nack,
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(results[0]["ok"], json!(true));
    for r in &results[1..] {
        assert_eq!(r["error"], json!("bad_command: interrupted by the user"));
    }
    let keys: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        keys,
        ["key_down shift", "key_up shift"],
        "c2 and c3 never posted, shift let go"
    );
}

#[test]
fn escape_twice_mid_batch_stops_before_the_next_command_in_any_mode() {
    // Background: takeover is off, Esc twice still stops the batch at once.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![esc(1.0), esc(1.2)]]));
    let bg = |id: &str, n: u32| json!({"cmd_id": id, "line": format!("click {n} {n}"), "frame_seq": 1, "mode": "background"});
    brain.say(
        "computer.commands",
        json!({"cmds": [bg("c1", 10), bg("c2", 20), bg("c3", 30)]}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": ["c2", "c3"], "released": []})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(
        results.iter().map(|r| r["ok"].as_bool().unwrap()).collect::<Vec<_>>(),
        [true, false, false]
    );
    assert!(c.stopped());
    assert_eq!(h.posted.borrow().len(), 3, "only c1's move, down and up");
    // Every later batch is refused.
    let r = command(&mut brain, &mut c, json!([bg("c4", 40)]));
    assert_eq!(r[0]["error"], json!("bad_command: stopped by the user"));
    assert_eq!(h.posted.borrow().len(), 3);
}

#[test]
fn the_runner_loop_sees_takeover_while_the_agent_holds_a_key() {
    // Between brain messages nothing is in flight; a held key still makes the agent busy.
    let (mut c, mut brain, h) = drive_session();
    command(&mut brain, &mut c, json!([cmd("c1", "hold control")]));
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert_eq!(brain.expect("computer.input.nack")["released"], json!(["control"]));
    assert!(h.held.borrow().is_empty());
    // Nothing held, nothing in flight: a click is the user's own business.
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore);
}

fn label(brain: &mut Brain, c: &mut Client<MemTransport>, label: &str) {
    brain.say("computer.label.updated", json!({ "label": label }));
    c.pump(T).unwrap();
}

#[test]
fn takeover_while_the_model_plans_stops_the_task_before_any_command() {
    let (mut c, mut brain, h) = drive_session();
    c.cfg.confirm = ConfirmPolicy::Approve;
    // Nothing in flight, nothing held: the user's click is their own business.
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore);
    // The model is thinking about the next step: the same click takes over.
    label(&mut brain, &mut c, "Thinking");
    c.set_user_monitor(monitor(vec![vec![CLICK], vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "user-input", "cmd_ids": [], "released": []})
    );
    // One NACK per takeover, however much the user goes on doing.
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore);
    assert!(brain.idle());
    // What the brain sent before it read the NACK never runs, and its
    // confirmations are refused.
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "click 10 10"), cmd("c2", "press a")]),
    );
    assert!(
        r.iter()
            .all(|r| r["error"] == json!("bad_command: interrupted by the user")),
        "{r:?}"
    );
    brain.say(
        "confirm.request",
        json!({"confirm_id": "k1", "cmd_id": "c3", "summary": "press return (send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
    assert_eq!(brain.expect("confirm.reply")["approved"], json!(false));
    assert!(h.posted.borrow().is_empty(), "nothing was posted");
    // The brain stopped the task: the next one runs and can be taken over again.
    label(&mut brain, &mut c, "Paused");
    let r = command(&mut brain, &mut c, json!([cmd("c4", "click 10 10")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    label(&mut brain, &mut c, "Working");
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert_eq!(brain.expect("computer.input.nack")["scope"], json!("user-input"));
    // Esc twice still stops everything while a takeover is pending.
    c.set_user_monitor(monitor(vec![vec![esc(3.0), esc(3.2)]]));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
}

#[test]
fn the_pointer_tolerance_decides_which_motion_takes_over() {
    let mv = |t: f64, x: i32| UserEvent {
        kind: UserEventKind::MouseMove { at: Some([x, 300]) },
        tag: 0,
        t,
    };
    // A head pointer drifting 20 px back and forth while the model thinks.
    let drift = vec![mv(1.0, 400), mv(1.1, 420), mv(1.2, 400), mv(1.3, 420)];
    let deliberate = vec![mv(2.0, 400), mv(2.1, 460), mv(2.2, 520)];
    for (pointer, drift_takes_over) in [(PointerTolerance::Standard, true), (PointerTolerance::Assistive, false)] {
        let (mut c, mut brain, _) = drive_session_with(pointer);
        label(&mut brain, &mut c, "Thinking");
        c.set_user_monitor(monitor(vec![drift.clone(), deliberate.clone()]));
        let first = c.poll_user().unwrap();
        assert_eq!(first == Decision::Interrupt, drift_takes_over, "{pointer:?}");
        if !drift_takes_over {
            assert!(brain.idle(), "drift sent no NACK");
            assert_eq!(
                c.poll_user().unwrap(),
                Decision::Interrupt,
                "a real move still takes over"
            );
        }
        assert_eq!(brain.expect("computer.input.nack")["scope"], json!("user-input"));
    }
}

#[test]
fn background_mode_never_takes_over_but_esc_twice_still_stops() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK], vec![CLICK]]));
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c1", "click 10 10"), bg("c2", "click 20 20")]),
    );
    assert!(
        r.iter().all(|r| r["ok"] == json!(true)),
        "the user keeps working elsewhere: {r:?}"
    );
    assert_eq!(h.posted.borrow().len(), 6);
    c.set_user_monitor(monitor(vec![vec![esc(2.0), esc(2.2)]]));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
}

#[test]
fn a_failed_post_releases_and_so_do_release_all_and_exit() {
    let (mut c, mut brain, h) = drive_session();
    // Windows cuts the post short after the first event of `press control+c`.
    *h.fail_after.borrow_mut() = Some(1);
    let r = command(&mut brain, &mut c, json!([cmd("c1", "press control+c")]));
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.held.borrow().is_empty(), "control was let go");
    assert!(
        h.released.borrow().contains(&vec!["control".to_string()]),
        "{:?}",
        h.released.borrow()
    );
    assert_eq!(h.posted.borrow().last().unwrap().1.to_string(), "key_up control");
    // `release all` lets go of everything.
    command(&mut brain, &mut c, json!([cmd("c2", "hold shift")]));
    let r = command(&mut brain, &mut c, json!([cmd("c3", "release all")]));
    assert_eq!(r[0]["observed"]["released"], json!(["shift"]));
    // Exit (or an error unwinding the client) lets go too.
    command(&mut brain, &mut c, json!([cmd("c4", "hold option")]));
    drop(c);
    assert_eq!(h.released.borrow().last().unwrap(), &vec!["option".to_string()]);
    assert!(h.held.borrow().is_empty());
}

#[test]
fn open_is_planned_in_dry_run_and_never_leaves_the_target() {
    let open = |name: &str, mode: &str| json!([{"cmd_id": "c1", "line": format!("open \"{name}\""), "frame_seq": 1, "mode": mode}]);
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let r = command(&mut brain, &mut c, open("Notepad", "dry-run"));
    assert_eq!(r[0]["observed"], json!({"via": "dry-run", "planned": ["open"]}));
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let r = command(&mut brain, &mut c, open("Notepad", "background"));
    assert_eq!(r[0]["error"], json!("off_target_app"));
    let r = command(&mut brain, &mut c, open("fixtureapp.exe", "background"));
    assert_eq!(
        r[0]["error"],
        json!("bad_command: this client cannot open apps or folders yet")
    );
    assert!(h.posted.borrow().is_empty());
    assert!(h.opened.borrow().is_empty());
}

#[test]
fn full_screen_drive_opens_the_name_as_written_and_reports_it() {
    let (mut c, mut brain, h) = drive_session();
    let open = |id: &str, name: &str| json!([cmd(id, &format!("open \"{name}\""))]);
    let r = command(&mut brain, &mut c, open("c1", "Google Chrome"));
    assert_eq!(
        r[0]["observed"],
        json!({"via": "open", "open": "app", "opened_app": "Google Chrome"})
    );
    let link = "https://Example.com/Watch?v=AbC";
    let r = command(&mut brain, &mut c, open("c2", link));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    assert_eq!(*h.opened.borrow(), ["Google Chrome", link], "case kept");
    assert!(h.posted.borrow().is_empty(), "open posts no input");
}

#[test]
fn only_a_consented_full_screen_drive_session_opens() {
    let cannot = "bad_command: this client cannot open apps or folders yet";
    for (mode, consent, private, name, error) in [
        (Mode::Drive, false, false, "Notepad", "bad_command: drive needs consent"),
        (Mode::Drive, true, true, "FixtureApp", cannot),
        (Mode::Drive, true, true, "Notepad", "off_target_app"),
        (Mode::Background, false, true, "FixtureApp", cannot),
        (
            Mode::Guide,
            false,
            false,
            "Notepad",
            "bad_command: guide mode never acts",
        ),
    ] {
        let (client_end, brain_end) = mem_pair();
        let (backends, h) = fakes::backends(private.then_some(APP));
        let mut cfg = ClientConfig::new("freefall-windows/0.1");
        cfg.mode = mode;
        cfg.drive_consent = consent;
        if private {
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: APP,
                name: "FixtureApp".into(),
            };
        }
        let mut brain = Brain(brain_end);
        brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
        let mut c = Client::new(cfg, client_end, backends);
        c.start(T).unwrap();
        brain.expect("session.create");
        let line = format!("open \"{name}\"");
        let r = command(
            &mut brain,
            &mut c,
            json!([{"cmd_id": "c1", "line": line, "frame_seq": 1, "mode": mode.as_str()}]),
        );
        assert_eq!(r[0]["error"], json!(error), "{} {name}", mode.as_str());
        assert!(h.opened.borrow().is_empty(), "{} {name}", mode.as_str());
    }
}

#[test]
fn windows_drive_reports_fresh_focus_before_each_frame_and_clears_lost_focus() {
    for private in [false, true] {
        let (mut c, mut brain, h) = session(Mode::Drive, private);
        c.cfg.platform = Some("windows".into());
        c.cfg.drive_consent = true;
        *h.pointer.borrow_mut() = Some((123., 158.));
        *h.focused_field.borrow_mut() = Some("Search".into());
        let capture = |c: &mut Client<MemTransport>, brain: &mut Brain| {
            assert!(c.capture_once().unwrap());
            let state = brain.expect(ev::CLIENT_STATE);
            brain.expect("media");
            brain.expect(ev::FRAME_META);
            if private {
                brain.expect(ev::AX_ELEMENTS);
            }
            state
        };
        let state = capture(&mut c, &mut brain);
        assert_eq!(state["ax_focus"], json!({"role":"field", "title":"Search"}));
        assert_eq!(state["pointer"], json!({"x":123., "y":158.}));
        let result = command(
            &mut brain,
            &mut c,
            json!([{"cmd_id":"c_1", "line":"press tab", "frame_seq":1, "mode":"drive"}]),
        );
        assert_eq!(result[0]["ok"], true);
        *h.focused_field.borrow_mut() = Some("Reply".into());
        assert_eq!(
            capture(&mut c, &mut brain)["ax_focus"],
            json!({"role":"field", "title":"Reply", "after_cmd":"c_1"})
        );
        *h.focused_field.borrow_mut() = None;
        assert!(capture(&mut c, &mut brain).get("ax_focus").is_none());
        *h.focused_field.borrow_mut() = Some("Reply".into());
        assert!(capture(&mut c, &mut brain).get("ax_focus").is_some());
        *h.pointer.borrow_mut() = None;
        assert!(capture(&mut c, &mut brain).get("ax_focus").is_none());
    }
}

#[test]
fn client_state_never_names_another_app() {
    let (mut c, mut brain, _) = session(Mode::DryRun, true);
    let other = TargetBinding { pid: 7, start_time: 7 };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(other), None)
        .unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(APP), None).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("FixtureApp"));
}

#[test]
fn a_wait_holds_back_later_commands_and_the_session_stays_responsive() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let ids = |v: Value| -> Vec<Value> {
        let results = v["results"].as_array().unwrap();
        results.iter().map(|r| r["cmd_id"].clone()).collect()
    };
    let start = Instant::now();
    let line = |id: &str, line: &str| json!({"cmd_id": id, "line": line});
    brain.say(
        "computer.commands",
        json!({"cmds": [line("c1", "say \"a\""), line("c2", "wait 150"), line("c3", "say \"b\"")]}),
    );
    c.pump(T).unwrap();
    assert_eq!(ids(brain.expect("computer.command.results")), ["c1"]);
    // Frames, queries and more commands are handled while it waits.
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    brain.expect("ax.result");
    brain.say("computer.commands", json!({"cmds": [line("c4", "say \"c\"")]}));
    c.pump(T).unwrap();
    assert!(brain.idle(), "c4 keeps its place in the queue");
    while c.results.len() < 4 {
        c.pump(Duration::from_secs(5)).unwrap(); // returns when the wait is over, not after 5 s
    }
    let took = start.elapsed();
    assert!(
        took >= Duration::from_millis(150) && took < Duration::from_secs(3),
        "{took:?}"
    );
    assert_eq!(ids(brain.expect("computer.command.results")), ["c2", "c3", "c4"]);
}

#[test]
fn stop_cuts_a_wait_short_and_drops_what_follows() {
    let batch = json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "wait 60"), cmd("c3", "press a")]});
    let (mut c, mut brain, h) = drive_session();
    brain.say("computer.commands", batch.clone());
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    assert_eq!(c.on_user_event(CLICK).unwrap(), Decision::Interrupt);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let refused = brain.expect("computer.command.results")["results"].clone();
    assert_eq!(refused[1]["error"], json!("bad_command: interrupted by the user"));

    // The brain ends that task and runs the batch again as a new one, then
    // ends it during the wait: nothing is sent back, and Shift comes up.
    label(&mut brain, &mut c, "Paused");
    brain.say("computer.commands", batch);
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    brain.say("computer.label.updated", json!({"label": "Paused"}));
    std::thread::sleep(Duration::from_millis(80)); // the wait is over too, but the task ended first
    c.pump(T).unwrap();
    c.pump(Duration::ZERO).unwrap();
    assert!(brain.idle());
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    let once = ["key_down shift", "key_up shift"];
    assert_eq!(posted, [once, once].concat(), "never `press a`");
}

/// Accept a move between refusals. Leave input classification to the session.
struct OffTargetInput {
    inner: Box<dyn Input>,
    error: &'static str,
}

impl Input for OffTargetInput {
    fn name(&self) -> &'static str {
        self.inner.name()
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if matches!(events, [PlannedEvent::MouseMove { .. }]) {
            self.inner.post(events, mode, target)
        } else {
            Err(self.error.into())
        }
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.inner.release_all()
    }
}

fn off_target_session(client: &str, mode: Mode, error: &'static str) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, h) = fakes::backends(Some(APP));
    backends.input = Box::new(OffTargetInput {
        inner: backends.input,
        error,
    });
    let mut cfg = ClientConfig::new(client);
    cfg.mode = mode;
    cfg.drive_consent = mode == Mode::Drive;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, h)
}

#[test]
fn background_off_target_window_refusals_get_distinct_local_hints() {
    let (mut c, mut brain, h) = off_target_session("freefall-windows/0.1", Mode::Background, "off_target_window");
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            bg("p1", "click 10 20"),
            bg("ok", "move 30 40"),
            bg("k1", r#"type "search words""#),
            bg("k2", "press return"),
            bg("p2", "scroll 20 30 0 1"),
        ]),
    );
    assert_eq!(r.len(), 5);
    for (res, id) in r.iter().zip(["p1", "ok", "k1", "k2", "p2"]) {
        assert_eq!(res["cmd_id"], id);
        assert_eq!(res["ok"], id == "ok");
        if id == "ok" {
            assert_eq!(res["observed"]["via"], "pid-events");
        } else {
            assert_eq!(res["error"], "off_target_window");
            assert!(res.get("observed").is_none());
        }
    }
    let pointer = "Background pointer input refused. Check that the requested point is inside the target window and unobstructed.";
    let keyboard = "Background keyboard/text input refused. Check that the target window is still open and the intended field is selected.";
    assert_eq!(
        c.refusal_hints().collect::<Vec<_>>(),
        [
            format!("p1: {pointer}"),
            format!("k1: {keyboard}"),
            format!("k2: {keyboard}"),
            format!("p2: {pointer}")
        ]
    );
    assert!(c.log.is_empty() && c.said.is_empty());
    assert_eq!(h.posted.borrow().len(), 1);
    assert_eq!(h.released.borrow().len(), 4);
}

#[test]
fn off_target_window_hints_stay_gated_to_exact_windows_background_post_failures() {
    let windows = "freefall-windows/0.1";
    for (client, mode, error) in [
        ("freefall-linux/0.1", Mode::Background, "off_target_window"),
        (windows, Mode::Drive, "off_target_window"),
        (
            windows,
            Mode::Background,
            "off_target_window: the target app is not in front",
        ),
        (windows, Mode::Background, "input: blocked part way (fake)"),
    ] {
        let (mut c, mut brain, _) = off_target_session(client, mode, error);
        let r = command(
            &mut brain,
            &mut c,
            json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1}]),
        );
        assert_eq!(r[0]["error"], error);
        assert!(c.refusal_hints().next().is_none());
    }

    let (mut c, mut brain, _) = off_target_session(windows, Mode::Background, "off_target_window");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 99},
            {"cmd_id": "c2", "line": "press #1", "frame_seq": 1, "element": {"table": "t9", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["error"], "no_frame_mapping");
    assert_eq!(r[1]["error"], "stale_target");
    assert!(c.refusal_hints().next().is_none());

    c.cfg.scope = CaptureScope::FullScreen { display: 1 };
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c3", "line": "press return", "frame_seq": 1}]),
    );
    assert_eq!(r[0]["error"], "no_target_app");
    assert!(c.refusal_hints().next().is_none());
}

fn events(h: &FakeHandles) -> Vec<PlannedEvent> {
    h.posted.borrow().iter().map(|(_, e)| e.clone()).collect()
}

/// The glide steps before a line's own events: each a move, then a pause.
fn glide_moves(steps: &[PlannedEvent]) -> Vec<(f64, f64)> {
    steps
        .chunks(2)
        .map(|pair| match pair {
            [
                PlannedEvent::MouseMove { x, y },
                PlannedEvent::Sleep { ms: GLIDE_STEP_MS },
            ] => (*x, *y),
            other => panic!("not a glide step: {other:?}"),
        })
        .collect()
}

#[test]
fn careful_drive_glides_the_pointer_to_a_click_and_the_other_speeds_jump() {
    use freefall_client_core::lines::Button;
    let to = (640.5, 360.5);
    for (speed, glides) in [(Speed::Careful, true), (Speed::Normal, false), (Speed::Fast, false)] {
        let (mut c, mut brain, h) = drive_session();
        c.cfg.speed = speed;
        *h.pointer.borrow_mut() = Some((0.0, 0.0));
        let r = command(&mut brain, &mut c, json!([cmd("c1", "click 640 360")]));
        assert_eq!(r[0]["observed"], json!({"via": "hid-events"}), "{speed:?}: {r:?}");
        let posted = events(&h);
        let (glide, click) = posted.split_at(posted.len() - 3);
        assert_eq!(
            click,
            [
                PlannedEvent::MouseMove { x: to.0, y: to.1 },
                PlannedEvent::MouseDown { button: Button::Left },
                PlannedEvent::MouseUp { button: Button::Left },
            ]
        );
        if !glides {
            assert!(glide.is_empty(), "{speed:?} jumps: {glide:?}");
            continue;
        }
        // About half a second of steps, each closer to the click.
        let moves = glide_moves(glide);
        let ms = (moves.len() as u64 + 1) * GLIDE_STEP_MS;
        assert!((340..=750).contains(&ms), "{ms} ms");
        let left = |p: (f64, f64)| (to.0 - p.0).hypot(to.1 - p.1);
        assert!(left(moves[0]) < left((0.0, 0.0)));
        assert!(moves.windows(2).all(|w| left(w[1]) < left(w[0])), "{moves:?}");
    }
}

#[test]
fn a_takeover_between_glide_steps_stops_it_before_the_click_with_one_result_per_command() {
    let start = |polls| {
        let (mut c, mut brain, h) = drive_session();
        c.cfg.speed = Speed::Careful;
        *h.pointer.borrow_mut() = Some((0.0, 0.0));
        c.set_user_monitor(monitor(polls));
        brain.say(
            "computer.commands",
            json!({"cmds": [cmd("c1", "click 640 360"), cmd("c2", r#"type "hi""#)]}),
        );
        c.pump(T).unwrap();
        (c, brain, h)
    };
    // One poll before c1, then one after each glide step: the user clicks
    // during the third step.
    let (c, mut brain, h) = start(vec![vec![], vec![], vec![], vec![CLICK]]);
    let nack = brain.expect("computer.input.nack");
    assert_eq!(
        (&nack["scope"], &nack["cmd_ids"]),
        (&json!("user-input"), &json!(["c1", "c2"]))
    );
    let results = brain.expect("computer.command.results")["results"].clone();
    let answered: Vec<(&str, &str)> = results
        .as_array()
        .unwrap()
        .iter()
        .map(|r| (r["cmd_id"].as_str().unwrap(), r["error"].as_str().unwrap()))
        .collect();
    let interrupted = "bad_command: interrupted by the user";
    assert_eq!(answered, [("c1", interrupted), ("c2", interrupted)]);
    assert!(brain.idle(), "no second result for the command that was gliding");
    assert_eq!(
        glide_moves(&events(&h)).len(),
        3,
        "three steps, then nothing pressed or typed"
    );
    assert!(!c.stopped());

    // Esc twice mid-glide stops the session for good.
    let (c, mut brain, h) = start(vec![vec![], vec![esc(1.0), esc(1.2)]]);
    assert_eq!(brain.expect("computer.input.nack")["cmd_ids"], json!(["c1", "c2"]));
    assert!(c.stopped());
    assert_eq!(glide_moves(&events(&h)).len(), 1);
}

#[test]
fn private_careful_glides_only_when_every_step_is_on_the_target_window() {
    let (mut c, mut brain, h) = session(Mode::Drive, true);
    c.cfg.drive_consent = true;
    c.cfg.speed = Speed::Careful;
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    // The pointer is off the app's window at [100, 100, 800, 500]: the click jumps.
    *h.pointer.borrow_mut() = Some((0.0, 0.0));
    let r = command(&mut brain, &mut c, json!([cmd("c1", "click 640 400")]));
    assert_eq!(
        r[0]["observed"]["glide"],
        json!("jump: the glide would leave the target app's window")
    );
    assert_eq!(events(&h).len(), 3, "a move and a click");
    // From there, the next click on the window glides, every step on it.
    let r = command(&mut brain, &mut c, json!([cmd("c2", "click 300 300")]));
    assert_eq!(r[0]["observed"], json!({"via": "hid-events"}));
    let posted = events(&h);
    let moves = glide_moves(&posted[3..posted.len() - 3]);
    assert!(moves.len() >= 20, "{moves:?}");
    let [wx, wy, w, hh] = h.window.borrow().unwrap();
    assert!(
        moves
            .iter()
            .all(|&(x, y)| (wx..wx + w).contains(&x) && (wy..wy + hh).contains(&y))
    );
}

#[test]
fn careful_says_why_the_pointer_jumped_and_never_glides_in_background() {
    let (mut c, mut brain, h) = drive_session();
    c.cfg.speed = Speed::Careful;
    // The fake knows no pointer position yet.
    let r = command(&mut brain, &mut c, json!([cmd("c1", "click 640 360")]));
    assert_eq!(
        r[0]["observed"]["glide"],
        json!("jump: this client cannot read the pointer position")
    );
    // A move while the agent holds a key is part of a chord or a drag.
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c2", "hold shift"), cmd("c3", "click 100 100")]),
    );
    assert_eq!(
        r[1]["observed"]["glide"],
        json!("jump: the agent holds a key or button")
    );
    // A move too short to follow is not a fallback: nothing to say.
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c4", "release shift"), cmd("c5", "move 110 104")]),
    );
    assert_eq!(r[1]["observed"], json!({"via": "hid-events"}));
    assert_eq!(events(&h).last(), Some(&PlannedEvent::MouseMove { x: 110.5, y: 104.5 }));

    // Background never moves the pointer, so it never glides.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.cfg.speed = Speed::Careful;
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    *h.pointer.borrow_mut() = Some((0.0, 0.0));
    let bg = json!([{"cmd_id": "b1", "line": "click 640 400", "frame_seq": 1, "mode": "background"}]);
    let r = command(&mut brain, &mut c, bg);
    assert_eq!(r[0]["observed"], json!({"via": "pid-events"}));
    assert_eq!(events(&h).len(), 3);
}
