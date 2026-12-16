import base64
import hashlib
import io
import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import List
import requests
from PIL import Image, ImageDraw, ImageFilter

from src.config import (
    CLOUDFLARE_ACCOUNT_ID,
    CLOUDFLARE_API_TOKEN,
    GEMINI_API_KEY,
    GEMINI_IMAGE_MODEL,
    HF_TOKEN,
    IMAGE_PROVIDER,
    IMAGES_16X9_DIR,
    IMAGES_9X16_DIR,
    POLLINATIONS_API_KEY,
    POLLINATIONS_IMAGE_MODEL,
    TIKTOK_SIZE,
    TOGETHER_API_KEY,
    YOUTUBE_SIZE,
)
from src.story_generator import StoryPackage, StoryScene

# Runtime state flags so exhausted endpoints are skipped cleanly on subsequent scenes
_GEMINI_IMAGE_QUOTA_EXHAUSTED = False
_HF_TOKEN_QUOTA_EXHAUSTED = False
_GEN_API_BALANCE_EXHAUSTED = False
_LAST_CLASSIC_SUCCESS_TS = 0.0

# Free public Hugging Face FLUX.1-schnell Gradio Spaces (0.00 USD, studio Disney/Pixar quality, no watermark)
# Each tuple: (space_url, api_path, payload_mode)
HF_FLUX_SPACES = [
    ("https://black-forest-labs-flux-1-schnell.hf.space", "/infer", "full"),
    ("https://evalstate-flux1-schnell.hf.space", "/infer", "full"),
    ("https://carrekop10-flux-1-schnell-t2i.hf.space", "/predict", "prompt_only"),
]

SHOT_FRAMINGS = [
    "Wide full-body establishing shot, characters centered together",
    "Medium full-body comedy two-shot, characters centered together",
    "Dynamic slapstick full-body action shot, characters centered",
    "Hilarious expressive medium reaction shot, characters centered",
    "Playful medium two-shot banter, characters close together in center",
    "Excited eureka discovery medium shot, characters centered together",
    "Joyful full-body teamwork triumph shot, characters centered",
    "Cheerful comedic finale full-body shot, characters centered together",
]


@dataclass
class SceneImages:
    scene_number: int
    youtube_16x9_path: Path
    tiktok_9x16_path: Path


def _story_seed(title: str, scene_number: int) -> int:
    """Deterministic base seed per story with a distinct offset per scene."""
    digest = hashlib.sha256(title.encode("utf-8")).hexdigest()
    base = int(digest[:8], 16) % 900_000
    return base + (scene_number * 137)


def _build_concise_scene_prompt(story_pkg: StoryPackage, scene: StoryScene) -> str:
    """
    Crafts a crystal-clear Disney/Pixar 3D animated comedy movie prompt optimized for FLUX.1-schnell:
    style anchor first, vivid comedic action & exaggerated expressions, clear Hero & Sidekick DNA,
    and centered full-body composition so both 16:9 and 9:16 crops look like studio film stills.
    """
    framing = SHOT_FRAMINGS[(scene.scene_number - 1) % len(SHOT_FRAMINGS)]
    action = scene.visual_prompt.strip().rstrip(".")
    hero_dna = getattr(story_pkg, "hero_visual_anchor", "").strip().rstrip(".")
    sidekick_dna = getattr(story_pkg, "sidekick_visual_anchor", "").strip().rstrip(".")
    world = getattr(story_pkg, "world_visual_anchor", "").strip().rstrip(".")

    parts = [
        "Walt Disney Animation Studios and Pixar 3D animated comedy movie frame",
        f"{framing}",
        action,
    ]
    if hero_dna and hero_dna[:22].lower() not in action.lower():
        parts.append(hero_dna)
    if sidekick_dna and sidekick_dna[:22].lower() not in action.lower():
        parts.append(sidekick_dna)
    if world and world[:22].lower() not in action.lower():
        parts.append(f"in {world}")

    parts.append(
        "big glossy expressive Disney cartoon eyes, hilarious cartoon facial expressions, "
        "vibrant saturated colors, bright sunny cinematic lighting, crisp 3D fur and textures, "
        "high quality studio render, no text, no letters, no speech bubbles, no watermark"
    )
    return ", ".join(parts)


