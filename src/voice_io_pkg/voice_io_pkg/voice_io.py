"""
Shared voice input/output: microphone capture, speech-to-text, text-to-speech.

Used by semantic_mapping_node, llm_nav_node and the standalone scripts in
tools/. It has no ROS dependency, so it can be tested on Windows or Linux
without ROS installed.

Environment variables:
  SEMANTIC_VOICE=1                     enable voice mode in the ROS nodes
  SEMANTIC_MIC_INDEX=<n>               microphone index (default: system mic)
  SEMANTIC_SILENCE_AUDIO_WARNINGS=0|1  hide noisy audio backend stderr (1)
  SEMANTIC_STT_ENGINE=whisper|google   speech-to-text backend (whisper)
  SEMANTIC_WHISPER_MODEL=<name>        Whisper model size (small)
  SEMANTIC_WHISPER_DEVICE=cpu|cuda     inference device (cpu)
  SEMANTIC_WHISPER_COMPUTE_TYPE=<t>    int8|float16|float32 (int8)
  SEMANTIC_STT_LANGUAGE=<code>         optional language hint, e.g. en
"""

import logging
import os
import tempfile
import threading

try:
    import speech_recognition as sr  # pyright: ignore[reportMissingImports]
except ImportError:
    sr = None

try:
    import pyttsx3  # pyright: ignore[reportMissingImports]
except ImportError:
    pyttsx3 = None

try:
    from faster_whisper import WhisperModel  # pyright: ignore[reportMissingImports]
except ImportError:
    WhisperModel = None


# Microphone capture settings (shared by the nodes and the test tools).
AMBIENT_NOISE_DURATION = 0.5
LISTEN_TIMEOUT = 8
PHRASE_TIME_LIMIT = 8
TTS_RATE = 170


def env_flag(name, default):
    """Return True when environment variable `name` is set to '1'."""
    return os.environ.get(name, default) == '1'


