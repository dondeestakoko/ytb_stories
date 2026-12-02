import asyncio
from dataclasses import dataclass
from pathlib import Path
import subprocess
from typing import List
import wave
import edge_tts
import imageio_ffmpeg
import numpy as np

from src.config import (
    AUDIO_DIR,
    OUTPUT_DIR,
    TTS_RATE,
    TTS_VOICE,
    TTS_VOICE_HERO,
    TTS_VOICE_SIDEKICK,
)
from src.story_generator import DialogueLine, StoryPackage, StoryScene

TARGET_SR = 44100


@dataclass
class SubtitleCue:
    start: float  # Seconds relative to the scene start
    end: float    # Seconds relative to the scene start
    text: str
    speaker: str = "narrator"       # "narrator" | "hero" | "sidekick"
    speaker_name: str = ""          # e.g., "Zippy", "Barnaby", or "" for narrator


@dataclass
class SceneAudioResult:
    scene_number: int
    audio_path: Path
    duration: float
    subtitles: List[SubtitleCue]


def _format_srt_timestamp(seconds: float) -> str:
    """Converts float seconds into SRT timestamp format HH:MM:SS,mmm."""
    millis = int(round(seconds * 1000))
    hours, rem = divmod(millis, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _build_proportional_subtitles(
    text: str,
    duration: float,
    speaker: str,
    speaker_name: str,
    offset: float = 0.0,
    words_per_cue: int = 7,
) -> List[SubtitleCue]:
    """Splits a dialogue line into readable phrases timed proportionally to character length."""
    words = text.strip().split()
    if not words:
        return []

    chunks: List[str] = []
    for i in range(0, len(words), words_per_cue):
        chunks.append(" ".join(words[i : i + words_per_cue]))

    total_chars = sum(max(len(c), 1) for c in chunks)
    cues: List[SubtitleCue] = []
    cursor = offset
    for chunk in chunks:
        weight = max(len(chunk), 1) / total_chars
        chunk_dur = duration * weight
        cues.append(
            SubtitleCue(
                start=cursor,
                end=min(offset + duration, cursor + chunk_dur),
                text=chunk,
                speaker=speaker,
                speaker_name=speaker_name,
            )
        )
        cursor += chunk_dur
    return cues


def _voice_profile_for_line(line: DialogueLine) -> tuple[str, str, str]:
    """
    Returns (voice_name, rate_str, pitch_str) tuned for expressive Disney/Looney-Tunes
    multi-character voice acting via 100% free Edge Neural TTS.
    """
    emotion = line.emotion

    if line.speaker == "hero":
        voice = TTS_VOICE_HERO
        rate_map = {
            "excited": "+10%",
            "funny": "+8%",
            "surprised": "+12%",
            "curious": "+5%",
            "proud": "+6%",
            "dramatic": "+2%",
        }
        pitch_map = {
            "excited": "+8Hz",
            "funny": "+6Hz",
            "surprised": "+12Hz",
            "curious": "+5Hz",
            "proud": "+6Hz",
            "dramatic": "+2Hz",
        }
        return voice, rate_map.get(emotion, "+6%"), pitch_map.get(emotion, "+6Hz")

    if line.speaker == "sidekick":
        voice = TTS_VOICE_SIDEKICK
        rate_map = {
            "excited": "+10%",
            "funny": "+8%",
            "surprised": "+11%",
            "curious": "+4%",
            "proud": "+6%",
            "dramatic": "+0%",
        }
        pitch_map = {
            "excited": "+10Hz",
            "funny": "+8Hz",
            "surprised": "+14Hz",
            "curious": "+4Hz",
            "proud": "+6Hz",
            "dramatic": "-4Hz",
        }
        return voice, rate_map.get(emotion, "+8%"), pitch_map.get(emotion, "+6Hz")

    # Playful theatrical Disney narrator
    voice = TTS_VOICE
    rate_map = {
        "excited": "+8%",
        "funny": "+6%",
        "surprised": "+8%",
        "curious": "+2%",
        "proud": "+4%",
        "dramatic": "+0%",
    }
    pitch_map = {
        "excited": "+4Hz",
        "funny": "+3Hz",
        "surprised": "+6Hz",
        "curious": "+2Hz",
        "proud": "+3Hz",
        "dramatic": "-2Hz",
    }
    return voice, rate_map.get(emotion, TTS_RATE or "+4%"), pitch_map.get(emotion, "+2Hz")


def _read_audio_as_mono_float32(path: Path) -> tuple[np.ndarray, float]:
    """Decodes an MP3/WAV clip via bundled FFmpeg into a normalized 44.1kHz mono float32 array."""
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(path),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ac",
            "1",
            "-ar",
            str(TARGET_SR),
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    pcm = np.frombuffer(proc.stdout, dtype=np.int16)
    mono = pcm.astype(np.float32) / 32768.0
    peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
    if peak > 1e-4:
        # Gentle per-line loudness normalization so all 3 cartoon voices sit evenly in the mix
        mono = mono * min(0.88 / peak, 2.2)
    return mono, len(mono) / float(TARGET_SR)


def _write_mono_wav(path: Path, samples: np.ndarray, sr: int = TARGET_SR) -> None:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


async def _synthesize_line_mp3(
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    out_path: Path,
) -> List[tuple[float, float, str]]:
    """Synthesizes a single dialogue line with Edge-TTS and returns WordBoundary events."""
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
    word_events: List[tuple[float, float, str]] = []
    with open(out_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start_sec = chunk["offset"] / 10_000_000.0
                dur_sec = chunk["duration"] / 10_000_000.0
                word_events.append((start_sec, start_sec + dur_sec, chunk["text"]))
    return word_events


async def _synthesize_scene_async(
    story_pkg: StoryPackage,
    scene: StoryScene,
    lang: str = "en",
) -> SceneAudioResult:
    """
    Synthesizes every character line in `scene.dialogue` with its own distinct cartoon voice,
    stitches them with snappy 0.14s comedic pauses into a scene WAV, and tracks speaker-tagged subtitles.
    """
    scene_wav_path = AUDIO_DIR / f"scene_{scene.scene_number}_{lang}.wav"
    pause_sec = 0.14
    pause_samples = np.zeros(int(TARGET_SR * pause_sec), dtype=np.float32)
    lead_in_sec = 0.12
    lead_out_sec = 0.22

    audio_segments: List[np.ndarray] = [np.zeros(int(TARGET_SR * lead_in_sec), dtype=np.float32)]
    all_cues: List[SubtitleCue] = []
    cursor_sec = lead_in_sec

    for idx, line in enumerate(scene.dialogue):
        clean_text = line.text.strip()
        if not clean_text:
            continue

        voice, rate, pitch = _voice_profile_for_line(line)
        speaker_name = (
            story_pkg.hero_name
            if line.speaker == "hero"
            else story_pkg.sidekick_name
            if line.speaker == "sidekick"
            else ""
        )

        tmp_mp3 = AUDIO_DIR / f"scene_{scene.scene_number}_line_{idx}_{lang}.mp3"
        word_events = await _synthesize_line_mp3(
            text=clean_text,
            voice=voice,
            rate=rate,
            pitch=pitch,
            out_path=tmp_mp3,
        )

        samples, line_dur = _read_audio_as_mono_float32(tmp_mp3)
        audio_segments.append(samples)

        # Group words into punchy readable cartoon subtitle cues (up to 7 words)
        if word_events:
            group_size = 7
            for i in range(0, len(word_events), group_size):
                group = word_events[i : i + group_size]
                start_t = cursor_sec + group[0][0]
                end_t = cursor_sec + group[-1][1]
                if i + group_size < len(word_events):
                    end_t = max(end_t, cursor_sec + word_events[i + group_size][0] - 0.04)
                else:
                    end_t = max(end_t, cursor_sec + line_dur - 0.05)
                phrase = " ".join(w[2] for w in group)
                all_cues.append(
                    SubtitleCue(
                        start=start_t,
                        end=min(end_t, cursor_sec + line_dur),
                        text=phrase,
                        speaker=line.speaker,
                        speaker_name=speaker_name,
                    )
                )
        else:
            all_cues.extend(
                _build_proportional_subtitles(
                    text=clean_text,
                    duration=line_dur,
                    speaker=line.speaker,
                    speaker_name=speaker_name,
                    offset=cursor_sec,
                    words_per_cue=7,
                )
            )

        cursor_sec += line_dur
        if idx < len(scene.dialogue) - 1:
            audio_segments.append(pause_samples)
            cursor_sec += pause_sec

    audio_segments.append(np.zeros(int(TARGET_SR * lead_out_sec), dtype=np.float32))
    full_scene_audio = np.concatenate(audio_segments)
    _write_mono_wav(scene_wav_path, full_scene_audio, sr=TARGET_SR)
    exact_duration = len(full_scene_audio) / float(TARGET_SR)

    return SceneAudioResult(
        scene_number=scene.scene_number,
        audio_path=scene_wav_path,
        duration=exact_duration,
        subtitles=all_cues,
    )


async def _generate_all_audio_async(
    story_pkg: StoryPackage,
    lang: str = "en",
) -> List[SceneAudioResult]:
    results: List[SceneAudioResult] = []
    for scene in story_pkg.scenes:
        res = await _synthesize_scene_async(story_pkg=story_pkg, scene=scene, lang=lang)
        speakers = ", ".join(d.speaker for d in scene.dialogue)
        print(
            f"      [{lang.upper()}] Scene {scene.scene_number} cartoon audio: {res.duration:.2f}s "
            f"(cast: {speakers} | sfx: {scene.sfx}) -> {res.audio_path.name}"
        )
        results.append(res)
    return results


def generate_narration_and_subtitles(
    story_pkg: StoryPackage,
    lang: str = "en",
) -> tuple[List[SceneAudioResult], Path]:
    """Synthesizes multi-character Disney cartoon voices with edge-tts and writes an .srt file."""
    print(
        f"[3/5] Synthesizing [{lang.upper()}] multi-character cartoon voices "
        f"(Narrator={TTS_VOICE}, Hero={TTS_VOICE_HERO}, Sidekick={TTS_VOICE_SIDEKICK})..."
    )
    scene_audios = asyncio.run(_generate_all_audio_async(story_pkg, lang=lang))

    srt_filename = "subtitles.srt" if lang == "en" else f"subtitles_{lang}.srt"
    srt_path = OUTPUT_DIR / srt_filename
    srt_lines: List[str] = []
    cue_index = 1
    global_offset = 0.0

    for scene_audio in scene_audios:
        for cue in scene_audio.subtitles:
            abs_start = global_offset + cue.start
            abs_end = global_offset + cue.end
            prefix = f"{cue.speaker_name}: " if cue.speaker_name else ""
            srt_lines.append(str(cue_index))
            srt_lines.append(f"{_format_srt_timestamp(abs_start)} --> {_format_srt_timestamp(abs_end)}")
            srt_lines.append(f"{prefix}{cue.text}")
            srt_lines.append("")
            cue_index += 1
        global_offset += scene_audio.duration

    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
    total_duration = sum(s.duration for s in scene_audios)
    print(f"      [{lang.upper()}] Total cartoon episode duration: {total_duration:.2f}s | SRT saved to {srt_path}")
    return scene_audios, srt_path