def _fetch_cloudflare_flux_image(prompt: str, width: int, height: int, seed: int) -> Image.Image:
    """
    Official 100% free-tier Cloudflare Workers AI (`@cf/black-forest-labs/flux-1-schnell`).
    Includes 10,000 free Neurons/day with no credit card required (~50+ FLUX images/day).
    """
    if not (CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN):
        raise ValueError("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are required.")

    url = (
        f"https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}"
        "/ai/run/@cf/black-forest-labs/flux-1-schnell"
    )
    resp = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}",
            "Content-Type": "application/json",
        },
        json={
            "prompt": prompt[:900],
            "steps": 4,
        },
        timeout=60,
    )
    resp.raise_for_status()
    payload = resp.json()
    b64_img = payload.get("result", {}).get("image")
    if not b64_img:
        raise RuntimeError(f"Cloudflare Workers AI returned no image: {str(payload)[:250]}")
    return Image.open(io.BytesIO(base64.b64decode(b64_img))).convert("RGB")


def _fetch_hf_flux_image(prompt: str, width: int, height: int, seed: int) -> Image.Image:
    """
    Generates a crisp, studio-grade FLUX.1-schnell 3D Disney/Pixar image using free public
    Hugging Face Gradio Spaces via pure HTTP (`requests`, zero extra dependencies, $0.00).
    Automatically uses `HF_TOKEN` (free HF account = 5x ZeroGPU quota) first, then falls back
    to the fresh GitHub runner's anonymous IP quota if the token's 24h quota runs out mid-episode.
    """
    global _HF_TOKEN_QUOTA_EXHAUSTED
    last_err: Exception | None = None
    auth_modes = [True, False] if (HF_TOKEN and not _HF_TOKEN_QUOTA_EXHAUSTED) else [False]

    for use_auth in auth_modes:
        headers = {"Content-Type": "application/json", "User-Agent": "YtbStoriesDisneyBot/2.0"}
        stream_headers = {"User-Agent": "YtbStoriesDisneyBot/2.0"}
        if use_auth and HF_TOKEN:
            headers["Authorization"] = f"Bearer {HF_TOKEN}"
            stream_headers["Authorization"] = f"Bearer {HF_TOKEN}"

        space_errors_for_mode = 0
        for space_url, api_path, payload_mode in HF_FLUX_SPACES:
            call_url = f"{space_url}/gradio_api/call{api_path}"
            data_args = (
                [prompt[:900]]
                if payload_mode == "prompt_only"
                else [prompt[:900], int(seed), False, int(width), int(height), 4]
            )
            for attempt in range(2):
                try:
                    resp = requests.post(
                        call_url,
                        json={"data": data_args},
                        headers=headers,
                        timeout=30,
                    )
                    if resp.status_code != 200:
                        last_err = RuntimeError(f"HF Space call HTTP {resp.status_code}: {resp.text[:200]}")
                        time.sleep(2)
                        continue

                    event_id = resp.json().get("event_id")
                    if not event_id:
                        last_err = RuntimeError(f"HF Space missing event_id: {resp.text[:200]}")
                        continue

                    stream_url = f"{call_url}/{event_id}"
                    s_resp = requests.get(stream_url, headers=stream_headers, timeout=120)
                    if s_resp.status_code != 200:
                        last_err = RuntimeError(f"HF Space stream HTTP {s_resp.status_code}: {s_resp.text[:200]}")
                        time.sleep(2)
                        continue

                    img_url: str | None = None
                    lines = s_resp.text.splitlines()
                    for idx, line in enumerate(lines):
                        if line.startswith("event: error"):
                            err_data = lines[idx + 1] if idx + 1 < len(lines) else "unknown error"
                            raise RuntimeError(f"HF Space returned error event: {err_data[:250]}")
                        if line.startswith("data:"):
                            raw_data = line[len("data:") :].strip()
                            try:
                                parsed = json.loads(raw_data)
                                if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                                    img_url = parsed[0].get("url")
                                    if not img_url and parsed[0].get("path"):
                                        img_url = f"{space_url}/gradio_api/file={parsed[0]['path']}"
                            except json.JSONDecodeError:
                                continue

                    if not img_url:
                        last_err = RuntimeError(f"HF Space returned no image URL: {s_resp.text[:300]}")
                        time.sleep(2)
                        continue

                    img_resp = requests.get(img_url, timeout=45)
                    img_resp.raise_for_status()
                    if len(img_resp.content) > 4096:
                        return Image.open(io.BytesIO(img_resp.content)).convert("RGB")
                    last_err = RuntimeError(f"Downloaded image too small ({len(img_resp.content)} bytes)")
                except Exception as exc:
                    last_err = exc
                    space_errors_for_mode += 1
                    wait_sec = 4 * (attempt + 1)
                    mode_tag = "HF_TOKEN" if use_auth else "anon-IP"
                    print(f"        [HF FLUX {mode_tag}] {space_url} attempt {attempt + 1}/2: {exc} (retrying in {wait_sec}s)")
                    time.sleep(wait_sec)

        if use_auth and space_errors_for_mode >= len(HF_FLUX_SPACES) * 2:
            print("        [HF FLUX Info] HF_TOKEN 24h ZeroGPU quota reached; switching remaining scenes to runner anon-IP quota.")
            _HF_TOKEN_QUOTA_EXHAUSTED = True

    raise RuntimeError(f"All free HF FLUX.1-schnell Spaces failed: {last_err}")


