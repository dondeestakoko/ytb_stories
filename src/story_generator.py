from datetime import datetime, timezone
import json
import time
from typing import List, Literal
import requests
from pydantic import BaseModel, Field

from src.config import (
    GEMINI_API_KEY,
    GEMINI_MODEL,
    OUTPUT_DIR,
    POLLINATIONS_API_KEY,
    STORY_HISTORY_FILE,
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    YOUTUBE_REFRESH_TOKEN,
)


class DialogueLine(BaseModel):
    speaker: Literal["narrator", "hero", "sidekick"] = Field(
        description="Who speaks this line: 'narrator' (playful Disney storyteller), 'hero' (energetic funny protagonist), or 'sidekick' (witty expressive best friend)."
    )
    text: str = Field(
        description=(
            "Punchy, funny, kid-friendly spoken English line (5 to 16 words). "
            "Use lively cartoon banter, expressive exclamations, and super simple Age 4-8 words."
        )
    )
    emotion: Literal["excited", "funny", "surprised", "curious", "proud", "dramatic"] = Field(
        description="Vocal performance emotion used to tune cartoon voice pitch and energy."
    )


class StoryScene(BaseModel):
    scene_number: int = Field(
        description="Scene index from 1 to 8 in chronological order."
    )
    dialogue: List[DialogueLine] = Field(
        description=(
            "2 to 3 short, snappy spoken lines for this scene (~22 to 36 words total per scene). "
            "Include lively funny back-and-forth banter between the hero and sidekick, with brief "
            "theatrical narrator setups when helpful!"
        )
    )
    sfx: Literal["boing", "pop", "whoosh", "ding", "giggle", "tada", "splash", "none"] = Field(
        description="Classic cartoon sound effect accenting this scene's comedic beat or discovery."
    )
    visual_prompt: str = Field(
        description=(
            "Detailed English prompt for a clean, adorable Walt Disney / Pixar 3D animated movie frame. "
            "Use WAIST-UP or MEDIUM CLOSE-UP framing so character faces are large, symmetrical, and crystal-clear. "
            "Use warm, charming, friendly expressions (happy smile, cute curious look, cheerful grin, joyful laugh — "
            "NEVER distorted, scary, or extreme contorted faces!). Alternate between solo close-ups and "
            "clear side-by-side waist-up two-shots."
        )
    )
    motion_prompt: str = Field(
        default="The adorable Disney 3D cartoon characters blink, smile warmly, nod, and gesture playfully with smooth cinematic studio animation.",
        description=(
            "Short English animation direction (12 to 22 words) for an AI Image-to-Video animator describing "
            "smooth, natural cartoon movement (e.g., 'Quackers happily flaps his wings, blinks his bright blue eyes, "
            "and bounces excitedly while Shelly nods and smiles warmly, smooth Pixar 3D animation')."
        ),
    )
    camera_motion: Literal["zoom_in", "zoom_out", "pan_left", "pan_right", "comic_pop"] = Field(
        description="Cartoon camera movement for this scene. Use 'comic_pop' for funny surprise reactions or punchlines!"
    )

    @property
    def narration(self) -> str:
        return " ".join(line.text.strip() for line in self.dialogue if line.text.strip())


