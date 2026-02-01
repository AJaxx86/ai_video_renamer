import argparse
import base64
import concurrent.futures
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from openai import OpenAI
from tqdm import tqdm

# Try to import rich
try:
    from rich import box
    from rich.console import Console
    from rich.layout import Layout
    from rich.live import Live
    from rich.panel import Panel
    from rich.progress import track
    from rich.table import Table
    from rich.text import Text

    HAS_RICH = True
except ImportError:
    HAS_RICH = False
    # Fallback/Error handling handled in main logic


# --- CONFIGURATION & LOGGING ---
logging.basicConfig(
    level=logging.INFO, format="%(message)s", handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)


def setup_logger(debug_mode=False):
    if debug_mode:
        logger.setLevel(logging.DEBUG)
    else:
        logger.setLevel(logging.INFO)


# --- CLASS FOR CONFIGURATION ---
class AppConfig:
    def __init__(self):
        self.directory = None
        self.api_key = os.environ.get("OPENROUTER_API_KEY")
        self.duration = 20
        self.limit = 0
        self.min_movie_length = 60  # minutes
        self.model = "google/gemini-3-flash-preview"
        self.prompt_mode = "Film"
        self.skip_pattern = r"\[\d{4}\]"
        self.verbose = False
        self.output_path = None
        self.apply_path = None
        self.workers = 3  # Default to 3 workers
        self.auto_apply = False  # Auto-apply renames after analysis
        self.move_to = None  # Destination folder for processed files

        self.config_file = Path(__file__).parent / "config.json"
        self.load()

    def validation_error(self, message):
        return message

    def validate(self, mode="ANALYZE"):
        if mode == "ANALYZE":
            if not self.directory:
                return "Target Directory not set."
            if not self.api_key:
                return "API Key not set."
        return None

    def load(self):
        if self.config_file.exists():
            try:
                with open(self.config_file, "r") as f:
                    data = json.load(f)
                    if "directory" in data:
                        self.directory = data["directory"]
                    if "api_key" in data:
                        self.api_key = data["api_key"]
                    if "model" in data:
                        self.model = data["model"]
                    if "min_movie_length" in data:
                        self.min_movie_length = data["min_movie_length"]
                    if "limit" in data:
                        self.limit = data["limit"]
                    if "duration" in data:
                        self.duration = data["duration"]
                    if "prompt_mode" in data:
                        self.prompt_mode = data["prompt_mode"]
                    if "skip_pattern" in data:
                        self.skip_pattern = data["skip_pattern"]
                    if "workers" in data:
                        self.workers = data["workers"]
                    if "auto_apply" in data:
                        self.auto_apply = data["auto_apply"]
                    if "move_to" in data:
                        self.move_to = data["move_to"]
            except Exception as e:
                logger.error(f"⚠️ Failed to load config: {e}")

    def save(self):
        try:
            data = {
                "directory": self.directory,
                "api_key": self.api_key,
                "model": self.model,
                "min_movie_length": self.min_movie_length,
                "limit": self.limit,
                "duration": self.duration,
                "prompt_mode": self.prompt_mode,
                "skip_pattern": self.skip_pattern,
                "workers": self.workers,
                "auto_apply": self.auto_apply,
                "move_to": self.move_to,
            }
            with open(self.config_file, "w") as f:
                json.dump(data, f, indent=4)
        except Exception as e:
            logger.error(f"⚠️ Failed to save config: {e}")


# --- HELPER FUNCTIONS ---


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def check_dependencies(api_key):
    """Checks if critical dependencies are met."""
    if not api_key:
        logger.error("❌ CRITICAL ERROR: API Key not provided.")
        return False

    if shutil.which("ffmpeg"):
        return True

    possible_paths = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\WinGet\Links"),
        os.path.join(
            os.environ.get("LOCALAPPDATA", ""),
            r"Microsoft\WinGet\Packages\Gyan.FFmpeg_9.9.9.9_x64\ffmpeg\bin",
        ),
        r"C:\ffmpeg\bin",
        r"C:\Program Files\ffmpeg\bin",
        r"C:\Program Files (x86)\ffmpeg\bin",
    ]

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    winget_packages = os.path.join(local_app_data, r"Microsoft\WinGet\Packages")
    if os.path.exists(winget_packages):
        try:
            for item in os.listdir(winget_packages):
                if "Gyan.FFmpeg" in item:
                    candidate = os.path.join(winget_packages, item, "ffmpeg", "bin")
                    if os.path.isdir(candidate):
                        possible_paths.append(candidate)
                    candidate_root = os.path.join(winget_packages, item)
                    if os.path.isdir(candidate_root):
                        possible_paths.append(candidate_root)
        except:
            pass

    for p in possible_paths:
        if os.path.exists(os.path.join(p, "ffmpeg.exe")):
            logger.info(f"   ✅ Found FFmpeg at: {p}")
            os.environ["PATH"] += os.pathsep + p
            return True

    logger.error("❌ CRITICAL ERROR: 'ffmpeg' not found.")
    return False


