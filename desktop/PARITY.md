# Kitewake and Freefall for Mac parity

This matrix compares Kitewake with the user-facing features of the macOS Freefall app in `app/Sources/` and the [original manual](../UPSTREAM.md). Mac citations are relative to `app/Sources/`, Windows citations are relative to the repository root, and each Proof names a test (under `desktop/`, `tests/` or `clients/`) or says `none`. Each verdict is one of `ported`, `windows-equivalent`, `planned`, `macos-only`, `divergent` or `windows-only`, and the [Status](#status) counts come from these tables.

## Launch and tray

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Tray icon, click opens the command box | `FreefallApp/main.swift:352` | `desktop/main.py:297`, `desktop/main.py:357` | ported | none |
| Tray icon shows a dot while a task runs or the microphone is open, and its tooltip names the talk shortcut | `FreefallApp/main.swift:331`, `FreefallApp/main.swift:467` | `desktop/tray.py:10`, `desktop/tray.py:49`, `desktop/tray.py:59` | ported | `desktop/test_control.py::test_the_tray_shows_a_dot_and_names_what_runs` |
| Settings in the tray menu | `FreefallApp/main.swift:385` | `desktop/tray.py:33`, `desktop/main.py:382` | ported | `desktop/test_control.py::test_settings_opens_from_the_tray_menu` |
| Quit in the tray menu | `FreefallApp/main.swift:388` | `desktop/main.py:304` | ported | none |
| Opening the app again focuses the running command box | `FreefallApp/main.swift:135` | `desktop/main.py:811`, `desktop/main.py:278` | ported | `desktop/test_features.py::test_second_launch_hands_off_to_the_running_copy`, `desktop/test_features.py::test_running_copy_comes_forward_when_launched_again` |
| Floating command box when the menu-bar icon is hidden | `FreefallApp/main.swift:211` | none | macos-only: the notch and menu-bar overflow have no tray counterpart | none |
| Open at login | `FreefallApp/SettingsView.swift:446`, `FreefallClient/Companion.swift:80` | `desktop/startup.py:29`, `desktop/startup.py:40`, `desktop/settings/personalize.py:31`, `desktop/main.py:932` | windows-equivalent: a value under the user's Run key starts the installed or portable app in the tray; a development run cannot turn it on | `desktop/test_control.py::test_the_installed_app_opens_at_sign_in_in_the_tray`, `desktop/test_control.py::test_a_sign_in_launch_waits_in_the_tray`, `desktop/test_control.py::test_a_development_run_cannot_turn_sign_in_on` |
| About window with version and credits | `FreefallApp/SettingsView.swift:552` | `desktop/main.py:320` | ported | `desktop/test_features.py::test_product_name_and_attribution` |
| Stop and Clear annotations in the tray menu | none | `desktop/main.py:301` | windows-only | none |
| Tray notification when a task ends while the panel is hidden | none | `desktop/main.py:744` | windows-only | none |

## Onboarding

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| First-run wizard with Agent, What is sent, Permissions, Voice and Practice pages that resumes at the saved page | `FreefallCore/Onboarding.swift:18`, `FreefallApp/main.swift:429` | `desktop/onboarding.py:67`, `desktop/wizard.py:34`, `desktop/main.py:352`, `desktop/main.py:862` | ported | `desktop/test_onboarding_flow.py::test_nothing_can_be_sent_before_consent_from_any_path_or_step`, `desktop/test_onboarding_flow.py::test_a_relaunch_resumes_where_the_first_run_left_off`, `desktop/test_onboarding.py::test_walking_through_saves_the_planner_the_consent_and_finishes`, `desktop/test_onboarding.py::test_closing_midway_resumes_there_on_the_next_launch`, `desktop/test_onboarding.py::test_an_install_from_before_the_first_run_window_is_not_asked`, `desktop/test_layout.py::test_every_first_run_page_fits_at_every_scale` |
| Detect Codex, Claude and Antigravity accounts signed in on this computer | `FreefallCore/AgentAccounts.swift:14` | `desktop/accounts.py:50`, `desktop/wizard.py:143`, `desktop/choice.py:28` | windows-equivalent: the ChatGPT plan is found signed in through the Microsoft Store Codex; Claude Code and the Antigravity CLI are found where they install and never run, and their cards lead to an Anthropic or Gemini key as on the Mac | `desktop/test_accounts.py::test_each_install_place_is_found`, `desktop/test_accounts.py::test_a_folder_named_like_a_pattern_is_read_literally`, `desktop/test_accounts.py::test_this_pc_answers_without_running_anything`, `desktop/test_accounts.py::test_the_first_run_points_each_agent_to_its_key`, `desktop/test_first_model.py::test_the_demo_model_offers_the_chatgpt_plan` |
| Check a key before saving it, with "Save without checking" as a fallback | `FreefallApp/OnboardingAgentStep.swift:266`, `FreefallApp/OnboardingAgentStep.swift:279` | `desktop/keycheck.py:83`, `desktop/settings/models.py:13`, `desktop/settings/models.py:98` | ported | `desktop/test_first_model.py::test_a_pasted_key_is_checked_with_the_provider_before_it_is_saved`, `desktop/test_first_model.py::test_save_with_a_refused_key_keeps_settings_open`, `desktop/test_first_model.py::test_a_custom_base_url_gets_the_key_only_when_the_brain_would_use_it`, `desktop/test_first_model.py::test_a_provider_with_no_check_saves_its_key_as_not_verified` |
| Consent to what is sent, and to whom, before the first frame | `FreefallCore/Onboarding.swift:19`, `FreefallApp/ShareView.swift:56` | `desktop/onboarding.py:244`, `desktop/onboarding.py:287`, `desktop/wizard.py:154`, `desktop/engine.py:336`, `clients/windows/src/bin/freefall-worker.rs:78` | windows-equivalent: the first run's What is sent page keeps a consent per company and, during the first run, asks again when a later page adds one. It gates the first run's pages, not the panel: a native dialog before each real task names the mode, target and recipients | `desktop/test_onboarding_flow.py::test_consent_covers_only_the_companies_accepted`, `desktop/test_onboarding_flow.py::test_who_a_spec_sends_to`, `desktop/test_onboarding.py::test_cloud_dictation_picked_on_voice_asks_again_before_practice`, `desktop/test_fixture.py::test_native_private_task` (opt-in) |
| Permissions page with System Settings links | `FreefallCore/Onboarding.swift:19`, `FreefallApp/SettingsView.swift:276` | `desktop/onboarding.py:345`, `desktop/wizard.py:162` | windows-equivalent: Windows asks no grant for capture or input, so the page reads the three microphone switches, links to them, and is passed over when they are on | `desktop/test_onboarding.py::test_the_microphone_is_allowed_unless_a_switch_is_off`, `desktop/test_onboarding.py::test_the_permissions_page_shows_a_microphone_switch_that_is_off` |
| Demo model that needs no key | `FreefallApp/OnboardingAgentStep.swift:102` | `desktop/engine.py:18`, `desktop/main.py:387` | ported | `desktop/test_desktop.py::test_demo` (needs the worker build) |
| Practice run on a sample app before real tasks | `FreefallApp/OnboardingView.swift:481` | `desktop/wizard.py:277`, `desktop/wizard.py:187`, `desktop/main.py:383` | windows-equivalent: the Agent page's first look plans "scroll down" on the Demo's sample screen, and the practice page ends with a dry run of it on your screen | `desktop/test_onboarding.py::test_the_first_look_plans_a_scroll_on_the_sample_screen` (needs the worker build), `desktop/test_onboarding.py::test_practice_finishes_and_runs_a_dry_run_on_this_screen` |
| Run onboarding again from Settings | `FreefallApp/SettingsView.swift:117` | `desktop/settings/setup.py:43`, `desktop/main.py:367` | ported | `desktop/test_onboarding.py::test_run_onboarding_again_from_setup_starts_over` |

## Command box and task lifecycle

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Type a request and press Enter or Run | `FreefallApp/PopoverView.swift:177` | `desktop/main.py:237` | ported | `desktop/test_windows_services.py::test_panel_completes_demo_and_recovers` (needs the worker build) |
| Status pill in the header | `FreefallApp/PopoverView.swift:83` | `desktop/main.py:212`, `desktop/main.py:582` | ported | none |
| Stop button and elapsed time for the running task | `FreefallApp/PopoverView.swift:292` | `desktop/main.py:284`, `desktop/main.py:442` | ported | none |
| Step timeline with per-step durations and the confirmation countdown | `FreefallApp/PopoverView.swift:284`, `FreefallApp/PopoverView.swift:323` | none, the activity log at `desktop/main.py:657` lists command lines only | planned | none |
| Recent tasks with result, duration and age, and See all | `FreefallApp/PopoverView.swift:340` | none, the "Recent" heading at `desktop/main.py:266` labels the activity log | planned | none |
| Copy the latest answer | `FreefallApp/PopoverView.swift:268`, `FreefallApp/AppState.swift:1439` | `desktop/main.py:455` | ported | none |
| Insert the answer into the field you were in, through the safety checks | `FreefallApp/PopoverView.swift:270`, `FreefallApp/AppState.swift:1448` | `desktop/main.py:505`, `desktop/engine.py:282`, `desktop/engine.py:371`, `src/freefall/server/session.py:1596` | ported | `desktop/test_insert.py::test_insert_reply_types_the_last_reply_and_keeps_it`, `desktop/test_insert.py::test_an_insert_is_done_only_when_the_line_ran`, `desktop/test_insert.py::test_an_insert_asks_no_planner_and_needs_no_planner_key`, `desktop/test_insert.py::test_insert_needs_a_real_model_and_a_mode_that_types`, `desktop/test_insert.py::test_a_finished_insert_says_what_happened_and_keeps_the_reply` |
| Follow-up requests in the same session | `FreefallClient/ClientSession.swift:511` | none, see `README.md:55` | divergent: `README.md:55` says each request starts a new session | none |
| Instant commands such as "scroll down" that skip the model | `FreefallCore/Protocol.swift:714` | `desktop/engine.py:252` reaches the same brain path | ported | none |
| Instant commands work before a key is saved, and the command box names them | `FreefallApp/PopoverView.swift:199`, `FreefallApp/OnboardingAgentStep.swift:76` | `desktop/engine.py:162`, `desktop/engine.py:346`, `desktop/main.py:173`, `desktop/main.py:270` | ported | `desktop/test_first_model.py::test_an_instant_command_needs_no_planner_key`, `desktop/test_first_model.py::test_kitewake_skips_the_planner_only_where_the_brain_does_in_any_app`, `desktop/test_first_model.py::test_the_command_box_names_instant_commands_that_need_no_model`, `desktop/test_first_model.py::test_the_demo_runs_an_instant_command_in_dry_run` (needs the worker build), `tests/test_instant.py::test_instant_runs_through_gate_and_mode` |

## Modes and capture

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Dry-run, Guide, Background and Drive modes | `FreefallApp/PopoverView.swift:252` | `desktop/main.py:154`, `desktop/main.py:246` | ported | `desktop/test_fixture.py::test_native_private_task` (opt-in) |
| Default mode | `FreefallApp/AppState.swift:465` starts in Background | `desktop/main.py:254` starts in Dry-run | divergent: `CONTRIBUTING.md:47` says "Default to Dry-run" | none |
| Drive needs an opt-in setting | `FreefallApp/SettingsView.swift:138` | `desktop/widgets.py:371`, `desktop/main.py:482` | ported | `desktop/test_features.py::test_setup_scope_and_theme` |
| Private mode shares one app | `FreefallApp/SettingsView.swift:246` | `desktop/main.py:257`, `desktop/widgets.py:207` | ported | `desktop/test_features.py::test_scope_boundaries`, `desktop/test_fixture.py::test_native_private_task` (opt-in) |
| Share a whole display | `FreefallApp/SettingsView.swift:247` | `desktop/widgets.py:183`, `desktop/main.py:259` | ported | `desktop/test_features.py::test_setup_scope_and_theme` |
| The Demo model only plans and never acts | `FreefallApp/PopoverView.swift:253` | `desktop/engine.py:125` | ported | `desktop/test_desktop.py::test_refuse_bad_scope` |
| Live voice and screen session | `FreefallApp/PopoverView.swift:234` | `desktop/main.py:282`, `desktop/engine.py:255` | ported | `desktop/test_features.py::test_live_audio_round_trip` |
| Line that names what is sent and to whom | `FreefallApp/PopoverView.swift:136` | `desktop/main.py:391` | windows-equivalent: the panel names the planner and decision model | none |
| Open an app, folder or link by name | `FreefallClient/Executor.swift:755`, `FreefallCore/OpenTarget.swift:11` | `clients/windows/src/open.rs`, `clients/windows/src/win/open.rs` | ported: any Start menu app, known folders with OneDrive redirection, http, https and mailto links, in full-screen Drive | `clients/windows/src/open.rs::links_open_exactly_as_written`, `tests/test_windows_open.py::test_the_planner_learns_open_only_where_the_windows_client_opens`, `clients/windows/tests/e2e_windows.rs::drive_opens_a_folder_and_notepad_from_the_start_menu` (CI) |
| Your mouse or keyboard takes over while the model is still planning | `FreefallClient/ClientSession.swift:136` | `clients/core/src/session.rs` (Turn) | ported | `clients/core/tests/session_fake.rs::takeover_while_the_model_plans_stops_the_task_before_any_command` |
| Drag moves in steps with pauses | `FreefallCore/EventPlan.swift:106` | `clients/core/src/plan.rs` | ported | `clients/core/src/plan.rs::a_drag_presses_steps_along_the_line_and_releases_on_the_end`, `clients/windows/tests/e2e_windows.rs::drive_drags_in_steps_over_the_target` (CI) |
| A click aimed at a part of the screen that changed since the model looked is refused | `FreefallCore/Safety.swift:231` | `clients/core/src/session.rs`, `clients/windows/src/win/capture.rs` | ported | `clients/core/tests/session_fake.rs::a_pixel_command_on_an_old_frame_is_dropped_when_its_point_changed` |
| An element with no accessibility action is clicked at its centre, and a moved element is found again | `FreefallClient/Executor.swift:864` | `clients/core/src/session.rs` | ported: re-find also requires the same dialog text, stricter than the Mac | `clients/core/tests/session_fake.rs::an_element_with_nothing_to_press_is_clicked_at_its_centre`, `clients/core/tests/session_fake.rs::a_moved_element_is_found_again_only_when_nothing_else_could_be_it` |
| A typed line stops mid-way on any user input, held modifier, lost hook or window change | none, the Mac checks between chunks | `clients/windows/src/keys.rs` (TypingWatch) | windows-only | `clients/windows/src/keys.rs::typing_watch_stops_on_input_modifiers_hooks_lost_and_window_changes` |
| Input is refused while you hold Shift, Ctrl, Alt or Win | none | `clients/windows/src/keys.rs` | windows-only | `clients/windows/src/keys.rs::modifier_guard_refuses_while_the_user_holds_one` |

## Models and keys

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Choose a provider and model | `FreefallApp/SettingsView.swift:174` | `desktop/widgets.py:315` | ported | `desktop/test_features.py::test_setup_scope_and_theme` |
| Save and remove API keys | `FreefallApp/SettingsView.swift:213` | `desktop/widgets.py:322`, `desktop/widgets.py:465` | windows-equivalent: Windows Credential Manager instead of the login Keychain | `desktop/test_windows_services.py::test_credential_round_trip` (opt-in) |
| Keys reach the brain only while it runs | `FreefallApp/SettingsView.swift:235` | `desktop/engine.py:77`, `desktop/engine.py:307` | ported | `desktop/test_desktop.py::test_keys_only_during_run` |
| ChatGPT plan without an API key | `FreefallApp/ChatGPTPlanOption.swift:285` | `desktop/engine.py:327`, `desktop/widgets.py:319` | windows-equivalent: uses the Microsoft Store Codex package, never a CLI path | `desktop/test_features.py::test_store_discovery_ignores_path` |
| Pick a working first model at launch | `FreefallApp/AppState+FirstModel.swift:21` | `desktop/main.py:481`, `desktop/choice.py:55` | ported | `desktop/test_first_model.py::test_a_fresh_install_starts_on_the_first_planner_that_works`, `desktop/test_first_model.py::test_a_planner_picked_at_an_earlier_launch_stays_until_the_checks_answer`, `desktop/test_first_model.py::test_a_planner_the_user_chose_is_never_replaced` |
| Offer one click to a working model when the Demo model or a missing key is selected | `FreefallApp/PopoverView.swift:113`, `FreefallApp/ChatGPTPlanOption.swift:38` | `desktop/choice.py:75`, `desktop/main.py:460` | ported | `desktop/test_first_model.py::test_the_demo_model_offers_the_chatgpt_plan`, `desktop/test_first_model.py::test_a_missing_key_offers_a_provider_whose_key_is_saved`, `desktop/test_first_model.py::test_with_nothing_ready_the_offer_opens_settings_on_models` |
| Brain URL, auto-start and remote brains | `FreefallApp/SettingsView.swift:156` | none | divergent: `README.md:56` says the build embeds the brain and does not connect to remote brains | none |
| Choose the safety decision model | none | `desktop/widgets.py:316` | windows-only | none |

## Voice

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Hold a global shortcut to talk | `FreefallApp/main.swift:291`, `FreefallApp/PopoverView.swift:193` | `desktop/main.py:376`, `desktop/main.py:406`, off by default at `desktop/widgets.py:367` | ported | none |
| Microphone button in the command box | `FreefallApp/PopoverView.swift:165` | `desktop/main.py:231` | ported | `desktop/test_windows_services.py::test_dictation_uses_default_device_rate` |
| A spoken request runs when you release the talk keys | `FreefallApp/AppState.swift:1369` | `desktop/main.py:584`, `desktop/widgets.py:355` | windows-equivalent: the transcript waits for Enter unless you turn on automatic submit | none |
| Choose a microphone | `FreefallApp/SettingsView.swift:358` | `desktop/widgets.py:341` | ported | none |
| An unplugged microphone falls back to the system default | `FreefallApp/SettingsView.swift:367` | `desktop/job.py:63`, `desktop/engine.py:42`, `desktop/engine.py:299`, `desktop/settings/voice.py:27` | ported: hold to talk and Live both record on the system default and say so in the activity log, and Settings keeps the saved choice listed | `desktop/test_voice.py::test_an_unplugged_microphone_records_on_the_system_default`, `desktop/test_voice.py::test_the_microphone_note_outlives_the_transcript`, `desktop/test_voice.py::test_a_connected_microphone_is_the_one_opened` |
| Choose the spoken language | `FreefallApp/SettingsView.swift:383` | `desktop/widgets.py:351` | ported | none |
| Cloud speech to text | `FreefallApp/SpeechModel.swift:123` | `desktop/engine.py:30` | ported | `desktop/test_windows_services.py::test_dictation_uses_default_device_rate` |
| Speech to text on a local Whisper server | `FreefallApp/SettingsView.swift:371` | `desktop/engine.py:33` | ported | none |
| On-device speech models downloaded in the app | `FreefallCore/Protocol.swift:161`, `FreefallApp/OnboardingVoiceStep.swift:128` | `desktop/main.py:104` | windows-equivalent: Windows offline dictation uses an installed Windows speech recognizer | `desktop/test_windows_services.py::test_windows_dictation_from_memory` (opt-in) |
| Fall back to the system recognizer when speech to text fails | `FreefallClient/OnDeviceSpeech.swift:5` | `desktop/job.py:109`, `desktop/job.py:124`, `desktop/engine.py:110` | windows-equivalent: a speech service that fails is retried once with Windows' own recognizer when its helper is installed, the activity log names which produced the text, and the chosen service's error stands when the retry fails too | `desktop/test_voice.py::test_a_speech_service_that_fails_falls_back_to_windows_offline`, `desktop/test_voice.py::test_the_chosen_services_problem_stands_when_windows_offline_cannot_help`, `desktop/test_voice.py::test_nothing_falls_back_when_windows_offline_is_not_installed` |
| Warn when no microphone audio arrives, then stop | `FreefallApp/AppState.swift:438`, `FreefallApp/AppState.swift:1262` | `desktop/job.py:18`, `desktop/job.py:87` | windows-equivalent: hold to talk warns in the activity log after `SILENT_WARNING` seconds of zero frames and stops after `SILENT_STOP` instead of waiting for the release, keeping what it heard before the silence. Live is not watched | `desktop/test_voice.py::test_no_audio_warns_and_then_stops_the_recording`, `desktop/test_voice.py::test_a_microphone_that_goes_quiet_keeps_what_it_heard` |
| Speak replies with an on-device voice | `FreefallApp/SettingsView.swift:394` | `desktop/main.py:460`, `desktop/widgets.py:354` | windows-equivalent: Windows SAPI reads replies aloud | none |
| Choose the reply voice engine, voice and rate, and play a test reply | `FreefallApp/SettingsView.swift:401`, `FreefallApp/SettingsView.swift:426` | `desktop/voices.py:19`, `desktop/settings/voice.py:44`, `desktop/settings/voice.py:60`, `desktop/main.py:487` | windows-equivalent: Settings > Voice picks any installed Windows voice and one of three reading speeds, and plays a test reply in the pick before it is saved. Windows reads replies on this PC, so there is no cloud engine to choose | `desktop/test_voice.py::test_settings_lists_the_installed_voices_and_plays_a_test_reply`, `desktop/test_voice.py::test_a_voice_windows_no_longer_has_stays_selected`, `desktop/test_voice.py::test_replies_are_read_in_the_chosen_voice_and_speed`, `desktop/test_prefs.py::test_every_pref_survives_settings_and_load` |

## Overlay, ink and companion

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Companion flies to each action target, with a show toggle | `FreefallApp/SettingsView.swift:87` | `desktop/widgets.py:229`, `desktop/widgets.py:370` | ported | none |
| Companion states (listening, thinking, working, waiting, paused, error, done) and its label pill | `FreefallClient/UI/Theme.swift:120` | `desktop/companion.py:21`, `desktop/companion.py:124`, `desktop/companion.py:114`, `desktop/main.py:573`, `desktop/main.py:770` | ported | `desktop/test_companion.py::test_the_pill_names_what_the_brain_says`, `desktop/test_companion.py::test_the_pill_offers_stop_except_in_drive_and_holds_the_result`, `desktop/test_companion.py::test_stop_ignores_a_press_the_worker_posted`, `desktop/test_companion.py::test_a_task_drives_the_pill_from_start_to_done` |
| Companion follows the cursor when idle, leaves a trail, and has a pointer speed setting | `FreefallApp/SettingsView.swift:88`, `FreefallApp/SettingsView.swift:105`, `FreefallClient/UI/BuddyModel.swift:106` | `desktop/companion.py:52`, `desktop/companion.py:219`, `desktop/companion.py:245`, `desktop/settings/companion.py:14` | ported | `desktop/test_companion.py::test_the_kite_follows_the_pointer_when_idle_and_hides_when_told_not_to`, `desktop/test_companion.py::test_the_kite_flies_to_a_target_leaves_a_trail_then_returns`, `desktop/test_companion.py::test_a_flight_arcs_from_start_to_end_and_takes_longer_when_further`, `desktop/test_companion.py::test_the_companion_flies_to_the_planners_target` |
| Draw boxes, arrows, steps, notes and answers on screen, with an on and off setting | `FreefallApp/SettingsView.swift:91`, `FreefallCore/Draw.swift:17` | `desktop/ink.py:66`, `desktop/widgets.py:369` | ported | `desktop/test_features.py::test_ink_painting_and_erase` |
| Clear all drawings | `FreefallClient/UI/DrawOverlay.swift:56` | `desktop/main.py:276`, `desktop/main.py:301` | ported | none |
| Clear drawings with one Esc, or dismiss one drawing by clicking it | `FreefallClient/ClientSession.swift:254`, `FreefallClient/UI/DrawOverlay.swift:68` | `desktop/ink.py:30`, `desktop/ink.py:35`, `desktop/ink.py:133`, `desktop/ink.py:114` | ported | `desktop/test_companion.py::test_a_click_dismisses_one_drawing_and_the_last_clears_them`, `desktop/test_companion.py::test_the_workers_own_click_dismisses_nothing`, `desktop/test_companion.py::test_one_user_esc_clears_and_the_workers_esc_does_not`, `desktop/test_companion.py::test_an_esc_clears_the_drawings_and_tells_the_brain`, `desktop/test_companion.py::test_drawings_let_clicks_through_while_drive_runs` |
| Let the model see its drawings | `FreefallApp/SettingsView.swift:98` | `desktop/main.py:231`, `desktop/settings/companion.py:21` | ported | `desktop/test_companion.py::test_the_model_sees_drawings_or_kitewake_only_when_allowed` |
| Let the model see the app's own windows | `FreefallApp/SettingsView.swift:271` | `desktop/main.py:231`, `desktop/settings/companion.py:27` | ported | `desktop/test_companion.py::test_the_model_sees_drawings_or_kitewake_only_when_allowed` |

## Memory, routines, history

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Remember recent tasks and stated preferences, send a summary with each request, and clear it | `FreefallApp/SettingsView.swift:469` | `desktop/recall.py:59`, `desktop/library.py:60`, `desktop/main.py:602`, `desktop/settings/memory.py:54` | ported | `desktop/test_recall.py::test_each_request_carries_the_earlier_tasks_and_is_remembered_after`, `desktop/test_recall.py::test_secrets_are_never_remembered`, `desktop/test_recall.py::test_memory_survives_a_relaunch_encrypted`, `desktop/test_recall.py::test_notes_come_first_and_memory_fills_what_is_left_of_2000`, `desktop/test_recall.py::test_settings_shows_what_is_remembered_and_forgets_it`, `desktop/test_recall.py::test_memory_off_neither_keeps_nor_sends` |
| Notes for one app | `FreefallApp/SettingsView.swift:499` | `desktop/widgets.py:380`, `desktop/library.py:56` | windows-equivalent: notes reach the planner only on private tasks, up to 990 characters | `desktop/test_features.py::test_protected_data_and_history_consent` |
| Notes sent with every real task | none | `desktop/widgets.py:384` | windows-only | `desktop/test_features.py::test_setup_scope_and_theme` |
| Save, preview and run routines | none | `desktop/main.py:765`, `desktop/main.py:844` | windows-only | `desktop/test_features.py::test_routine_rejects_wrong_scope_before_launch`, `desktop/test_fixture.py::test_native_private_task` (opt-in) |
| History window with search | `FreefallApp/HistoryView.swift:47` | `desktop/main.py:777` | ported | none |
| History grouped by day, with six clocks and waited time per action | `FreefallApp/HistoryView.swift:24`, `FreefallApp/HistoryView.swift:125` | none | planned | none |
| Run a past task again | `FreefallApp/HistoryView.swift:99` | `desktop/main.py:844` | windows-equivalent: Reuse prompt puts the text back in the input for review | none |
| Copy a task's log | `FreefallApp/HistoryView.swift:103` | none | planned | none |
| History kept across launches | `FreefallApp/AppState.swift:521` | `desktop/widgets.py:372`, `desktop/library.py:36` | windows-equivalent: opt-in, DPAPI-encrypted, up to 50 tasks | `desktop/test_features.py::test_protected_data_and_history_consent` |
| Delete one entry or clear all history | none | `desktop/main.py:859` | windows-only | none |

## Settings and shortcuts

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Settings window with panes | `FreefallApp/SettingsView.swift:7` | `desktop/widgets.py:271` | ported | `desktop/test_features.py::test_setup_scope_and_theme` |
| Keyboard shortcut for Settings | `FreefallApp/main.swift:385` | `desktop/main.py:314` | ported | none |
| Record any talk shortcut, with clash checks and refusal of system shortcuts | `FreefallApp/SettingsView.swift:322`, `FreefallApp/ShortcutRecorder.swift:6` | `desktop/shortcuts.py:52`, `desktop/shortcuts.py:136`, `desktop/settings/form.py:58`, `desktop/main.py:382` | ported | `desktop/test_shortcuts.py::test_a_shortcut_reads_and_writes_the_saved_text`, `desktop/test_shortcuts.py::test_windows_shortcuts_are_refused_or_warned`, `desktop/test_shortcuts.py::test_recording_takes_the_keys_refuses_windows_ones_and_esc_cancels`, `desktop/test_shortcuts.py::test_a_soft_conflict_is_kept_with_a_warning`, `desktop/test_shortcuts.py::test_settings_lets_go_of_the_shortcuts_while_it_records` |
| Global shortcut that opens the command box | `FreefallApp/SettingsView.swift:328`, `FreefallApp/main.swift:305` | `desktop/main.py:330`, `desktop/main.py:351`, `desktop/settings/personalize.py:18` | ported | `desktop/test_shortcuts.py::test_the_panel_takes_each_saved_shortcut_from_windows`, `desktop/test_shortcuts.py::test_open_comes_forward_except_during_drive_and_stop_ends_a_task` |
| Extra global stop shortcut | `FreefallApp/SettingsView.swift:336` | `desktop/main.py:358`, `desktop/settings/personalize.py:19` | ported | `desktop/test_shortcuts.py::test_the_panel_takes_each_saved_shortcut_from_windows`, `desktop/test_shortcuts.py::test_open_comes_forward_except_during_drive_and_stop_ends_a_task` |
| Speed setting, Careful or Fast | `FreefallApp/SettingsView.swift:81` | `desktop/settings/safety.py:22`, `desktop/engine.py:382`, `clients/core/src/plan.rs:237` | windows-equivalent: Careful makes Drive glide the real pointer to each target; the client's Fast moves like Normal, so Settings offers Careful and Normal | `desktop/test_control.py::test_the_safety_tab_reaches_the_worker`, `desktop/test_prefs.py::test_every_pref_survives_settings_and_load` |
| Light, dark or system theme | none | `desktop/widgets.py:75`, `desktop/widgets.py:366` | windows-only | `desktop/test_features.py::test_setup_scope_and_theme` |
| Panel shortcuts Ctrl+L and Ctrl+H | none | `desktop/main.py:313`, `desktop/main.py:315` | windows-only | none |

## Updates and diagnostics

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Check for updates from the menu and once a day | `FreefallApp/main.swift:373`, `FreefallApp/SettingsView.swift:452`, `FreefallApp/UpdateController.swift:52` | `desktop/updates.py:75`, `desktop/updates.py:134`, `desktop/tray.py:34`, `desktop/main.py:388`, `desktop/main.py:373`, `desktop/settings/personalize.py:22` | ported: GitHub releases tagged `desktop-vX.Y.Z`, drafts and prereleases skipped, a GitHub error refused rather than read as no releases | `desktop/test_updates.py::test_a_version_is_compared_as_numbers_and_never_as_text`, `desktop/test_updates.py::test_only_a_published_desktop_release_newer_than_this_one_is_offered`, `desktop/test_updates.py::test_a_github_error_is_refused_instead_of_read_as_no_releases`, `desktop/test_updates.py::test_the_daily_check_waits_a_day_and_a_click_never_waits`, `desktop/test_updates.py::test_nothing_is_asked_of_github_until_the_check_is_turned_on`, `desktop/test_updates.py::test_check_for_updates_in_the_tray_names_the_newer_version_and_opens_its_page`, `desktop/test_updates.py::test_the_daily_check_asks_github_once_a_day` |
| Download, install and roll back an update | `FreefallCore/UpdateInstall.swift:312`, `FreefallCore/UpdateInstall.swift:381`, `FreefallApp/main.swift:378` | `desktop/main.py:401` opens the release page instead | divergent: the preview MSI is unsigned, so Kitewake never installs one for you. It names the newer version and opens its release page; you run the MSI, which upgrades in place and keeps your settings | `desktop/test_updates.py::test_check_for_updates_in_the_tray_names_the_newer_version_and_opens_its_page`, `desktop/test_updates.py::test_a_release_page_is_built_from_the_tag_kitewake_matched` |
| Copy a diagnostic report that leaves out keys and request text | `FreefallApp/SettingsView.swift:565`, `FreefallApp/PopoverView.swift:273`, `FreefallCore/DiagnosticReport.swift:66` | `desktop/report.py:37`, `desktop/report.py:68`, `desktop/settings/setup.py:40` | windows-equivalent: Setup copies the versions, displays and scale, worker and speech helper, planner, mode preferences and the last log lines; Windows grants no capture or input permission to report | `desktop/test_updates.py::test_the_diagnostic_report_leaves_out_the_saved_key_and_the_request` |
| Rotating brain logs | `FreefallCore/BrainLogs.swift:3` | `desktop/logs.py:39`, `desktop/main.py:929`, `desktop/job.py:38` | windows-equivalent: a RotatingFileHandler under `%LOCALAPPDATA%\Kitewake\logs` rotates by size rather than per launch, and every line passes through `freefall.redact` | `desktop/test_updates.py::test_a_task_result_reaches_the_log_without_what_was_asked`, `desktop/test_updates.py::test_a_failure_reaches_the_log_and_the_log_rotates_with_the_key_scrubbed` |
| Check this PC | none | `desktop/widgets.py:421`, `desktop/widgets.py:428` | windows-only | none |

## Safety

| Feature | Mac (file:line) | Windows today (file:line or "none") | Verdict | Proof |
| --- | --- | --- | --- | --- |
| Esc twice stops everything | `FreefallCore/Safety.swift:24` | `clients/windows/src/hooks.rs:4` | ported | none |
| Your own mouse or keyboard input takes over from Drive | `FreefallClient/InputTap.swift:6` | `clients/windows/src/hooks.rs:5` | ported | none |
| Ask before sending, deleting, paying or entering a password | `FreefallClient/UI/BuddyViews.swift:197` | `desktop/main.py:726` | windows-equivalent: a modal Yes or No dialog that defaults to No and refuses after 59 s | `desktop/test_desktop.py::test_no_silent_approval` |
| Turn those confirmations off | `FreefallApp/SettingsView.swift:126` | none | divergent: `CONTRIBUTING.md:47` rules out bypassing the safety gate | none |
| Confirmation countdown length and pointer tolerance | `FreefallApp/SettingsView.swift:132`, `FreefallApp/SettingsView.swift:146` | `desktop/settings/safety.py:19`, `desktop/main.py:723`, `clients/windows/src/bin/freefall-worker.rs:153` | ported | `desktop/test_control.py::test_a_confirmation_counts_down_and_refuses_when_time_runs_out`, `desktop/test_control.py::test_the_safety_tab_reaches_the_worker`, `desktop/test_control.py::test_a_target_named_like_a_flag_stays_a_target` |
| Keep password fields out of frames | `FreefallClient/SecureFieldMask.swift:7` | `clients/windows/src/win/capture.rs:344`, `clients/windows/src/uia.rs:106` | ported | `desktop/test_fixture.py::test_native_private_task` (opt-in) |

## Status

The tables hold 101 rows. Run this from the repository root to recount them.

```powershell
python -c "import collections as c;t=open('desktop/PARITY.md',encoding='utf8').read().split('## Status')[0];print(c.Counter(r.split(' | ')[3].split(':')[0] for r in t.splitlines() if r.startswith('| ') and not r.startswith(('| Feature','| ---'))))"
```

| Verdict | Rows |
| --- | --- |
| ported | 59 |
| windows-equivalent | 21 |
| planned | 4 |
| macos-only | 1 |
| divergent | 5 |
| windows-only | 11 |

The planned rows ship in three pull requests, in this order.

3. History, answer actions, report and logs
The planned rows ship in five pull requests, in this order.
3. History and answer actions
   - Step timeline with per-step durations and the confirmation countdown
   - Recent tasks with result, duration and age, and See all
   - History grouped by day, with six clocks and waited time per action
   - Copy a task's log
