# Handoff: LLM-powered semantic navigation thesis (continuing on Linux)

## Project
M.Tech thesis (IIT Gandhinagar): autonomous indoor navigation for wheelchair users.
- Phase 1: the robot maps the space with SLAM, and the user names rooms by voice or keyboard ("this is the kitchen").
- Phase 2: the user says "take me to the kitchen". Speech-to-text, then an LLM picks the room, then the semantic map gives coordinates, then Nav2 drives there.
- Stack: ROS 2 Humble, Ubuntu 22.04, Gazebo, slam_toolbox, Nav2, Mistral API (`mistral-small-latest`), faster-whisper, pyttsx3.
- End goal: a real small robot with ROS, mapping, navigation, speech-to-text and the LLM running on edge hardware.

## Repo
- GitHub: https://github.com/Zeenu03/ros_nevigation
- The repo root IS the ROS workspace (it contains `src/`, `maps/`, `params/`, `tools/`). Clone or keep it at `~/ros2_ws`, because the nodes hard-code `~/ros2_ws/maps/`.
- Latest work is on branch **`fix/tf-pose-nav-callbacks-shared-voice`** (code commit `d671383`, plus the commit that added this file). It is NOT merged into `main` yet.
  ```bash
  cd ~/ros2_ws && git fetch origin && git checkout fix/tf-pose-nav-callbacks-shared-voice
  # when happy: git checkout main && git merge fix/tf-pose-nav-callbacks-shared-voice && git push
  ```

## Packages (src/)
- `semantic_mapping_pkg/semantic_mapping_node.py`: interactive room labelling.
  - Commands: `list`, `delete <room>`, `save`, `done`, `voice_test`.
  - Mistral turns the input into JSON with the room name and any clash with an existing room; the user confirms yes / no / correct.
  - Saves `maps/semantic_map.json` after every label; `save` or `done` also saves `my_map.pgm/.yaml` using `nav2_map_server map_saver_cli`.
- `llm_nav_pkg/llm_nav_node.py`: Mistral picks the room from a free-text command (or replies "unknown"), then the node sends a `NavigateToPose` goal in the `map` frame. Commands: `quit`, `voice_test`.
- `voice_io_pkg/voice_io.py` (NEW, no ROS dependency): shared `VoiceIO` class.
  - Mic capture: SpeechRecognition + PyAudio.
  - Speech-to-text: faster-whisper by default, Google as fallback.
  - Text-to-speech: pyttsx3.
  - Keyboard fallback when voice fails.
  - Env vars: `SEMANTIC_VOICE=1`, `SEMANTIC_MIC_INDEX`, `SEMANTIC_STT_ENGINE=whisper|google`, `SEMANTIC_WHISPER_MODEL` (default small), `SEMANTIC_WHISPER_DEVICE`, `SEMANTIC_WHISPER_COMPUTE_TYPE`, `SEMANTIC_STT_LANGUAGE`.
- `tools/voice_io_test.py`, `tools/stt_node_parity_test.py [--wav file.wav]`: voice tests without ROS, using the same VoiceIO code.
- Old prototypes `llm_nav.py` and `sementic_node.py` in the parent thesis folder (not in this repo) are outdated. Ignore them.

## What commit d671383 changed (all three bugs fixed)
1. **Room positions came from `/odom`, which drifts away from the map frame.**
   - The mapping node now reads TF `map -> base_link` (tf2 Buffer + TransformListener) and stores `frame_id: "map"`.
   - ROS params: `map_frame` (map), `base_frame` (base_link), `tf_timeout_sec` (2.0). Example: `--ros-args -p base_frame:=base_footprint`.
   - If TF is missing, it warns and does not save the label.
2. **llm_nav_node callbacks never ran, and it hung after `quit`.**
   - Both nodes now spin in a background `SingleThreadedExecutor` thread while the main thread runs the input loop.
   - Feedback is printed at most every 2 s (`feedback_interval_sec`), and the result ("You have arrived at X") prints while the prompt waits.
   - Waiting for Nav2 times out after `nav_server_timeout_sec` (5 s).
   - `quit` cancels an active goal, or one sent but not yet accepted, then exits cleanly.
   - Messages from navigation callbacks are queued and spoken from the main thread, because pyttsx3 isn't thread-safe.
3. **Voice code was copied into 4 files.** It now lives only in `voice_io_pkg`; both `package.xml` files declare `<exec_depend>voice_io_pkg</exec_depend>`.
- Also: EOF or Ctrl+D now exits cleanly instead of looping on errors. The README was updated.