def get_video_duration(input_path):
    try:
        cmd_probe = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            input_path,
        ]
        return float(subprocess.check_output(cmd_probe).decode().strip())
    except:
        return 0.0


def create_summary_clip(input_path, output_path, duration, clip_duration):
    try:
        t1, t2, t3 = 0, duration * 0.4, duration * 0.8
        cd = clip_duration

        # If video is too short for 3 separate clips, just take one chunk or the whole thing
        if duration < (clip_duration * 3.5):
            t1 = 0
            # If extremely short, just copy
            if duration < clip_duration:
                shutil.copy(input_path, output_path)
                return True

            # Simple trim for short videos
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                input_path,
                "-ss",
                "0",
                "-t",
                str(clip_duration),
                "-map",
                "0:v:0?",
                "-map",
                "0:a:0?",  # Use map 0:v:0? to pick first video stream if exists, ignore if not
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "30",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                output_path,
            ]
            subprocess.run(cmd, check=True)
            return True

        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            input_path,
            "-filter_complex",
            f"[0:v]trim=start={t1}:duration={cd},setpts=PTS-STARTPTS,scale=-2:480[v1];"
            f"[0:a]atrim=start={t1}:duration={cd},asetpts=PTS-STARTPTS[a1];"
            f"[0:v]trim=start={t2}:duration={cd},setpts=PTS-STARTPTS,scale=-2:480[v2];"
            f"[0:a]atrim=start={t2}:duration={cd},asetpts=PTS-STARTPTS[a2];"
            f"[0:v]trim=start={t3}:duration={cd},setpts=PTS-STARTPTS,scale=-2:480[v3];"
            f"[0:a]atrim=start={t3}:duration={cd},asetpts=PTS-STARTPTS[a3];"
            f"[v1][a1][v2][a2][v3][a3]concat=n=3:v=1:a=1[outv][outa]",
            "-map",
            "[outv]",
            "-map",
            "[outa]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "30",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            output_path,
        ]
        subprocess.run(cmd, check=True)
        return True
    except KeyboardInterrupt:
        raise
    except Exception as e:
        try:
            shutil.copy(input_path, output_path)
            return True
        except:
            return False


def get_ai_filename(client, video_path, parent_folder, config, is_feature):
    """Encodes video and asks Gemini for a filename."""
    try:
        with open(video_path, "rb") as video_file:
            video_base64 = base64.b64encode(video_file.read()).decode("utf-8")

        context_type = (
            "MAIN FEATURE FILM"
            if is_feature
            else "EXTRA/BONUS (Interview, Deleted Scene, etc)"
        )

        prompt = (
            "Rename this video file based on its audio and visual content. "
            "The video is a composite of 3 clips (start, middle, end).\n"
            f"Parent Folder: '{parent_folder}'\n"
            f"Video Context: This file is a {context_type} (> {config.min_movie_length} mins? {'Yes' if is_feature else 'No'}).\n\n"
            "NAMING RULES:\n"
            "1. Feature Film -> '[Title] - [Year]'\n"
            "   (Only if context says it is a MAIN FEATURE)\n"
            "2. Extras -> '[Simple Descriptive Title]'\n"
            "   (Context says it is an EXTRA. STRICTLY FORBIDDEN to include the Movie Title or Parent Folder Name as a prefix.\n"
            "    BAD: 'The Matrix - Deleted Scene', 'Matrix BTS'.\n"
            "    GOOD: 'Deleted Scene - Neo Wakes Up', 'Behind the Scenes - Bullet Time'.)\n"
            "3. Output ONLY the clean filename ending in .mkv."
        )

        # Use with_raw_response to access headers (metrics) and raw body
        response = client.chat.completions.with_raw_response.create(
            model=config.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "video_url",
                            "video_url": {
                                "url": f"data:video/mp4;base64,{video_base64}"
                            },
                        },
                    ],
                }
            ],
            extra_body={"usage": {"include": True}},
        )

        completion = response.parse()
        headers = response.headers

        cost = 0.0

        # 1. Try to extract cost from the response body (OpenRouter standard)
        try:
            # APIResponse stores the raw bytes in http_response.content
            raw_body = json.loads(response.http_response.content)
            if "usage" in raw_body and "cost" in raw_body["usage"]:
                cost = float(raw_body["usage"]["cost"])
        except Exception:
            pass

        # 2. Fallback to headers if body didn't have it
        if cost == 0.0:
            try:
                for k, v in headers.items():
                    if k.lower() == "x-openrouter-cost":
                        cost = float(v)
                        break
            except ValueError:
                pass

        content = completion.choices[0].message.content.strip()

        # --- REGEX CLEANER ---
        # Look for the last valid filename-like string ending in .mkv
        # Allows alphanumeric, spaces, dashes, underscores, parens, apostrophes
        pattern = r"(?P<filename>[\w\s\-\(\)\.\']+\.mkv)"
        candidates = re.findall(pattern, content)
        if candidates:
            content = candidates[-1].strip()
        # ---------------------

        usage = completion.usage
        return content, usage, cost

    except KeyboardInterrupt:
        raise
    except Exception as e:
        logger.error(f"   ⚠️ API/Network Error: {e}")
        return None, None, 0.0


