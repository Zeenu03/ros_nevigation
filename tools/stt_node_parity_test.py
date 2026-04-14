#!/usr/bin/env python3
"""
Standalone STT parity test for Windows/Linux.

This script mirrors the speech-to-text logic used in:
- semantic_mapping_node.py
- llm_nav_node.py

It does not require ROS2 and is intended to validate microphone + STT backend behavior.
"""

import os
import tempfile

import speech_recognition as sr

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None


def init_stt_backend():
    """Initialize speech-to-text backend (Whisper preferred)."""
    requested_engine = os.environ.get(
        'SEMANTIC_STT_ENGINE', 'whisper'
    ).strip().lower()

    whisper_model_name = os.environ.get(
        'SEMANTIC_WHISPER_MODEL', 'small'
    )
    whisper_device = os.environ.get(
        'SEMANTIC_WHISPER_DEVICE', 'cpu'
    )
    whisper_compute_type = os.environ.get(
        'SEMANTIC_WHISPER_COMPUTE_TYPE', 'int8'
    )

    if requested_engine == 'whisper':
        if WhisperModel is None:
            print('Whisper requested but faster-whisper is not installed.')
            print('Falling back to Google STT.')
            return 'google', None

        try:
            whisper_model = WhisperModel(
                whisper_model_name,
                device=whisper_device,
                compute_type=whisper_compute_type
            )
            print(
                'Using STT backend: '
                f'whisper ({whisper_model_name}, '
                f'{whisper_device}, {whisper_compute_type})'
            )
            return 'whisper', whisper_model
        except Exception as exc:
            print(f'Failed to load Whisper model: {exc}')
            print('Falling back to Google STT.')
            return 'google', None

    if requested_engine == 'google':
        print('Using STT backend: google')
        return 'google', None

    print(
        f'Unknown SEMANTIC_STT_ENGINE="{requested_engine}". '
        'Using Google STT.'
    )
    return 'google', None


def transcribe_audio(audio, recognizer, stt_engine, whisper_model):
    """Transcribe speech exactly like the nodes."""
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
            transcript = ' '.join(
                segment.text.strip() for segment in segments
            ).strip()
            return transcript
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

    return recognizer.recognize_google(audio)


def main():
    print('=' * 60)
    print('Node-Parity STT Test')
    print('=' * 60)

    recognizer = sr.Recognizer()

    try:
        microphones = sr.Microphone.list_microphone_names()
    except Exception as exc:
        print(f'Failed to list microphones: {exc}')
        return 1

    if not microphones:
        print('No microphones detected.')
        return 1

    print('Detected microphones:')
    for index, name in enumerate(microphones):
        print(f'  [{index}] {name}')

    mic_index_env = os.environ.get('SEMANTIC_MIC_INDEX')
    mic_index = None
    if mic_index_env is not None:
        try:
            mic_index = int(mic_index_env)
        except ValueError:
            print('SEMANTIC_MIC_INDEX must be an integer. Using default mic.')

    stt_engine, whisper_model = init_stt_backend()

    print('-' * 60)
    print('Speak after the prompt.')
    print('Capture settings: timeout=8s, phrase_time_limit=8s')
    print('-' * 60)

    try:
        with sr.Microphone(device_index=mic_index) as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            audio = recognizer.listen(
                source,
                timeout=8,
                phrase_time_limit=8
            )

        text = transcribe_audio(
            audio,
            recognizer,
            stt_engine,
            whisper_model
        )

        if not text:
            print('Transcription completed, but text is empty.')
            return 2

        print('Transcription successful:')
        print(text)
        return 0

    except sr.WaitTimeoutError:
        print('Timeout: no speech detected within 8 seconds.')
        return 2
    except sr.UnknownValueError:
        print('STT could not understand audio.')
        return 2
    except sr.RequestError as exc:
        print(f'Google STT request error: {exc}')
        return 2
    except Exception as exc:
        print(f'STT test failed: {exc}')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
