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
    VIDEOS_DIR,
    YOUTUBE_UPLOAD_NORMAL,
)
from src.image_generator import SceneImages
from src.story_generator import StoryPackage, StoryScene

POLLINATIONS_MEDIA_UPLOAD_URL = "https://media.pollinations.ai/upload"
POLLINATIONS_VIDEO_BASE_URL = "https://gen.pollinations.ai/video"
POLLINATIONS_JOBS_BASE_URL = "https://gen.pollinations.ai/v1/jobs"


def _scene_seed(title: str, scene_number: int) -> int:
    digest = hashlib.sha256(f"{title}:seedance:{scene_number}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 900_000


def _build_animation_prompt(story_pkg: StoryPackage, scene: StoryScene) -> str:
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
    """Uploads the keyframe (720x1280 for Shorts-only 9:16, or 1280x720 for 16:9) to media.pollinations.ai."""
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
    start_frame_url: str,
    seed: int,
    headers: dict,
    aspect_ratio: str = "9:16",
) -> bytes:
    """
    Calls Pollinations `/video/{prompt}` using `bytedance/seedance-1-pro-fast` with
    `Prefer: respond-async` so long generations poll cleanly without HTTP timeouts.
    """
    encoded_prompt = urllib.parse.quote(prompt, safe="")
    params = {
        "model": POLLINATIONS_VIDEO_MODEL,
        "duration": str(AI_VIDEO_CLIP_SECONDS),
        "aspectRatio": aspect_ratio,
        "resolution": AI_VIDEO_RESOLUTION,
        "image": start_frame_url,
        "seed": str(seed),
    }
    url = f"{POLLINATIONS_VIDEO_BASE_URL}/{encoded_prompt}?{urllib.parse.urlencode(params)}"

    req_headers = {
        **headers,
        "Prefer": "respond-async",
    }

    resp = requests.get(url, headers=req_headers, timeout=180)

    # Cached or fast synchronous completion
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

    # Poll GET /v1/jobs/{id} until succeeded or failed (up to 6 minutes)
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
    scene_images: List[SceneImages],
) -> Dict[int, Path]:
    """
    Animates every Disney/Pixar scene keyframe into a real moving `.mp4` cartoon clip
    using Pollinations (`bytedance/seedance-1-pro-fast`, 5s 720p ~$0.105/clip).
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
    img_map = {
        si.scene_number: (si.tiktok_9x16_path if vertical_only else si.youtube_16x9_path)
        for si in scene_images
    }
    total = len(story_pkg.scenes)
    print(
        f"[2.5/5] Animating {total} scenes via Pollinations ({POLLINATIONS_VIDEO_MODEL}, "
        f"{AI_VIDEO_CLIP_SECONDS}s @ {AI_VIDEO_RESOLUTION}, {aspect_ratio})..."
    )

    animated_clips: Dict[int, Path] = {}
    for scene in story_pkg.scenes:
        img_path = img_map.get(scene.scene_number)
        if not img_path or not img_path.exists():
            continue

        out_mp4 = VIDEOS_DIR / f"scene_{scene.scene_number}_animated.mp4"
        seed = _scene_seed(story_pkg.title, scene.scene_number)
        anim_prompt = _build_animation_prompt(story_pkg, scene)

        last_err: Exception | None = None
        for attempt in range(3):
            try:
                print(
                    f"      Scene {scene.scene_number}/{total}: Uploading {aspect_ratio} keyframe & animating "
                    f"with {POLLINATIONS_VIDEO_MODEL} (attempt {attempt + 1}/3)..."
                )
                frame_url = _upload_start_frame(img_path, headers, vertical=vertical_only)
                mp4_bytes = _generate_pollinations_video_clip(
                    prompt=anim_prompt,
                    start_frame_url=frame_url,
                    seed=seed,
                    headers=headers,
                    aspect_ratio=aspect_ratio,
                )
                out_mp4.write_bytes(mp4_bytes)
                animated_clips[scene.scene_number] = out_mp4
                print(f"        -> Animated clip saved: {out_mp4.name} ({len(mp4_bytes) // 1024} KB)")
                last_err = None
                break
            except PermissionError:
                # Paid balance / key permission issue — fail fast with clear message
                raise
            except Exception as exc:
                last_err = exc
                wait_sec = 6 * (attempt + 1)
                print(f"        [Seedance Retry {attempt + 1}/3] {exc} (waiting {wait_sec}s)")
                time.sleep(wait_sec)

        if last_err is not None:
            print(f"      [Warning] Scene {scene.scene_number} animation failed ({last_err}); using smooth camera fallback.")

    print(f"      Animated {len(animated_clips)}/{total} scenes into real Seedance cartoon clips.")
    return animated_clips
