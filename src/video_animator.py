import hashlib
import io
import json
import time
from pathlib import Path
from typing import Dict, List
import requests
from PIL import Image

from src.config import AI_VIDEO_CLIP_SECONDS, ENABLE_AI_VIDEO, HF_TOKEN, VIDEOS_DIR
from src.image_generator import SceneImages
from src.story_generator import StoryPackage, StoryScene

NEGATIVE_MOTION_PROMPT = (
    "blurry, distorted face, melting face, ugly, scary, creepy, horror, extra eyes, "
    "deformed mouth, bad anatomy, static image, jitter, flicker, watermark, text, letters"
)


def _scene_seed(title: str, scene_number: int) -> int:
    digest = hashlib.sha256(f"{title}:vid:{scene_number}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 900_000


def _build_animation_prompt(story_pkg: StoryPackage, scene: StoryScene) -> str:
    motion = getattr(scene, "motion_prompt", "").strip()
    if not motion:
        motion = (
            f"{story_pkg.hero_name} and {story_pkg.sidekick_name} smile warmly, blink, "
            "and move playfully in bright sunlight"
        )
    return (
        f"Smooth Walt Disney Animation Studios and Pixar 3D cartoon animation: {motion}. "
        "Consistent adorable character faces, crisp clear eyes, fluid joyful motion, "
        "bright cinematic lighting, no face morphing, no text."
    )


def _prepare_upload_image(image_path: Path, max_w: int = 832, max_h: int = 480) -> bytes:
    """Resizes the 16:9 keyframe cleanly to 832x480 (16:9 Wan 2.2 native) for fast, crisp I2V."""
    with Image.open(image_path) as im:
        rgb = im.convert("RGB").resize((max_w, max_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG")
        return buf.getvalue()


def _upload_to_gradio(space_url: str, img_bytes: bytes, filename: str, headers: dict) -> str:
    resp = requests.post(
        f"{space_url}/gradio_api/upload",
        files={"files": (filename, img_bytes, "image/png")},
        headers=headers,
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list) or not data:
        raise RuntimeError(f"Unexpected Gradio upload response: {resp.text[:200]}")
    return data[0]


def _extract_video_url_from_sse(space_url: str, sse_text: str) -> str:
    lines = sse_text.splitlines()
    for idx, line in enumerate(lines):
        if line.startswith("event: error"):
            err_detail = lines[idx + 1] if idx + 1 < len(lines) else "unknown error"
            raise RuntimeError(f"Gradio error event: {err_detail[:300]}")
        if line.startswith("data:"):
            raw = line[len("data:") :].strip()
            if not raw or raw == "null":
                continue
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict):
                        # Gradio Video component may nest {"video": {"url": ...}} or direct {"url": ...}
                        vid_obj = item.get("video") if isinstance(item.get("video"), dict) else item
                        url = vid_obj.get("url")
                        path = vid_obj.get("path")
                        if url and str(url).endswith(".mp4"):
                            return url
                        if path and str(path).endswith(".mp4"):
                            return f"{space_url}/gradio_api/file={path}"
                        if url:
                            return url
                        if path:
                            return f"{space_url}/gradio_api/file={path}"
    raise RuntimeError(f"No video URL found in Gradio SSE response: {sse_text[:300]}")


def _call_gradio_i2v(
    space_url: str,
    endpoint: str,
    data_payload: list,
    headers: dict,
    timeout_sec: int = 210,
) -> bytes:
    call_url = f"{space_url}/gradio_api/call{endpoint}"
    call_resp = requests.post(
        call_url,
        json={"data": data_payload},
        headers={**headers, "Content-Type": "application/json"},
        timeout=30,
    )
    if call_resp.status_code != 200:
        raise RuntimeError(f"HTTP {call_resp.status_code}: {call_resp.text[:220]}")
    event_id = call_resp.json().get("event_id")
    if not event_id:
        raise RuntimeError(f"Missing event_id: {call_resp.text[:220]}")

    stream_resp = requests.get(f"{call_url}/{event_id}", headers=headers, timeout=timeout_sec)
    if stream_resp.status_code != 200:
        raise RuntimeError(f"Stream HTTP {stream_resp.status_code}: {stream_resp.text[:220]}")

    video_url = _extract_video_url_from_sse(space_url, stream_resp.text)
    vid_resp = requests.get(video_url, headers=headers, timeout=90)
    vid_resp.raise_for_status()
    if len(vid_resp.content) < 16384:
        raise RuntimeError(f"Downloaded video too small ({len(vid_resp.content)} bytes)")
    return vid_resp.content


def _animate_on_wan22_aoti(img_bytes: bytes, prompt: str, seed: int, duration: float, headers: dict) -> bytes:
    space = "https://zerogpu-aoti-wan2-2-fp8da-aoti-faster.hf.space"
    uploaded = _upload_to_gradio(space, img_bytes, f"scene_{seed}.png", headers)
    payload = [
        {"path": uploaded, "meta": {"_type": "gradio.FileData"}},
        prompt,
        4,  # 4 Lightning steps: fast + clean
        NEGATIVE_MOTION_PROMPT,
        min(max(duration, 2.5), 5.0),
        1,
        1,
        seed,
        False,
    ]
    return _call_gradio_i2v(space, "/generate_video", payload, headers)


def _animate_on_wan22_lightning(img_bytes: bytes, prompt: str, seed: int, duration: float, headers: dict) -> bytes:
    space = "https://saravutw-wan2-2-i2v-lightning-4-8step-custom.hf.space"
    uploaded = _upload_to_gradio(space, img_bytes, f"scene_{seed}.png", headers)
    payload = [
        {"path": uploaded, "meta": {"_type": "gradio.FileData"}},
        None,  # last_image
        prompt,
        4,  # steps
        NEGATIVE_MOTION_PROMPT,
        min(max(duration, 2.5), 5.0),
        1,
        1,
        seed,
        False,
        5,  # quality
        "UniPCMultistep",
        3.0,
        16,
        False,
        True,
    ]
    return _call_gradio_i2v(space, "/generate_video", payload, headers)


def _animate_on_ltx_upsampler(img_bytes: bytes, prompt: str, seed: int, duration: float, headers: dict) -> bytes:
    space = "https://upsampler-ltx-video.hf.space"
    uploaded = _upload_to_gradio(space, img_bytes, f"scene_{seed}.png", headers)
    payload = [
        {"path": uploaded, "meta": {"_type": "gradio.FileData"}},
        prompt,
        min(max(duration, 2.0), 4.0),
        False,
        seed,
        False,
        512,
        832,
    ]
    return _call_gradio_i2v(space, "/generate_video", payload, headers)


def _animate_on_ltx_deeprat(img_bytes: bytes, prompt: str, seed: int, duration: float, headers: dict) -> bytes:
    space = "https://deeprat-ltx-video-zerogpu-optimized.hf.space"
    uploaded = _upload_to_gradio(space, img_bytes, f"scene_{seed}.png", headers)
    payload = [
        prompt,
        NEGATIVE_MOTION_PROMPT,
        {"path": uploaded, "meta": {"_type": "gradio.FileData"}},
        None,
        512,
        704,
        "image-to-video",
        min(max(duration, 2.0), 4.0),
        9,
        seed,
        False,
        1,
        True,
        False,
    ]
    return _call_gradio_i2v(space, "/image_to_video", payload, headers)


I2V_PROVIDERS = [
    ("Wan2.2-14B-ZeroGPU", _animate_on_wan22_aoti),
    ("Wan2.2-Lightning-ZeroGPU", _animate_on_wan22_lightning),
    ("LTX-Video-Upsampler", _animate_on_ltx_upsampler),
    ("LTX-Video-ZeroGPU", _animate_on_ltx_deeprat),
]


def animate_scene_videos(
    story_pkg: StoryPackage,
    scene_images: List[SceneImages],
) -> Dict[int, Path]:
    """
    Animates each Disney/Pixar scene keyframe into a real moving `.mp4` cartoon clip
    using $0.00 free Hugging Face ZeroGPU Image-to-Video Spaces (Wan 2.2 + LTX-Video).
    Automatically rotates across backup Spaces if any Space hits ZeroGPU quota.
    """
    if not ENABLE_AI_VIDEO:
        print("[2.5/5] AI Image-to-Video disabled (ENABLE_AI_VIDEO=false). Using static keyframes.")
        return {}

    headers = {"User-Agent": "YtbStoriesDisneyBot/2.0"}
    if HF_TOKEN:
        headers["Authorization"] = f"Bearer {HF_TOKEN}"

    img_map = {si.scene_number: si.youtube_16x9_path for si in scene_images}
    total = len(story_pkg.scenes)
    print(
        f"[2.5/5] Animating {total} scenes into real AI cartoon video clips "
        f"({AI_VIDEO_CLIP_SECONDS:.1f}s each, $0.00 HF ZeroGPU Wan 2.2 / LTX-Video)..."
    )

    exhausted_providers: set[str] = set()
    animated_clips: Dict[int, Path] = {}

    for idx, scene in enumerate(story_pkg.scenes):
        img_path = img_map.get(scene.scene_number)
        if not img_path or not img_path.exists():
            continue

        out_mp4 = VIDEOS_DIR / f"scene_{scene.scene_number}_animated.mp4"
        img_bytes = _prepare_upload_image(img_path)
        anim_prompt = _build_animation_prompt(story_pkg, scene)
        seed = _scene_seed(story_pkg.title, scene.scene_number)

        # Rotate starting provider slightly across Wan2.2 Spaces to spread free ZeroGPU load
        ordered = [p for p in I2V_PROVIDERS if p[0] not in exhausted_providers]
        if not ordered:
            print(f"      Scene {scene.scene_number}/{total}: All free ZeroGPU Spaces hit quota; falling back to smooth camera motion.")
            break

        success = False
        for prov_name, prov_fn in ordered:
            try:
                print(f"      Scene {scene.scene_number}/{total}: Animating via {prov_name} (seed={seed})...")
                mp4_bytes = prov_fn(img_bytes, anim_prompt, seed, AI_VIDEO_CLIP_SECONDS, headers)
                out_mp4.write_bytes(mp4_bytes)
                animated_clips[scene.scene_number] = out_mp4
                print(f"        -> Animated clip saved: {out_mp4.name} ({len(mp4_bytes) // 1024} KB)")
                success = True
                break
            except Exception as exc:
                err_str = str(exc)
                print(f"        [{prov_name} Info] {err_str[:220]}")
                if any(k in err_str.lower() for k in ("quota", "exceeded", "zero gpu", "zerogpu", "too many requests")):
                    exhausted_providers.add(prov_name)
                time.sleep(2)

        if not success:
            print(f"      Scene {scene.scene_number}/{total}: Falling back to smooth keyframe motion for this scene.")

    print(f"      Animated {len(animated_clips)}/{total} scenes into real AI video clips.")
    return animated_clips