def _parse_retry_after_seconds(error_text: str, default_wait: int = 46) -> int:
    match = re.search(r"Retry after\s+(\d+)\s*s", error_text, flags=re.IGNORECASE)
    if match:
        return max(int(match.group(1)) + 4, 8)
    return default_wait


def _fetch_pollinations_gen_only(prompt: str, width: int, height: int, seed: int) -> Image.Image:
    """Fast studio-grade FLUX.1-schnell via authenticated `gen.pollinations.ai` (~$0.002/image, never touches Classic)."""
    global _GEN_API_BALANCE_EXHAUSTED
    trimmed_prompt = prompt[:650].strip()
    encoded_prompt = urllib.parse.quote(trimmed_prompt, safe="")
    model_chain = urllib.parse.quote(POLLINATIONS_IMAGE_MODEL, safe=",/")
    gen_url = (
        f"https://gen.pollinations.ai/image/{encoded_prompt}"
        f"?model={model_chain}&width={width}&height={height}&seed={seed}"
    )
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(
                gen_url,
                headers={
                    "Authorization": f"Bearer {POLLINATIONS_API_KEY}",
                    "User-Agent": "YtbStoriesDisneyBot/2.0",
                },
                timeout=75,
            )
            if resp.status_code == 200 and len(resp.content) > 4096:
                return Image.open(io.BytesIO(resp.content)).convert("RGB")
            if resp.status_code in (401, 402, 403):
                _GEN_API_BALANCE_EXHAUSTED = True
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            last_err = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            time.sleep(3 * (attempt + 1))
        except Exception as exc:
            last_err = exc
            if _GEN_API_BALANCE_EXHAUSTED:
                raise
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"gen.pollinations.ai failed: {last_err}")