def safe_filename(name):
    return "".join(x for x in name if x.isalnum() or x in " -_().")


# --- CORE LOGIC ---


def process_single_file(
    file_path, config, client, worker_id, status_callback, stop_event
):
    """
    Processes a single file with cancellation support and live status updates.
    """
    logs = []

    # Helper to check cancellation
    def check_cancel():
        if stop_event.is_set():
            raise KeyboardInterrupt("Cancelled by user")

    # Update status helper
    def set_status(msg):
        if status_callback:
            status_callback(worker_id, file_path.parent.name, file_path.name, msg)

    # Setup thread-local temp file
    thread_id = threading.get_ident()
    temp_preview = f"temp_preview_{thread_id}.mp4"

    try:
        set_status("Starting...")
        check_cancel()

        parent_folder = file_path.parent.name
        logs.append(f"\n📂 Processing: [{parent_folder}] {file_path.name}")

        set_status("Checking duration...")
        duration = get_video_duration(str(file_path))
        logs.append(f"   ⏱️  Duration: {duration:.1f}s")

        check_cancel()

        is_feature = duration > (config.min_movie_length * 60)
        logs.append(
            f"   ⚖️  Class: {'FEATURE (Keep in Root)' if is_feature else 'EXTRA (Move to extras/)'}"
        )

        # --- SMART SKIP ---
        if is_feature:
            match = re.search(r"\s\(\d{4}\)", file_path.stem)
            if match:
                logs.append("   ✅ Already correctly named. Skipping.")
                set_status("Skipped (Already Named)")
                return None, None, 0, 0.0, logs

        renamed_path = None
        usage = None
        cost = 0.0
        tokens = 0

        if is_feature:
            set_status("Processing Feature...")
            logs.append("   📂 Using Folder Name for Main Feature...")
            new_name = parent_folder
            clean_name = safe_filename(new_name)
            if not clean_name.lower().endswith(file_path.suffix.lower()):
                clean_name += file_path.suffix

            new_full_path = file_path.parent / clean_name

            # Collision
            if new_full_path.exists() and new_full_path != file_path:
                counter = 1
                base = new_full_path.stem
                ext = new_full_path.suffix
                while new_full_path.exists():
                    new_full_path = new_full_path.parent / f"{base} ({counter}){ext}"
                    counter += 1

            logs.append(f"   💡 Suggestion: {new_full_path}")
            renamed_path = str(new_full_path)
            set_status("Done (Feature)")

        else:
            # Extras -> Ask AI
            check_cancel()
            set_status("Generating Clip...")

            # We pass down check_cancel logic roughly by checking before long ops?
            # create_summary_clip uses generic subprocess, hard to interrupt cleanly without process kill
            # but we check before we start it.
            if create_summary_clip(
                str(file_path), temp_preview, duration, config.duration
            ):
                check_cancel()

                set_status("Asking AI...")
                logs.append("   🤖 Asking AI...")
                # Similar here, network call might block, but we check right before
                new_name, usage_obj, cost_val = get_ai_filename(
                    client, temp_preview, parent_folder, config, is_feature
                )

                check_cancel()
                set_status("Processing Response...")

                cost = cost_val
                if usage_obj:
                    tokens = usage_obj.total_tokens
                    logs.append(
                        f"   📊 Usage: {tokens} tokens (In: {usage_obj.prompt_tokens}, Out: {usage_obj.completion_tokens})"
                    )

                if cost > 0:
                    logs.append(f"   💰 Cost: ${cost:.6f}")
                elif cost == 0 and usage_obj:
                    logs.append(f"   💰 Cost: Not Reported (likely free tier)")

                if new_name:
                    clean_name = safe_filename(new_name)
                    if not clean_name.lower().endswith(file_path.suffix.lower()):
                        clean_name += file_path.suffix

                    if file_path.parent.name.lower() == "extras":
                        extras_dir = file_path.parent
                    else:
                        extras_dir = file_path.parent / "extras"

                    new_full_path = extras_dir / clean_name

                    # Collision
                    if new_full_path.exists() and new_full_path != file_path:
                        counter = 1
                        base = new_full_path.stem
                        ext = new_full_path.suffix
                        while new_full_path.exists():
                            new_full_path = (
                                new_full_path.parent / f"{base} ({counter}){ext}"
                            )
                            counter += 1

                    logs.append(f"   💡 Suggestion: {new_full_path}")
                    renamed_path = str(new_full_path)
                    set_status("Done (AI)")
                else:
                    logs.append("   ❓ AI returned no result.")
                    set_status("Failed (No Result)")

        return str(file_path), renamed_path, tokens, cost, logs

    except KeyboardInterrupt:
        set_status("Cancelled")
        return None, None, 0, 0.0, logs
    except Exception as e:
        logs.append(f"   ❌ Error processing file: {e}")
        set_status("Error")
        return None, None, 0, 0.0, logs
    finally:
        if os.path.exists(temp_preview):
            try:
                os.remove(temp_preview)
            except:
                pass


