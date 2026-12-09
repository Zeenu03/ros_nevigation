#!/usr/bin/env python3
"""
Standalone STT test for Windows/Linux (no ROS required).

Uses the same voice_io_pkg.VoiceIO code as semantic_mapping_node and
llm_nav_node, so the behaviour matches the nodes exactly.

Usage:
  python tools/stt_node_parity_test.py               # speak into the mic
  python tools/stt_node_parity_test.py --wav a.wav   # transcribe a file
"""

import argparse
import logging
import os
import sys

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 '..', 'src', 'voice_io_pkg')
)

import speech_recognition as sr  # noqa: E402

from voice_io_pkg import voice_io  # noqa: E402
from voice_io_pkg.voice_io import VoiceIO  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--wav', help='transcribe this WAV file instead of the microphone'
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format='%(message)s')

    print('=' * 60)
    print('Node-Parity STT Test')
    print('=' * 60)

    voice = VoiceIO(enabled=False)
    voice.init_stt_backend()
    print(f'Using STT backend: {voice.describe_stt_backend()}')

    try:
        if args.wav:
            print(f'Transcribing file: {args.wav}')
            text = voice.transcribe_file(args.wav)
        else:
            try:
                microphones = voice.list_microphones()
            except Exception as exc:
                print(f'Failed to list microphones: {exc}')
                return 1
            if not microphones:
                print('No microphones detected.')
                return 1

            print('Detected microphones:')
            for index, name in enumerate(microphones):
                print(f'  [{index}] {name}')

            voice.init_microphone()
            print('-' * 60)
            print('Speak after the prompt.')
            print(
                f'Capture settings: ambient={voice_io.AMBIENT_NOISE_DURATION}s, '
                f'timeout={voice_io.LISTEN_TIMEOUT}s, '
                f'phrase_time_limit={voice_io.PHRASE_TIME_LIMIT}s'
            )
            print('-' * 60)
            text = voice.listen()

        if not text:
            print('Transcription completed, but text is empty.')
            return 2

        print('Transcription successful:')
        print(text)
        return 0

    except sr.WaitTimeoutError:
        print(f'Timeout: no speech detected within '
              f'{voice_io.LISTEN_TIMEOUT} seconds.')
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