def _fetch_pollinations_image(prompt: str, width: int, height: int, seed: int) -> Image.Image:
    """Fallback image fetcher via Pollinations Gen API -> Classic endpoint."""
    global _GEN_API_BALANCE_EXHAUSTED, _LAST_CLASSIC_SUCCESS_TS

    trimmed_prompt = prompt[:650].strip()
    encoded_prompt = urllib.parse.quote(trimmed_prompt, safe="")

    if POLLINATIONS_API_KEY and not _GEN_API_BALANCE_EXHAUSTED:
        model_chain = urllib.parse.quote(POLLINATIONS_IMAGE_MODEL, safe=",/")
        gen_url = (
            f"https://gen.pollinations.ai/image/{encoded_prompt}"
            f"?model={model_chain}&width={width}&height={height}&seed={seed}"
        )
        try:
            resp = requests.get(
                gen_url,
                headers={
                    "Authorization": f"Bearer {POLLINATIONS_API_KEY}",
                    "User-Agent": "YtbStoriesDisneyBot/2.0",
                },
                timeout=75,
            )
            if resp.status_code == 200 and len(resp.content) > 4096:
                return Image.open(io.BytesIO(resp.content)).convert("RGB")
            if resp.status_code in (401, 402, 403):
                _GEN_API_BALANCE_EXHAUSTED = True
        except Exception as exc:
            print(f"        [Pollinations Info] gen.pollinations.ai error ({exc})")

    classic_url = (
        f"https://image.pollinations.ai/prompt/{encoded_prompt}"
        f"?width={width}&height={height}&seed={seed}&model=flux&nologo=true"
    )

    if _LAST_CLASSIC_SUCCESS_TS > 0:
        elapsed = time.time() - _LAST_CLASSIC_SUCCESS_TS
        if elapsed < 46.0:
            wait_gap = int(46.5 - elapsed) + 1
            print(f"        [Rate-Limit Pacing] Waiting {wait_gap}s before next Pollinations request...")
            time.sleep(wait_gap)

    last_err: Exception | None = None
    for attempt in range(7):
        try:
            resp = requests.get(
                classic_url,
                headers={"User-Agent": f"Mozilla/5.0 YtbStoriesDisneyBot/2.0 (scene-seed-{seed})"},
                timeout=90,
            )
            if resp.status_code == 200 and len(resp.content) > 4096:
                _LAST_CLASSIC_SUCCESS_TS = time.time()
                return Image.open(io.BytesIO(resp.content)).convert("RGB")
            last_err = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            wait_sec = _parse_retry_after_seconds(resp.text, default_wait=46) if resp.status_code in (402, 429) else 15
            time.sleep(wait_sec)
        except Exception as exc:
            last_err = exc
            time.sleep(12)

    raise RuntimeError(f"Pollinations image generation failed: {last_err}")


def _fetch_together_image(prompt: str, width: int, height: int, seed: int) -> Image.Image:
    """Optional Together AI Flux.1-schnell provider."""
    if not TOGETHER_API_KEY:
        raise ValueError("TOGETHER_API_KEY is required when IMAGE_PROVIDER=together")

    resp = requests.post(
        "https://api.together.xyz/v1/images/generations",
        headers={
            "Authorization": f"Bearer {TOGETHER_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": "black-forest-labs/FLUX.1-schnell",
            "prompt": prompt[:800],
            "width": width,
            "height": height,
            "steps": 4,
            "seed": seed,
            "n": 1,
            "response_format": "b64_json",
        },
        timeout=60,
    )
    resp.raise_for_status()
    b64_data = resp.json()["data"][0]["b64_json"]
    return Image.open(io.BytesIO(base64.b64decode(b64_data))).convert("RGB")


def _generate_fallback_storybook_canvas(width: int, height: int, seed: int) -> Image.Image:
    """Creates a bright colorful cartoon gradient backdrop if all image APIs are unreachable."""
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    palettes = [
        ((58, 168, 255), (132, 217, 255), (255, 224, 130)),
        ((96, 198, 137), (171, 232, 168), (255, 241, 168)),
        ((255, 136, 102), (255, 194, 128), (153, 217, 255)),
    ]
    top_c, mid_c, bot_c = palettes[seed % len(palettes)]
    for y in range(height):
        ratio = y / max(height - 1, 1)
        if ratio < 0.5:
            t = ratio * 2.0
            r = int(top_c[0] * (1 - t) + mid_c[0] * t)
            g = int(top_c[1] * (1 - t) + mid_c[1] * t)
            b = int(top_c[2] * (1 - t) + mid_c[2] * t)
        else:
            t = (ratio - 0.5) * 2.0
            r = int(mid_c[0] * (1 - t) + bot_c[0] * t)
            g = int(mid_c[1] * (1 - t) + bot_c[1] * t)
            b = int(mid_c[2] * (1 - t) + bot_c[2] * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))
    return img.filter(ImageFilter.GaussianBlur(radius=2))