def run_analysis_logic(config):
    setup_logger(config.verbose)
    if not check_dependencies(config.api_key):
        return

    client = OpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key=config.api_key,
    )

    target_dir = Path(config.directory)
    if not target_dir.exists():
        logger.error(f"❌ Error: Directory not found: {target_dir}")
        return

    # Output File Setup
    if config.output_path:
        output_json = config.output_path
    else:
        json_dir = Path("jsons")
        json_dir.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        safe_model = config.model.replace("/", "-")
        safe_target_name = "".join(
            x
            for x in str(target_dir.absolute())
            .replace(":", "")
            .replace("\\", "_")
            .replace("/", "_")
            if x.isalnum() or x in " -_"
        )
        filename = f"{safe_model}, {safe_target_name} - {timestamp}.json"
        output_json = str(json_dir / filename)

    if HAS_RICH:
        console = Console()
        dashboard = AnalysisDashboard(config.workers, str(target_dir), config.model)
    else:
        # Fallback logging
        logger.info(f"--- 🎬 Smart Rename Analysis ---")
        logger.info(f"Directory: {target_dir}")
        logger.info(f"Heuristics: Films > {config.min_movie_length} mins")
        logger.info(f"Workers: {config.workers}")

    files_to_process = []
    skipped_count = 0
    skip_regex = re.compile(config.skip_pattern)
    folders_processed = 0

    if not HAS_RICH:
        logger.info("🔍 Scanning directory...")
    # ... scan logic ...
    # Using walk logic with Limit
    files_to_process = []
    primary_roots = []  # Track unique "film folders"

    folders_processed = 0  # This will track PRIMARY folders now
    skipped_count = 0

    stop_scan = False
    for root, dirs, files in os.walk(target_dir):
        if stop_scan:
            break

        has_video = False
        current_files = []

        for file in files:
            if file.lower().endswith((".mkv", ".mp4", ".avi", ".mov")):
                has_video = True
                fp = Path(root) / file
                if skip_regex.search(file):
                    skipped_count += 1
                else:
                    current_files.append(fp)

        if has_video:
            # Check if this is a subfolder of an already counted primary root
            current_path = Path(root)
            is_sub = False
            for p_root in primary_roots:
                # Check if current_path is inside p_root
                try:
                    current_path.relative_to(p_root)
                    is_sub = True
                    break
                except ValueError:
                    continue

            if not is_sub:
                # Top level of a new film/show
                if config.limit > 0 and folders_processed >= config.limit:
                    del dirs[:]  # Stop deeper recursion
                    stop_scan = True
                    continue  # Do not add these files

                primary_roots.append(current_path)
                folders_processed += 1

            # Always add files if we reach here (either is_sub or new folder within limit)
            files_to_process.extend(current_files)

    if HAS_RICH and dashboard:
        dashboard.total_files = len(files_to_process)
        console.print(
            f"[bold]📝 Found {len(files_to_process)} videos in {folders_processed} film folders (Skipped {skipped_count})[/bold]"
        )
    else:
        logger.info(
            f"📝 Found {len(files_to_process)} videos in {folders_processed} film folders (Skipped {skipped_count})"
        )

    renames = {}
    total_tokens = 0
    total_cost = 0.0

    stop_event = threading.Event()

    try:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=config.workers
        ) as executor:
            # Use Live Context if Rich is available
            with Live(
                dashboard.generate_layout() if HAS_RICH else None,
                refresh_per_second=4,
                screen=True,
            ) as live:
                # Map files to futures
                futures = {}
                for i, fp in enumerate(files_to_process):
                    worker_id = i % config.workers
                    futures[
                        executor.submit(
                            process_single_file,
                            fp,
                            config,
                            client,
                            worker_id,
                            dashboard.update_worker if HAS_RICH else None,
                            stop_event,
                        )
                    ] = fp

                # If no Rich, fallback to tqdm
                iterable = concurrent.futures.as_completed(futures)
                if not HAS_RICH:
                    iterable = tqdm(
                        iterable,
                        total=len(files_to_process),
                        desc="Processing",
                        unit="video",
                    )

                for future in iterable:
                    if stop_event.is_set():
                        break
                    try:
                        orig_path, new_path, tokens, cost, logs = future.result()

                        # Print logs if not Rich (Rich hides specific logs to keep clean UI, or we could add log panel)
                        if not HAS_RICH and logs:
                            for log_line in logs:
                                tqdm.write(log_line)

                        if orig_path and new_path:
                            renames[orig_path] = new_path
                            total_tokens += tokens
                            total_cost += cost
                            if HAS_RICH:
                                dashboard.add_result(orig_path, new_path, cost, tokens)
                                live.update(dashboard.generate_layout())
                        elif HAS_RICH and orig_path:
                            # Track failures/skips
                            dashboard.add_result(orig_path, None, 0, 0)
                            live.update(dashboard.generate_layout())

                    except KeyboardInterrupt:
                        stop_event.set()
                        if HAS_RICH:
                            # We can't really print inside live easily without breaking layout usually,
                            # but we can update status
                            pass
                        else:
                            tqdm.write("\n🛑 Interrupted!")
                        break

                    except Exception as e:
                        if not HAS_RICH:
                            tqdm.write(f"❌ Exception in worker: {e}")

    except KeyboardInterrupt:
        stop_event.set()
        logger.warning("\n🛑 Interrupted by user. Saving progress...")

    finally:
        if renames:
            try:
                with open(output_json, "w") as f:
                    json.dump(renames, f, indent=4)

                if HAS_RICH:
                    console.print(
                        f"\n[bold green]💾 Saved {len(renames)} suggestions to: {output_json}[/bold green]"
                    )
                    console.print(
                        f"📊 Total Stats: {total_tokens} tokens, ${total_cost:.4f} est. cost"
                    )
                else:
                    logger.info(
                        f"\n💾 Saved {len(renames)} suggestions to: {output_json}"
                    )
                    logger.info(
                        f"📊 Total Stats: {total_tokens} tokens, ${total_cost:.4f} est. cost"
                    )

                if config.limit > 0:
                    msg = f"⚠️  Note: Stopped after {config.limit} folders per --limit settings."
                    if HAS_RICH:
                        console.print(f"[yellow]{msg}[/yellow]")
                    else:
                        logger.info(msg)

                # Auto-apply renames if enabled
                if config.auto_apply:
                    logger.info("\n🔄 Auto-applying renames...")
                    apply_renames_from_dict(renames)

                    # Move processed folders if destination specified
                    if config.move_to:
                        logger.info(f"\n🚚 Moving processed folders to: {config.move_to}")
                        move_processed_folders(renames, config.move_to)

            except Exception as e:
                logger.error(f"❌ Failed to save JSON: {e}")
        else:
            logger.info("ℹ️  No renames generated.")


