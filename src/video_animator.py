import hashlib
import io
import time
import urllib.parse
from pathlib import Path
from typing import Dict, List
import requests
from PIL import Image

from src.config import (
    AI_VIDEO_CLIP_SECONDS,
    AI_VIDEO_RESOLUTION,
    ENABLE_AI_VIDEO,
    POLLINATIONS_API_KEY,
    POLLINATIONS_VIDEO_MODEL,
    SEEDANCE_TEXT_TO_VIDEO,
    VIDEOS_DIR,
    YOUTUBE_UPLOAD_NORMAL,
)
from src.image_generator import SceneImages
from src.story_generator import StoryPackage, StoryScene

POLLINATIONS_MEDIA_UPLOAD_URL = "https://media.pollinations.ai/upload"
POLLINATIONS_VIDEO_BASE_URL = "https://gen.pollinations.ai/video"
POLLINATIONS_JOBS_BASE_URL = "https://gen.pollinations.ai/v1/jobs"


def _story_base_seed(title: str) -> int:
    """Locks a consistent seed per episode so Seedance keeps the same Disney 3D visual style across scenes."""
    digest = hashlib.sha256(f"{title}:disney_seedance".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 900_000


def _build_disney_t2v_prompt(story_pkg: StoryPackage, scene: StoryScene) -> str:
    """
    Builds a rich, pure Text-to-Video Walt Disney / Pixar 3D animation prompt for Seedance
    so Seedance generates the entire scene directly (no separate FLUX image step).
    """
    hero_dna = getattr(story_pkg, "hero_visual_anchor", "").strip().rstrip(".")
    sidekick_dna = getattr(story_pkg, "sidekick_visual_anchor", "").strip().rstrip(".")
    world = getattr(story_pkg, "world_visual_anchor", "").strip().rstrip(".")
    action = scene.visual_prompt.strip().rstrip(".")
    motion = getattr(scene, "motion_prompt", "").strip().rstrip(".")

    parts = [
        "Walt Disney Animation Studios and Pixar 3D animated movie scene",
        action,
    ]
    if motion:
        parts.append(f"Animation: {motion}")
    if hero_dna and hero_dna[:20].lower() not in action.lower():
        parts.append(hero_dna)
    if sidekick_dna and sidekick_dna[:20].lower() not in action.lower():
        parts.append(sidekick_dna)
    if world and world[:20].lower() not in action.lower():
        parts.append(f"Setting: {world}")

    parts.append(
        "adorable clean symmetrical Disney 3D faces, big expressive glossy eyes, "
        "fluid Pixar character animation, bright sunny cinematic lighting, vibrant colors, "
        "studio feature film quality, no text, no letters, no watermark"
    )
    return ", ".join(parts)[:780]


def _build_i2v_motion_prompt(story_pkg: StoryPackage, scene: StoryScene) -> str:
    motion = getattr(scene, "motion_prompt", "").strip()
    if not motion:
        motion = (
            f"{story_pkg.hero_name} and {story_pkg.sidekick_name} blink, smile warmly, "
            "gesture playfully, and move naturally in bright sunlight"
        )
    return (
        f"Smooth Walt Disney Animation Studios and Pixar 3D cartoon animation: {motion}. "
        "Keep exact same adorable character faces, crisp eyes, colors, and outfits from the starting frame. "
        "Fluid joyful character motion, warm cinematic lighting, no face distortion, no text, no watermark."
    )[:480]


def _upload_start_frame(image_path: Path, headers: dict, vertical: bool = False) -> str:
    """Uploads an optional keyframe to media.pollinations.ai when I2V mode is enabled."""
    target_dim = (720, 1280) if vertical else (1280, 720)
    with Image.open(image_path) as im:
        rgb = im.convert("RGB").resize(target_dim, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=92)
        jpg_bytes = buf.getvalue()

    resp = requests.post(
        POLLINATIONS_MEDIA_UPLOAD_URL,
        headers={
            **headers,
            "Content-Type": "image/jpeg",
            "X-File-Name": f"{image_path.stem}.jpg",
        },
        data=jpg_bytes,
        timeout=45,
    )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Pollinations media upload HTTP {resp.status_code}: {resp.text[:240]}")

    payload = resp.json()
    url = payload.get("url")
    if not url and payload.get("id"):
        url = f"https://media.pollinations.ai/{payload['id']}"
    if not url:
        raise RuntimeError(f"Pollinations media upload returned no URL: {payload}")
    return url


def _generate_pollinations_video_clip(
    prompt: str,
    seed: int,
    headers: dict,
    aspect_ratio: str = "9:16",
    start_frame_url: str | None = None,
) -> bytes:
    """
    Calls Pollinations `/video/{prompt}` using `bytedance/seedance-1-pro-fast` with
    `Prefer: respond-async` so long generations poll cleanly without HTTP timeouts.
    Supports both pure Text-to-Video (`start_frame_url=None`) and Image-to-Video.
    """
    encoded_prompt = urllib.parse.quote(prompt, safe="")
    params = {
        "model": POLLINATIONS_VIDEO_MODEL,
        "duration": str(AI_VIDEO_CLIP_SECONDS),
        "aspectRatio": aspect_ratio,
        "resolution": AI_VIDEO_RESOLUTION,
        "seed": str(seed),
    }
    if start_frame_url:
        params["image"] = start_frame_url

    url = f"{POLLINATIONS_VIDEO_BASE_URL}/{encoded_prompt}?{urllib.parse.urlencode(params)}"
    req_headers = {**headers, "Prefer": "respond-async"}

    resp = requests.get(url, headers=req_headers, timeout=180)

    if resp.status_code == 200 and len(resp.content) > 16384:
        return resp.content

    if resp.status_code in (401, 402, 403):
        raise PermissionError(
            f"Pollinations video HTTP {resp.status_code} (check Paid Pollen balance and make sure "
            f"'Quest Pollen Only' is OFF on your API key at https://enter.pollinations.ai/keys): "
            f"{resp.text[:300]}"
        )

    if resp.status_code != 202:
        raise RuntimeError(f"Pollinations video HTTP {resp.status_code}: {resp.text[:300]}")

    job_data = resp.json()
    job_id = job_data.get("id")
    if not job_id:
        raise RuntimeError(f"Pollinations async response missing job id: {job_data}")

    poll_url = f"{POLLINATIONS_JOBS_BASE_URL}/{job_id}"
    deadline = time.time() + 360
    while time.time() < deadline:
        time.sleep(5)
        st_resp = requests.get(poll_url, headers=headers, timeout=30)
        if st_resp.status_code != 200:
            continue
        st = st_resp.json()
        status = str(st.get("status", "")).lower()
        if status == "succeeded":
            res_url = st.get("result_url") or f"{poll_url}/result"
            vid_resp = requests.get(res_url, headers=headers, timeout=120)
            vid_resp.raise_for_status()
            if len(vid_resp.content) < 16384:
                raise RuntimeError(f"Downloaded Seedance video too small ({len(vid_resp.content)} bytes)")
            return vid_resp.content
        if status in ("failed", "cancelled", "expired"):
            raise RuntimeError(f"Pollinations video job {job_id} {status}: {st}")

    raise TimeoutError(f"Pollinations video job {job_id} timed out after 360s")


def animate_scene_videos(
    story_pkg: StoryPackage,
    scene_images: List[SceneImages] | None = None,
) -> Dict[int, Path]:
    """
    Generates all scene clips directly with Seedance (`bytedance/seedance-1-pro-fast`)
    in Walt Disney / Pixar 3D animated movie style!
    - When `SEEDANCE_TEXT_TO_VIDEO=true` (default): 100% pure Seedance Text-to-Video (no FLUX images!).
    - When `SEEDANCE_TEXT_TO_VIDEO=false`: Image-to-Video using `scene_images` as start frames.
    """
    if not ENABLE_AI_VIDEO:
        print("[2.5/5] AI Video Animation disabled (ENABLE_AI_VIDEO=false).")
        return {}

    if not POLLINATIONS_API_KEY:
        raise ValueError(
            "ENABLE_AI_VIDEO=true requires POLLINATIONS_API_KEY with Paid Pollen balance."
        )

    headers = {
        "Authorization": f"Bearer {POLLINATIONS_API_KEY}",
        "User-Agent": "YtbStoriesDisneyBot/2.0",
    }

    vertical_only = not YOUTUBE_UPLOAD_NORMAL
    aspect_ratio = "9:16" if vertical_only else "16:9"
    use_t2v = SEEDANCE_TEXT_TO_VIDEO or not scene_images

    img_map = {
        si.scene_number: (si.tiktok_9x16_path if vertical_only else si.youtube_16x9_path)
        for si in (scene_images or [])
    }

    base_seed = _story_base_seed(story_pkg.title)
    total = len(story_pkg.scenes)
    mode_label = "Pure Seedance Disney Text-to-Video" if use_t2v else "Seedance Image-to-Video"
    print(
        f"[2/5] Generating {total} Disney 3D cartoon video scenes via {mode_label} "
        f"({POLLINATIONS_VIDEO_MODEL}, {AI_VIDEO_CLIP_SECONDS}s @ {AI_VIDEO_RESOLUTION}, {aspect_ratio})..."
    )

    animated_clips: Dict[int, Path] = {}
    for scene in story_pkg.scenes:
        out_mp4 = VIDEOS_DIR / f"scene_{scene.scene_number}_animated.mp4"
        seed = base_seed + (scene.scene_number * 17)
        prompt = (
            _build_disney_t2v_prompt(story_pkg, scene)
            if use_t2v
            else _build_i2v_motion_prompt(story_pkg, scene)
        )

        last_err: Exception | None = None
        for attempt in range(3):
            try:
                frame_url: str | None = None
                if not use_t2v:
                    img_path = img_map.get(scene.scene_number)
                    if img_path and img_path.exists():
                        frame_url = _upload_start_frame(img_path, headers, vertical=vertical_only)

                print(
                    f"      Scene {scene.scene_number}/{total}: Generating {aspect_ratio} Disney video "
                    f"with {POLLINATIONS_VIDEO_MODEL} (seed={seed}, attempt {attempt + 1}/3)..."
                )
                mp4_bytes = _generate_pollinations_video_clip(
                    prompt=prompt,
                    seed=seed,
                    headers=headers,
                    aspect_ratio=aspect_ratio,
                    start_frame_url=frame_url,
                )
                out_mp4.write_bytes(mp4_bytes)
                animated_clips[scene.scene_number] = out_mp4
                print(f"        -> Seedance clip saved: {out_mp4.name} ({len(mp4_bytes) // 1024} KB)")
                last_err = None
                break
            except PermissionError:
                raise
            except Exception as exc:
                last_err = exc
                wait_sec = 6 * (attempt + 1)
                print(f"        [Seedance Retry {attempt + 1}/3] {exc} (waiting {wait_sec}s)")
                time.sleep(wait_sec)

        if last_err is not None:
            raise RuntimeError(f"Seedance failed on scene {scene.scene_number}: {last_err}")

    print(f"      All {len(animated_clips)}/{total} scenes generated 100% with Seedance!")
    return animated_clips