class StoryPackage(BaseModel):
    title: str = Field(
        description="Super catchy, fun Disney-cartoon-style English YouTube title (under 65 characters)."
    )
    educational_topic: str = Field(
        description="Short label for the kid-friendly educational topic taught in this episode (e.g., 'How Rainbows Work', 'Why Bees Dance', 'Teamwork & Sharing', 'Gravity Made Fun')."
    )
    fun_fact: str = Field(
        description="One cheerful, super simple educational takeaway sentence for kids (under 15 words), shown on the closing 'What Did We Learn?' banner."
    )
    moral: str = Field(
        description="The core educational & life lesson of the episode in one simple upbeat English sentence."
    )
    hero_name: str = Field(
        description="Short, memorable cartoon name for the funny hero (e.g., 'Quackers', 'Zippy', 'Bongo')."
    )
    hero_visual_anchor: str = Field(
        description=(
            "STRICT CHARACTER DNA for the Hero (concise, ~20-28 words): exact species, body shape, "
            "vivid colors, big expressive Disney eyes, and 1 signature outfit/prop "
            "(e.g., 'Zippy, a bouncy bright-orange cartoon squirrel with fluffy tail, huge expressive amber eyes, "
            "wearing a shiny red bow tie and tiny aviator goggles')."
        )
    )
    sidekick_name: str = Field(
        description="Short, memorable cartoon name for the witty sidekick (e.g., 'Shelly', 'Professor Puddles', 'Mochi')."
    )
    sidekick_visual_anchor: str = Field(
        description=(
            "STRICT CHARACTER DNA for the Sidekick (concise, ~20-28 words): contrasting species, "
            "distinct colors, big expressive Disney eyes, and 1 signature outfit/prop "
            "(e.g., 'Barnaby, a chubby green cartoon turtle with oversized round blue glasses "
            "and a tiny yellow detective cap')."
        )
    )
    world_visual_anchor: str = Field(
        description=(
            "STRICT WORLD & LIGHTING DNA used across all 8 scenes (concise, ~18-24 words): "
            "bright, colorful Disney/Pixar comedy setting with crisp sunny daylight lighting "
            "(e.g., 'bright sunny Toonville backyard park with colorful wooden treehouse, blooming flowers, and blue sky')."
        )
    )
    scenes: List[StoryScene] = Field(
        description="Exactly 8 chronological cartoon scenes forming a hilarious, educational ~210-260 word mini-episode."
    )
    youtube_description: str = Field(
        description="Fun, upbeat English YouTube video description highlighting the comedy, characters, and what kids will learn."
    )
    youtube_tags: List[str] = Field(
        description="10 to 15 relevant English SEO tags (e.g., funny kids cartoon, disney style animation, educational stories for kids, kids learning, cartoon comedy)."
    )
    tiktok_caption: str = Field(
        description="Playful English TikTok caption with 5-8 hashtags (under 280 chars)."
    )

    @property
    def character_visual_anchor(self) -> str:
        return f"{self.hero_visual_anchor}; {self.sidekick_visual_anchor}"

    @property
    def full_story_text(self) -> str:
        lines: List[str] = []
        for scene in self.scenes:
            for d in scene.dialogue:
                label = (
                    self.hero_name
                    if d.speaker == "hero"
                    else self.sidekick_name
                    if d.speaker == "sidekick"
                    else "Narrator"
                )
                lines.append(f"{label}: {d.text.strip()}")
        return "\n".join(lines)