def apply_renames_from_dict(renames):
    """Apply renames from an in-memory dictionary."""
    if not renames:
        logger.info("ℹ️  No renames to apply.")
        return 0

    success_count = 0
    items = renames.items()
    if HAS_RICH:
        iterator = track(items, description="Renaming...", total=len(items))
    else:
        iterator = tqdm(items, desc="Renaming", unit="file")

    for original, new in iterator:
        orig_path = Path(original)
        new_path = Path(new)

        if not orig_path.exists():
            continue

        new_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            os.rename(orig_path, new_path)
            success_count += 1
        except OSError as e:
            logger.error(f"❌ Rename failed for {orig_path.name}: {e}")

    logger.info(
        f"\n🎉 Done! Successfully renamed {success_count}/{len(renames)} files."
    )
    return success_count


def run_apply_logic(json_path):
    if not os.path.exists(json_path):
        logger.error(f"❌ Error: JSON file not found: {json_path}")
        return

    try:
        with open(json_path, "r") as f:
            renames = json.load(f)
    except json.JSONDecodeError:
        logger.error(f"❌ Error: Invalid JSON file.")
        return

    logger.info(f"📂 Applying renames from: {json_path}")
    logger.info(f"🔢 Total items: {len(renames)}")

    success_count = 0
    items = renames.items()
    if HAS_RICH:
        iterator = track(items, description="Renaming...", total=len(items))
    else:
        iterator = tqdm(items, desc="Renaming", unit="file")

    for original, new in iterator:
        orig_path = Path(original)
        new_path = Path(new)

        if not orig_path.exists():
            continue

        new_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            os.rename(orig_path, new_path)
            success_count += 1
        except OSError as e:
            logger.error(f"❌ Rename failed for {orig_path.name}: {e}")

    logger.info(
        f"\n🎉 Done! Successfully renamed {success_count}/{len(renames)} files."
    )
    return success_count


