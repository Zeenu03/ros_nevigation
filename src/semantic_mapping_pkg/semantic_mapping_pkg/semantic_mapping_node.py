import rclpy
from rclpy.node import Node
from nav_msgs.msg import Odometry
from mistralai import Mistral
import json
import os
import datetime
import subprocess
import tempfile

try:
    import speech_recognition as sr  # pyright: ignore[reportMissingImports]
    import pyttsx3  # pyright: ignore[reportMissingImports]
except ImportError:
    sr = None
    pyttsx3 = None

try:
    from faster_whisper import WhisperModel  # pyright: ignore[reportMissingImports]
except ImportError:
    WhisperModel = None

class SemanticMappingNode(Node):

    def __init__(self):
        super().__init__('semantic_mapping_node')

        # Semantic map storage
        self.semantic_map = {}

        # Current robot position
        self.current_x = 0.0
        self.current_y = 0.0
        self.position_received = False

        # Map save path
        self.map_dir = os.path.expanduser('~/ros2_ws/maps')
        self.map_path = os.path.join(
            self.map_dir, 'semantic_map.json'
        )
        self.geo_map_path = os.path.join(
            self.map_dir, 'my_map'
        )
        os.makedirs(self.map_dir, exist_ok=True)

        # Initialise Mistral client
        api_key = os.environ.get('MISTRAL_API_KEY')
        if not api_key:
            self.get_logger().error(
                'MISTRAL_API_KEY not set. '
                'Run: export MISTRAL_API_KEY=your_key'
            )
            raise RuntimeError('MISTRAL_API_KEY not set')

        self.llm_client = Mistral(api_key=api_key)
        self.get_logger().info('Connected to Mistral API')

        # Load existing map if available
        self.load_existing_map()

        # Subscribe to odometry
        self.odom_sub = self.create_subscription(
            Odometry,
            '/odom',
            self.odom_callback,
            10
        )

        # Optional voice mode (enable with: export SEMANTIC_VOICE=1)
        self.voice_enabled = os.environ.get('SEMANTIC_VOICE', '0') == '1'
        self.silence_audio_warnings = (
            os.environ.get('SEMANTIC_SILENCE_AUDIO_WARNINGS', '1') == '1'
        )
        self.recognizer = None
        self.microphone = None
        self.tts_engine = None
        self.stt_engine = 'google'
        self.whisper_model = None
        self.whisper_model_name = os.environ.get(
            'SEMANTIC_WHISPER_MODEL', 'small'
        )
        self.whisper_device = os.environ.get(
            'SEMANTIC_WHISPER_DEVICE', 'cpu'
        )
        self.whisper_compute_type = os.environ.get(
            'SEMANTIC_WHISPER_COMPUTE_TYPE', 'int8'
        )
        self.setup_voice_io()

        self.get_logger().info('Semantic Mapping Node started')
        self.get_logger().info(
            f'Known rooms: {list(self.semantic_map.keys())}'
        )

        # Start labelling loop
        self.run_labelling_loop()

    def _run_quietly(self, func, *args, **kwargs):
        """Run audio backend calls while suppressing noisy stderr warnings."""
        if not self.silence_audio_warnings:
            return func(*args, **kwargs)

        stderr_fd = os.dup(2)
        devnull_fd = None
        try:
            devnull_fd = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull_fd, 2)
            return func(*args, **kwargs)
        finally:
            os.dup2(stderr_fd, 2)
            os.close(stderr_fd)
            if devnull_fd is not None:
                os.close(devnull_fd)

    def setup_voice_io(self):
        """Initialize speech recognition and text-to-speech when enabled."""
        if not self.voice_enabled:
            print('Voice mode disabled. Set SEMANTIC_VOICE=1 to enable.')
            return

        if sr is None or pyttsx3 is None:
            self.get_logger().warn(
                'Voice mode requested, but dependencies are missing. '
                'Falling back to keyboard mode.'
            )
            self.voice_enabled = False
            return

        try:
            self.recognizer = sr.Recognizer()

            mic_names = self._run_quietly(
                sr.Microphone.list_microphone_names
            )
            if not mic_names:
                self.get_logger().warn(
                    'No microphones detected by system audio. '
                    'Falling back to keyboard mode.'
                )
                self.voice_enabled = False
                return

            self.get_logger().info(
                f'Detected microphones: {mic_names}'
            )

            mic_index_env = os.environ.get('SEMANTIC_MIC_INDEX')
            mic_index = None
            if mic_index_env is not None:
                try:
                    mic_index = int(mic_index_env)
                except ValueError:
                    self.get_logger().warn(
                        'SEMANTIC_MIC_INDEX must be an integer. '
                        'Using default microphone.'
                    )

            self.microphone = self._run_quietly(
                sr.Microphone,
                device_index=mic_index
            )
            self.tts_engine = pyttsx3.init()
            self.tts_engine.setProperty('rate', 170)
            self.init_stt_backend()
            self.get_logger().info('Voice mode enabled')
            self.get_logger().info(
                f'Using STT backend: {self.stt_engine}'
            )
            self.speak('Voice mode enabled.')
        except Exception as e:
            self.get_logger().warn(
                f'Failed to initialize voice mode: {e}. '
                'Falling back to keyboard mode.'
            )
            self.voice_enabled = False

    def init_stt_backend(self):
        """Initialize speech-to-text backend (Whisper preferred)."""
        requested_engine = os.environ.get(
            'SEMANTIC_STT_ENGINE', 'whisper'
        ).strip().lower()

        if requested_engine == 'whisper':
            if WhisperModel is None:
                self.get_logger().warn(
                    'Whisper requested but faster-whisper is not installed. '
                    'Falling back to Google STT.'
                )
                self.stt_engine = 'google'
                return

            try:
                self.whisper_model = WhisperModel(
                    self.whisper_model_name,
                    device=self.whisper_device,
                    compute_type=self.whisper_compute_type
                )
                self.stt_engine = 'whisper'
            except Exception as e:
                self.get_logger().warn(
                    f'Failed to load Whisper model: {e}. '
                    'Falling back to Google STT.'
                )
                self.stt_engine = 'google'
                self.whisper_model = None
            return

        if requested_engine == 'google':
            self.stt_engine = 'google'
            return

        self.get_logger().warn(
            f'Unknown SEMANTIC_STT_ENGINE="{requested_engine}". '
            'Using Google STT.'
        )
        self.stt_engine = 'google'

    def transcribe_audio(self, audio):
        """Convert microphone audio to text using selected STT backend."""
        if self.stt_engine == 'whisper' and self.whisper_model is not None:
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    suffix='.wav',
                    delete=False
                ) as tmp_file:
                    tmp_file.write(audio.get_wav_data())
                    tmp_path = tmp_file.name

                language = os.environ.get('SEMANTIC_STT_LANGUAGE')
                segments, _ = self.whisper_model.transcribe(
                    tmp_path,
                    beam_size=1,
                    vad_filter=True,
                    language=language if language else None
                )
                transcript = ' '.join(
                    segment.text.strip() for segment in segments
                ).strip()
                return transcript
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.remove(tmp_path)

        return self.recognizer.recognize_google(audio)

    def speak(self, text):
        """Speak assistant output when voice mode is enabled."""
        if not self.voice_enabled or self.tts_engine is None:
            return

        try:
            self.tts_engine.say(text)
            self.tts_engine.runAndWait()
        except Exception as e:
            self.get_logger().warn(f'TTS error: {e}')

    def get_user_input(self, prompt):
        """Get user input from microphone when enabled, else keyboard."""
        if not self.voice_enabled:
            return input(prompt).strip()

        print(prompt, end='', flush=True)
        self.speak(prompt)

        try:
            with self.microphone as source:
                self._run_quietly(
                    self.recognizer.adjust_for_ambient_noise,
                    source, duration=0.5
                )
                audio = self._run_quietly(
                    self.recognizer.listen,
                    source,
                    timeout=8,
                    phrase_time_limit=8
                )

            recognized_text = self.transcribe_audio(audio)
            print(recognized_text)
            return recognized_text.strip()
        except Exception:
            self.speak('I did not catch that. Please type your input.')
            return input(prompt).strip()

    def run_voice_self_test(self):
        """Run a standalone voice input/output test."""
        print('\n--- Voice Self Test ---')
        if not self.voice_enabled:
            print('Voice mode is disabled. Set SEMANTIC_VOICE=1.')
            return

        self.speak(
            'Voice test started. Please say any short sentence '
            'after the beep prompt.'
        )
        heard = self.get_user_input('Say something for test: ')
        if heard:
            print(f'Heard: {heard}')
            self.speak(f'I heard: {heard}')
        else:
            print('No voice input captured.')
            self.speak('No voice input captured.')
        print('--- Voice Self Test Complete ---\n')

    def load_existing_map(self):
        """Load existing semantic map if available."""
        if os.path.exists(self.map_path):
            with open(self.map_path, 'r') as f:
                self.semantic_map = json.load(f)
            self.get_logger().info(
                f'Loaded existing map with '
                f'{len(self.semantic_map)} rooms'
            )
        else:
            self.semantic_map = {}
            self.get_logger().info('Starting fresh semantic map')

    def odom_callback(self, msg):
        """Continuously track robot position."""
        self.current_x = msg.pose.pose.position.x
        self.current_y = msg.pose.pose.position.y
        self.position_received = True

    def get_current_position(self):
        """Get current robot position."""
        rclpy.spin_once(self, timeout_sec=1.0)
        if not self.position_received:
            self.get_logger().warn(
                'No position received yet. '
                'Make sure Gazebo and SLAM are running.'
            )
            return None, None
        return round(self.current_x, 3), round(self.current_y, 3)

    def confirm_with_llm(self, user_input, x, y):
        """Use Mistral API to understand room label."""

        existing_rooms = list(self.semantic_map.keys())

        prompt = f"""You are an assistant helping label rooms during robot mapping.
The user is standing in a room and wants to label it.

User input: "{user_input}"
Current robot position: x={x}, y={y}
Already labelled rooms: {existing_rooms}

Extract the room name and respond ONLY with this JSON format:
{{
    "room_name": "extracted room name in lowercase",
    "understood": true or false,
    "conflict": true or false,
    "conflict_room": "name of conflicting room or null",
    "message": "short confirmation message to user"
}}

Only respond with the JSON object, no other text."""

        response = self.llm_client.chat.complete(
            model="mistral-small-latest",
            messages=[
                {
                    "role": "system",
                    "content": "You are a room labelling assistant. Always respond with valid JSON only."
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ]
        )

        raw = response.choices[0].message.content.strip()

        # Clean JSON if wrapped in code blocks
        if '```' in raw:
            raw = raw.split('```')[1]
            if raw.startswith('json'):
                raw = raw[4:]

        # Extract JSON object
        start = raw.find('{')
        end = raw.rfind('}') + 1
        if start != -1 and end != 0:
            raw = raw[start:end]

        result = json.loads(raw)
        return result

    def save_semantic_map(self, auto=False):
        """Save semantic map to JSON file."""
        with open(self.map_path, 'w') as f:
            json.dump(self.semantic_map, f, indent=2)

        save_type = 'Auto-saved' if auto else 'Saved'
        self.get_logger().info(
            f'{save_type} semantic map to {self.map_path}'
        )

    def save_geometric_map(self):
        """Save geometric map (.pgm and .yaml) using nav2 map saver."""
        print('\nSaving geometric map (.pgm and .yaml)...')
        self.get_logger().info(
            f'Saving geometric map to {self.geo_map_path}'
        )

        try:
            result = subprocess.run(
                [
                    'ros2', 'run', 'nav2_map_server', 'map_saver_cli',
                    '-f', self.geo_map_path,
                    '--ros-args', '-p', 'use_sim_time:=true'
                ],
                capture_output=True,
                text=True,
                timeout=15
            )

            if result.returncode == 0:
                print('Geometric map saved successfully.')
                print(f'  {self.geo_map_path}.pgm')
                print(f'  {self.geo_map_path}.yaml')
                self.get_logger().info(
                    'Geometric map saved successfully'
                )
            else:
                print(
                    f'Warning: Geometric map save failed.\n'
                    f'Error: {result.stderr}\n'
                    f'Make sure SLAM Toolbox is running.'
                )
                self.get_logger().warn(
                    f'Geometric map save failed: {result.stderr}'
                )

        except subprocess.TimeoutExpired:
            print(
                'Warning: Map save timed out. '
                'Make sure SLAM Toolbox is running.'
            )
        except Exception as e:
            print(f'Warning: Could not save geometric map: {e}')
            self.get_logger().error(
                f'Geometric map save error: {e}'
            )

    def save_all_maps(self):
        """Save semantic map and geometric map together."""
        print('\n' + '='*45)
        print('Saving all maps...')
        print('='*45)

        # Save semantic map
        self.save_semantic_map()
        print(f'Semantic map saved: {self.map_path}')

        # Save geometric map
        self.save_geometric_map()

        print('='*45)
        print('All maps saved successfully.')
        print(f'Location: {self.map_dir}')
        print('='*45 + '\n')

    def show_current_map(self):
        """Display all labelled rooms."""
        print('\n--- Current Semantic Map ---')
        if not self.semantic_map:
            print('  No rooms labelled yet.')
        else:
            for room, coords in self.semantic_map.items():
                print(
                    f'  {room}: '
                    f'x={coords["x"]}, '
                    f'y={coords["y"]}'
                )
        print('----------------------------\n')

    def run_labelling_loop(self):
        """Main interactive loop for room labelling."""

        print('\n' + '='*55)
        print('  Semantic Mapping System (Mistral API)')
        print('='*55)
        print('Commands:')
        print('  Type room name  → Label current location')
        print('  "list"          → Show all labelled rooms')
        print('  "delete <room>" → Remove a room label')
        print('  "save"          → Save all maps manually')
        print('  "done"          → Finish and save all maps')
        print('  "voice_test"    → Test microphone and speaker')
        if self.voice_enabled:
            print('  Voice mode      → Speak commands and confirmations')
        print('='*55 + '\n')

        while rclpy.ok():
            try:
                user_input = self.get_user_input(
                    'Label this location: '
                ).strip()

                if not user_input:
                    continue

                # Handle special commands
                if user_input.lower() == 'list':
                    self.show_current_map()
                    continue

                if user_input.lower() == 'save':
                    self.save_all_maps()
                    continue

                if user_input.lower() == 'done':
                    self.save_all_maps()
                    print('\nMapping complete. Final semantic map:')
                    self.show_current_map()
                    break

                if user_input.lower() == 'voice_test':
                    self.run_voice_self_test()
                    continue

                if user_input.lower().startswith('delete '):
                    room_to_delete = user_input[7:].strip().lower()
                    if room_to_delete in self.semantic_map:
                        del self.semantic_map[room_to_delete]
                        self.save_semantic_map(auto=True)
                        print(f'Deleted "{room_to_delete}"')
                    else:
                        print(
                            f'Room "{room_to_delete}" not found.'
                        )
                    continue

                # Get current robot position
                print('Getting current robot position...')
                x, y = self.get_current_position()

                if x is None:
                    print(
                        'Could not get position. '
                        'Is Gazebo running?'
                    )
                    continue

                print(f'Current position: x={x}, y={y}')
                print('Asking Mistral to confirm...')

                # Send to LLM
                try:
                    result = self.confirm_with_llm(
                        user_input, x, y
                    )
                except Exception as e:
                    self.get_logger().error(f'LLM error: {e}')
                    print(
                        f'LLM error: {e}\n'
                        'Falling back to raw input as room name.'
                    )
                    result = {
                        'room_name': user_input.lower(),
                        'understood': True,
                        'conflict': False,
                        'message': (
                            f'Saved as "{user_input.lower()}"'
                        )
                    }

                if not result.get('understood', True):
                    print(
                        f'LLM: {result["message"]}\n'
                        'Please try again with a clearer name.'
                    )
                    self.speak(result['message'])
                    continue

                room_name = result['room_name']
                print(f'\nLLM: {result["message"]}')
                self.speak(result['message'])

                # Handle conflict
                if result.get('conflict'):
                    print(
                        f'Warning: "{room_name}" conflicts with '
                        f'existing "{result["conflict_room"]}"'
                    )
                    self.speak(
                        f'{room_name} conflicts with '
                        f'{result["conflict_room"]}. '
                        'Do you want to overwrite?'
                    )
                    overwrite = self.get_user_input(
                        'Overwrite existing label? (yes/no): '
                    ).strip().lower()
                    if overwrite != 'yes':
                        print('Cancelled. Try a different name.')
                        self.speak('Cancelled. Try a different name.')
                        continue

                # Ask user to confirm
                print(f'\nAbout to save:')
                print(f'  Room    : {room_name}')
                print(f'  Position: x={x}, y={y}')
                self.speak(
                    f'About to save {room_name} at x {x} and y {y}. '
                    'Confirm? yes, no, or correct.'
                )
                confirm = self.get_user_input(
                    'Confirm? (yes / no / correct): '
                ).strip().lower()

                if confirm == 'no':
                    print('Label cancelled.')
                    self.speak('Label cancelled.')
                    continue

                elif confirm == 'correct':
                    corrected = self.get_user_input(
                        'Enter correct room name: '
                    ).strip().lower()
                    if corrected:
                        room_name = corrected
                        print(f'Using: "{room_name}"')
                        self.speak(f'Using {room_name}')
                    else:
                        print('No name entered. Cancelled.')
                        self.speak('No name entered. Cancelled.')
                        continue

                # Save to semantic map
                self.semantic_map[room_name] = {
                    'x': x,
                    'y': y,
                    'labelled_at': (
                        datetime.datetime.now().isoformat()
                    )
                }

                # Auto-save semantic map after every label
                self.save_semantic_map(auto=True)

                print(f'\nSaved "{room_name}" at x={x}, y={y}')
                self.speak(
                    f'Saved {room_name} at x {x} and y {y}.'
                )
                self.show_current_map()

            except KeyboardInterrupt:
                print('\nSaving all maps before exit...')
                self.save_all_maps()
                break
            except Exception as e:
                self.get_logger().error(f'Error: {e}')
                print(f'Error: {e}')


def main(args=None):
    rclpy.init(args=args)
    node = SemanticMappingNode()
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()