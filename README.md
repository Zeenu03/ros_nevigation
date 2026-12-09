# ROS 2 Semantic Mapping + LLM Navigation

This workspace contains three ROS 2 Python packages:

- `semantic_mapping_pkg`: interactively labels rooms with the robot's map-frame position (from TF) and saves semantic + geometric maps.
- `llm_nav_pkg`: takes natural-language commands, extracts a destination room using Mistral, and sends Nav2 goals.
- `voice_io_pkg`: shared voice input/output (microphone, speech-to-text, text-to-speech) used by both nodes and the `tools/` test scripts. It has no ROS dependency.

## Workspace Layout

- `src/semantic_mapping_pkg`: semantic map creation node.
- `src/llm_nav_pkg`: LLM-driven navigation node.
- `src/voice_io_pkg`: shared voice I/O module (`voice_io_pkg/voice_io.py`).
- `tools/`: voice test scripts that run without ROS (Windows or Linux).
- `maps/`: generated map files (`semantic_map.json`, `my_map.pgm`, `my_map.yaml`).
- `params/nav2_params.yaml`: Nav2 configuration.

## 1. Prerequisites

Tested on Ubuntu 22.04 with ROS 2 Humble.

Install core tools:

```bash
sudo apt update
sudo apt install -y \
  python3-colcon-common-extensions \
  python3-rosdep \
  python3-pip
```

Install ROS 2 Humble packages:

```bash
sudo apt install -y \
  ros-humble-navigation2 \
  ros-humble-nav2-bringup \
  ros-humble-nav2-map-server \
  ros-humble-slam-toolbox \
  ros-humble-tf2-geometry-msgs
```

Initialize rosdep once (safe to run multiple times):

```bash
sudo rosdep init || true
rosdep update
```

## 2. Python Dependencies

From the workspace root:

```bash
cd ~/ros2_ws
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
```

Optional voice extras (microphone backend + Whisper STT via pip):

```bash
python3 -m pip install -r requirements-voice.txt
```

Optional voice I/O support packages (recommended for `SEMANTIC_VOICE=1`):

```bash
sudo apt install -y portaudio19-dev python3-pyaudio espeak-ng
```

For Whisper audio decoding, install FFmpeg:

```bash
sudo apt install -y ffmpeg
```

## 3. Build the Workspace

```bash
cd ~/ros2_ws
source /opt/ros/humble/setup.bash
rosdep install --from-paths src --ignore-src -r -y
colcon build --symlink-install
source install/setup.bash
```

Tip: add this to `~/.bashrc` for convenience:

```bash
source /opt/ros/humble/setup.bash
source ~/ros2_ws/install/setup.bash
```

## 4. Configure Mistral API Key

Both nodes require this environment variable:

```bash
export MISTRAL_API_KEY="your_mistral_api_key_here"
```

To persist it:

```bash
echo 'export MISTRAL_API_KEY="your_mistral_api_key_here"' >> ~/.bashrc
source ~/.bashrc
```

## 5. Runtime Bringup (Required Before Nodes)

Start your robot/simulator + localization/mapping + Nav2 stack first.

At minimum, the following must be available:

