import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from nav2_msgs.action import NavigateToPose
from geometry_msgs.msg import PoseStamped
from mistralai import Mistral
import json
import os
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

class LLMNavNode(Node):

    def __init__(self):
        super().__init__('llm_nav_node')

        # Nav2 action client
        self._action_client = ActionClient(
            self,
            NavigateToPose,
            'navigate_to_pose'
        )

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

        # Load semantic map
        map_path = os.path.expanduser(
            '~/ros2_ws/maps/semantic_map.json'
        )
        if not os.path.exists(map_path):
            self.get_logger().error(
                f'Semantic map not found at {map_path}. '
                'Run semantic_mapping_node first.'
            )
            raise RuntimeError('Semantic map not found')

        with open(map_path, 'r') as f:
            self.semantic_map = json.load(f)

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

        self.get_logger().info('LLM Navigation Node started')
        self.get_logger().info(
            f'Known rooms: {list(self.semantic_map.keys())}'
        )

        # Start command loop
        self.run_command_loop()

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
            self.speak('Voice mode enabled for navigation.')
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
            self.speak('I did not catch that. Please type your command.')
            return input(prompt).strip()

    def run_voice_self_test(self):
        """Run a standalone voice input/output test."""
        print('\n--- Voice Self Test ---')
        if not self.voice_enabled:
            print('Voice mode is disabled. Set SEMANTIC_VOICE=1.')
            return

        self.speak(
            'Navigation voice test started. Please say a short sentence.'
        )
        heard = self.get_user_input('Say something for test: ')
        if heard:
            print(f'Heard: {heard}')
            self.speak(f'I heard: {heard}')
        else:
            print('No voice input captured.')
            self.speak('No voice input captured.')
        print('--- Voice Self Test Complete ---\n')

    def extract_room_from_llm(self, user_input):
        """Use Mistral to extract target room from user command."""

        rooms = list(self.semantic_map.keys())

        response = self.llm_client.chat.complete(
            model="mistral-small-latest",
            messages=[
                {
                    "role": "system",
                    "content": (
                        f"You are a navigation assistant for a wheelchair robot. "
                        f"Extract ONLY the destination room name from the user command. "
                        f"Available rooms: {rooms}. "
                        f"Reply with ONLY the room name from the list, nothing else. "
                        f"If no valid room is mentioned, reply with: unknown"
                    )
                },
                {
                    "role": "user",
                    "content": user_input
                }
            ]
        )

        room = response.choices[0].message.content.strip().lower()
        self.get_logger().info(f'LLM extracted room: {room}')
        return room

    def send_navigation_goal(self, room_name):
        """Send NavigateToPose goal to Nav2."""

        if room_name not in self.semantic_map:
            self.get_logger().warn(
                f'Room "{room_name}" not found in semantic map'
            )
            print(f'Unknown room: "{room_name}"')
            print(f'Available: {list(self.semantic_map.keys())}')
            return

        coords = self.semantic_map[room_name]
        self.get_logger().info(
            f'Navigating to {room_name} at '
            f'x={coords["x"]}, y={coords["y"]}'
        )

        # Wait for Nav2 action server
        self.get_logger().info('Waiting for Nav2...')
        self._action_client.wait_for_server()

        # Build goal message
        goal_msg = NavigateToPose.Goal()
        goal_msg.pose = PoseStamped()
        goal_msg.pose.header.frame_id = 'map'
        goal_msg.pose.header.stamp = (
            self.get_clock().now().to_msg()
        )
        goal_msg.pose.pose.position.x = float(coords['x'])
        goal_msg.pose.pose.position.y = float(coords['y'])
        goal_msg.pose.pose.position.z = 0.0
        goal_msg.pose.pose.orientation.w = 1.0

        # Send goal
        print(f'Sending navigation goal to Nav2...')
        send_goal_future = self._action_client.send_goal_async(
            goal_msg,
            feedback_callback=self.feedback_callback
        )
        send_goal_future.add_done_callback(
            self.goal_response_callback
        )

        # Spin to process callbacks
        rclpy.spin_once(self, timeout_sec=2.0)

    def feedback_callback(self, feedback_msg):
        """Called periodically with navigation progress."""
        distance = feedback_msg.feedback.distance_remaining
        print(f'Distance remaining: {distance:.2f} m')

    def goal_response_callback(self, future):
        """Called when Nav2 accepts or rejects the goal."""
        goal_handle = future.result()
        if not goal_handle.accepted:
            print('Goal rejected by Nav2.')
            return

        print('Goal accepted. Robot is navigating...')
        result_future = goal_handle.get_result_async()
        result_future.add_done_callback(self.result_callback)

    def result_callback(self, future):
        """Called when navigation is complete."""
        status = future.result().status
        if status == 4:
            print('Navigation succeeded!')
        else:
            print(f'Navigation failed with status: {status}')

    def run_command_loop(self):
        """Main loop — accepts user text commands."""
        print('\n' + '='*55)
        print('  Wheelchair LLM Navigation (Mistral API)')
        print('='*55)
        print(
            f'Available rooms: '
            f'{list(self.semantic_map.keys())}'
        )
        print('Examples:')
        print('  "take me to the kitchen"')
        print('  "I want to sleep"')
        print('  "go to the bathroom"')
        print('  "voice_test" to test microphone and speaker')
        print('Type "quit" to exit')
        if self.voice_enabled:
            print('Voice mode enabled: speak commands when prompted')
        print('='*55 + '\n')

        while rclpy.ok():
            try:
                user_input = self.get_user_input('Command: ').strip()

                if user_input.lower() == 'quit':
                    self.speak('Exiting navigation mode.')
                    break

                if user_input.lower() == 'voice_test':
                    self.run_voice_self_test()
                    continue

                if not user_input:
                    continue

                print('Asking Mistral to extract room...')
                room = self.extract_room_from_llm(user_input)

                if room == 'unknown':
                    print(
                        'Could not identify a valid room. '
                        'Please try again.'
                    )
                    self.speak(
                        'Could not identify a valid room. '
                        'Please try again.'
                    )
                    continue

                print(f'Navigating to: {room}')
                self.speak(f'Navigating to {room}.')
                self.send_navigation_goal(room)

            except KeyboardInterrupt:
                break
            except Exception as e:
                self.get_logger().error(f'Error: {e}')
                print(f'Error: {e}')


def main(args=None):
    rclpy.init(args=args)
    node = LLMNavNode()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
