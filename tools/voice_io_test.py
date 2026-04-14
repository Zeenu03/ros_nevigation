#!/usr/bin/env python3
"""
Standalone voice input/output test script (Windows & Linux).
Tests microphone capture, speech-to-text, and text-to-speech.

Usage:
  python voice_io_test.py
"""

import sys
import os
import tempfile
import speech_recognition as sr
import pyttsx3

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None


def init_stt_backend():
    """Initialize selected STT backend, preferring Whisper."""
    requested_engine = os.environ.get(
        'SEMANTIC_STT_ENGINE', 'whisper'
    ).strip().lower()

    if requested_engine == 'whisper' and WhisperModel is not None:
        model_name = os.environ.get('SEMANTIC_WHISPER_MODEL', 'small')
        device = os.environ.get('SEMANTIC_WHISPER_DEVICE', 'cpu')
        compute_type = os.environ.get(
            'SEMANTIC_WHISPER_COMPUTE_TYPE', 'int8'
        )
        try:
            model = WhisperModel(
                model_name,
                device=device,
                compute_type=compute_type
            )
            print(
                '✓ STT backend: '
                f'Whisper ({model_name}, {device}, {compute_type})'
            )
            return 'whisper', model
        except Exception as e:
            print(
                f'! Whisper init failed ({e}). '
                'Falling back to Google STT.'
            )

    if requested_engine == 'whisper' and WhisperModel is None:
        print('! faster-whisper not installed. Falling back to Google STT.')

    print('✓ STT backend: Google via speech_recognition')
    return 'google', None


def transcribe_audio(audio, stt_engine, whisper_model):
    """Transcribe speech using Whisper or Google backend."""
    if stt_engine == 'whisper' and whisper_model is not None:
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                suffix='.wav',
                delete=False
            ) as tmp_file:
                tmp_file.write(audio.get_wav_data())
                tmp_path = tmp_file.name

            language = os.environ.get('SEMANTIC_STT_LANGUAGE')
            segments, _ = whisper_model.transcribe(
                tmp_path,
                beam_size=1,
                vad_filter=True,
                language=language if language else None
            )
            return ' '.join(
                segment.text.strip() for segment in segments
            ).strip()
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

    return sr.Recognizer().recognize_google(audio)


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

    stt_engine, whisper_model = init_stt_backend()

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

        print(f"Recognizing speech with {stt_engine} backend...")
        text = transcribe_audio(audio, stt_engine, whisper_model)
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