SYSTEM_INSTRUCTION = """You are a top Disney / Pixar children's cartoon comedy writer and 3D animation director!
Your job is to create a 100% ORIGINAL, LAUGH-OUT-LOUD FUNNY, and GENUINELY EDUCATIONAL children's mini-cartoon divided into EXACTLY 8 snappy scenes (in English).

STYLE INSPIRATION (think classic Disney Mickey Mouse slapstick + Looney Tunes witty duo banter + Pixar The Incredibles lively comedic timing):
- NOT a sleepy bedtime story! Every episode must feel ALIVE, joyful, silly, energetic, and bursting with personality!
- Star a HILARIOUS BUDDY DUO (`hero` + `sidekick`) with contrasting personalities:
  * The **Hero** is enthusiastic, overly confident, curious, and prone to hilarious cartoon blunders.
  * The **Sidekick** is clever, expressive, slightly dramatic, and delivers witty comic reactions and smart clues.
- Feature REAL BACK-AND-FORTH DIALOGUE between `hero`, `sidekick`, and a playful theatrical `narrator`!

CRITICAL RULES YOU MUST FOLLOW:
1. FUNNY + EDUCATIONAL FOR KIDS (AGE 4-8):
   - Every episode MUST teach a REAL, memorable educational fact or life skill (e.g., how rainbows form from sunlight & rain, why bees dance to share flower maps, how gravity works, why brushing teeth beats sugar bugs, how plants drink water, why the Moon changes shape, how teamwork multiplies effort, saving water, recycling, honest communication, counting/patterns, healthy sleep).
   - Structure the 8 scenes like a real cartoon episode:
     * Scene 1: Bright comedic intro + hero makes a hilariously wrong guess or goofy plan!
     * Scene 2: Sidekick reacts with classic cartoon skepticism; witty banter starts the adventure.
     * Scene 3: First slapstick attempt goes comically wrong (use `boing` or `splash`!).
     * Scene 4: Hilarious cartoon chaos / funny misunderstanding (exaggerated shocked faces, `comic_pop`!).
     * Scene 5: Sidekick notices a silly clue and asks a curious question.
     * Scene 6: THE "AHA!" EDUCATIONAL MOMENT (`sfx="ding"`!) — explain the real fact/lesson in super fun, crystal-clear kid words!
     * Scene 7: Hero and Sidekick test the real idea together and succeed in a funny, joyful way!
     * Scene 8: Celebratory final laugh / punchline (`sfx="tada"`) + upbeat wrap-up!
   - Keep sentences super short, energetic, and easy for kids (5 to 16 words per dialogue line; 2 to 3 lines per scene; ~210-260 words total across all 8 scenes).
2. 8 VISIBLY DISTINCT DISNEY/PIXAR ANIMATED SCENES WITH CLEAN, ADORABLE FACES:
   - Keep `hero_visual_anchor` and `sidekick_visual_anchor` concise and vivid with distinct colors and signature props (e.g. bright red bow tie, round blue glasses).
   - CRITICAL FACE QUALITY RULE: Always frame characters WAIST-UP or MEDIUM CLOSE-UP so their faces are large, symmetrical, crisp, and super cute (like Disney's Hexed, Zootopia, or Pixar). Use charming, friendly expressions (happy smile, curious head tilt, gentle surprise, cheerful laugh). NEVER ask for extreme contorted faces, jaw-dropped horror looks, or tiny distant full-body figures.
   - Alternate between solo character focus shots (even cleaner faces!) and warm waist-up buddy two-shots.
   - For every scene, also write a lively `motion_prompt` describing smooth 3D character animation (blinking, smiling, gesturing, bouncing, turning heads, sparkling environment).
   - Never include text, speech bubbles, letters, or watermarks in `visual_prompt`.
3. NEVER REPEAT PAST STORIES OR CHARACTERS:
   - Invent a completely fresh comedy duo, species, names, setting, gag, and educational topic that do NOT overlap with the provided history blocklist.
4. Vary `camera_motion` across scenes (`zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `comic_pop`) and pick fitting cartoon `sfx` cues.
"""


def load_story_history() -> List[dict]:
    """Loads previously generated stories from `data/story_history.json`."""
    if not STORY_HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(STORY_HISTORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except Exception as exc:
        print(f"      [History] Could not read {STORY_HISTORY_FILE}: {exc}")
    return []


def fetch_recent_youtube_titles() -> List[str]:
    """
    Fetches the last 25 uploaded video titles directly from the user's YouTube channel
    (costs only 2 quota units) so we never repeat a story even across fresh environments.
    """
    if not (YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN):
        return []
    try:
        token_resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": YOUTUBE_CLIENT_ID,
                "client_secret": YOUTUBE_CLIENT_SECRET,
                "refresh_token": YOUTUBE_REFRESH_TOKEN,
                "grant_type": "refresh_token",
            },
            timeout=15,
        )
        if token_resp.status_code != 200:
            return []
        access_token = token_resp.json().get("access_token")
        headers = {"Authorization": f"Bearer {access_token}"}

        ch_resp = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "contentDetails", "mine": "true"},
            headers=headers,
            timeout=15,
        )
        if ch_resp.status_code != 200:
            return []
        items = ch_resp.json().get("items", [])
        if not items:
            return []
        uploads_playlist = (
            items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        )
        if not uploads_playlist:
            return []

        pl_resp = requests.get(
            "https://www.googleapis.com/youtube/v3/playlistItems",
            params={
                "part": "snippet",
                "playlistId": uploads_playlist,
                "maxResults": 25,
            },
            headers=headers,
            timeout=15,
        )
        if pl_resp.status_code != 200:
            return []
        titles = [
            it.get("snippet", {}).get("title", "").strip()
            for it in pl_resp.json().get("items", [])
            if it.get("snippet", {}).get("title")
        ]
        return titles
    except Exception:
        return []