- TF from `map` to `base_link` (published by SLAM Toolbox or AMCL plus the robot's odometry)
- Nav2 action server `navigate_to_pose`
- SLAM toolbox running if you want to save geometric maps

If you are using your own launch files, run them in separate terminals before starting the nodes below.

## 6. Create or Update Semantic Map

In a new terminal:

```bash
cd ~/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
export MISTRAL_API_KEY="your_mistral_api_key_here"
ros2 run semantic_mapping_pkg semantic_mapping_node
```

Room positions are read from TF (`map` -> `base_link`), so they are in the same
`map` frame that Nav2 goals use. If your robot's base frame has a different name,
set it with a parameter:

```bash
ros2 run semantic_mapping_pkg semantic_mapping_node --ros-args   -p base_frame:=base_footprint -p map_frame:=map -p tf_timeout_sec:=2.0
```

Interactive commands inside node:

- `list`: show labeled rooms
- `delete <room>`: remove one room
- `save`: save semantic + geometric maps immediately
- `done`: finish and save everything
- `voice_test`: test microphone/speaker

Output files:

- `maps/semantic_map.json`
- `maps/my_map.pgm`
- `maps/my_map.yaml`

## 7. Run LLM Navigation

In another terminal:

```bash
cd ~/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
export MISTRAL_API_KEY="your_mistral_api_key_here"
ros2 run llm_nav_pkg llm_nav_node
```

Example commands at prompt:

- `take me to the kitchen`
- `go to bedroom`
- `voice_test`
- `quit` (also cancels a navigation goal that is still running)

Navigation progress (distance remaining, printed every 2 s) and the result
("You have arrived at ...") appear while the prompt is waiting for your next
command. Optional parameters:

```bash
ros2 run llm_nav_pkg llm_nav_node --ros-args   -p nav_server_timeout_sec:=5.0 -p feedback_interval_sec:=2.0
```

## 8. Optional Voice Mode

Enable voice mode for either node:

```bash
export SEMANTIC_VOICE=1
```

Useful voice-related environment variables:

- `SEMANTIC_MIC_INDEX=<number>`: choose microphone index
- `SEMANTIC_SILENCE_AUDIO_WARNINGS=1`: suppress noisy audio backend warnings (default enabled)
- `SEMANTIC_STT_ENGINE=whisper|google`: choose speech-to-text backend (default: `whisper`)
- `SEMANTIC_WHISPER_MODEL=tiny|base|small|medium|large-v3`: Whisper model size (default: `small`)
- `SEMANTIC_WHISPER_DEVICE=cpu|cuda`: inference device (default: `cpu`)
- `SEMANTIC_WHISPER_COMPUTE_TYPE=int8|float16|float32`: Whisper compute type (default: `int8`)
- `SEMANTIC_STT_LANGUAGE=<code>`: optional language hint, e.g. `en`

If voice mode fails, unset it and continue in keyboard mode:

```bash
unset SEMANTIC_VOICE
```

## 9. Typical Terminal Workflow

1. Terminal 1: robot/sim + SLAM + Nav2 bringup
2. Terminal 2: `semantic_mapping_node` to create room labels
3. Terminal 3: `llm_nav_node` to issue natural-language navigation goals

## 10. Windows: Voice I/O Testing (No ROS Required)

If you want to test only the voice input/output on Windows without running ROS:

### Quick Setup

```powershell
cd C:\path\to\ros2_ws
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -r requirements-voice.txt
```

If `PyAudio` installation fails on Windows:

```powershell
python -m pip install pipwin
pipwin install pyaudio
```

### Run Voice Test

```powershell
python tools/voice_io_test.py
```

This script:

- Initializes text-to-speech engine
- Lists available microphones
- Tests speaker (speaks a prompt)
- Records your voice (8-second timeout)
- Converts speech to text using Whisper (default) or Google fallback
- Echoes back what it heard

Expected output: ✓ checks for microphone list, TTS, speech recognition, and echo confirmation.

## 11. Linux: STT Parity Testing (No ROS Required)

If you want to validate only the speech-to-text logic used by both ROS nodes on Linux:

### Quick Setup (Ubuntu)

```bash
cd ~/ros2_ws
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements-voice.txt
sudo apt install -y ffmpeg portaudio19-dev python3-pyaudio espeak-ng
```

### Configure STT Backend

```bash
export SEMANTIC_STT_ENGINE=whisper
export SEMANTIC_WHISPER_MODEL=small
export SEMANTIC_WHISPER_DEVICE=cpu
export SEMANTIC_WHISPER_COMPUTE_TYPE=int8
export SEMANTIC_STT_LANGUAGE=en
# Optional: choose a microphone index
# export SEMANTIC_MIC_INDEX=0
```

### Run Node-Parity STT Test

```bash
python3 tools/stt_node_parity_test.py
# or transcribe a recorded file instead of the microphone:
python3 tools/stt_node_parity_test.py --wav path/to/command.wav
```

This script uses the same `voice_io_pkg` code as the nodes:

- Uses the same mic capture settings (ambient calibration 0.5s, timeout 8s, phrase limit 8s)
- Uses Whisper first by default
- Falls back to Google STT if Whisper is unavailable
- Prints recognized text and exits with a clear status code

### Optional Google-Only Test

```bash
export SEMANTIC_STT_ENGINE=google
python3 tools/stt_node_parity_test.py
```

## 12. Troubleshooting

### `MISTRAL_API_KEY not set`

Set the key in the same terminal before running the node:

```bash
export MISTRAL_API_KEY="..."
```

### `Semantic map not found`

Run semantic mapping first and ensure this file exists:

- `~/ros2_ws/maps/semantic_map.json`

### `Could not get transform map -> base_link`

The mapping node reads the robot position from TF. Make sure SLAM Toolbox (or
AMCL) and the robot/simulator are running, and check the frame names:

```bash
ros2 run tf2_ros tf2_echo map base_link
```

If your base frame is not `base_link`, pass `-p base_frame:=<name>`.

### Navigation goal does not start

Check Nav2 action server availability:

```bash
ros2 action list | grep navigate_to_pose
```

If absent, start Nav2 bringup first.

### Geometric map save fails

Make sure SLAM toolbox is running before using `save` or `done` in mapping node.

## 13. Useful Maintenance Commands

Rebuild only your packages:

```bash
cd ~/ros2_ws
colcon build --symlink-install --packages-select voice_io_pkg semantic_mapping_pkg llm_nav_pkg
source install/setup.bash
```

Clean build artifacts:

```bash
cd ~/ros2_ws
rm -rf build install log
colcon build --symlink-install
source install/setup.bash
```