## How it was verified (on Windows; no real Gazebo or Nav2 yet)
- Windows `.venv`: Whisper small correctly transcribed a TTS-generated WAV of "Please take me to the kitchen"; the mic and TTS start.
- Docker `ros:humble` with a fake `navigate_to_pose` action server and static TF `map->odom->base_link`: 21/21 integration checks passed in 3 consecutive runs. Checks covered:
  - pose composed correctly to (2.5, -1.25), and JSON saved in the map frame;
  - TF-missing warning;
  - `ros2 run` entry points;
  - feedback, result and throttling;
  - quit cancels an active goal and a pending one;
  - Nav2-missing timeout.
- That test harness was in a temporary Windows folder and is NOT in the repo. Recreate it if needed.
- Lint: `voice_io_pkg` passes flake8 and pep257. Older code still has a few pep257 docstring warnings, 2 flake8 warnings and a missing copyright/license (the license is still TODO).

## First things to do on Linux
1. Check out the branch, then `colcon build --symlink-install` and `source install/setup.bash`. Run `pip install -r requirements.txt -r requirements-voice.txt` and `sudo apt install ffmpeg portaudio19-dev espeak-ng`.
2. **Real end-to-end test in Gazebo + slam_toolbox + Nav2:** check `ros2 run tf2_ros tf2_echo map base_link` works, label a room, then navigate to it. Check that progress and arrival messages appear and that `quit` cancels a running goal.
3. **Re-label the rooms.** The current `maps/semantic_map.json` (kitchen, `bad_room` (probably "bedroom"), living_room, hall) was recorded from `/odom` with the old code.

## Next planned work: multilingual voice (English, Hindi, Gujarati)
- Goal: test speech-to-text first, using an open, lightweight model.
- Plan: write `tools/multilingual_stt_test.py` that:
  - records from the mic, or replays saved WAVs (record about 10 commands per language once);
  - compares Whisper `small` / `medium` / `large-v3-turbo`;
  - limits language detection to en/hi/gu (Whisper often confuses hi/ur and gu/hi on short clips);
  - compares `task="transcribe"` (native script, then Mistral maps it to a room) with `task="translate"` (straight to English); note large-v3-turbo can't translate well;
  - reports detected language, text, delay and whether the right room was picked (Mistral against `semantic_map.json`).
- If Gujarati is weak: AI4Bharat IndicConformer (MIT; 600M multilingual or 120M Gujarati-only; runs on CPU via the `indic-asr-onnx` package) for hi/gu, with Whisper for English.

## Edge hardware research (full write-up: https://claude.ai/artifact/QWXZkg365bHbPd5mXcoUKr)
- **Recommended:** Raspberry Pi 5 8GB (ROS 2, SLAM, Nav2, sensors) plus a Jetson Orin Nano Super (speech-to-text, local LLM, TTS), joined by a short Ethernet cable and talking over HTTP. The LLM runs as an OpenAI-style server (llama.cpp or Ollama).
- **Why HTTP and not shared ROS topics:** the Pi 5 natively runs Ubuntu 24.04 with Jazzy (Ubuntu 22.04 doesn't officially support the Pi 5), while JetPack 6 is Ubuntu 22.04 with Humble. Mixed ROS versions don't talk reliably, and ROS 2 network discovery is flaky on Wi-Fi. For shared ROS topics, use the same ROS version, a wired link and `rmw_zenoh`.
- **First buy:** one Jetson Orin Nano Super, which can run the whole stack alone as a prototype. NVIDIA figures: Llama 3.2 3B at 43 tok/s, SmolLM2 1.7B at 64 tok/s (4-bit); Whisper small about 3 s per 20 s of audio. Price is $399 after the July 2026 increase; Indian listings ₹30k–₹55k. 8 GB shared memory is the limit.
- **Alternatives:** Orin NX 16GB ($999 module); Pi 5 + AI HAT+ 2 (Hailo-10H, about 6.5 tok/s, limited model choice); RK3588 boards.
- **LLM job is tiny** (pick one room from a list), so a local 1.5–4B model with its answer limited to the room list is enough. Candidates: Gemma 3 4B, Qwen3-1.7B, Sarvam-1 2B (built for Indic languages). Keep Mistral as a cloud fallback.
- **Lingo lab (IITGN):** Ganga-1B / Ganga-2-1B are Hindi only; no Gujarati and no speech models yet. Ganga-2-1B is worth one test as the Hindi room-picker. Contact: lingo@iitgn.ac.in.
- **Thesis experiment idea:** measure LLM delay on the Jetson while Nav2 and SLAM are running; nothing published covers this.

## Open decisions for the user
- Is a Jetson in budget, or plan around the cheaper Pi 5 + AI HAT+ 2?
- Merge the branch into `main`?
- Which to start first: the multilingual speech-to-text test script, or making room-picking switchable between Mistral and a local LLM?
