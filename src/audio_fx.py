"""
100% Copyright-Free Procedural Cartoon Music & Sound Effects Synthesizer.
Generates bouncy Disney/Pixar-inspired xylophone/marimba background music
and classic cartoon sound effects (boing, pop, whoosh, ding, giggle, tada, splash)
purely in NumPy + standard-library `wave` (zero external assets or licensing fees).
"""
from pathlib import Path
import wave
import numpy as np

SAMPLE_RATE = 44100


def _write_wav(path: Path, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> Path:
    """Writes a float32 [-1.0, 1.0] mono or stereo array to a 16-bit PCM WAV file."""
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    channels = 1 if pcm.ndim == 1 else pcm.shape[1]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def _note_freq(midi_note: int) -> float:
    return 440.0 * (2.0 ** ((midi_note - 69) / 12.0))


def _marimba_tone(freq: float, dur: float, sr: int = SAMPLE_RATE, amp: float = 0.35) -> np.ndarray:
    """Warm wooden marimba / xylophone pluck with bright cartoon overtone."""
    n = int(sr * dur)
    if n <= 0:
        return np.zeros(0, dtype=np.float32)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    attack = np.minimum(t / 0.008, 1.0)
    decay = np.exp(-t * 6.5)
    body = (
        0.72 * np.sin(2.0 * np.pi * freq * t)
        + 0.22 * np.sin(2.0 * np.pi * (freq * 4.0) * t) * np.exp(-t * 18.0)
        + 0.10 * np.sin(2.0 * np.pi * (freq * 2.0) * t) * np.exp(-t * 10.0)
    )
    return (amp * attack * decay * body).astype(np.float32)


def _pizzicato_bass(freq: float, dur: float, sr: int = SAMPLE_RATE, amp: float = 0.28) -> np.ndarray:
    """Bouncy cartoon pizzicato upright bass pluck."""
    n = int(sr * dur)
    if n <= 0:
        return np.zeros(0, dtype=np.float32)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    attack = np.minimum(t / 0.006, 1.0)
    decay = np.exp(-t * 9.0)
    sig = (
        0.80 * np.sin(2.0 * np.pi * freq * t)
        + 0.20 * np.sin(2.0 * np.pi * (freq * 2.0) * t) * np.exp(-t * 14.0)
    )
    return (amp * attack * decay * sig).astype(np.float32)


def _soft_shaker(dur: float, sr: int = SAMPLE_RATE, amp: float = 0.035) -> np.ndarray:
    """Gentle brushed percussion tick for playful cartoon rhythm."""
    n = int(sr * dur)
    if n <= 0:
        return np.zeros(0, dtype=np.float32)
    rng = np.random.default_rng(1234)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    noise = rng.standard_normal(n).astype(np.float32)
    # High-pass feel via first difference
    hp = np.diff(noise, prepend=0.0)
    env = np.exp(-t * 48.0)
    return (amp * env * hp).astype(np.float32)


def generate_cartoon_bgm(output_path: Path, duration: float, volume: float = 0.14) -> Path:
    """
    Generates a cheerful, bouncy Disney/Pixar-inspired C-major marimba + pizzicato
    cartoon score lasting `duration` seconds, faded smoothly at start and end.
    """
    total_samples = int(SAMPLE_RATE * max(duration, 1.0))
    buf = np.zeros(total_samples, dtype=np.float32)

    bpm = 124.0
    beat = 60.0 / bpm  # ~0.484s per beat
    half_beat = beat * 0.5

    # Playful 16-beat (4-bar) cartoon melody loop (MIDI notes, None = rest)
    # Bright major-key bounce reminiscent of classic cartoon adventure underscores
    melody_pattern = [
        (0.0, 72, 0.35), (0.5, 76, 0.30), (1.0, 79, 0.35), (1.5, 81, 0.28),
        (2.0, 79, 0.35), (2.5, 76, 0.30), (3.0, 74, 0.42),
        (4.0, 74, 0.35), (4.5, 77, 0.30), (5.0, 81, 0.35), (5.5, 79, 0.28),
        (6.0, 77, 0.35), (6.5, 74, 0.30), (7.0, 76, 0.42),
        (8.0, 72, 0.35), (8.5, 76, 0.30), (9.0, 79, 0.35), (9.5, 84, 0.35),
        (10.0, 81, 0.35), (10.5, 79, 0.30), (11.0, 77, 0.42),
        (12.0, 76, 0.32), (12.5, 79, 0.32), (13.0, 81, 0.32), (13.5, 79, 0.28),
        (14.0, 74, 0.32), (14.5, 76, 0.30), (15.0, 72, 0.48),
    ]

    # Bouncy oom-pah pizzicato bass line (C - G - F - G)
    bass_pattern = [
        (0.0, 48), (1.0, 55), (2.0, 48), (3.0, 55),
        (4.0, 50), (5.0, 55), (6.0, 50), (7.0, 55),
        (8.0, 48), (9.0, 55), (10.0, 53), (11.0, 57),
        (12.0, 55), (13.0, 59), (14.0, 55), (15.0, 48),
    ]

    # Soft staccato chord pops on off-beats
    chord_pattern = [
        (0.5, [64, 67]), (2.5, [64, 67]),
        (4.5, [65, 69]), (6.5, [62, 67]),
        (8.5, [64, 67]), (10.5, [65, 69]),
        (12.5, [62, 67]), (14.5, [64, 67]),
    ]

    loop_beats = 16.0
    loop_sec = loop_beats * beat
    num_loops = int(np.ceil(duration / loop_sec)) + 1

    for loop_idx in range(num_loops):
        t_offset = loop_idx * loop_sec
        if t_offset >= duration:
            break

        for b_pos, midi_n, note_dur in melody_pattern:
            start = int((t_offset + b_pos * beat) * SAMPLE_RATE)
            if start >= total_samples:
                continue
            tone = _marimba_tone(_note_freq(midi_n), note_dur, amp=0.30)
            end = min(start + len(tone), total_samples)
            buf[start:end] += tone[: end - start]

        for b_pos, midi_n in bass_pattern:
            start = int((t_offset + b_pos * beat) * SAMPLE_RATE)
            if start >= total_samples:
                continue
            tone = _pizzicato_bass(_note_freq(midi_n), 0.36, amp=0.32)
            end = min(start + len(tone), total_samples)
            buf[start:end] += tone[: end - start]

        for b_pos, notes in chord_pattern:
            start = int((t_offset + b_pos * beat) * SAMPLE_RATE)
            if start >= total_samples:
                continue
            for midi_n in notes:
                tone = _marimba_tone(_note_freq(midi_n), 0.16, amp=0.10)
                end = min(start + len(tone), total_samples)
                buf[start:end] += tone[: end - start]

        for b_idx in range(16):
            start = int((t_offset + (b_idx + 0.5) * beat) * SAMPLE_RATE)
            if start >= total_samples:
                continue
            tick = _soft_shaker(half_beat * 0.4, amp=0.04)
            end = min(start + len(tick), total_samples)
            buf[start:end] += tick[: end - start]

    # Normalize & scale to target background volume with gentle fade-in / fade-out
    peak = float(np.max(np.abs(buf)))
    if peak > 1e-6:
        buf = (buf / peak) * volume

    fade_in = min(int(0.8 * SAMPLE_RATE), total_samples // 4)
    fade_out = min(int(1.6 * SAMPLE_RATE), total_samples // 4)
    if fade_in > 0:
        buf[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
    if fade_out > 0:
        buf[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)

    return _write_wav(output_path, buf)


def generate_cartoon_sfx(sfx_name: str, output_path: Path, volume: float = 0.42) -> Path | None:
    """
    Synthesizes a classic cartoon sound effect WAV for the given cue name:
    `boing`, `pop`, `whoosh`, `ding`, `giggle`, `tada`, `splash`.
    """
    name = (sfx_name or "none").strip().lower()
    if name in ("none", ""):
        return None

    sr = SAMPLE_RATE

    if name == "boing":
        dur = 0.52
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        # Classic springy pitch glide + rapid vibrato wobble
        freq = 160.0 + 360.0 * (1.0 - np.exp(-t * 9.0)) + 48.0 * np.sin(2.0 * np.pi * 19.0 * t) * np.exp(-t * 2.5)
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        env = np.minimum(t / 0.01, 1.0) * np.exp(-t * 5.0)
        sig = np.sin(phase) * env + 0.25 * np.sin(2.0 * phase) * env

    elif name == "pop":
        dur = 0.18
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        freq = 220.0 + 780.0 * np.exp(-t * 26.0)
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        env = np.minimum(t / 0.004, 1.0) * np.exp(-t * 24.0)
        sig = np.sin(phase) * env

    elif name == "whoosh":
        dur = 0.36
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(77)
        noise = rng.standard_normal(n).astype(np.float32)
        # Smooth moving-average band shaping + whistle sweep
        kernel = np.ones(18, dtype=np.float32) / 18.0
        soft_noise = np.convolve(noise, kernel, mode="same")
        env = np.sin(np.pi * (t / dur)) ** 1.6
        sweep_freq = 320.0 + 620.0 * np.sin(np.pi * (t / dur))
        sweep = 0.25 * np.sin(2.0 * np.pi * np.cumsum(sweep_freq) / sr)
        sig = (soft_noise * 0.85 + sweep) * env

    elif name == "ding":
        # Bright "Aha!" lightbulb bell chime (E6 + B6 shimmer)
        dur = 0.72
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        attack = np.minimum(t / 0.005, 1.0)
        sig = attack * (
            0.65 * np.sin(2.0 * np.pi * 1318.5 * t) * np.exp(-t * 5.5)
            + 0.35 * np.sin(2.0 * np.pi * 2637.0 * t) * np.exp(-t * 8.5)
            + 0.20 * np.sin(2.0 * np.pi * 3951.0 * t) * np.exp(-t * 12.0)
        )

    elif name == "giggle":
        # Playful rising cartoon xylophone sparkle arpeggio
        dur = 0.55
        n = int(sr * dur)
        sig = np.zeros(n, dtype=np.float32)
        for idx, midi_n in enumerate([72, 76, 79, 84, 88]):
            start = int(idx * 0.075 * sr)
            tone = _marimba_tone(_note_freq(midi_n), 0.18, amp=0.55)
            end = min(start + len(tone), n)
            sig[start:end] += tone[: end - start]

    elif name == "tada":
        # Joyful Disney-style major chord fanfare (C5 - E5 - G5 - C6!)
        dur = 0.95
        n = int(sr * dur)
        sig = np.zeros(n, dtype=np.float32)
        hits = [(0.00, [60, 64, 67], 0.20, 0.32), (0.18, [60, 64, 67, 72, 76], 0.75, 0.38)]
        for onset, notes, ndur, namp in hits:
            start = int(onset * sr)
            for midi_n in notes:
                tone = _marimba_tone(_note_freq(midi_n), ndur, amp=namp)
                end = min(start + len(tone), n)
                sig[start:end] += tone[: end - start]

    elif name == "splash":
        dur = 0.48
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(99)
        noise = rng.standard_normal(n).astype(np.float32)
        kernel = np.ones(8, dtype=np.float32) / 8.0
        filtered = np.convolve(noise, kernel, mode="same")
        env = np.minimum(t / 0.02, 1.0) * np.exp(-t * 7.5)
        # Add bubbly water plinks
        bubbles = np.zeros(n, dtype=np.float32)
        for idx, (onset, base_f) in enumerate([(0.05, 420.0), (0.14, 610.0), (0.24, 520.0)]):
            st = int(onset * sr)
            bdur = 0.09
            bt = np.linspace(0.0, bdur, int(sr * bdur), endpoint=False, dtype=np.float32)
            bf = base_f + 350.0 * (bt / bdur)
            bwave = 0.45 * np.sin(2.0 * np.pi * np.cumsum(bf) / sr) * np.exp(-bt * 24.0)
            en = min(st + len(bwave), n)
            bubbles[st:en] += bwave[: en - st]
        sig = filtered * env * 0.7 + bubbles

    else:
        return None

    peak = float(np.max(np.abs(sig)))
    if peak > 1e-6:
        sig = (sig / peak) * volume
    return _write_wav(output_path, sig)
