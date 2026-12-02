import json
import math
from pathlib import Path
import requests

from src.config import (
    TIKTOK_CLIENT_KEY,
    TIKTOK_CLIENT_SECRET,
    TIKTOK_COOKIES_JSON,
    TIKTOK_PRIVACY_LEVEL,
    TIKTOK_REFRESH_TOKEN,
    TIKTOK_UPLOAD_MODE,
)
from src.story_generator import StoryPackage

TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_VIDEO_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
TIKTOK_STUDIO_UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload?lang=en"


def _refresh_tiktok_access_token() -> tuple[str, str | None]:
    """Exchanges TIKTOK_REFRESH_TOKEN for a fresh access_token via TikTok OAuth v2."""
    resp = requests.post(
        TIKTOK_TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": TIKTOK_CLIENT_KEY,
            "client_secret": TIKTOK_CLIENT_SECRET,
            "grant_type": "refresh_token",
            "refresh_token": TIKTOK_REFRESH_TOKEN,
        },
        timeout=30,
    )
    resp.raise_for_status()
    payload = resp.json()
    if "access_token" not in payload:
        raise RuntimeError(f"TikTok OAuth refresh failed: {payload}")
    return payload["access_token"], payload.get("refresh_token")


def _upload_via_official_api(video_path: Path, story_pkg: StoryPackage) -> str:
    """Uploads the 9:16 video using TikTok's official Content Posting API v2."""
    print(f"      [TikTok-Official] Refreshing OAuth2 token and uploading {video_path.name}...")
    access_token, _ = _refresh_tiktok_access_token()

    video_size = video_path.stat().st_size
    chunk_size = video_size if video_size <= 60 * 1024 * 1024 else 10 * 1024 * 1024
    total_chunk_count = math.ceil(video_size / chunk_size)

    caption = f"{story_pkg.title} - {story_pkg.tiktok_caption}"[:2200]

    privacy_candidates = [TIKTOK_PRIVACY_LEVEL]
    if "SELF_ONLY" not in privacy_candidates:
        privacy_candidates.append("SELF_ONLY")

    init_data = None
    for privacy in privacy_candidates:
        init_resp = requests.post(
            TIKTOK_VIDEO_INIT_URL,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            json={
                "post_info": {
                    "title": caption,
                    "privacy_level": privacy,
                    "disable_duet": False,
                    "disable_comment": False,
                    "disable_stitch": False,
                },
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": video_size,
                    "chunk_size": chunk_size,
                    "total_chunk_count": total_chunk_count,
                },
            },
            timeout=30,
        )
        body = init_resp.json()
        err_code = body.get("error", {}).get("code", "ok")
        if init_resp.status_code == 200 and err_code == "ok":
            init_data = body["data"]
            if privacy != TIKTOK_PRIVACY_LEVEL:
                print(
                    "      [TikTok-Official] Note: App is unaudited, posted with privacy_level=SELF_ONLY."
                )
            break
        elif "unaudited" in str(err_code).lower() and privacy != "SELF_ONLY":
            print(
                f"      [TikTok-Official] {err_code} with {privacy}; retrying with SELF_ONLY..."
            )
            continue
        else:
            raise RuntimeError(f"TikTok video init failed: {body}")

    if not init_data:
        raise RuntimeError("TikTok video init returned no data.")

    upload_url = init_data["upload_url"]
    publish_id = init_data["publish_id"]

    with open(video_path, "rb") as f:
        for chunk_idx in range(total_chunk_count):
            chunk_bytes = f.read(chunk_size)
            start_byte = chunk_idx * chunk_size
            end_byte = start_byte + len(chunk_bytes) - 1
            put_resp = requests.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(chunk_bytes)),
                    "Content-Range": f"bytes {start_byte}-{end_byte}/{video_size}",
                },
                data=chunk_bytes,
                timeout=120,
            )
            put_resp.raise_for_status()

    print(f"      [TikTok-Official] Upload complete! publish_id={publish_id}")
    return f"tiktok://publish/{publish_id}"


def _parse_cookies_for_playwright(raw_cookies: str) -> list[dict]:
    """Parses exported browser cookies (JSON array or Netscape cookies.txt) for Playwright."""
    raw = raw_cookies.strip()
    pw_cookies: list[dict] = []

    if raw.startswith("["):
        for c in json.loads(raw):
            name = c.get("name", "")
            value = c.get("value", "")
            if not name:
                continue
            item: dict = {
                "name": name,
                "value": value,
                "domain": c.get("domain", ".tiktok.com"),
                "path": c.get("path", "/"),
                "secure": bool(c.get("secure", True)),
                "httpOnly": bool(c.get("httpOnly", False)),
            }
            exp = c.get("expirationDate") or c.get("expires")
            if exp:
                try:
                    item["expires"] = float(exp)
                except (TypeError, ValueError):
                    pass
            same_site = str(c.get("sameSite", "")).lower()
            if same_site in ("strict", "lax", "none"):
                item["sameSite"] = same_site.capitalize()
            pw_cookies.append(item)
        return pw_cookies

    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            domain, _, path, secure_str, exp_str, name, value = parts[:7]
            item = {
                "name": name,
                "value": value,
                "domain": domain,
                "path": path or "/",
                "secure": secure_str.upper() == "TRUE",
                "httpOnly": False,
            }
            try:
                exp_val = float(exp_str)
                if exp_val > 0:
                    item["expires"] = exp_val
            except ValueError:
                pass
            pw_cookies.append(item)
    return pw_cookies


