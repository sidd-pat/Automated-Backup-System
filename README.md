# Automated Backup System

A Python-based automated backup tool with incremental backups, compression, and a rich terminal UI.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)

## Features

- **Multi-source backup** — configure multiple directories in `config.json`
- **Incremental backups** — MD5 hash tracking; only changed/new files are archived
- **Zip compression** — each backup is a timestamped `.zip` file
- **Auto-cleanup** — prompts to delete backups older than the configured retention period
- **Retry logic** — configurable retry count and delay on failure
- **Structured logging** — writes to `backup.log` with timestamps, file counts, sizes, and errors
- **Rich terminal UI** — dashboard with color-coded status, source directory health, and progress bar

## Quick Start

```bash
# Clone the repo
git clone https://github.com/sidd-pat/Automated-Backup-System.git
cd Automated-Backup-System

# Install dependencies
pip install -r requirements.txt

# Edit config.json with your directories
# Then run
python main.py
```

## Configuration

Edit `config.json` to customize:

```json
{
    "source_directories": [
        "C:\\path\\to\\folder1",
        "C:\\path\\to\\folder2"
    ],
    "backup_destination": "C:\\path\\to\\backups",
    "schedule_time": "14:00",
    "retention_days": 30,
    "max_retries": 3,
    "retry_delay_seconds": 5
}
```

| Key | Description |
|-----|-------------|
| `source_directories` | List of directories to back up |
| `backup_destination` | Where backup zips are saved |
| `schedule_time` | Daily backup time (24h format) |
| `retention_days` | Delete backups older than this |
| `max_retries` | Retry attempts on failure |
| `retry_delay_seconds` | Wait between retries |

## How It Works

1. **Dashboard** — shows backup status, source dirs, last/next backup times
2. **Run now?** — option to trigger an immediate backup
3. **Incremental check** — hashes all source files, compares to the last manifest, zips only changes
4. **Cleanup** — lists expired backups and asks for confirmation before deleting
5. **Scheduler** — optionally runs the backup daily at the configured time