def move_processed_folders(renames, destination):
    """
    Move processed film folders to destination directory.
    Identifies unique parent folders from the renames and moves them.
    """
    if not destination:
        return 0

    dest_path = Path(destination)
    if not dest_path.exists():
        try:
            dest_path.mkdir(parents=True, exist_ok=True)
            logger.info(f"📁 Created destination directory: {dest_path}")
        except Exception as e:
            logger.error(f"❌ Failed to create destination: {e}")
            return 0

    # Find unique film folders (parent directories of renamed files)
    folders_to_move = set()
    for original, new in renames.items():
        new_path = Path(new)
        # Get the film folder (parent of the file, or parent of extras/)
        if new_path.parent.name.lower() == "extras":
            film_folder = new_path.parent.parent
        else:
            film_folder = new_path.parent
        folders_to_move.add(film_folder)

    moved_count = 0
    for folder in folders_to_move:
        if not folder.exists():
            logger.warning(f"⚠️  Folder no longer exists: {folder}")
            continue

        dest_folder = dest_path / folder.name

        # Handle name collision
        if dest_folder.exists():
            counter = 1
            base_name = folder.name
            while dest_folder.exists():
                dest_folder = dest_path / f"{base_name} ({counter})"
                counter += 1

        try:
            shutil.move(str(folder), str(dest_folder))
            logger.info(f"📦 Moved: {folder.name} → {dest_folder}")
            moved_count += 1
        except Exception as e:
            logger.error(f"❌ Failed to move {folder.name}: {e}")

    logger.info(f"\n🚚 Moved {moved_count}/{len(folders_to_move)} folders to {destination}")
    return moved_count


class AnalysisDashboard:
    def __init__(self, num_workers, directory, model):
        self.num_workers = num_workers
        self.directory = directory
        self.model = model
        self.start_time = time.time()

        # State
        self.worker_status = {i: "Idle" for i in range(num_workers)}
        self.worker_file = {i: "-" for i in range(num_workers)}
        self.worker_parent = {i: "-" for i in range(num_workers)}
        self.history = []  # list of (old_name, new_name, cost)
        self.total_tokens = 0
        self.total_cost = 0.0
        self.completed_count = 0
        self.total_files = 0

        self.lock = threading.Lock()

    def update_worker(self, worker_id, parent, filename, status):
        with self.lock:
            self.worker_parent[worker_id] = parent
            self.worker_file[worker_id] = filename
            self.worker_status[worker_id] = status

    def add_result(self, old, new, cost, tokens):
        with self.lock:
            self.completed_count += 1
            self.total_cost += cost
            self.total_tokens += tokens

            # Shorten names for table
            parent_name = Path(old).parent.name
            old_short = Path(old).name
            if new:
                new_short = Path(new).name
                self.history.insert(0, (parent_name, old_short, new_short, cost))
            else:
                self.history.insert(0, (parent_name, old_short, "[Skipped/Error]", 0.0))

            # Keep history valid size
            if len(self.history) > 8:
                self.history.pop()

    def generate_layout(self):
        layout = Layout()
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="workers", size=self.num_workers + 4),
            Layout(name="history", ratio=1),
            Layout(name="footer", size=3),
        )

        # Header
        elapsed = time.time() - self.start_time
        layout["header"].update(
            Panel(
                f"📂 {self.directory} | 🧠 {self.model} | ⏱️  {elapsed:.1f}s | 🛑 Limit: {self.total_files}",
                title="🎬 Smart Rename Analysis",
                style="bold white on blue",
            )
        )

        # Workers Table
        table = Table(box=box.SIMPLE)
        table.add_column("ID", width=4, style="cyan")
        table.add_column("Parent Folder", style="magenta", ratio=1)
        table.add_column("File", ratio=1)
        table.add_column("Status", width=20, style="yellow")

        for i in range(self.num_workers):
            table.add_row(
                f"#{i}",
                self.worker_parent[i],
                self.worker_file[i],
                self.worker_status[i],
            )

        layout["workers"].update(Panel(table, title="👷 Workers", border_style="cyan"))

        # History Table
        h_table = Table(box=box.SIMPLE_HEAD)
        h_table.add_column("Parent", style="magenta")
        h_table.add_column("Original", ratio=1, style="dim")
        h_table.add_column("Suggestion", ratio=1, style="green")
        h_table.add_column("Cost", width=10, justify="right")

        for parent, old, new, cost in self.history:
            c_str = f"${cost:.4f}" if cost > 0 else "-"
            h_table.add_row(parent, old, new, c_str)

        layout["history"].update(
            Panel(
                h_table,
                title=f"📜 History (Last {len(self.history)})",
                border_style="green",
            )
        )

        # Footer
        layout["footer"].update(
            Panel(
                f"✅ Completed: {self.completed_count}/{self.total_files} | 💰 Cost: ${self.total_cost:.4f} | 📊 Tokens: {self.total_tokens}",
                style="bold white on black",
            )
        )

        return layout


