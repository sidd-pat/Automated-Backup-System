import os
import sys
import json
import hashlib
import shutil
import zipfile
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path

import schedule
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeElapsedColumn
from rich.prompt import Confirm
from rich.text import Text
from rich import box

# ---------------------------------------------------------------------------
# Globals
# ---------------------------------------------------------------------------
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
MANIFEST_NAME = ".backup_manifest.json"

console = Console()

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backup.log")
logging.basicConfig(
    filename=log_path,
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("backup")

# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def load_config() -> dict:
    """Load and validate configuration from config.json."""
    if not os.path.isfile(CONFIG_PATH):
        console.print(f"[bold red]ERROR:[/] Config file not found at {CONFIG_PATH}")
        sys.exit(1)
    with open(CONFIG_PATH, "r") as f:
        cfg = json.load(f)
    required = ["source_directories", "backup_destination", "schedule_time",
                 "retention_days", "max_retries", "retry_delay_seconds"]
    for key in required:
        if key not in cfg:
            console.print(f"[bold red]ERROR:[/] Missing config key: {key}")
            sys.exit(1)
    return cfg

# ---------------------------------------------------------------------------
# Hashing / manifest
# ---------------------------------------------------------------------------

def file_hash(filepath: str) -> str:
    """Return MD5 hex digest of a file."""
    h = hashlib.md5()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(dest_dir: str) -> dict:
    """Load the previous backup manifest (path -> hash)."""
    manifest_path = os.path.join(dest_dir, MANIFEST_NAME)
    if os.path.isfile(manifest_path):
        with open(manifest_path, "r") as f:
            return json.load(f)
    return {}


def save_manifest(dest_dir: str, manifest: dict) -> None:
    """Persist the manifest to the backup destination."""
    manifest_path = os.path.join(dest_dir, MANIFEST_NAME)
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)

# ---------------------------------------------------------------------------
# Core backup logic
# ---------------------------------------------------------------------------

def collect_files(source_dirs: list[str]) -> list[str]:
    """Walk all source directories and return a flat list of file paths."""
    files = []
    for src in source_dirs:
        if not os.path.isdir(src):
            logger.warning("Source directory does not exist: %s", src)
            console.print(f"  [yellow]⚠ Skipping missing source:[/] {src}")
            continue
        for root, _, filenames in os.walk(src):
            for fname in filenames:
                files.append(os.path.join(root, fname))
    return files