def _dismiss_optional_popups(page) -> None:
    """Safely closes non-blocking TikTok Studio banners/tooltips WITHOUT clicking upload Cancel."""
    # 1. Cookie banner & tooltips (safe exact labels)
    for label in ("Allow all", "Got it", "Not now"):
        try:
            btn = page.get_by_role("button", name=label, exact=True).first
            if btn.count() > 0 and btn.is_visible():
                btn.click(timeout=1500, force=True)
                page.wait_for_timeout(300)
        except Exception:
            pass

    # 2. Specifically dismiss "Turn on automatic content checks?" modal ONLY (never upload Cancel!)
    try:
        # Match TUXModal / role=dialog case-insensitively
        checks_modal = page.locator("[role='dialog'], [class*='modal' i]").filter(
            has_text="automatic content checks"
        ).first
        if checks_modal.count() > 0 and checks_modal.is_visible():
            cancel_btn = checks_modal.get_by_role("button", name="Cancel").first
            if cancel_btn.count() > 0 and cancel_btn.is_visible():
                cancel_btn.click(timeout=1500, force=True)
                page.wait_for_timeout(300)
    except Exception:
        pass


def _upload_via_cookies(video_path: Path, story_pkg: StoryPackage) -> str:
    """
    Uploads the 9:16 video directly via Playwright to TikTok Studio using browser session cookies,
    handling modern TikTok Studio modals and strictly verifying publish confirmation.
    """
    from playwright.sync_api import sync_playwright

    pw_cookies = _parse_cookies_for_playwright(TIKTOK_COOKIES_JSON)
    if not pw_cookies:
        raise ValueError("TIKTOK_COOKIES_JSON could not be parsed into any valid cookies.")

    # Verify which account owns the cookie session (helpful for logs & debugging)
    account_handle = "unknown"
    try:
        jar = {c["name"]: c["value"] for c in pw_cookies if c.get("name")}
        info_resp = requests.get(
            "https://www.tiktok.com/passport/web/account/info/",
            cookies=jar,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Referer": "https://www.tiktok.com/",
            },
            timeout=15,
        )
        if info_resp.status_code == 200:
            data = info_resp.json().get("data", {})
            if data.get("username"):
                account_handle = f"@{data['username']}"
    except Exception:
        pass

    print(
        f"      [TikTok-Studio] Uploading {video_path.name} to TikTok account {account_handle}..."
    )

    caption = f"{story_pkg.title} — {story_pkg.tiktok_caption}"[:2000]

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 1000},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="en-US",
        )
        context.add_cookies(pw_cookies)
        page = context.new_page()

        try:
            page.goto(TIKTOK_STUDIO_UPLOAD_URL, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(4000)

            if "/login" in page.url.lower():
                raise RuntimeError(
                    "TikTok redirected to login page — your TIKTOK_COOKIES_JSON session expired. "
                    "Export fresh cookies from tiktok.com and update your secret."
                )

            _dismiss_optional_popups(page)

            # 1. Attach the 9:16 MP4 file
            file_input = page.locator("input[type='file']").first
            file_input.wait_for(state="attached", timeout=30000)
            file_input.set_input_files(str(video_path.resolve()))
            print("      [TikTok-Studio] Video attached; waiting for upload & processing...")

            # 2. Wait until the Post button becomes visible & enabled (up to 180s)
            post_btn = page.locator("button[data-e2e='post_video_button']").first
            post_btn.wait_for(state="attached", timeout=60000)
            print("      [TikTok-Studio] Upload form appeared; waiting for video to finish uploading...")

            ready = False
            for tick in range(90):
                _dismiss_optional_popups(page)
                try:
                    state = page.evaluate(
                        """() => {
                            const postBtn = document.querySelector("button[data-e2e='post_video_button']");
                            const btns = Array.from(document.querySelectorAll('button')).map(b => (b.innerText || '').trim());
                            const hasReplace = btns.some(t => t === 'Replace' || t.startsWith('Replace'));
                            const bodyTxt = (document.body.innerText || '');
                            const hasUploaded = bodyTxt.includes('Uploaded') || hasReplace;
                            const postEnabled = !!postBtn && !postBtn.disabled && postBtn.getAttribute('aria-disabled') !== 'true';
                            return {hasReplace, hasUploaded, postEnabled};
                        }"""
                    )
                    if state.get("hasUploaded") and state.get("postEnabled"):
                        ready = True
                        break
                    if tick % 5 == 0:
                        print(f"      [TikTok-Studio] Waiting... state={state}")
                except Exception:
                    pass
                page.wait_for_timeout(2000)

            if not ready:
                err_shot = video_path.parent / "tiktok_upload_debug.png"
                page.screenshot(path=str(err_shot), full_page=True)
                raise RuntimeError(
                    f"TikTok Studio Post button stayed disabled after 120s. Debug screenshot: {err_shot}"
                )

            print("      [TikTok-Studio] Video ready! Filling caption...")
            page.wait_for_timeout(1500)
            _dismiss_optional_popups(page)

            # 3. Fill the caption cleanly into the Draft.js / contenteditable box
            caption_box = page.locator("div[contenteditable='true']").first
            caption_box.wait_for(state="visible", timeout=15000)
            caption_box.click(timeout=5000, force=True)
            page.wait_for_timeout(300)
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(200)
            page.keyboard.insert_text(caption)
            page.wait_for_timeout(800)

            # 4. Scroll to and click the Post button
            _dismiss_optional_popups(page)
            post_btn.scroll_into_view_if_needed(timeout=5000)
            post_btn.click(timeout=10000, force=True)
            print("      [TikTok-Studio] Clicked Post; confirming publish...")

            # Handle optional "Continue to post?" / "Post now" confirmation dialog
            page.wait_for_timeout(2500)
            for confirm_label in ("Post now", "Continue to post", "Post"):
                try:
                    confirm_btn = page.locator("[role='dialog'], [class*='modal' i]").get_by_role(
                        "button", name=confirm_label, exact=True
                    ).first
                    if confirm_btn.count() > 0 and confirm_btn.is_visible():
                        confirm_btn.click(timeout=5000, force=True)
                        print(f"      [TikTok-Studio] Confirmed dialog button '{confirm_label}'.")
                        break
                except Exception:
                    pass

            # 5. Strictly verify that TikTok accepted and published the post
            confirmed = False
            for _ in range(30):
                cur_url = page.url.lower()
                if "/tiktokstudio/content" in cur_url or "/creator-center/content" in cur_url:
                    confirmed = True
                    break
                body_text = (page.locator("body").inner_text(timeout=3000) or "").lower()
                if any(
                    phrase in body_text
                    for phrase in (
                        "your video has been uploaded",
                        "video published",
                        "manage your posts",
                        "upload another video",
                        "your video is being uploaded",
                    )
                ):
                    confirmed = True
                    break
                page.wait_for_timeout(2000)

            if not confirmed:
                err_shot = video_path.parent / "tiktok_upload_debug.png"
                page.screenshot(path=str(err_shot), full_page=True)
                raise RuntimeError(
                    f"TikTok Studio did not confirm publish within 60s (URL: {page.url}). "
                    f"Debug screenshot saved to {err_shot}"
                )

            print(
                f"      [TikTok-Studio] Successfully published to {account_handle}! "
                f"(final URL: {page.url})"
            )
            return f"tiktok://studio-upload/{account_handle}"
        finally:
            context.close()
            browser.close()


def upload_to_tiktok(video_path: Path, story_pkg: StoryPackage) -> str | None:
    """
    Uploads the 9:16 story video to TikTok.
    Supports Official Content Posting API, direct TikTok Studio Playwright upload, or auto fallback.
    """
    has_official = bool(TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET and TIKTOK_REFRESH_TOKEN)
    has_cookies = bool(TIKTOK_COOKIES_JSON)

    if TIKTOK_UPLOAD_MODE == "official":
        if not has_official:
            raise ValueError(
                "TIKTOK_UPLOAD_MODE=official requires TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET, and TIKTOK_REFRESH_TOKEN."
            )
        return _upload_via_official_api(video_path, story_pkg)

    if TIKTOK_UPLOAD_MODE == "cookies":
        if not has_cookies:
            raise ValueError("TIKTOK_UPLOAD_MODE=cookies requires TIKTOK_COOKIES_JSON.")
        return _upload_via_cookies(video_path, story_pkg)

    # Auto mode: prefer official API if configured, otherwise TikTok Studio cookies
    if has_official:
        try:
            return _upload_via_official_api(video_path, story_pkg)
        except Exception as exc:
            print(f"      [TikTok] Official API failed ({exc}).")
            if has_cookies:
                print("      [TikTok] Falling back to TikTok Studio cookie uploader...")
                return _upload_via_cookies(video_path, story_pkg)
            raise

    if has_cookies:
        return _upload_via_cookies(video_path, story_pkg)

    print(
        "      [TikTok] Skipping upload: Neither Official TikTok OAuth credentials nor TIKTOK_COOKIES_JSON configured."
    )
    return None
