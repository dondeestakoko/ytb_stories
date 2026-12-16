import gc
from pathlib import Path
import re
import subprocess
from typing import Dict, List, Tuple
import textwrap
import wave
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from src.audio_fx import SAMPLE_RATE, generate_cartoon_bgm, generate_cartoon_sfx
from src.config import (
    AUDIO_DIR,
    BURN_SUBTITLES,
    ENABLE_BACKGROUND_MUSIC,
    ENABLE_CARTOON_SFX,
    OUTPUT_DIR,
    TIKTOK_SIZE,
    VIDEO_FPS,
    YOUTUBE_SIZE,
    YOUTUBE_UPLOAD_NORMAL,
)
from src.image_generator import SceneImages
from src.story_generator import StoryPackage, StoryScene
from src.tts_generator import SceneAudioResult, SubtitleCue

# Distinct Disney/cartoon speaker palette: (text_fill, badge_fill, badge_text_fill)
SPEAKER_COLORS = {
    "narrator": ((255, 246, 196, 255), (34, 42, 74, 215), (255, 224, 102, 255)),
    "hero": ((255, 255, 255, 255), (22, 134, 217, 230), (255, 255, 255, 255)),
    "sidekick": ((255, 255, 255, 255), (235, 106, 44, 230), (255, 255, 255, 255)),
}


