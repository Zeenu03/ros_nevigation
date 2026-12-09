#!/usr/bin/env python3
"""
Standalone voice input/output test script (Windows & Linux, no ROS).
Tests microphone capture, speech-to-text, and text-to-speech using the
same voice_io_pkg.VoiceIO code as the ROS nodes.

Usage:
  python tools/voice_io_test.py
"""

import logging
import os
import sys

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 '..', 'src', 'voice_io_pkg')
)

import speech_recognition as sr  # noqa: E402

from voice_io_pkg.voice_io import VoiceIO  # noqa: E402


def test_voice_io():
    """Run interactive voice I/O test."""
    print("="*60)
    print("  Voice I/O Test")
    print("="*60)

    voice = VoiceIO(enabled=False)

    # Initialize TTS engine
    try:
        voice.init_tts()
        print("✓ Text-to-speech engine initialized")
    except Exception as e:
        print(f"✗ TTS initialization failed: {e}")
        return False

    # List microphones and open the selected one
    try:
        mics = voice.list_microphones()
        print(f"✓ Found {len(mics)} microphone(s):")
        for i, mic in enumerate(mics):
            print(f"    [{i}] {mic}")
        voice.init_microphone()
        print("✓ Speech recognizer and microphone initialized")
    except Exception as e:
        print(f"✗ Microphone initialization failed: {e}")
        return False

    voice.init_stt_backend()
    print(f"✓ STT backend: {voice.describe_stt_backend()}")

    # All parts initialised: speak() only talks when voice is enabled.
    voice.enabled = True

    # Test TTS
    print("\n--- Testing Text-to-Speech ---")
    msg = "Voice test started. Please say something after this message."
    print(f"Speaking: '{msg}'")
    voice.speak(msg)
    print("✓ TTS playback finished")

    # Test speech recognition
    print("\n--- Testing Speech Recognition ---")
    try:
        print("Listening (8 second timeout)...")
        text = voice.listen()
        print(f"✓ You said: '{text}'")

        echo_msg = f"I heard: {text}"
        print(f"Speaking: '{echo_msg}'")
        voice.speak(echo_msg)
        print("✓ Echo playback finished")

    except sr.WaitTimeoutError:
        print("✗ No speech detected before timeout")
        return False
    except sr.UnknownValueError:
        print("✗ Could not understand audio")
        voice.speak("Sorry, I could not understand your speech.")
        return False
    except sr.RequestError as e:
        print(f"✗ Google Speech API error: {e}")
        voice.speak("Sorry, network error occurred.")
        return False
    except Exception as e:
        print(f"✗ Speech recognition failed: {e}")
        return False

    print("\n" + "="*60)
    print("  Voice I/O Test Passed")
    print("="*60)
    return True


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    success = test_voice_io()
    sys.exit(0 if success else 1)
