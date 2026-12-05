import datetime
import json
import os
import subprocess
import threading

import rclpy
from rclpy.duration import Duration
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.time import Time
from tf2_ros import TransformException
from tf2_ros.buffer import Buffer
from tf2_ros.transform_listener import TransformListener
from mistralai import Mistral

from voice_io_pkg.voice_io import VoiceIO


class SemanticMappingNode(Node):

    def __init__(self):
        super().__init__('semantic_mapping_node')

        # Semantic map storage
        self.semantic_map = {}

        # Frames used to read the robot pose. Room positions are stored in
        # the map frame, the same frame llm_nav_node sends Nav2 goals in.
        self.map_frame = self.declare_parameter(
            'map_frame', 'map'
        ).value
        self.base_frame = self.declare_parameter(
            'base_frame', 'base_link'
        ).value
        self.tf_timeout_sec = self.declare_parameter(
            'tf_timeout_sec', 2.0
        ).value

        # TF listener (callbacks are processed by the executor thread
        # started in main()).
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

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

        # Optional voice mode (enable with: export SEMANTIC_VOICE=1)
        self.voice = VoiceIO(logger=self.get_logger())
        if self.voice.enabled:
            self.speak('Voice mode enabled.')
        else:
            print('Voice mode disabled. Set SEMANTIC_VOICE=1 to enable.')

        self.get_logger().info('Semantic Mapping Node started')
        self.get_logger().info(
            f'Reading robot pose from TF: '
            f'{self.map_frame} -> {self.base_frame}'
        )
        self.get_logger().info(
            f'Known rooms: {list(self.semantic_map.keys())}'
        )

    def speak(self, text):
        """Speak assistant output when voice mode is enabled."""
        self.voice.speak(text)

    def get_user_input(self, prompt):
        """Get user input from microphone when enabled, else keyboard."""
        return self.voice.get_user_input(
            prompt, 'I did not catch that. Please type your input.'
        )

    def run_voice_self_test(self):
        """Run a standalone voice input/output test."""
        self.voice.run_self_test(
            'Voice test started. Please say any short sentence '
            'after the beep prompt.'
        )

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

    def get_current_position(self):
        """Get the robot position in the map frame from TF."""
        try:
            transform = self.tf_buffer.lookup_transform(
                self.map_frame,
                self.base_frame,
                Time(),
                timeout=Duration(seconds=self.tf_timeout_sec)
            )
        except TransformException as e:
            self.get_logger().warn(
                f'Could not get transform {self.map_frame} -> '
                f'{self.base_frame}: {e}. '
                'Make sure Gazebo and SLAM Toolbox (or AMCL) are running.'
            )
            return None, None

        translation = transform.transform.translation
        return round(translation.x, 3), round(translation.y, 3)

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
        if self.voice.enabled:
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
                        'Is Gazebo running with SLAM?'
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
                    'frame_id': self.map_frame,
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

            except (KeyboardInterrupt, EOFError):
                print('\nSaving all maps before exit...')
                self.save_all_maps()
                break
            except Exception as e:
                self.get_logger().error(f'Error: {e}')
                print(f'Error: {e}')


def main(args=None):
    rclpy.init(args=args)
    node = None
    executor = None
    spin_thread = None
    try:
        node = SemanticMappingNode()

        # Process ROS callbacks (TF) in the background while the
        # interactive loop blocks on keyboard / microphone input.
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        spin_thread = threading.Thread(target=executor.spin, daemon=True)
        spin_thread.start()

        node.run_labelling_loop()
    except KeyboardInterrupt:
        pass
    finally:
        if executor is not None:
            executor.shutdown()
        if spin_thread is not None:
            spin_thread.join(timeout=2.0)
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
