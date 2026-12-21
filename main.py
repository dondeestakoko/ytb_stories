import argparse
import json
import sys
from pathlib import Path
from PIL import Image

from src.config import (
    ENABLE_AI_VIDEO,
    IMAGES_16X9_DIR,
    IMAGES_9X16_DIR,
    OUTPUT_DIR,
    SEEDANCE_TEXT_TO_VIDEO,
    STORY_LANGUAGES,
    TIKTOK_SIZE,
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    YOUTUBE_REFRESH_TOKEN,
    YOUTUBE_SIZE,
)
from src.image_generator import SceneImages, generate_scene_images
from src.story_generator import DialogueLine, StoryPackage, StoryScene, generate_story_package
from src.tiktok_uploader_client import upload_to_tiktok
from src.tts_generator import generate_narration_and_subtitles
from src.video_animator import animate_scene_videos
from src.video_maker import stitch_dual_videos
from src.youtube_uploader import refresh_youtube_access_token, upload_both_to_youtube


def _get_sample_story_package() -> StoryPackage:
    """Built-in 8-scene funny & educational Disney-style buddy-comedy episode (--mock-story)."""
    return StoryPackage(
        title="Quackers & Shelly's Crazy Rainbow Hunt!",
        educational_topic="How Rainbows Are Made (Sunlight + Raindrops)",
        fun_fact="Rainbows appear when sunlight shines through tiny raindrops and splits into 7 bright colors!",
        moral="Curiosity and teamwork help us discover the real science magic all around us!",
        hero_name="Quackers",
        hero_visual_anchor=(
            "Quackers, a bouncy bright-yellow cartoon duckling with fluffy head feathers, "
            "big expressive blue Disney eyes, wearing a shiny red bow tie and tiny aviator goggles"
        ),
        sidekick_name="Shelly",
        sidekick_visual_anchor=(
            "Shelly, a chubby emerald-green cartoon turtle with oversized round purple glasses, "
            "big expressive amber Disney eyes, wearing a tiny orange explorer backpack"
        ),
        world_visual_anchor=(
            "bright sunny Toonville meadow park after a light rain shower with colorful flowers, "
            "sparkling puddles, and a vivid blue sky"
        ),
        scenes=[
            StoryScene(
                scene_number=1,
                dialogue=[
                    DialogueLine(
                        speaker="narrator",
                        text="Right after a tiny sun shower, a giant rainbow popped up over Toonville Park!",
                        emotion="excited",
                    ),
                    DialogueLine(
                        speaker="hero",
                        text="Aha! Free giant fruit candy in the sky! I am gonna catch it!",
                        emotion="funny",
                    ),
                ],
                sfx="tada",
                visual_prompt=(
                    "Quackers pointing dramatically up at a huge glowing rainbow in the sky with a goofy thrilled grin "
                    "while Shelly pushes up her glasses looking amused beside sparkling park puddles"
                ),
                camera_motion="zoom_out",
            ),
            StoryScene(
                scene_number=2,
                dialogue=[
                    DialogueLine(
                        speaker="sidekick",
                        text="Wait a second, Quackers! You cannot catch a rainbow with a butterfly net!",
                        emotion="funny",
                    ),
                    DialogueLine(
                        speaker="hero",
                        text="Watch a master in action, Shelly! Nobody outruns my turbo duck feet!",
                        emotion="excited",
                    ),
                ],
                sfx="whoosh",
                visual_prompt=(
                    "Quackers proudly holding an oversized silly butterfly net and striking a heroic cartoon superhero pose "
                    "while Shelly raises one eyebrow and puts a hand on her hip in disbelief"
                ),
                camera_motion="pan_right",
            ),
            StoryScene(
                scene_number=3,
                dialogue=[
                    DialogueLine(
                        speaker="hero",
                        text="Almost got it! One giant super jump and... WHOA, SLIPPERY PUDDLE!",
                        emotion="surprised",
                    ),
                    DialogueLine(
                        speaker="narrator",
                        text="Splash! Quackers zoomed through the air and landed right in a muddy puddle!",
                        emotion="funny",
                    ),
                ],
                sfx="splash",
                visual_prompt=(
                    "Slapstick cartoon freeze-frame of Quackers mid-air slipping over a big sparkling puddle with flying water droplets, "
                    "eyes wide as saucers, goggles askew, butterfly net flying upward while Shelly gasps"
                ),
                camera_motion="comic_pop",
            ),
            StoryScene(
                scene_number=4,
                dialogue=[
                    DialogueLine(
                        speaker="hero",
                        text="Hey! Why did the rainbow move away? Is it playing hide and seek?",
                        emotion="dramatic",
                    ),
                    DialogueLine(
                        speaker="sidekick",
                        text="Hehe, nice mud hat! Look closely, Quackers. A rainbow is not a solid thing!",
                        emotion="funny",
                    ),
                ],
                sfx="boing",
                visual_prompt=(
                    "Hilarious close-up of Quackers sitting drenched in a puddle with a silly green leaf stuck on his head looking grumpy "
                    "while Shelly giggles and points toward the bright sun behind them"
                ),
                camera_motion="comic_pop",
            ),
            StoryScene(
                scene_number=5,
                dialogue=[
                    DialogueLine(
                        speaker="hero",
                        text="Not a solid thing? Wait, then who painted seven bright stripes in the sky?",
                        emotion="curious",
                    ),
                    DialogueLine(
                        speaker="sidekick",
                        text="Two best buddies did! Bright yellow sunlight and tiny floating raindrops!",
                        emotion="excited",
                    ),
                ],
                sfx="pop",
                visual_prompt=(
                    "Shelly excitedly holding up a sparkling magnifying glass toward floating sunlit water droplets "
                    "while Quackers leans in with huge curious cartoon eyes and his beak slightly open"
                ),
                camera_motion="zoom_in",
            ),
            StoryScene(
                scene_number=6,
                dialogue=[
                    DialogueLine(
                        speaker="sidekick",
                        text="White sunlight secretly hides seven colors! Each raindrop acts like a tiny magic mirror!",
                        emotion="excited",
                    ),
                    DialogueLine(
                        speaker="hero",
                        text="WHOA! Red, orange, yellow, green, blue, indigo, and violet! Sunlight is a secret superhero!",
                        emotion="surprised",
                    ),
                ],
                sfx="ding",
                visual_prompt=(
                    "Magical colorful cartoon close-up of a beam of golden sunlight passing through a sparkling raindrop and fanning into "
                    "seven dazzling rainbow colors as Quackers and Shelly stare in awe with sparkling eyes"
                ),
                camera_motion="zoom_in",
            ),
            StoryScene(
                scene_number=7,
                dialogue=[
                    DialogueLine(
                        speaker="hero",
                        text="Wait! If we spray water from the garden hose in the sun, can WE make a rainbow?",
                        emotion="excited",
                    ),
                    DialogueLine(
                        speaker="sidekick",
                        text="Science time! Turn the hose on gently... NOT FULL BLAST, QUACKERS!",
                        emotion="surprised",
                    ),
                ],
                sfx="giggle",
                visual_prompt=(
                    "Joyful dynamic cartoon scene of Quackers excitedly spraying a sparkling garden hose mist into golden sunlight "
                    "creating a miniature glowing rainbow right across the sunny park while Shelly laughs and shields her glasses"
                ),
                camera_motion="pan_left",
            ),
            StoryScene(
                scene_number=8,
                dialogue=[
                    DialogueLine(
                        speaker="narrator",
                        text="Ta-da! A mini rainbow sparkled right in their backyard! Science is pretty awesome!",
                        emotion="proud",
                    ),
                    DialogueLine(
                        speaker="hero",
                        text="We made our own rainbow! Next time, let's see if puddles can make chocolate rain!",
                        emotion="funny",
                    ),
                ],
                sfx="tada",
                visual_prompt=(
                    "Joyful Disney cartoon finale of Quackers and Shelly doing a celebratory high-five under their sparkling backyard mini-rainbow "
                    "with huge bright smiles, golden sunbeams, and colorful flowers"
                ),
                camera_motion="zoom_out",
            ),
        ],
        youtube_description=(
            "Laugh and learn with Quackers the goofy duckling and Shelly the clever turtle! "
            "When Quackers tries to catch a rainbow with a butterfly net, hilarious cartoon chaos leads "
            "to an awesome science discovery: how sunlight and raindrops team up to create 7 bright colors!"
        ),
        youtube_tags=[
            "funny kids cartoon",
            "educational cartoon for kids",
            "disney style animation",
            "how rainbows work for kids",
            "science for kids",
            "kids learning videos",
            "animated story for children",
            "cartoon comedy for kids",
            "storytime for kids",
            "pixar style cartoon",
        ],
        tiktok_caption=(
            "Quackers tried to catch a rainbow with a net... and learned awesome science instead! 🦆🐢🌈 "
            "#KidsCartoon #FunnyKids #KidsLearning #ScienceForKids #EducationalCartoon #AnimatedStory"
        ),
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Automated Every-2-Days Disney-Style Funny & Educational Kids Cartoon Pipeline (YouTube 16:9 + Shorts/TikTok 9:16)."
    )
    parser.add_argument(
        "--theme",
        type=str,
        default=None,
        help="Optional custom funny educational topic. If omitted, invents a 100%% unique duo, gag & lesson.",
    )
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="Generate story, narration, images, and MP4 videos without uploading or recording history.",
    )
    parser.add_argument(
        "--mock-story",
        action="store_true",
        help="Use built-in 8-scene funny & educational Rainbow Hunt episode without calling Gemini.",
    )
    parser.add_argument(
        "--reuse-assets",
        action="store_true",
        help="Reuse existing output/metadata.json and output/images_16x9/scene_*.png to re-render audio & video.",
    )
    args = parser.parse_args()

    print("=" * 76)
    print("  DISNEY-STYLE FUNNY & EDUCATIONAL KIDS CARTOON PIPELINE (16:9 + 9:16)")
    print("=" * 76)

    # Step 1 & 2: Story & Disney/Pixar 3D Scene Images
    if args.reuse_assets:
        from PIL import Image
        from src.config import IMAGES_16X9_DIR, IMAGES_9X16_DIR, OUTPUT_DIR, TIKTOK_SIZE, YOUTUBE_SIZE
        from src.image_generator import SceneImages

        meta_path = OUTPUT_DIR / "metadata.json"
        print(f"[1/5] Reusing existing episode script from {meta_path}...")
        story_pkg = StoryPackage.model_validate_json(meta_path.read_text(encoding="utf-8"))
        print(f"[2/5] Reusing {len(story_pkg.scenes)} existing Disney/Pixar frames...")
        scene_images = []
        for sc in story_pkg.scenes:
            yt_p = IMAGES_16X9_DIR / f"scene_{sc.scene_number}_16x9.png"
            tt_p = IMAGES_9X16_DIR / f"scene_{sc.scene_number}_9x16.png"
            with Image.open(yt_p) as im:
                rgb = im.convert("RGB")
                if rgb.size != YOUTUBE_SIZE:
                    rgb.resize(YOUTUBE_SIZE, Image.Resampling.LANCZOS).save(yt_p, format="PNG")
                w, h = rgb.size
                cw = min(w, int(round(h * 9 / 16)))
                x0 = max(0, (w - cw) // 2)
                rgb.crop((x0, 0, x0 + cw, h)).resize(TIKTOK_SIZE, Image.Resampling.LANCZOS).save(tt_p, format="PNG")
            scene_images.append(SceneImages(scene_number=sc.scene_number, youtube_16x9_path=yt_p, tiktok_9x16_path=tt_p))
    else:
        if args.mock_story:
            print("[1/5] Using built-in 8-scene funny & educational episode (--mock-story)...")
            story_pkg = _get_sample_story_package()
        else:
            story_pkg = generate_story_package(
                custom_theme=args.theme,
                record_history=not args.skip_upload,
            )

        # Step 2: Generate visuals — skip FLUX images when pure Seedance Text-to-Video is enabled
        if ENABLE_AI_VIDEO and SEEDANCE_TEXT_TO_VIDEO:
            print("[2/5] Pure Seedance Disney Text-to-Video enabled — skipping separate FLUX image generation.")
            scene_images = []
        else:
            scene_images = generate_scene_images(story_pkg)

    # Generate all 8 Disney 3D animated scene clips directly with Seedance
    scene_videos = animate_scene_videos(story_pkg=story_pkg, scene_images=scene_images)

    # Step 3 & 4: Synthesize multi-character cartoon voices + stitch 16:9 & 9:16 animated videos with music & SFX
    rendered_videos: dict[str, tuple[Path, Path, Path]] = {}
    for lang in STORY_LANGUAGES:
        scene_audios, srt_path = generate_narration_and_subtitles(story_pkg, lang=lang)
        yt_mp4, tt_mp4 = stitch_dual_videos(
            story_pkg=story_pkg,
            scene_images=scene_images,
            scene_audios=scene_audios,
            lang=lang,
            scene_videos=scene_videos,
        )
        rendered_videos[lang] = (yt_mp4, tt_mp4, srt_path)

    # Step 5: Upload Normal (16:9) + Short (9:16) to YouTube & TikTok
    if args.skip_upload:
        print("[5/5] Skipping upload (--skip-upload enabled).")
    else:
        print(f"[5/5] Uploading videos for languages {STORY_LANGUAGES} to YouTube (Normal + Short) and TikTok...")
        yt_configured = bool(YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN)
        yt_uploaded_count = 0
        yt_errors: list[str] = []

        try:
            yt_access_token = refresh_youtube_access_token()
        except Exception as exc:
            print(f"      [YouTube Auth ERROR] {exc}")
            yt_errors.append(str(exc))
            yt_access_token = None

        if yt_access_token:
            for lang, (yt_mp4, tt_mp4, _) in rendered_videos.items():
                try:
                    normal_url, short_url = upload_both_to_youtube(
                        normal_video_path=yt_mp4,
                        short_video_path=tt_mp4,
                        story_pkg=story_pkg,
                        lang=lang,
                        access_token=yt_access_token,
                    )
                    if normal_url:
                        yt_uploaded_count += 1
                    if short_url:
                        yt_uploaded_count += 1
                    print(
                        f"      [{lang.upper()} YouTube Summary] Normal: {normal_url or 'Not uploaded'} | "
                        f"Short: {short_url or 'Not uploaded'}"
                    )
                except Exception as exc:
                    print(f"      [{lang.upper()} YouTube ERROR] {exc}")
                    yt_errors.append(f"[{lang.upper()}] {exc}")

        first_lang = STORY_LANGUAGES[0]
        try:
            tt_result = upload_to_tiktok(rendered_videos[first_lang][1], story_pkg)
            print(f"      [TikTok Summary] {tt_result or 'Not uploaded'}")
        except Exception as exc:
            print(f"      [TikTok ERROR] {exc}")

        if yt_configured and yt_uploaded_count == 0:
            raise RuntimeError(
                "YouTube credentials are configured, but 0 videos were uploaded to YouTube. "
                f"Errors: {'; '.join(yt_errors)}"
            )

    print("=" * 76)
    print("  PIPELINE FINISHED SUCCESSFULLY!")
    for lang, (yt_mp4, tt_mp4, srt_path) in rendered_videos.items():
        print(f"  - [{lang.upper()}] YouTube 16:9 : {yt_mp4}")
        print(f"  - [{lang.upper()}] Short 9:16   : {tt_mp4}")
        print(f"  - [{lang.upper()}] Subtitles    : {srt_path}")
    print("=" * 76)
    return 0


if __name__ == "__main__":
    sys.exit(main())