class VoiceIO:
    """Microphone + speech-to-text + text-to-speech, with keyboard fallback."""

    def __init__(self, logger=None, enabled=None):
        """
        Create the voice interface.

        logger:  an rclpy logger or a Python logging.Logger.
        enabled: True/False to force voice mode on/off. None reads the
                 SEMANTIC_VOICE environment variable.
        """
        self.logger = logger or logging.getLogger('voice_io')
        if enabled is None:
            enabled = env_flag('SEMANTIC_VOICE', '0')
        self.enabled = enabled
        self.silence_audio_warnings = env_flag(
            'SEMANTIC_SILENCE_AUDIO_WARNINGS', '1'
        )

        self.recognizer = None
        self.microphone = None
        self.tts_engine = None
        self.stt_engine = 'google'
        self.whisper_model = None
        self.whisper_model_name = os.environ.get(
            'SEMANTIC_WHISPER_MODEL', 'small'
        )
        self.whisper_device = os.environ.get('SEMANTIC_WHISPER_DEVICE', 'cpu')
        self.whisper_compute_type = os.environ.get(
            'SEMANTIC_WHISPER_COMPUTE_TYPE', 'int8'
        )
        # pyttsx3 engines are not safe to drive from two threads at once.
        self._tts_lock = threading.Lock()

        if self.enabled:
            self.setup()

    # ------------------------------------------------------------------
    # Logging helpers (work with both rclpy and Python loggers)
    # ------------------------------------------------------------------
    def _info(self, msg):
        self.logger.info(msg)

    def _warn(self, msg):
        warn = getattr(self.logger, 'warning', None) or self.logger.warn
        warn(msg)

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

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------
    def setup(self):
        """Initialise microphone, TTS and STT. Disables voice on failure."""
        if sr is None or pyttsx3 is None:
            self._warn(
                'Voice mode requested, but dependencies are missing '
                '(SpeechRecognition, pyttsx3). Falling back to keyboard mode.'
            )
            self.enabled = False
            return False

        try:
            mic_names = self.list_microphones()
            if not mic_names:
                self._warn(
                    'No microphones detected by system audio. '
                    'Falling back to keyboard mode.'
                )
                self.enabled = False
                return False
            self._info(f'Detected microphones: {mic_names}')

            self.init_microphone()
            self.init_tts()
            self.init_stt_backend()
        except Exception as e:
            self._warn(
                f'Failed to initialize voice mode: {e}. '
                'Falling back to keyboard mode.'
            )
            self.enabled = False
            return False

        self.enabled = True
        self._info('Voice mode enabled')
        self._info(f'Using STT backend: {self.stt_engine}')
        return True

    def list_microphones(self):
        """Return the names of the microphones the audio system reports."""
        return self._run_quietly(sr.Microphone.list_microphone_names)

    def mic_index_from_env(self):
        """Return SEMANTIC_MIC_INDEX as an int, or None for the default mic."""
        mic_index_env = os.environ.get('SEMANTIC_MIC_INDEX')
        if mic_index_env is None:
            return None
        try:
            return int(mic_index_env)
        except ValueError:
            self._warn(
                'SEMANTIC_MIC_INDEX must be an integer. Using default mic.'
            )
            return None

    def init_microphone(self):
        """Create the recognizer and microphone. Raises on failure."""
        self.recognizer = sr.Recognizer()
        self.microphone = self._run_quietly(
            sr.Microphone, device_index=self.mic_index_from_env()
        )

    def init_tts(self):
        """Create the text-to-speech engine. Raises on failure."""
        self.tts_engine = pyttsx3.init()
        self.tts_engine.setProperty('rate', TTS_RATE)

    def init_stt_backend(self):
        """Initialise speech-to-text backend (Whisper preferred)."""
        if self.recognizer is None and sr is not None:
            self.recognizer = sr.Recognizer()

        requested_engine = os.environ.get(
            'SEMANTIC_STT_ENGINE', 'whisper'
        ).strip().lower()

        if requested_engine == 'whisper':
            if WhisperModel is None:
                self._warn(
                    'Whisper requested but faster-whisper is not installed. '
                    'Falling back to Google STT.'
                )
                self.stt_engine = 'google'
                return self.stt_engine

            try:
                self.whisper_model = WhisperModel(
                    self.whisper_model_name,
                    device=self.whisper_device,
                    compute_type=self.whisper_compute_type
                )
                self.stt_engine = 'whisper'
            except Exception as e:
                self._warn(
                    f'Failed to load Whisper model: {e}. '
                    'Falling back to Google STT.'
                )
                self.stt_engine = 'google'
                self.whisper_model = None
            return self.stt_engine

        if requested_engine != 'google':
            self._warn(
                f'Unknown SEMANTIC_STT_ENGINE="{requested_engine}". '
                'Using Google STT.'
            )
        self.stt_engine = 'google'
        return self.stt_engine

    def describe_stt_backend(self):
        """Return a short human-readable description of the STT backend."""
        if self.stt_engine == 'whisper':
            return (
                f'whisper ({self.whisper_model_name}, '
                f'{self.whisper_device}, {self.whisper_compute_type})'
            )
        return 'google'

    # ------------------------------------------------------------------
    # Speech-to-text
    # ------------------------------------------------------------------
    def _transcribe_wav_with_whisper(self, wav_path):
        language = os.environ.get('SEMANTIC_STT_LANGUAGE')
        segments, _ = self.whisper_model.transcribe(
            wav_path,
            beam_size=1,
            vad_filter=True,
            language=language if language else None
        )
        return ' '.join(segment.text.strip() for segment in segments).strip()

    def transcribe_audio(self, audio):
        """Convert speech_recognition AudioData to text."""
        if self.stt_engine == 'whisper' and self.whisper_model is not None:
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    suffix='.wav', delete=False
                ) as tmp_file:
                    tmp_file.write(audio.get_wav_data())
                    tmp_path = tmp_file.name
                return self._transcribe_wav_with_whisper(tmp_path)
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.remove(tmp_path)

        return self.recognizer.recognize_google(audio)

    def transcribe_file(self, wav_path):
        """Convert a WAV file to text (useful for repeatable tests)."""
        if self.stt_engine == 'whisper' and self.whisper_model is not None:
            return self._transcribe_wav_with_whisper(wav_path)

        with sr.AudioFile(wav_path) as source:
            audio = self.recognizer.record(source)
        return self.recognizer.recognize_google(audio)

    def listen(self):
        """
        Record one phrase from the microphone and return it as text.

        Raises speech_recognition errors (WaitTimeoutError,
        UnknownValueError, RequestError) so callers can report them.
        """
        with self.microphone as source:
            self._run_quietly(
                self.recognizer.adjust_for_ambient_noise,
                source, duration=AMBIENT_NOISE_DURATION
            )
            audio = self._run_quietly(
                self.recognizer.listen,
                source,
                timeout=LISTEN_TIMEOUT,
                phrase_time_limit=PHRASE_TIME_LIMIT
            )
        return self.transcribe_audio(audio).strip()

    # ------------------------------------------------------------------
    # Text-to-speech and user interaction
    # ------------------------------------------------------------------
    def speak(self, text):
        """Speak text when voice mode is enabled."""
        if not self.enabled or self.tts_engine is None:
            return

        with self._tts_lock:
            try:
                self.tts_engine.say(text)
                self.tts_engine.runAndWait()
            except Exception as e:
                self._warn(f'TTS error: {e}')

    def get_user_input(
        self, prompt,
        fallback_message='I did not catch that. Please type your input.'
    ):
        """Get user input from the microphone when enabled, else keyboard."""
        if not self.enabled:
            return input(prompt).strip()

        print(prompt, end='', flush=True)
        self.speak(prompt)

        try:
            recognized_text = self.listen()
            print(recognized_text)
            return recognized_text
        except Exception:
            self.speak(fallback_message)
            return input(prompt).strip()

    def run_self_test(self, intro):
        """Ask the user to say something and repeat it back."""
        print('\n--- Voice Self Test ---')
        if not self.enabled:
            print('Voice mode is disabled. Set SEMANTIC_VOICE=1.')
            return

        self.speak(intro)
        heard = self.get_user_input('Say something for test: ')
        if heard:
            print(f'Heard: {heard}')
            self.speak(f'I heard: {heard}')
        else:
            print('No voice input captured.')
            self.speak('No voice input captured.')
        print('--- Voice Self Test Complete ---\n')