def _derive_aspect_ratios_from_master(
    master_img: Image.Image,
) -> tuple[Image.Image, Image.Image]:
    """
    Derives both 16:9 (1920x1080) and 9:16 (1080x1920) frames cleanly from a 1024x768 (4:3)
    master studio illustration without chopping off character heads or edges.
    """
    w, h = master_img.size

    # 16:9 horizontal: preserves 75% of 4:3 height, slightly biased upward to keep heads/faces framed
    crop_h_16x9 = min(h, int(round(w * 9 / 16)))
    y0_16x9 = max(0, int((h - crop_h_16x9) * 0.42))
    img_16x9 = master_img.crop((0, y0_16x9, w, y0_16x9 + crop_h_16x9)).resize(
        YOUTUBE_SIZE, Image.Resampling.LANCZOS
    )

    # 9:16 vertical: clean center crop from full height
    crop_w_9x16 = min(w, int(round(h * 9 / 16)))
    x0_9x16 = max(0, (w - crop_w_9x16) // 2)
    img_9x16 = master_img.crop((x0_9x16, 0, x0_9x16 + crop_w_9x16, h)).resize(
        TIKTOK_SIZE, Image.Resampling.LANCZOS
    )

    return img_16x9, img_9x16


def _fetch_gemini_image(
    prompt: str,
    reference_image_bytes: bytes | None = None,
) -> Image.Image:
    """
    Generates a studio-grade Disney/Pixar 3D illustration directly via the Gemini API
    (`gemini-3.1-flash-image` / `gemini-3.1-flash-lite-image`) using GEMINI_API_KEY.
    When `reference_image_bytes` (Scene 1) is supplied, Gemini keeps the exact same
    character faces, colors, and outfits across all 8 scenes.
    """
    global _GEMINI_IMAGE_QUOTA_EXHAUSTED
    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is required for Gemini image generation.")

    models_to_try = list(
        dict.fromkeys(
            [
                GEMINI_IMAGE_MODEL,
                "gemini-3.1-flash-image",
                "gemini-3.1-flash-lite-image",
                "gemini-2.5-flash-image",
            ]
        )
    )

    parts: list[dict] = []
    if reference_image_bytes:
        parts.append(
            {
                "inlineData": {
                    "mimeType": "image/jpeg",
                    "data": base64.b64encode(reference_image_bytes).decode("ascii"),
                }
            }
        )
        parts.append(
            {
                "text": (
                    "Keep the EXACT same characters, faces, colors, and outfits from this reference image. "
                    f"Generate the next movie scene: {prompt}"
                )
            }
        )
    else:
        parts.append({"text": prompt})

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": "4:3"},
        },
    }

    last_err: Exception | None = None
    quota_hits = 0
    for model_name in models_to_try:
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                params={"key": GEMINI_API_KEY},
                headers={"Content-Type": "application/json"},
                json=payload,
                timeout=90,
            )
            if resp.status_code == 200:
                data = resp.json()
                for cand in data.get("candidates", []):
                    for part in cand.get("content", {}).get("parts", []):
                        inline = part.get("inlineData") or part.get("inline_data")
                        if inline and inline.get("data"):
                            raw_bytes = base64.b64decode(inline["data"])
                            return Image.open(io.BytesIO(raw_bytes)).convert("RGB")
                last_err = RuntimeError(f"Gemini {model_name} returned no image data")
            elif resp.status_code == 429:
                quota_hits += 1
                last_err = RuntimeError(f"Gemini {model_name} HTTP 429 (quota/billing required)")
            else:
                last_err = RuntimeError(f"Gemini {model_name} HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as exc:
            last_err = exc

    if quota_hits == len(models_to_try):
        _GEMINI_IMAGE_QUOTA_EXHAUSTED = True

    raise RuntimeError(f"Gemini image generation unavailable: {last_err}")


def _fetch_master_image(
    prompt: str,
    seed: int,
    reference_image_bytes: bytes | None = None,
) -> Image.Image:
    # 1024x768 (4:3) preserves generous headroom for 16:9 AND full vertical body framing for 9:16
    w, h = 1024, 768

    if GEMINI_API_KEY and IMAGE_PROVIDER == "gemini" and not _GEMINI_IMAGE_QUOTA_EXHAUSTED:
        try:
            return _fetch_gemini_image(prompt, reference_image_bytes=reference_image_bytes)
        except Exception as exc:
            print(f"        [Info] Gemini image unavailable ({exc}), falling back to free FLUX...")

    if CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN and IMAGE_PROVIDER in ("auto", "cloudflare"):
        try:
            return _fetch_cloudflare_flux_image(prompt, w, h, seed)
        except Exception as exc:
            print(f"        [Warning] Cloudflare FLUX failed ({exc}), falling back to free HF FLUX.1-schnell...")

    if IMAGE_PROVIDER == "together" and TOGETHER_API_KEY:
        try:
            return _fetch_together_image(prompt, w, h, seed)
        except Exception as exc:
            print(f"        [Warning] Together AI failed ({exc}), falling back to free HF FLUX.1-schnell...")

    if POLLINATIONS_API_KEY and IMAGE_PROVIDER in ("auto", "pollinations") and not _GEN_API_BALANCE_EXHAUSTED:
        try:
            return _fetch_pollinations_gen_only(prompt, w, h, seed)
        except Exception as exc:
            print(f"        [Info] Pollinations Gen unavailable ({exc}), falling back to free HF FLUX.1-schnell...")

    # Primary studio-grade free FLUX.1-schnell via Hugging Face (with HF_TOKEN = 5x ZeroGPU quota)
    # Never fall back to low-quality Pollinations Classic or blank gradients that ruin the video!
    return _fetch_hf_flux_image(prompt, w, h, seed)


def generate_scene_images(story_pkg: StoryPackage) -> List[SceneImages]:
    """
    Generates distinct Disney/Pixar 3D comedy illustrations for all scenes
    (1 master 1024x768 studio FLUX.1-schnell image per scene, adapted to both 16:9 and 9:16).
    """
    total_scenes = len(story_pkg.scenes)
    print(
        f"[2/5] Generating {total_scenes} Disney/Pixar 3D cartoon frames (adapted to 16:9 & 9:16) "
        f"[provider={IMAGE_PROVIDER} -> free FLUX.1-schnell]..."
    )
    results: List[SceneImages] = []
    scene1_ref_bytes: bytes | None = None

    for scene in story_pkg.scenes:
        scene_seed = _story_seed(story_pkg.title, scene.scene_number)
        scene_prompt = _build_concise_scene_prompt(story_pkg, scene)

        yt_path = IMAGES_16X9_DIR / f"scene_{scene.scene_number}_16x9.png"
        tt_path = IMAGES_9X16_DIR / f"scene_{scene.scene_number}_9x16.png"

        print(f"      Scene {scene.scene_number}/{total_scenes}: Generating Disney/Pixar frame (seed={scene_seed})...")
        master_img = _fetch_master_image(
            prompt=scene_prompt,
            seed=scene_seed,
            reference_image_bytes=scene1_ref_bytes,
        )
        if scene.scene_number == 1:
            buf = io.BytesIO()
            master_img.convert("RGB").resize((768, 576), Image.Resampling.LANCZOS).save(buf, format="JPEG", quality=85)
            scene1_ref_bytes = buf.getvalue()
        yt_img, tt_img = _derive_aspect_ratios_from_master(master_img)

        yt_img.save(yt_path, format="PNG")
        tt_img.save(tt_path, format="PNG")
        time.sleep(2)

        results.append(
            SceneImages(
                scene_number=scene.scene_number,
                youtube_16x9_path=yt_path,
                tiktok_9x16_path=tt_path,
            )
        )

    print(f"      All {total_scenes} studio Disney/Pixar scenes (16:9 + 9:16) generated and saved.")
    return results