def select_json_file():
    """
    Shows a menu to select recent JSON files for applying.
    """
    if not HAS_RICH:
        return prompt_string("Enter path to JSON file")

    json_dir = Path("jsons")
    if not json_dir.exists():
        return prompt_string("Enter path to JSON file")

    files = sorted(json_dir.glob("*.json"), key=os.path.getmtime, reverse=True)
    if not files:
        print("No JSON files found in jsons/.")
        return prompt_string("Enter path to JSON file")

    console = Console()
    table = Table(title="📂 Recent Rename Configurations")
    table.add_column("#", style="cyan", width=4)
    table.add_column("Date", style="dim")
    table.add_column("Filename", style="yellow")
    table.add_column("Size", justify="right")

    to_show = files[:10]
    for idx, f in enumerate(to_show):
        dt = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        size = f"{f.stat().st_size / 1024:.1f} KB"
        table.add_row(str(idx + 1), dt, f.name, size)

    console.print(table)
    console.print(
        "[dim]Enter number to select, or paste full path. 'c' to cancel.[/dim]"
    )

    val = input("Selection > ").strip()
    if val.lower() == "c":
        return None

    if val.isdigit():
        idx = int(val) - 1
        if 0 <= idx < len(to_show):
            return str(to_show[idx])

    # Otherwise treat as path
    return val.strip('"')


# --- TUI ---


def prompt_string(label, default=None):
    if default:
        val = input(f"{label} [{default}]: ").strip()
        return val if val else default
    else:
        return input(f"{label}: ").strip()


def prompt_int(label, default):
    val = input(f"{label} [{default}]: ").strip()
    if not val:
        return default
    try:
        return int(val)
    except:
        return default


def interactive_loop(config):
    while True:
        clear_screen()
        print("╔════════════════════════════════════════╗")
        print("║      🎬    Smart Renamer (TUI)         ║")
        print("╚════════════════════════════════════════╝")
        print(
            f" 📂 Directory : {config.directory if config.directory else '❌ Not Set'}"
        )
        print(f" 🔑 API Key   : {'✅ Set' if config.api_key else '❌ Not Set'}")
        print(f" 🧠 Model     : {config.model}")
        print(f" ⏱️  Min Film  : {config.min_movie_length} mins")
        print(f" 🛑 Limit     : {config.limit if config.limit > 0 else 'All Folders'}")
        print(f" 🔨 Workers   : {config.workers}")
        print("──────────────────────────────────────────")
        print(" 1. 📂 Set Target Directory")
        print(" 2. 🔑 Set API Key")
        print(" 3. ⚙️  Advanced Config")
        print(" 4. 🚀 RUN ANALYSIS (Generate JSON)")
        print(" 5. 💾 Apply Renames from JSON")
        print(" q. 🚪 Quit")
        print("──────────────────────────────────────────")

        choice = input("Select option: ").strip().lower()

        if choice == "1":
            d = input("Enter Path: ").strip().strip('"')
            if os.path.exists(d):
                config.directory = d
                config.save()
            else:
                input("❌ Path does not exist. Press Enter...")

        elif choice == "2":
            k = input("Enter OpenRouter Key: ").strip()
            if k:
                config.api_key = k
                config.save()

        elif choice == "3":
            advanced_config_loop(config)

        elif choice == "4":
            err = config.validate("ANALYZE")
            if err:
                input(f"❌ Cannot Run: {err}\nPress Enter...")
                continue

            print(f"\n🚀 Starting Analysis with {config.workers} workers...")
            run_analysis_logic(config)
            input("\n✅ Analysis Complete. Press Enter to return to menu...")

        elif choice == "5":
            path = select_json_file()
            if path and os.path.exists(path):
                run_apply_logic(path)
                input("\n✅ Done. Press Enter...")
            else:
                if path is not None:  # Not cancelled
                    input("❌ File not found. Press Enter...")

        elif choice == "q":
            print("Bye!")
            sys.exit(0)