def save_story_to_history(story_pkg: StoryPackage) -> None:
    """Appends the newly generated story to `data/story_history.json`."""
    history = load_story_history()
    history.append(
        {
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "title": story_pkg.title,
            "educational_topic": story_pkg.educational_topic,
            "character": story_pkg.character_visual_anchor,
            "moral": story_pkg.moral,
        }
    )
    history = history[-200:]
    STORY_HISTORY_FILE.write_text(
        json.dumps(history, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _build_infinite_theme_prompt(custom_theme: str | None = None) -> str:
    """Builds a prompt that enforces fresh Disney buddy-comedy variety and blocks past stories."""
    history = load_story_history()
    channel_titles = fetch_recent_youtube_titles()

    blocked_lines: List[str] = []
    for entry in history[-40:]:
        topic = entry.get("educational_topic", "")
        topic_part = f" | Topic: {topic}" if topic else ""
        blocked_lines.append(
            f"- Title: '{entry.get('title')}'{topic_part} | "
            f"Character: {entry.get('character')} | Moral: {entry.get('moral')}"
        )
    for yt_title in channel_titles:
        if not any(yt_title in line for line in blocked_lines):
            blocked_lines.append(f"- Previously uploaded YouTube video: '{yt_title}'")

    blocklist_section = (
        "\n".join(blocked_lines)
        if blocked_lines
        else "- Finn the Little Red Fox and the Whispering Bridge"
    )

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d (%A)")
    if custom_theme:
        base_request = (
            f"Create a laugh-out-loud funny, Disney/Pixar-style educational kids cartoon episode about: {custom_theme}."
        )
    else:
        base_request = (
            f"Today is {today_str}. Invent a brand-new, hilarious Disney/Pixar-style cartoon buddy duo "
            "(an enthusiastic goofy hero + a witty expressive sidekick), a colorful sunny cartoon setting, "
            "a slapstick comedic misunderstanding, and a fun, real educational fact/lesson for children ages 4-8!"
        )

    return (
        f"{base_request}\n\n"
        "PAST STORIES BLOCKLIST (DO NOT repeat any of these characters, animal species, titles, or topics):\n"
        f"{blocklist_section}\n\n"
        "Provide the complete 8-scene English Disney-style funny & educational cartoon package with "
        "lively multi-speaker dialogue (`narrator`, `hero`, `sidekick`), cartoon SFX cues, "
        "strict Hero/Sidekick/World visual DNA, and YouTube + TikTok metadata."
    )


def _extract_json_text(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _extract_text_from_interactions_response(data: dict) -> str:
    """Extracts the final model_output text from an Interactions API JSON payload."""
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"]

    for step in reversed(data.get("steps", [])):
        if step.get("type") == "model_output":
            texts = [
                part.get("text", "")
                for part in step.get("content", [])
                if part.get("type") == "text" and part.get("text")
            ]
            if texts:
                return "".join(texts)

    for out in reversed(data.get("outputs", [])):
        if out.get("text"):
            return out["text"]

    raise ValueError(f"Could not extract output_text from Interactions API response: {data}")


def _call_gemini_interactions_rest(user_input: str) -> str:
    """
    Calls the Gemini Interactions API (`v1beta/interactions`) with structured output,
    automatically retrying on transient 503 demand spikes across current Gemini 3.x Flash models.
    """
    models_to_try = list(
        dict.fromkeys(
            [
                GEMINI_MODEL,
                "gemini-3.8-flash",
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
            ]
        )
    )

    last_error = None
    for model_name in models_to_try:
        interactions_url = "https://generativelanguage.googleapis.com/v1beta/interactions"
        interactions_payload = {
            "model": model_name,
            "system_instruction": SYSTEM_INSTRUCTION,
            "input": user_input,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": StoryPackage.model_json_schema(),
            },
        }
        try:
            resp = requests.post(
                interactions_url,
                headers={
                    "x-goog-api-key": GEMINI_API_KEY,
                    "Content-Type": "application/json",
                    "Api-Revision": "2026-05-20",
                },
                json=interactions_payload,
                timeout=60,
            )
            if resp.status_code == 200:
                return _extract_text_from_interactions_response(resp.json())
            last_error = f"Interactions HTTP {resp.status_code} ({model_name}): {resp.text[:300]}"
            print(f"      [Info] {last_error}")
        except requests.RequestException as exc:
            last_error = f"Interactions network error ({model_name}): {exc}"
            print(f"      [Info] {last_error}")

        gen_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        schema_prompt = (
            f"{user_input}\n\nReturn ONLY valid JSON matching this schema:\n"
            + json.dumps(StoryPackage.model_json_schema())
        )
        gen_payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": [{"role": "user", "parts": [{"text": schema_prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        try:
            resp2 = requests.post(
                gen_url,
                params={"key": GEMINI_API_KEY},
                headers={"Content-Type": "application/json"},
                json=gen_payload,
                timeout=60,
            )
            if resp2.status_code == 200:
                return resp2.json()["candidates"][0]["content"]["parts"][0]["text"]
            last_error = f"generateContent HTTP {resp2.status_code} ({model_name}): {resp2.text[:300]}"
            print(f"      [Info] {last_error}")
        except requests.RequestException as exc:
            last_error = f"generateContent network error ({model_name}): {exc}"
            print(f"      [Info] {last_error}")

        time.sleep(2)

    if POLLINATIONS_API_KEY:
        schema_prompt = (
            f"{user_input}\n\nReturn ONLY valid JSON matching this schema:\n"
            + json.dumps(StoryPackage.model_json_schema())
        )
        try:
            polli_resp = requests.post(
                "https://gen.pollinations.ai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {POLLINATIONS_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "google/gemini-3.8-flash,google/gemini-3.5-flash-lite,openai/gpt-5.4-nano",
                    "messages": [
                        {"role": "system", "content": SYSTEM_INSTRUCTION},
                        {"role": "user", "content": schema_prompt},
                    ],
                    "response_format": {"type": "json_object"},
                },
                timeout=60,
            )
            if polli_resp.status_code == 200:
                return polli_resp.json()["choices"][0]["message"]["content"]
            last_error = f"Pollinations Chat HTTP {polli_resp.status_code}: {polli_resp.text[:300]}"
        except requests.RequestException as exc:
            last_error = f"Pollinations Chat network error: {exc}"

    raise RuntimeError(f"Gemini API call failed across all models: {last_error}")


def generate_story_package(
    custom_theme: str | None = None,
    record_history: bool = True,
) -> StoryPackage:
    """Calls Gemini to generate a unique 8-scene Disney-style funny & educational kids cartoon package."""
    if not (GEMINI_API_KEY or POLLINATIONS_API_KEY):
        raise ValueError(
            "Missing GEMINI_API_KEY (and POLLINATIONS_API_KEY). Get a free API key at "
            "https://aistudio.google.com/apikey and set it in your .env file or GitHub Actions Secrets."
        )

    user_input = _build_infinite_theme_prompt(custom_theme)
    print(f"[1/5] Generating funny & educational Disney-style 8-scene cartoon with {GEMINI_MODEL}...")

    raw_json_output: str | None = None
    try:
        from google import genai  # type: ignore

        client = genai.Client(api_key=GEMINI_API_KEY)
        for model_name in dict.fromkeys(
            [GEMINI_MODEL, "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
        ):
            try:
                interaction = client.interactions.create(
                    model=model_name,
                    system_instruction=SYSTEM_INSTRUCTION,
                    input=user_input,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": StoryPackage.model_json_schema(),
                    },
                )
                raw_json_output = interaction.output_text
                if raw_json_output:
                    break
            except Exception as sdk_err:
                print(f"      [SDK Retry] {model_name}: {sdk_err}")
                continue
    except ImportError:
        raw_json_output = None

    if not raw_json_output:
        raw_json_output = _call_gemini_interactions_rest(user_input)

    story_pkg = StoryPackage.model_validate_json(_extract_json_text(raw_json_output))

    if len(story_pkg.scenes) != 8:
        raise ValueError(f"Expected 8 scenes from Gemini, got {len(story_pkg.scenes)}.")

    if record_history:
        save_story_to_history(story_pkg)

    metadata_path = OUTPUT_DIR / "metadata.json"
    metadata_path.write_text(
        json.dumps(story_pkg.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(
        f"      Episode: '{story_pkg.title}' | Topic: {story_pkg.educational_topic}\n"
        f"      Cast: {story_pkg.hero_name} (Hero) & {story_pkg.sidekick_name} (Sidekick)\n"
        f"      Fun Fact: {story_pkg.fun_fact}"
    )
    print(f"      Saved metadata to {metadata_path}")
    return story_pkg
