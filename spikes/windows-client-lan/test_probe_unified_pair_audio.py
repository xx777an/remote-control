import array
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

from probe_unified_pair_audio import (pcm_summary, write_tone, choose_frequencies, config_for_audio,
                                      ogg_prefix, read_log_command, scratch)


class AudioFixture(unittest.TestCase):
    def test_ai9_uses_its_existing_strict_ssh_identity(self):
        env = dict(os.environ, RTC_TRIAL_PEER_NAME='AI9H365-880M', RTC_TRIAL_PEER_IP='192.168.6.4')
        cmd = [sys.executable, '-B', '-c',
               'from stage_pair_trial import PEER_NAME, DEST, SSH_OPTS; '
               'assert PEER_NAME == "ai9h365-880m" and DEST.endswith("@192.168.6.4"); '
               'assert "StrictHostKeyChecking=yes" in SSH_OPTS and "IdentitiesOnly=yes" in SSH_OPTS; '
               'assert SSH_OPTS[SSH_OPTS.index("-i") + 1].endswith("id_ed25519_remote"); '
               'assert not any("192.168.6.153" in x for x in SSH_OPTS)']
        results = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(results.returncode, 0, results.stderr)
        unsafe = subprocess.run(cmd, env=dict(env, RTC_TRIAL_PEER_IP='192.168.6.3'),
                                capture_output=True, text=True, timeout=10)
        self.assertIn('must not be 147', unsafe.stderr)

    def test_known_stereo_passes_but_silence_and_swapped_channels_fail(self):
        with tempfile.TemporaryDirectory() as name:
            target = Path(name) / 'test.wav'
            hz = choose_frequencies('local')
            write_tone(target, hz)
            with wave.open(str(target), 'rb') as source:
                self.assertEqual((source.getnchannels(), source.getsampwidth(), source.getframerate()), (2, 2, 48000))
                pcm = source.readframes(source.getnframes())
            stats = pcm_summary(pcm, hz)
            self.assertGreaterEqual(stats['matched_windows'], 8)
            samples = array.array('h', pcm)
            self.assertLessEqual(max(map(abs, samples)), 1200)
            swapped = samples[:]
            swapped[::2], swapped[1::2] = samples[1::2], samples[::2]
            self.assertEqual(pcm_summary(swapped.tobytes(), hz)['matched_windows'], 0)
            self.assertEqual(pcm_summary(bytes(len(pcm)), hz)['matched_windows'], 0)
            self.assertEqual(pcm_summary(pcm, choose_frequencies('peer'))['matched_windows'], 0)

    def test_settings_allow_only_isolated_audio_attachment(self):
        cfg = dict(channels=None, clipboard=True, audio=False, drop=True, device_code='123456789')
        patched = config_for_audio(cfg)
        self.assertIsNone(cfg['channels'])
        self.assertFalse(patched['clipboard'])
        self.assertFalse(patched['drop'])
        self.assertTrue(patched['audio'])
        self.assertEqual(set(patched['channels']), {'http', 'input', 'cursor'})
        self.assertEqual(patched['device_code'], cfg['device_code'])

    def test_opus_prefix_rejects_short_or_non_stereo_header(self):
        def page(payload):
            return b'OggS' + bytes(22) + bytes((1, len(payload))) + payload

        self.assertIsNone(ogg_prefix(page(b'OpusHead' + bytes(11))[:-1]))
        for payload in (b'OpusHead', b'OpusHead' + bytes((1, 1)) + bytes(9)):
            with self.assertRaisesRegex(RuntimeError, 'Opus'):
                ogg_prefix(page(payload))

    @unittest.skipUnless(os.name == 'nt', 'PowerShell is a Windows dependency')
    def test_powershell_poll_reads_utf8_log_with_a_live_writer(self):
        from stage_pair_trial import ps

        with scratch() as name:
            log = Path(name) / 'qa log.txt'
            with log.open('w', encoding='utf-8') as writer:
                writer.write('音频证据' + chr(10))
                writer.flush()
                self.assertEqual(ps(read_log_command(log)), '音频证据')


if __name__ == '__main__':
    unittest.main()