def advanced_config_loop(config):
    while True:
        clear_screen()
        print("╔════════════════════════════════════════╗")
        print("║        ⚙️  Advanced Config             ║")
        print("╚════════════════════════════════════════╝")
        print(f"  model            = {config.model}")
        print(f"  min_movie_length = {config.min_movie_length}m")
        print(f"  duration         = {config.duration}s")
        print(f"  limit            = {config.limit}")
        print(f"  prompt_mode      = {config.prompt_mode}")
        print(f"  skip_pattern     = {config.skip_pattern}")
        print(f"  workers          = {config.workers}")
        print(f"  auto_apply       = {config.auto_apply}")
        print(f"  move_to          = {config.move_to if config.move_to else 'Not Set'}")
        print("──────────────────────────────────────────")
        print("Type 'key=value' to change a setting.")
        print("Type 'back' or 'b' to return.")
        print("──────────────────────────────────────────")

        val = input("Config > ").strip()

        if val.lower() in ["back", "b", "q", "exit"]:
            return

        if "=" not in val:
            input("❌ Invalid format. Use key=value. Press Enter...")
            continue

        key, value = [x.strip() for x in val.split("=", 1)]

        if key == "model":
            config.model = value
        elif key == "min_movie_length":
            try:
                config.min_movie_length = int(value)
            except:
                input("❌ Value must be an integer.")
                continue
        elif key == "duration":
            try:
                config.duration = int(value)
            except:
                input("❌ Value must be an integer.")
                continue
        elif key == "limit":
            try:
                config.limit = int(value)
            except:
                input("❌ Value must be an integer.")
                continue
        elif key == "workers":
            try:
                config.workers = int(value)
            except:
                input("❌ Value must be an integer.")
                continue
        elif key == "prompt_mode":
            if value in ["Film", "TV"]:
                config.prompt_mode = value
            else:
                input("❌ Value must be 'Film' or 'TV'.")
                continue
        elif key == "skip_pattern":
            config.skip_pattern = value
        elif key == "auto_apply":
            config.auto_apply = value.lower() in ["true", "1", "yes", "on"]
        elif key == "move_to":
            if value.lower() in ["none", "clear", ""]:
                config.move_to = None
            elif os.path.exists(value) or value:
                config.move_to = value
            else:
                input("❌ Path does not exist. Press Enter...")
                continue
        else:
            input(f"❌ Unknown setting: {key}. Press Enter...")
            continue

        config.save()


# --- ENTRY POINT ---


def main():
    # If arguments provided -> Headless Mode
    if len(sys.argv) > 1:
        parser = argparse.ArgumentParser(description="AI Video Renamer CLI")
        parser.add_argument("directory", nargs="?", help="Root directory")
        parser.add_argument("--api-key", help="OpenRouter API Key")
        parser.add_argument("--duration", type=int, default=20)
        parser.add_argument("--model", default="google/gemini-3-flash-preview")
        parser.add_argument("--prompt-mode", choices=["Film", "TV"], default="Film")
        parser.add_argument("--skip-pattern", default=r"\[\d{4}\]")
        parser.add_argument("--verbose", action="store_true")
        parser.add_argument("--output", help="Output JSON path")
        parser.add_argument("--apply", help="Apply JSON path")

        # New args
        parser.add_argument(
            "--min-movie-length",
            type=int,
            default=60,
            help="Minutes to consider a file a Main Feature",
        )
        parser.add_argument("--limit", type=int, default=0, help="Max folders to scan")
        parser.add_argument(
            "--workers",
            type=int,
            default=3,
            help="Number of parallel workers (default: 3)",
        )
        parser.add_argument(
            "--auto-apply",
            action="store_true",
            help="Automatically apply renames after analysis (no intermediate JSON needed)",
        )
        parser.add_argument(
            "--move-to",
            type=str,
            help="Move processed film folders to this destination after renaming",
        )

        args = parser.parse_args()

        config = AppConfig()
        if args.apply:
            run_apply_logic(args.apply)
            return

        if args.directory:
            config.directory = args.directory
        if args.api_key:
            config.api_key = args.api_key
        config.duration = args.duration
        config.model = args.model
        config.prompt_mode = args.prompt_mode
        config.skip_pattern = args.skip_pattern
        config.verbose = args.verbose
        config.output_path = args.output
        config.min_movie_length = args.min_movie_length
        config.limit = args.limit
        config.workers = args.workers
        config.auto_apply = args.auto_apply
        config.move_to = args.move_to

        err = config.validate("ANALYZE")
        if err:
            print(f"Error: {err}")
            sys.exit(1)

        run_analysis_logic(config)

    else:
        # TUI Mode
        config = AppConfig()
        interactive_loop(config)


if __name__ == "__main__":
    main()
