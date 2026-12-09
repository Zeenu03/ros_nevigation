import json
import os
import queue
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from rclpy.executors import SingleThreadedExecutor
from action_msgs.msg import GoalStatus
from nav2_msgs.action import NavigateToPose
from geometry_msgs.msg import PoseStamped
from mistralai import Mistral

from voice_io_pkg.voice_io import VoiceIO


class LLMNavNode(Node):

    def __init__(self):
        super().__init__('llm_nav_node')

        # Nav2 action client
        self._action_client = ActionClient(
            self,
            NavigateToPose,
            'navigate_to_pose'
        )

        # How long to wait for Nav2, and how often to print progress
        self.nav_server_timeout_sec = self.declare_parameter(
            'nav_server_timeout_sec', 5.0
        ).value
        self.feedback_interval_sec = self.declare_parameter(
            'feedback_interval_sec', 2.0
        ).value

        # Navigation state (updated from executor-thread callbacks)
        self._nav_lock = threading.Lock()
        self._goal_handle = None
        self._send_goal_future = None
        self._last_feedback_time = 0.0
        # Messages produced by callbacks, spoken by the main thread
        self._announcements = queue.Queue()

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
        self.voice = VoiceIO(logger=self.get_logger())
        if self.voice.enabled:
            self.speak('Voice mode enabled for navigation.')

        self.get_logger().info('LLM Navigation Node started')
        self.get_logger().info(
            f'Known rooms: {list(self.semantic_map.keys())}'
        )

    def speak(self, text):
        """Speak assistant output when voice mode is enabled."""
        self.voice.speak(text)

    def get_user_input(self, prompt):
        """Get user input from microphone when enabled, else keyboard."""
        return self.voice.get_user_input(
            prompt, 'I did not catch that. Please type your command.'
        )

    def run_voice_self_test(self):
        """Run a standalone voice input/output test."""
        self.voice.run_self_test(
            'Navigation voice test started. Please say a short sentence.'
        )

    def _announce(self, text):
        """Print now (any thread); speak later from the main thread."""
        print(text, flush=True)
        self._announcements.put(text)

    def speak_pending_announcements(self):
        """Speak messages queued by navigation callbacks."""
        while True:
            try:
                text = self._announcements.get_nowait()
            except queue.Empty:
                return
            self.speak(text)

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
        """Send NavigateToPose goal to Nav2 (returns without blocking)."""

        if room_name not in self.semantic_map:
            self.get_logger().warn(
                f'Room "{room_name}" not found in semantic map'
            )
            print(f'Unknown room: "{room_name}"')
            print(f'Available: {list(self.semantic_map.keys())}')
            return False

        coords = self.semantic_map[room_name]
        self.get_logger().info(
            f'Navigating to {room_name} at '
            f'x={coords["x"]}, y={coords["y"]}'
        )

        # Wait for Nav2 action server
        self.get_logger().info('Waiting for Nav2...')
        if not self._action_client.wait_for_server(
            timeout_sec=self.nav_server_timeout_sec
        ):
            print(
                'Nav2 action server "navigate_to_pose" is not available. '
                'Is Nav2 running?'
            )
            self.speak('Navigation system is not available.')
            return False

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

        # Send goal. Feedback and result callbacks run on the executor
        # thread started in main(), so the command prompt stays usable.
        print('Sending navigation goal to Nav2...')
        send_goal_future = self._action_client.send_goal_async(
            goal_msg,
            feedback_callback=self.feedback_callback
        )
        with self._nav_lock:
            self._send_goal_future = send_goal_future
        send_goal_future.add_done_callback(
            lambda future: self.goal_response_callback(future, room_name)
        )
        return True

    def feedback_callback(self, feedback_msg):
        """Called periodically with navigation progress (throttled)."""
        now = time.monotonic()
        if now - self._last_feedback_time < self.feedback_interval_sec:
            return
        self._last_feedback_time = now
        distance = feedback_msg.feedback.distance_remaining
        print(f'Distance remaining: {distance:.2f} m', flush=True)

    def goal_response_callback(self, future, room_name):
        """Called when Nav2 accepts or rejects the goal."""
        goal_handle = future.result()
        # Update both fields together so cancel_active_goal() never sees
        # the goal as neither pending nor active.
        with self._nav_lock:
            if self._send_goal_future is future:
                self._send_goal_future = None
            if goal_handle.accepted:
                self._goal_handle = goal_handle
        if not goal_handle.accepted:
            self._announce(f'Goal to {room_name} was rejected by Nav2.')
            return

        print('Goal accepted. Robot is navigating...', flush=True)
        result_future = goal_handle.get_result_async()
        result_future.add_done_callback(
            lambda f: self.result_callback(f, goal_handle, room_name)
        )

    def result_callback(self, future, goal_handle, room_name):
        """Called when navigation is complete."""
        status = future.result().status
        with self._nav_lock:
            if self._goal_handle is goal_handle:
                self._goal_handle = None

        if status == GoalStatus.STATUS_SUCCEEDED:
            self._announce(
                f'Navigation succeeded! You have arrived at {room_name}.'
            )
        elif status == GoalStatus.STATUS_CANCELED:
            self._announce(f'Navigation to {room_name} was cancelled.')
        else:
            self._announce(
                f'Navigation to {room_name} failed with status: {status}'
            )

    def cancel_active_goal(self, wait_sec=3.0):
        """Cancel the current navigation goal, if any."""
        deadline = time.monotonic() + wait_sec
        with self._nav_lock:
            goal_handle = self._goal_handle
            pending = self._send_goal_future

        # A goal was sent but Nav2 has not answered yet: wait for the
        # answer so an accepted goal does not keep running after we exit.
        if goal_handle is None and pending is not None:
            while not pending.done() and time.monotonic() < deadline:
                time.sleep(0.05)
            if not pending.done():
                self.get_logger().warn(
                    'Nav2 did not answer the last goal request; '
                    'it may still start. Check the robot.'
                )
            else:
                response = pending.result()
                if response is not None and response.accepted:
                    goal_handle = response
        if goal_handle is None:
            return

        print('Cancelling active navigation goal...')
        cancel_future = goal_handle.cancel_goal_async()
        deadline = time.monotonic() + wait_sec
        while not cancel_future.done() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not cancel_future.done():
            self.get_logger().warn('Cancel request was not confirmed.')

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
        if self.voice.enabled:
            print('Voice mode enabled: speak commands when prompted')
        print('='*55 + '\n')

        while rclpy.ok():
            try:
                self.speak_pending_announcements()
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

            except (KeyboardInterrupt, EOFError):
                break
            except Exception as e:
                self.get_logger().error(f'Error: {e}')
                print(f'Error: {e}')

        # Do not leave the wheelchair driving after the commander exits.
        self.cancel_active_goal()


def main(args=None):
    rclpy.init(args=args)
    node = None
    executor = None
    spin_thread = None
    try:
        node = LLMNavNode()

        # Process ROS callbacks (Nav2 feedback/results) in the background
        # while the command loop blocks on keyboard / microphone input.
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        spin_thread = threading.Thread(target=executor.spin, daemon=True)
        spin_thread.start()

        node.run_command_loop()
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