def run_backup(cfg: dict) -> bool:
    """
    Perform an incremental backup:
      1. Hash every source file.
      2. Compare against last manifest.
      3. Copy only changed / new files into a timestamped zip.
      4. Update the manifest.
    Returns True on success.
    """
    source_dirs: list[str] = cfg["source_directories"]
    dest_dir: str = cfg["backup_destination"]
    os.makedirs(dest_dir, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    zip_name = f"backup_{timestamp}.zip"
    zip_path = os.path.join(dest_dir, zip_name)

    old_manifest = load_manifest(dest_dir)
    new_manifest: dict[str, str] = {}

    all_files = collect_files(source_dirs)
    if not all_files:
        console.print("[yellow]No source files found. Nothing to back up.[/]")
        logger.info("No source files found – backup skipped.")
        return True

    copied, skipped = 0, 0
    total_size = 0

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=40),
        TextColumn("[cyan]{task.completed}/{task.total}[/]"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Backing up files…", total=len(all_files))

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fpath in all_files:
                progress.advance(task)
                try:
                    h = file_hash(fpath)
                except (OSError, PermissionError) as exc:
                    logger.error("Cannot read %s: %s", fpath, exc)
                    continue

                new_manifest[fpath] = h

                if old_manifest.get(fpath) == h:
                    skipped += 1
                    continue

                arcname = fpath  # preserve full path inside archive
                zf.write(fpath, arcname)
                fsize = os.path.getsize(fpath)
                total_size += fsize
                copied += 1

    # If nothing changed, remove the empty zip
    if copied == 0:
        os.remove(zip_path)
        console.print("[green]✔ All files up-to-date. No new backup created.[/]")
        logger.info("Incremental check: 0 changed files – no archive created.")
    else:
        zip_size = os.path.getsize(zip_path)
        save_manifest(dest_dir, new_manifest)
        console.print(
            f"[bold green]✔ Backup complete:[/] {zip_name}  "
            f"({zip_size / 1024:.1f} KB compressed)"
        )
        logger.info(
            "Backup created: %s | copied=%d skipped=%d raw_size=%d compressed=%d",
            zip_name, copied, skipped, total_size, zip_size,
        )

    # Always update the manifest so next run knows current state
    save_manifest(dest_dir, new_manifest)

    console.print(f"  Files copied: [cyan]{copied}[/]  |  Skipped (unchanged): [dim]{skipped}[/]")
    return True

# ---------------------------------------------------------------------------
# Retry wrapper
# ---------------------------------------------------------------------------

def run_backup_with_retry(cfg: dict) -> bool:
    max_retries: int = cfg.get("max_retries", 3)
    delay: int = cfg.get("retry_delay_seconds", 5)

    for attempt in range(1, max_retries + 1):
        try:
            console.print(f"\n[bold]▶ Backup attempt {attempt}/{max_retries}[/]")
            logger.info("Backup attempt %d/%d", attempt, max_retries)
            if run_backup(cfg):
                return True
        except Exception as exc:
            logger.error("Attempt %d failed: %s", attempt, exc)
            console.print(f"[bold red]✘ Attempt {attempt} failed:[/] {exc}")
            if attempt < max_retries:
                console.print(f"  Retrying in {delay}s…")
                time.sleep(delay)

    console.print("[bold red]✘ All backup attempts failed.[/]")
    logger.error("All %d backup attempts exhausted.", max_retries)
    return False

# ---------------------------------------------------------------------------
# Retention / cleanup
# ---------------------------------------------------------------------------

def cleanup_old_backups(cfg: dict) -> None:
    dest_dir: str = cfg["backup_destination"]
    retention_days: int = cfg["retention_days"]
    cutoff = datetime.now() - timedelta(days=retention_days)

    if not os.path.isdir(dest_dir):
        return

    old_zips: list[tuple[str, datetime]] = []
    for fname in os.listdir(dest_dir):
        if not fname.startswith("backup_") or not fname.endswith(".zip"):
            continue
        # Parse timestamp from filename
        try:
            ts_str = fname.removeprefix("backup_").removesuffix(".zip")
            ts = datetime.strptime(ts_str, "%Y-%m-%d_%H-%M-%S")
        except ValueError:
            continue
        if ts < cutoff:
            old_zips.append((os.path.join(dest_dir, fname), ts))

    if not old_zips:
        console.print(f"[dim]No backups older than {retention_days} days.[/]")
        return

    table = Table(title="Old Backups", box=box.SIMPLE)
    table.add_column("File", style="red")
    table.add_column("Date", style="dim")
    for path, ts in sorted(old_zips, key=lambda x: x[1]):
        table.add_row(os.path.basename(path), ts.strftime("%Y-%m-%d %H:%M"))
    console.print(table)

    if Confirm.ask(f"[yellow]Delete {len(old_zips)} old backup(s)?[/]"):
        for path, _ in old_zips:
            os.remove(path)
            logger.info("Deleted old backup: %s", os.path.basename(path))
        console.print("[green]✔ Old backups deleted.[/]")
    else:
        console.print("[dim]Skipped cleanup.[/]")

# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

def show_dashboard(cfg: dict) -> None:
    dest_dir: str = cfg["backup_destination"]
    source_dirs: list[str] = cfg["source_directories"]
    schedule_time: str = cfg["schedule_time"]

    # Find last backup
    last_backup = "Never"
    last_ts: datetime | None = None
    if os.path.isdir(dest_dir):
        for fname in sorted(os.listdir(dest_dir), reverse=True):
            if fname.startswith("backup_") and fname.endswith(".zip"):
                try:
                    ts_str = fname.removeprefix("backup_").removesuffix(".zip")
                    last_ts = datetime.strptime(ts_str, "%Y-%m-%d_%H-%M-%S")
                    last_backup = last_ts.strftime("%Y-%m-%d %H:%M:%S")
                except ValueError:
                    pass
                break

    # Next scheduled run
    now = datetime.now()
    sched_hour, sched_min = map(int, schedule_time.split(":"))
    next_run = now.replace(hour=sched_hour, minute=sched_min, second=0, microsecond=0)
    if next_run <= now:
        next_run += timedelta(days=1)

    # Source dirs table
    src_table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    src_table.add_column("Status")
    src_table.add_column("Path")
    for sd in source_dirs:
        exists = os.path.isdir(sd)
        icon = "[green]●[/]" if exists else "[red]●[/]"
        src_table.add_row(icon, sd)

    # Status colour
    if last_ts and (now - last_ts) < timedelta(days=1):
        status = Text("● Healthy", style="bold green")
    elif last_ts:
        status = Text("● Stale", style="bold yellow")
    else:
        status = Text("● No backups yet", style="bold red")

    info = Table.grid(padding=(0, 2))
    info.add_column(justify="right", style="bold")
    info.add_column()
    info.add_row("Status", status)
    info.add_row("Last Backup", last_backup)
    info.add_row("Next Scheduled", next_run.strftime("%Y-%m-%d %H:%M"))
    info.add_row("Destination", dest_dir)
    info.add_row("Retention", f"{cfg['retention_days']} days")
    info.add_row("Max Retries", str(cfg["max_retries"]))

    console.print()
    console.print(Panel(info, title="[bold cyan]Automated Backup System[/]", border_style="cyan", padding=(1, 2)))
    console.print(Panel(src_table, title="[bold]Source Directories[/]", border_style="dim", padding=(0, 1)))

# ---------------------------------------------------------------------------
# Scheduler loop
# ---------------------------------------------------------------------------

def scheduler_loop(cfg: dict) -> None:
    schedule_time: str = cfg["schedule_time"]

    def job():
        run_backup_with_retry(cfg)
        cleanup_old_backups(cfg)

    schedule.every().day.at(schedule_time).do(job)
    console.print(f"[dim]Scheduler running – daily at {schedule_time}. Press Ctrl+C to stop.[/]\n")
    logger.info("Scheduler started – daily at %s", schedule_time)

    try:
        while True:
            schedule.run_pending()
            time.sleep(30)
    except KeyboardInterrupt:
        console.print("\n[yellow]Scheduler stopped.[/]")
        logger.info("Scheduler stopped by user.")

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    cfg = load_config()
    show_dashboard(cfg)

    console.print()
    if Confirm.ask("[bold]Run a backup now?[/]", default=True):
        success = run_backup_with_retry(cfg)
        if success:
            cleanup_old_backups(cfg)

    console.print()
    if Confirm.ask("[bold]Start the daily scheduler?[/]", default=True):
        scheduler_loop(cfg)
    else:
        console.print("[dim]Exiting. Goodbye![/]")


if __name__ == "__main__":
    main()