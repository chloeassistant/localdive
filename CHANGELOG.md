# Changelog

All notable changes to localdive are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `LOCALDIVE_ASSISTANT_SOCKET` sends requests that call Chloe or Assistente to a remote text assistant, which can only show and speak replies.

## [0.2.5] - 2026-12-19

### Added

- Set `language` in `config.toml`, for example `language = "de"`, and localdive uses matching local speech models: Parakeet TDT 0.6B v3, SenseVoice or Whisper to listen, and Supertonic 3 to reply in 31 languages. Run `localdive models pull voice` to download them. Empty or `en` keeps the English models, and `language = "auto"` keeps the English reply voice unless `reply.model = "multilingual"` (#128, thanks @Tretboot).
- An OpenAI-compatible model can read its key from an environment variable with `api_key_env`. `localdive config show`, error messages and `localdive logs` mask the key (#133, thanks @Tretboot).
- Grounding adapters for Qwen2.5-VL and OS-Atlas-Base. A grounding model whose name contains `qwen2.5-vl` or `os-atlas-base` uses the matching adapter, and `docs/models.md` lists both (#157, thanks @zt90nqm).

### Changed

- The LM Studio model probe now runs only for servers on the local machine (#133, thanks @Tretboot).
- `docs/safety.md` explains the human takeover pause (#171, thanks @Tretboot).
- The decision agent can use `open` or `switch` when the goal belongs to an app other than the one in front (#194, thanks @Tretboot).
- The German README matches the English one again (#172, thanks @Tretboot).
- The configuration guide shows the editor each platform falls back to and the real partial transcript default, and documents the top-level `instructions` setting (#186, thanks @rajvveer).

### Fixed

- On Windows, an App Paths entry that points to a folder is skipped when opening an app, and new tests cover uninstaller shortcuts and App Paths lookups (#170, thanks @Tretboot).
- `run_task` over MCP uses `max_steps` from the configuration when the client leaves it out. A value sent by the client still wins (#187, thanks @yyh9527J).
- A click or typing step with an empty target fails at once instead of sending an empty target to the vision model, and the decision agent no longer offers to type the whole task into the window in front (#194, thanks @Tretboot).
- When `config.toml` is invalid or names an unknown profile, `config show`, `up`, `do`, `run`, `point`, `models pull voice` and `benchmark duplex --real` print the file path, the error and the fix, and exit with status 1 (#183, thanks @loaff123).
- The `screenshot` MCP tool rejects a monitor number below 1, and its schema says which monitor it uses when none is given (#191, thanks @A3GlS).
- The Hermes Agent command in the MCP client guide installs localdive from GitHub with `--from` (#227, thanks @Song-d-s).

## [0.2.4] - 2026-12-19

### Changed

- On a Wayland session, `localdive doctor` names the compositor and shows which capture and input paths a task uses. `scripts/wayland_probe.py` is an opt-in check of native portal input and capture on one monitor (#167, thanks @suirindo).
- The Hindi README reads naturally and matches the English one (#166, thanks @RishiGoswami-code).

### Fixed

- Saying `stop` or pressing the cancel shortcut now discards the rest of that utterance, so a late final transcript cannot start a new task, and cancellation still finishes when the speaker fails to stop (#168, thanks @suirindo).
- After a click through the vision model, the step summary says `Clicked where the vision model pointed for the goal.` Before, it named the whole request as the clicked control (#145, thanks @zt90nqm).
- A click on a window's close button, such as a target named `close button` or `Close window` in any supported language, now asks first, the same way the close shortcut does (#148, thanks @zt90nqm).
- A plain `Close` click asks first when the accessibility tree shows it is the window's own title-bar button, on Windows, Linux and macOS. A `Close` button inside a dialog still clicks without asking (#149, thanks @webinstudio-plugins).

## [0.2.3] - 2026-12-17

### Added

- `localdive benchmark duplex` times a duplex session with in-memory components, so CI can check its timing. Add `--real` for a guided run with your own models and microphone (#77, thanks @bferanmi806-sketch).
- `monitor = N` pins screen capture and grounding to display N on a setup with several monitors. The default `0` follows the display under the cursor as before (#124, thanks @Tretboot).
- localdive pauses a task when you move the mouse and resumes once the mouse rests. Set `takeover = false` to turn this off (#130, thanks @Tretboot).
- An optional second grounding model in `[eyes.advisor]` retries a target the first model missed (`mode = "fallback"`), or checks every target in parallel and, when the two disagree, shows both points to a model that picks one (`mode = "parallel"`) (#134, thanks @Tretboot).
- `prefer_ipv4 = true` on an OpenAI-compatible model connects over IPv4, which avoids slow first connections when a server's IPv6 route drops packets (#135, thanks @Tretboot).

### Changed

- The MCP server uses the MCP Python SDK 2.x (`mcp>=2.3,<3`) (#57, thanks @kanalia7355).
- The overlay follows the `language` setting. Unset or `auto` keeps the system locale (#129, thanks @Tretboot).

### Fixed

- The decision planner works with windows whose controls are not accessible. It offers the vision model when no accessible control is named in the goal, clicks for the goal when the language model repeats the vision choice, and an unsure decider passes its ranking to the language model. Before, such a task could end without a click, or with a click on the window's own close button (#81).
- Ghost cursor glides requested from a worker thread now run on the overlay's Qt timer, which fixes `Signal source has been deleted` errors when a session closes during a glide (#131, thanks @Tretboot).
- On Windows, opening an app by name also finds it through its Start Menu shortcut, the App Paths registry or a built-in alias, and skips uninstaller shortcuts (#132, thanks @Tretboot).

## [0.2.2] - 2026-12-17

### Added

- On X11, `localdive doctor` reports whether a compositor is running and suggests picom or xcompmgr when none is (#63, thanks @kanalia7355).
- Ollama roles accept an optional `num_gpu` setting, which splits a model between CPU and GPU when graphics memory is short. Without it, Ollama keeps its default (#123, thanks @Tretboot).

### Changed

- The ghost cursor glides to the target before localdive clicks, types or points, and the action starts when it arrives. With reduced motion the cursor jumps as before.
- On Windows, the accessibility tree of a window is read with one cached call. If that call fails, localdive walks the tree as before (#123, thanks @Tretboot).
- Screenshots sent to the models use faster PNG compression and stay lossless (#123, thanks @Tretboot).
- After typing, the vision check looks only at the part of the window that changed when that part is small (#121, thanks @Tretboot).
- After an action opens a menu, a popover or a dialog, grounding looks in that region first. When the target is not there, it searches the window and then the whole screen (#121, thanks @Tretboot).

### Fixed

- The overlay no longer crashes when Python collects garbage while the ghost cursor paints. The ghost polygon is now built when the cursor moves.
- On X11 without a compositor, the pointer draws in a shaped window. Before, it painted the whole screen black (#63, thanks @kanalia7355).
- A calibration file with a zero, negative, `NaN` or infinite temperature is rejected with an error, and such a value is skipped when a temperature is looked up (#116, thanks @inanitynoupcase).
- On Windows, screen captures in `localdive up` no longer fail with a BitBlt error after the first turn. Each capture opens its own screen session (#125, thanks @Tretboot).
- On Windows, a microphone or speaker name that appears under several audio APIs resolves to one device and prefers WASAPI. Before, it failed with `Multiple input devices found` (#119, thanks @Tretboot).
- `localdive doctor --voice` measures the microphone set in `listen.input_device`. Before, it always measured the default microphone (#119, thanks @Tretboot).
- On Windows, `localdive config edit` opens Notepad when `EDITOR` is unset and keeps quoted paths with spaces intact. A missing editor ends with an error message and exit code `1` (#118, thanks @Tretboot).

### Tests

- New tests cover display scaling, rotated monitors and monitors to the left of the primary display (#117, thanks @Tretboot).

## [0.2.1] - 2026-12-17

### Added

- GigaAM v4 can recognize Russian and English speech. Set `listen.model` to `stt-gigaam-v4` to use it (#109, thanks @MikhailSagalaev).

### Fixed

- A server address without `http://` in front, such as `localhost:1234`, works for every runtime.
- A `NaN` or `Infinity` coordinate in a vision model's answer counts as no position instead of raising an error (#102, thanks @inanitynoupcase).
- Two rare crashes on macOS that our test runs hit: one when the overlay closed while global shortcuts were still starting, and one when the temporary pointer of `localdive do`, `run` or `point` closed.

### Tests

- The test suite works in temporary folders with a fake screen and window list, so a run no longer writes to your localdive folders or captures your screen.
- Overlay and pointer tests wait for the state they check or step the animation themselves, so they pass on slow macOS runners.

## [0.2.0] - 2026-12-17

### Added

- `localdive doctor` uses every part the way a task does and tells `OK`, `FIX`, `NOTE` and `NOT CHECKED` apart. It asks each model a real question, reads the front window, moves the mouse by a pixel, names the app that needs a macOS permission, and shows how long the models take to load and to answer. `--quick` leaves the models out.
- `localdive setup --yes` and `localdive models pull` download only what is missing, show the progress, and prove at the end that the models work.
- `localdive models pull voice` downloads the speech models.
- `--verbose` shows every decision, how a control was found and the seconds per model call. `localdive logs` prints the last run for a bug report.
- MCP tools describe every argument, report progress, can be cancelled, and answer errors with a reason and a fix.
- Plain desktop commands in seven languages can run without a language model and verify each action.
- Voice sessions listen, act and reply together, accept follow-ups, and support stop, clear, restart, yes and no in every overlay language.
- Global shortcuts register with Windows, macOS and X11 and move to a free default when another application has claimed one.
- Window discovery can list, choose and activate windows on Windows, macOS and X11.

### Changed

- Failed commands end with an exit code that tells the reason, from `3` for a target that was not found to `130` for a stop. See [the list](docs/cli.md#when-something-fails).
- `localdive doctor` ends with exit code `1` when something needs a fix.
- Changing the profile keeps your hotkeys and other settings. Before, the whole file was replaced.
- A computer with 16 GB of memory gets the `balanced` profile, and a graphics card with 24 GB gets `max`. Systems report slightly less than that, so both got a smaller one.
- The Hermes plugin starts the MCP server in place of native tools and needs Hermes Agent 1.0.0 or newer. Its tools are now called `mcp__localdive__click` and so on.
- `localdive mcp --http` accepts only `127.0.0.1`, `localhost` and `::1`.
- A risky action over MCP needs an explicit yes from the person. An accepted but empty answer counts as no.
- The voice extra needs sherpa-onnx 2.0.4 or newer.
- Decision models use the selected brain runtime and now work with Ollama, LM Studio, llama.cpp, mlx-vlm, vLLM and custom endpoints.
- Model discovery asks servers concurrently and distinguishes llama.cpp from mlx-vlm.
- Visual grounding starts with the active window and uses a larger image when the window is small.
- The overlay and tray show the global text shortcut that is actually active.

### Fixed

- Intel Macs install a ready-made cryptography package and need no Rust compiler.
- `localdive up --no-voice` starts without the speech models (#59).
- The npm launcher runs on systems with an older Python, names the command that installs uv on your system, and passes Ctrl+C on only once.
- The decision planner rechecks completion after a successful action before asking another question (#81).
- Both planners verify completed actions and preserve the reason when an action fails (#82).
- Typed characters and shortcuts reach X11 applications through the X server, including with Caps Lock (#83).
- The text shortcut opens a folded overlay instead of hiding it on the first press (#84).
- Windows accessibility initializes UI Automation correctly and reads the active window (#61).
- Empty model answers are reported instead of being treated as valid replies.
- Model loops can be interrupted without leaving a request or confirmation running.
- Voice echo filtering learns the first spoken reply without dropping new speech.
- On macOS, typed text and shortcuts reach the front app (#95).
- On macOS, a key press with no visible effect is reported as unverified, so a run no longer claims a result it could not see (#96).
- On macOS, a control that is missing from accessibility is found with the vision model (#97).
- On macOS, a combo box change counts as done once the new state shows (#98).
- Close shortcuts written with aliases such as control or option, or with spaces around a key, now ask for confirmation (#99).
- Closing and minimizing windows use native system actions and preserve control state.
- llama.cpp startup reports that its model is still loading instead of reporting a missing server.
- Dict-form deciders inherit the matching catalog prompt and calibration while keeping explicit overrides.

## [0.1.1] - 2026-12-17

### Added

- The desktop overlay follows the system language for controls, status text and confirmations, and mirrors its layout for right-to-left languages.
- `localdive doctor --voice` marks the default microphone (#73, thanks @luckey8031).
- The install guide explains how to uninstall localdive and which files stay behind (#65, thanks @luckey8031).
- The architecture guide has a worked example of grounding coordinates (#64, thanks @kanalia7355).

### Changed

- `localdive up --no-voice` also leaves the microphone off unless `--listen` is given, so it starts without the speech models (#74, thanks @luckey8031).
- The error for an unknown scroll direction names the four that work (#68, thanks @luckey8031).
- The Japanese README explains the voice controls and local audio privacy more clearly (#53, thanks @suirindo).

### Fixed

- The overlay keeps the bar, the reply card and the orb in one fixed window and cross-fades between them in place, so it no longer jumps or resizes in two steps (#86).
- The overlay no longer repaints while nothing changes (#86).
- Clicks pass through the pointer on every X11 window manager, including openbox and xfwm4 (#86).
- Typed keys and Enter in the bar are no longer lost when the idle timer folds it into the orb (#60).
- The npm launcher installs the release wheel with all extras, including the voice and overlay dependencies.
- A `click` with an empty or missing target now returns a tool error before grounding or input (#51, thanks @Pybsama).
- The language-model planner takes a fresh screenshot after each typing attempt, so a repeated `type_text` no longer enters the text twice (#40, thanks @Erfouni).

### Tests

- New tests cover provider deduplication on a shared port, vLLM discovery, incomplete grounding JSON and Holo box mapping (#52, #54, thanks @Pybsama), and the HTTP server's loopback check, the card checksum boundary, event unsubscribe, the config path and the MCP status tool's response fields (#66, #67, #69, #70, #71, thanks @luckey8031).

## [0.1.0] - 2026-12-15

### Added

- Cross-platform CLI for setup, diagnostics, model selection, configuration, tasks, pointing and MCP.
- Do and Show me agent modes with local brain and grounding runtimes.
- Resident duplex sessions with always-listening voice, typed input, on-screen replies, optional spoken replies, interruption and correction.
- A floating overlay, pointer, confirmation prompts, tray controls and start-at-login support.
- Decision loop with one forward pass per action, first-token probabilities, optional fitted calibration and a confidence gate that acts or asks.
- OS accessibility snapshots through UI Automation, AX and AT-SPI, with Deixis as the visual target fallback.
- `localdive run` request routing across `act`, `show`, `answer` and `ask`.
- `--planner decision|llm`, with the older language-model tool-call loop available through `llm`.
- Deixis, Holo, UI-TARS and generic JSON grounding adapters.
- Ollama, LM Studio, llama.cpp, mlx-vlm, vLLM and custom OpenAI-compatible endpoint support.
- Tiny, balanced, max and Hermes model profiles.
- Screen, click, type, keyboard, scroll, app opening, pointing, speech, listening, task and status tools through MCP.
- Native Hermes Agent plugin with 12 tools and a catalog draft.
- sherpa-onnx speech recognition, speech synthesis, VAD, push-to-talk and interruption support.
- SHA-256 checked voice model downloads in the platform cache.
- Risk confirmation, dry-run previews, stop controls and JSONL action logging.
- Homebrew, Scoop, uv and pipx installation paths.
- User documentation, integration presets, contribution guidance and CI checks.

### Fixed

- `point` and Show me tasks open a temporary pointer when `localdive up` is absent. Headless runs print the coordinates, target box and a hint about starting the overlay.
- Qt import and startup failures print one warning with an install hint. `do` and `point` continue without the overlay, `up` exits cleanly, and `doctor` reports the failure.

[Unreleased]: https://github.com/EschatiaLabs/localdive/compare/v0.2.5...HEAD
[0.2.5]: https://github.com/EschatiaLabs/localdive/compare/v0.2.4...v0.2.5
[0.2.4]: https://github.com/EschatiaLabs/localdive/compare/v0.2.3...v0.2.4
[0.2.3]: https://github.com/EschatiaLabs/localdive/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/EschatiaLabs/localdive/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/EschatiaLabs/localdive/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/EschatiaLabs/localdive/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/EschatiaLabs/localdive/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/EschatiaLabs/localdive/releases/tag/v0.1.0