def _load_font(font_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Loads a bold playful sans-serif font across Windows, macOS, and Ubuntu runners."""
    candidate_paths = [
        "C:/Windows/Fonts/comicbd.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    for path in candidate_paths:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=font_size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=font_size)
    except TypeError:
        return ImageFont.load_default()


def _prerender_subtitle_strip(
    cue: SubtitleCue,
    frame_size: Tuple[int, int],
) -> Tuple[int, Image.Image]:
    """
    Pre-renders a vibrant cartoon subtitle strip as a compact RGBA PIL Image
    with speaker color-coding and an optional character name badge pill.
    """
    width, height = frame_size
    is_vertical = height > width
    font_size = 46 if is_vertical else 44
    badge_font_size = 28 if is_vertical else 26
    max_chars_per_line = 25 if is_vertical else 44
    strip_height = 290 if is_vertical else 220
    bottom_margin = 190 if is_vertical else 44

    font = _load_font(font_size)
    badge_font = _load_font(badge_font_size)
    text_fill, pill_fill, _ = SPEAKER_COLORS.get(cue.speaker, SPEAKER_COLORS["narrator"])

    wrapped_lines = textwrap.wrap(cue.text.strip(), width=max_chars_per_line) or [cue.text.strip()]
    multiline_text = "\n".join(wrapped_lines)

    overlay = Image.new("RGBA", (width, strip_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    bbox = draw.multiline_textbbox((0, 0), multiline_text, font=font, align="center", spacing=8)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    pad_x, pad_y = 34, 18
    box_center_y = strip_height // 2 + (14 if cue.speaker_name else 0)
    box_x0 = max(20, (width - text_w) // 2 - pad_x)
    box_y0 = max(36 if cue.speaker_name else 8, box_center_y - text_h // 2 - pad_y)
    box_x1 = min(width - 20, (width + text_w) // 2 + pad_x)
    box_y1 = min(strip_height - 8, box_center_y + text_h // 2 + pad_y)

    draw.rounded_rectangle(
        [box_x0, box_y0, box_x1, box_y1],
        radius=24,
        fill=(18, 22, 38, 198),
        outline=pill_fill,
        width=4,
    )

    if cue.speaker_name:
        badge_label = cue.speaker_name.upper()
        bb = draw.textbbox((0, 0), badge_label, font=badge_font)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        bx0 = (width - bw) // 2 - 18
        bx1 = (width + bw) // 2 + 18
        by1 = box_y0 + 10
        by0 = max(2, by1 - bh - 14)
        draw.rounded_rectangle(
            [bx0, by0, bx1, by1],
            radius=14,
            fill=pill_fill,
            outline=(255, 255, 255, 235),
            width=2,
        )
        draw.text(
            ((width - bw) // 2, by0 + (by1 - by0 - bh) // 2 - bb[1]),
            badge_label,
            font=badge_font,
            fill=(255, 255, 255, 255),
        )

    text_x = (width - text_w) // 2
    text_y = box_y0 + (box_y1 - box_y0 - text_h) // 2 - bbox[1]

    draw.multiline_text(
        (text_x, text_y),
        multiline_text,
        font=font,
        fill=text_fill,
        stroke_width=4,
        stroke_fill=(0, 0, 0, 255),
        align="center",
        spacing=8,
    )

    y_top = max(0, height - strip_height - bottom_margin)
    return y_top, overlay


def _prerender_banner_strip(
    headline: str,
    subline: str,
    frame_size: Tuple[int, int],
    accent_rgba: Tuple[int, int, int, int],
) -> Tuple[int, Image.Image]:
    """
    Pre-renders a clean Disney-style animated banner (opening episode title or closing
    'WHAT DID WE LEARN?' educational takeaway card) as an RGBA PIL Image.
    """
    width, height = frame_size
    is_vertical = height > width
    head_font = _load_font(44 if is_vertical else 48)
    sub_font = _load_font(30 if is_vertical else 30)
    max_chars = 26 if is_vertical else 42

    wrapped_head = "\n".join(textwrap.wrap(headline.strip(), width=max_chars) or [headline.strip()])
    wrapped_sub = "\n".join(textwrap.wrap(subline.strip(), width=max_chars + 10) or [subline.strip()])

    strip_h = 260 if is_vertical else 210
    overlay = Image.new("RGBA", (width, strip_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    hb = draw.multiline_textbbox((0, 0), wrapped_head, font=head_font, align="center", spacing=6)
    sb = draw.multiline_textbbox((0, 0), wrapped_sub, font=sub_font, align="center", spacing=6)
    hw, hh = hb[2] - hb[0], hb[3] - hb[1]
    sw, sh = sb[2] - sb[0], sb[3] - sb[1]

    content_w = max(hw, sw)
    content_h = hh + 14 + sh
    pad_x, pad_y = 42, 22
    bx0 = max(24, (width - content_w) // 2 - pad_x)
    bx1 = min(width - 24, (width + content_w) // 2 + pad_x)
    by0 = max(8, (strip_h - content_h) // 2 - pad_y)
    by1 = min(strip_h - 8, (strip_h + content_h) // 2 + pad_y)

    draw.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=28,
        fill=(18, 28, 62, 215),
        outline=accent_rgba,
        width=5,
    )

    hx = (width - hw) // 2
    hy = by0 + pad_y - hb[1]
    draw.multiline_text(
        (hx, hy),
        wrapped_head,
        font=head_font,
        fill=(255, 226, 78, 255),
        stroke_width=4,
        stroke_fill=(0, 0, 0, 255),
        align="center",
        spacing=6,
    )

    sx = (width - sw) // 2
    sy = hy + hh + 14 - sb[1]
    draw.multiline_text(
        (sx, sy),
        wrapped_sub,
        font=sub_font,
        fill=(255, 255, 255, 255),
        stroke_width=3,
        stroke_fill=(0, 0, 0, 255),
        align="center",
        spacing=6,
    )

    y_top = 150 if is_vertical else 42
    return y_top, overlay


def _paste_rgba_with_opacity(base_rgb: Image.Image, overlay_rgba: Image.Image, y_top: int, opacity: float = 1.0) -> None:
    """Fast native-C Pillow alpha compositing with optional opacity scaling (zero NumPy overhead)."""
    if opacity <= 0.01:
        return
    if opacity >= 0.99:
        base_rgb.paste(overlay_rgba, (0, y_top), overlay_rgba)
    else:
        alpha = overlay_rgba.getchannel("A").point(lambda a: int(a * opacity))
        base_rgb.paste(overlay_rgba, (0, y_top), alpha)


def _read_wav_mono_float32(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
        channels = wf.getnchannels()
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return pcm


def _write_wav_mono_float32(path: Path, samples: np.ndarray, sr: int = SAMPLE_RATE) -> Path:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def _mix_episode_master_audio(
    story_pkg: StoryPackage,
    audio_map: Dict[int, SceneAudioResult],
    output_wav_path: Path,
) -> Path:
    """
    Mixes all scene dialogue WAVs + upbeat Disney-style BGM + cartoon SFX cleanly in NumPy
    with smooth peak normalization so voices remain crystal clear.
    """
    dialogue_chunks: List[np.ndarray] = []
    scene_start_samples: List[Tuple[int, StoryScene]] = []
    cursor_samples = 0

    for scene in story_pkg.scenes:
        sa = audio_map[scene.scene_number]
        chunk = _read_wav_mono_float32(sa.audio_path)
        scene_start_samples.append((cursor_samples, scene))
        dialogue_chunks.append(chunk)
        cursor_samples += len(chunk)

    master = np.concatenate(dialogue_chunks).astype(np.float32)
    total_samples = len(master)
    total_duration = total_samples / float(SAMPLE_RATE)

    if ENABLE_BACKGROUND_MUSIC and total_samples > 0:
        bgm_path = AUDIO_DIR / "cartoon_bgm.wav"
        generate_cartoon_bgm(bgm_path, duration=total_duration, volume=0.11)
        bgm = _read_wav_mono_float32(bgm_path)
        n = min(len(bgm), total_samples)
        master[:n] += bgm[:n]

    if ENABLE_CARTOON_SFX and total_samples > 0:
        for start_idx, scene in scene_start_samples:
            sfx_name = getattr(scene, "sfx", "none")
            if sfx_name and sfx_name != "none":
                sfx_path = AUDIO_DIR / f"sfx_scene_{scene.scene_number}_{sfx_name}.wav"
                created = generate_cartoon_sfx(sfx_name, sfx_path, volume=0.32)
                if created and created.exists():
                    sfx = _read_wav_mono_float32(created)
                    onset = start_idx + int(0.04 * SAMPLE_RATE)
                    end = min(onset + len(sfx), total_samples)
                    if end > onset:
                        master[onset:end] += sfx[: end - onset]

    peak = float(np.max(np.abs(master))) if total_samples > 0 else 0.0
    if peak > 0.96:
        master = master * (0.95 / peak)

    return _write_wav_mono_float32(output_wav_path, master, sr=SAMPLE_RATE)


def _build_motion_filter(
    motion: str,
    width: int,
    height: int,
    n_frames: int,
) -> str:
    """
    Returns an FFmpeg filter expression for crisp, smooth Disney cartoon camera motion
    (`zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `comic_pop`) at `VIDEO_FPS`.
    """
    nf = max(n_frames - 1, 1)
    # Supersample slightly (1.2x) before zoompan so movement is silky smooth without jitter
    sw = int(round(width * 1.20)) // 2 * 2
    sh = int(round(height * 1.20)) // 2 * 2

    if motion == "zoom_out":
        z_expr = f"1.14-0.14*(on/{nf})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_right":
        z_expr = "1.14"
        x_expr = f"(iw-iw/zoom)*(on/{nf})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z_expr = "1.14"
        x_expr = f"(iw-iw/zoom)*(1-on/{nf})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "comic_pop":
        # Fast cartoon pop-in over the first 9 frames (~0.37s), then gentle drift
        z_expr = f"if(lt(on,9),1.0+0.11*(on/9),1.11+0.03*((on-9)/{max(nf - 9, 1)}))"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    else:
        # zoom_in (default)
        z_expr = f"1.0+0.14*(on/{nf})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"

    return (
        f"scale={sw}:{sh}:force_original_aspect_ratio=increase,"
        f"crop={sw}:{sh},"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={n_frames}:s={width}x{height}:fps={VIDEO_FPS},"
        "setsar=1"
    )


def _probe_video_duration(ffmpeg_exe: str, video_path: Path, default: float = 5.0) -> float:
    """Reads an MP4 clip's duration cleanly from ffmpeg stderr without needing ffprobe."""
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-i", str(video_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=15,
        )
        stderr_txt = proc.stderr.decode("utf-8", errors="ignore")
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr_txt)
        if m:
            hrs, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
            dur = hrs * 3600.0 + mins * 60.0 + secs
            if dur > 0.2:
                return dur
    except Exception:
        pass
    return default


def _build_animated_video_filter(
    width: int,
    height: int,
    clip_duration: float,
    target_duration: float,
    fade_in: bool,
    fade_out: bool,
) -> str:
    """
    Scales/crops a real Seedance animated MP4 clip cleanly to `width x height` (16:9 or centered 9:16)
    and smoothly matches `target_duration` via gentle speed-matching or seamless ping-pong looping.
    """
    base_scale = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},setsar=1,fps={VIDEO_FPS}"
    )

    if clip_duration >= target_duration - 0.05:
        time_chain = f"[0:v]{base_scale},trim=duration={target_duration:.4f},setpts=PTS-STARTPTS[vbase]"
    elif target_duration <= clip_duration * 1.42:
        pts_factor = target_duration / max(clip_duration, 0.25)
        time_chain = (
            f"[0:v]{base_scale},setpts={pts_factor:.4f}*PTS,"
            f"trim=duration={target_duration:.4f},setpts=PTS-STARTPTS[vbase]"
        )
    else:
        cycle_dur = max(clip_duration * 2.0, 0.5)
        repeats = max(1, int((target_duration / cycle_dur) + 0.999))
        if repeats == 1:
            time_chain = (
                f"[0:v]{base_scale}[vf];"
                f"[vf]split[f0][r0];[r0]reverse[rv0];"
                f"[f0][rv0]concat=n=2:v=1:a=0,trim=duration={target_duration:.4f},setpts=PTS-STARTPTS[vbase]"
            )
        else:
            time_chain = (
                f"[0:v]{base_scale}[vf];"
                f"[vf]split[f0][r0];[r0]reverse[rv0];"
                f"[f0][rv0]concat=n=2:v=1:a=0,loop=loop={repeats - 1}:size=32767:start=0,"
                f"trim=duration={target_duration:.4f},setpts=PTS-STARTPTS[vbase]"
            )

    fades: List[str] = []
    if fade_in:
        fades.append("fade=t=in:st=0:d=0.18")
    if fade_out:
        fades.append(f"fade=t=out:st={max(0.0, target_duration - 0.35):.2f}:d=0.35")

    if fades:
        return f"{time_chain};[vbase]{','.join(fades)}[v0]"
    return time_chain.replace("[vbase]", "[v0]")


def _render_complete_video(
    story_pkg: StoryPackage,
    scene_images: List[SceneImages],
    scene_audios: List[SceneAudioResult],
    target_size: Tuple[int, int],
    output_filename: str,
    use_vertical: bool,
    master_wav_path: Path,
    scene_videos: Dict[int, Path] | None = None,
) -> Path:
    """
    Ultra-low-RAM, blazing-fast pure FFmpeg scene-by-scene renderer:
      1. Uses real Seedance AI-animated MP4 clips from `scene_videos` whenever available.
      2. Overlays speaker-colored subtitles and title/recap banners.
      3. Concatenates all scenes losslessly (`-c:v copy`) and muxes the mastered voice + BGM + SFX track.
    """
    width, height = target_size
    tag = "9x16" if use_vertical else "16x9"
    img_map: Dict[int, Path] = {
        si.scene_number: (si.tiktok_9x16_path if use_vertical else si.youtube_16x9_path)
        for si in scene_images
    }
    audio_map: Dict[int, SceneAudioResult] = {
        sa.scene_number: sa for sa in scene_audios
    }
    vid_map: Dict[int, Path] = scene_videos or {}

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    tmp_dir = AUDIO_DIR / f"render_{tag}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    opening_y, opening_img = _prerender_banner_strip(
        headline=story_pkg.title,
        subline=f"Fun Lesson: {story_pkg.educational_topic}",
        frame_size=target_size,
        accent_rgba=(255, 210, 63, 255),
    )
    opening_png = tmp_dir / "banner_open.png"
    opening_img.save(opening_png, format="PNG")
    opening_img.close()

    closing_y, closing_img = _prerender_banner_strip(
        headline="WHAT DID WE LEARN?",
        subline=story_pkg.fun_fact,
        frame_size=target_size,
        accent_rgba=(72, 224, 152, 255),
    )
    closing_png = tmp_dir / "banner_close.png"
    closing_img.save(closing_png, format="PNG")
    closing_img.close()

    total_scenes = len(story_pkg.scenes)
    scene_mp4_paths: List[Path] = []

    for scene_idx, scene in enumerate(story_pkg.scenes):
        sa = audio_map[scene.scene_number]
        duration = sa.duration
        n_frames = max(1, int(round(duration * VIDEO_FPS)))
        scene_out = tmp_dir / f"scene_{scene.scene_number}.mp4"

        anim_mp4 = vid_map.get(scene.scene_number)
        use_animated_clip = bool(anim_mp4 and anim_mp4.exists())

        inputs: List[str] = ["-i", str(anim_mp4 if use_animated_clip else img_map[scene.scene_number])]
        overlays: List[Tuple[int, int, float, float]] = []  # (input_idx, y_top, start_t, end_t)
        next_in = 1

        if scene_idx == 0:
            inputs.extend(["-i", str(opening_png)])
            overlays.append((next_in, opening_y, 0.0, min(2.8, duration)))
            next_in += 1

        if scene_idx == total_scenes - 1 and duration > 1.0:
            inputs.extend(["-i", str(closing_png)])
            overlays.append((next_in, closing_y, max(0.0, duration - 3.6), duration))
            next_in += 1

        if BURN_SUBTITLES:
            for c_idx, cue in enumerate(sa.subtitles):
                y_top, strip_img = _prerender_subtitle_strip(cue, target_size)
                sub_png = tmp_dir / f"sub_s{scene.scene_number}_{c_idx}.png"
                strip_img.save(sub_png, format="PNG")
                strip_img.close()
                inputs.extend(["-i", str(sub_png)])
                overlays.append((next_in, y_top, cue.start, cue.end))
                next_in += 1

        if use_animated_clip:
            clip_dur = _probe_video_duration(ffmpeg_exe, anim_mp4)
            base_filter = _build_animated_video_filter(
                width=width,
                height=height,
                clip_duration=clip_dur,
                target_duration=duration,
                fade_in=(scene_idx > 0),
                fade_out=(scene_idx == total_scenes - 1),
            )
            filter_parts = [base_filter]
        else:
            motion_chain = _build_motion_filter(scene.camera_motion, width, height, n_frames)
            if scene_idx > 0:
                motion_chain += ",fade=t=in:st=0:d=0.16"
            if scene_idx == total_scenes - 1:
                motion_chain += f",fade=t=out:st={max(0.0, duration - 0.35):.2f}:d=0.35"
            filter_parts = [f"[0:v]{motion_chain}[v0]"]
        cur_label = "v0"
        for o_idx, (inp_i, y_top, st_t, en_t) in enumerate(overlays, start=1):
            nxt_label = f"v{o_idx}"
            filter_parts.append(
                f"[{cur_label}][{inp_i}:v]overlay=0:{y_top}:enable='between(t,{st_t:.3f},{en_t:.3f})'[{nxt_label}]"
            )
            cur_label = nxt_label

        filter_complex = ";".join(filter_parts)
        cmd = [
            ffmpeg_exe,
            "-y",
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            f"[{cur_label}]",
            "-t",
            f"{duration:.4f}",
            "-r",
            str(VIDEO_FPS),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-threads",
            "1",
            "-x264-params",
            "rc-lookahead=4:bframes=0",
            "-pix_fmt",
            "yuv420p",
            str(scene_out),
        ]

        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if res.returncode != 0:
            err_msg = res.stderr.decode("utf-8", errors="ignore")[-600:]
            raise RuntimeError(f"FFmpeg failed on scene {scene.scene_number}: {err_msg}")

        scene_mp4_paths.append(scene_out)
        gc.collect()
        print(f"        Rendered scene {scene.scene_number}/{total_scenes} ({n_frames} frames)")

    # Losslessly concat all 8 encoded scenes + mux mastered audio track
    concat_file = tmp_dir / "concat_list.txt"
    concat_lines = [
        f"file '{p.resolve().as_posix()}'" for p in scene_mp4_paths
    ]
    concat_file.write_text("\n".join(concat_lines), encoding="utf-8")

    output_path = OUTPUT_DIR / output_filename
    mux_cmd = [
        ffmpeg_exe,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-i",
        str(master_wav_path),
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    mux_res = subprocess.run(mux_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if mux_res.returncode != 0:
        err_msg = mux_res.stderr.decode("utf-8", errors="ignore")[-600:]
        raise RuntimeError(f"FFmpeg final concat/mux failed: {err_msg}")

    print(f"        Muxed {total_scenes} scenes + cartoon audio -> {output_path.name}")
    return output_path


def stitch_dual_videos(
    story_pkg: StoryPackage,
    scene_images: List[SceneImages],
    scene_audios: List[SceneAudioResult],
    lang: str = "en",
    scene_videos: Dict[int, Path] | None = None,
) -> Tuple[Path, Path]:
    """
    Renders both:
      1. 16:9 Horizontal video for YouTube Normal Video (`final_story[_lang]_youtube_16x9.mp4`)
      2. 9:16 Vertical video for YouTube Shorts & TikTok (`final_story[_lang]_tiktok_9x16.mp4`)
    """
    suffix = "" if lang == "en" else f"_{lang}"
    yt_filename = f"final_story{suffix}_youtube_16x9.mp4"
    tt_filename = f"final_story{suffix}_tiktok_9x16.mp4"

    anim_count = len(scene_videos or {})
    print(
        f"[4/5] Stitching [{lang.upper()}] Disney-style animated cartoon videos "
        f"({anim_count}/{len(story_pkg.scenes)} Seedance clips + multi-voice dialogue + music + SFX + subtitles)..."
    )

    audio_map: Dict[int, SceneAudioResult] = {sa.scene_number: sa for sa in scene_audios}
    master_wav_path = _mix_episode_master_audio(
        story_pkg=story_pkg,
        audio_map=audio_map,
        output_wav_path=AUDIO_DIR / f"episode_master_audio_{lang}.wav",
    )

    youtube_video_path: Path | None = None
    if YOUTUBE_UPLOAD_NORMAL:
        print(f"      -> Rendering [{lang.upper()}] YouTube 16:9 video ({YOUTUBE_SIZE[0]}x{YOUTUBE_SIZE[1]})...")
        youtube_video_path = _render_complete_video(
            story_pkg=story_pkg,
            scene_images=scene_images,
            scene_audios=scene_audios,
            target_size=YOUTUBE_SIZE,
            output_filename=yt_filename,
            use_vertical=False,
            master_wav_path=master_wav_path,
            scene_videos=scene_videos,
        )
    else:
        print(f"      -> Skipping [{lang.upper()}] 16:9 Normal video (YOUTUBE_UPLOAD_NORMAL=false; Shorts-only mode).")

    print(f"      -> Rendering [{lang.upper()}] Vertical 9:16 Short/TikTok video ({TIKTOK_SIZE[0]}x{TIKTOK_SIZE[1]})...")
    tiktok_video_path = _render_complete_video(
        story_pkg=story_pkg,
        scene_images=scene_images,
        scene_audios=scene_audios,
        target_size=TIKTOK_SIZE,
        output_filename=tt_filename,
        use_vertical=True,
        master_wav_path=master_wav_path,
        scene_videos=scene_videos,
    )

    if lang == "en":
        legacy_path = OUTPUT_DIR / "final_story.mp4"
        src_for_legacy = youtube_video_path if youtube_video_path else tiktok_video_path
        legacy_path.write_bytes(src_for_legacy.read_bytes())

    if youtube_video_path:
        print(f"      [{lang.upper()}] YouTube 16:9 video ready: {youtube_video_path}")
    print(f"      [{lang.upper()}] Vertical 9:16 Short/TikTok ready: {tiktok_video_path}")
    return youtube_video_path, tiktok_video_path
