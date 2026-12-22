# ChatGPT commands streamed line by line

With the ChatGPT planner, the first command of a reply is ready a median of **471 ms** sooner: about 2.9 s after the step starts instead of 3.3 s. It was sooner in 10 of 12 pairs of real model turns. Every line parsed in both versions, and each pair planned the same steps, apart from optional `box` labels.

The laptop is the one from [the 0.8.0 page](0.8.0.md): Windows 11, Microsoft Store Codex 0.179.0, model `gpt-6.3-astra` at low effort. It was busy with other work, so the two versions alternated.

## What Codex sends

Kitewake used to ask for the commands in a tool call. Codex 0.179 reports a tool call only when all of it is written: its protocol has no event for part of a tool call's arguments. Text that the model writes as its message arrives in pieces of a few characters.

A reply of six commands, in milliseconds after `turn/start`:

| Commands in a tool call | Commands as the message |
| --- | --- |
| 20 `thread/settings/updated` | 12 `thread/settings/updated` |
| 23 `thread/status/changed`, `turn/started` | 12 `thread/status/changed`, `turn/started` |
| 54 `item/started`, `item/completed` (user message) | 21 `item/started`, `item/completed` (user message) |
| 3786 `turn/moderationMetadata` | 2685 `item/started` (agent message) |
| 3943 `item/started` (tool call), `item/tool/call` | 2685–3233 `item/agentMessage/delta`, 41 times; the first line is complete at 2686 |
| 3945 `item/completed` (tool call) | 3265 `turn/moderationMetadata`, `item/completed` (agent message) |
| 3949 `thread/tokenUsage/updated` | 3265 `thread/tokenUsage/updated` |
| | 3269 `thread/status/changed`, `turn/completed` |

## Time to the first command and to the end of the reply

Twelve pairs of turns with replies of four to six commands, on synthetic app screens. Each conversation was prepared ahead, as the app does.

| | First command, median (range) | End of the reply, median (range) | Output tokens, median |
| --- | --- | --- | --- |
| Tool call | 3279 (2921–3955) | 3288 (2950–3962) | 48 |
| Message | about 2900 | 2996 (2462–3918) | 30 |

The turns ran before mouse positions waited for the whole reply (see below) and the first command was then ready at 2767 (2300–3822) ms. The figure in the table applies that rule to the same recorded turns.

The model call still sets the pace. Part of the gain comes from shorter replies, and from the prompt cache: 11 of 12 message turns reused 3,200 cached tokens, and 1 of 12 tool call turns did.

## Mouse positions wait for the whole reply

Sending every line at once when it was complete made some tasks slower. After the first click the screen changed before the second click was written, and the stale-target check refused the second one. In three real runs of a task that clicks a seat and then a button, every run needed three steps instead of two.

So from the first line that aims at a position in the screenshot, the lines wait for the end of the reply. Lines that use elements, keys and text go out one by one.

Whole tasks in a simulated app, with a scripted planner that replays the reply times above, median seconds:

| Task | Tool call | Message, every line at once | Message, positions wait |
| --- | --- | --- | --- |
| Fill in a form | 3.99 | 3.94 | 3.70 |
| Menus | 14.98 | 12.47 | 12.93 |
| Add and tick tasks | 4.20 | 3.44 | 3.36 |
| Scroll, then click | 3.71 | 7.13 | 3.30 |
| Two clicks | 3.73 | 3.43 | 3.57 |

There were six runs of each, and all of them reached the right result. In 24 more pairs the planner ended the task one step later, as the real model does. There the last column's version had a lower median by 0.7 s (form), 1.0 s (tasks) and 1.6 s (a dialog), with the same number of steps.

## Limits

- One laptop, one session, one model. No real app was driven.
- The rule for mouse positions was tried in one real run of each of two tasks. Both took the usual two steps. The rest of its evidence is simulated.
- When the last command makes only a small change, the wait for the screen can run to its limit of 1.5 s. That happened in 2 of 3 real runs of the task list that streamed every line, in none of 3 with the tool call, and in 1 of 8 simulated runs of the final version, all while the laptop was overloaded. It did not happen in 55 simulated runs on a quieter machine. The cause is not known.
