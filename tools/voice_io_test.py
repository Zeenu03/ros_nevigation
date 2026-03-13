#!/usr/bin/env python3
"""
Standalone voice input/output test script (Windows & Linux).
Tests microphone capture, speech-to-text, and text-to-speech.

Usage:
  python voice_io_test.py
"""

import sys
import speech_recognition as sr
import pyttsx3


def test_voice_io():
    """Run interactive voice I/O test."""
    print("="*60)
    print("  Voice I/O Test")
    print("="*60)

    # Initialize TTS engine
    try:
        tts = pyttsx3.init()
        tts.setProperty('rate', 170)
        print("✓ Text-to-speech engine initialized")
    except Exception as e:
        print(f"✗ TTS initialization failed: {e}")
        return False

    # Initialize recognizer
    try:
        recognizer = sr.Recognizer()
        print("✓ Speech recognizer initialized")
    except Exception as e:
        print(f"✗ Recognizer initialization failed: {e}")
        return False

    # List microphones
    try:
        mics = sr.Microphone.list_microphone_names()
        print(f"✓ Found {len(mics)} microphone(s):")
        for i, mic in enumerate(mics):
            print(f"    [{i}] {mic}")
    except Exception as e:
        print(f"✗ Microphone enumeration failed: {e}")
        return False

    # Test TTS
    print("\n--- Testing Text-to-Speech ---")
    try:
        msg = "Voice test started. Please say something after this message."
        print(f"Speaking: '{msg}'")
        tts.say(msg)
        tts.runAndWait()
        print("✓ TTS playback successful")
    except Exception as e:
        print(f"✗ TTS playback failed: {e}")
        return False

    # Test speech recognition
    print("\n--- Testing Speech Recognition ---")
    try:
        with sr.Microphone() as source:
            print("Listening (8 second timeout)...")
            recognizer.adjust_for_ambient_noise(source, duration=1)
            audio = recognizer.listen(source, timeout=8, phrase_time_limit=8)
            print("Processing audio...")

        print("Recognizing speech with Google API...")
        text = recognizer.recognize_google(audio)
        print(f"✓ You said: '{text}'")

        # Echo back
        echo_msg = f"I heard: {text}"
        print(f"Speaking: '{echo_msg}'")
        tts.say(echo_msg)
        tts.runAndWait()
        print("✓ Echo playback successful")

    except sr.UnknownValueError:
        print("✗ Could not understand audio")
        tts.say("Sorry, I could not understand your speech.")
        tts.runAndWait()
        return False
    except sr.RequestError as e:
        print(f"✗ Google Speech API error: {e}")
        tts.say("Sorry, network error occurred.")
        tts.runAndWait()
        return False
    except Exception as e:
        print(f"✗ Speech recognition failed: {e}")
        return False

    print("\n" + "="*60)
    print("  Voice I/O Test Passed")
    print("="*60)
    return True


if __name__ == '__main__':
    success = test_voice_io()
    sys.exit(0 if success else 1)
