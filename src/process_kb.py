"""
Process Knowledge Base — explains what common Windows and macOS processes do,
whether they're safe to kill, and why they might spike.
"""

import subprocess
import sys
import os

# Reliability ratings
ESSENTIAL = "ESSENTIAL"       # Windows will break without it
RECOMMENDED = "RECOMMENDED"   # Important for security/functionality
OPTIONAL = "OPTIONAL"         # User app, safe to kill
SUSPICIOUS = "SUSPICIOUS"     # Unknown or potentially unwanted

KNOWN_PROCESSES = {
    # === Windows Core ===
    "system": {
        "description": "Windows NT kernel. Handles core OS operations, hardware abstraction, and memory management.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": [
            "Heavy disk I/O from other processes (kernel mediates all I/O)",
            "Driver issues causing kernel-level resource consumption",
            "Memory-mapped file operations",
        ],
    },
    "system idle process": {
        "description": "Placeholder process that runs when CPU has nothing to do. High CPU here means the system is IDLE, not busy.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["High CPU % on this process is NORMAL — it means CPU is free."],
    },
    "smss.exe": {
        "description": "Session Manager Subsystem. Starts the Windows session, handles environment variables and subsystem startup.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Rarely spikes. If it does, possible system corruption."],
    },
    "csrss.exe": {
        "description": "Client/Server Runtime Subsystem. Manages console windows, thread creation/deletion, and shutdown.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Console-heavy applications", "Many windows being created/destroyed"],
    },
    "wininit.exe": {
        "description": "Windows Initialization process. Launches critical system services at boot.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Only active during boot."],
    },
    "winlogon.exe": {
        "description": "Handles Windows login/logout, Ctrl+Alt+Del, user profile loading, and screen locking.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Profile loading", "Group policy processing"],
    },
    "services.exe": {
        "description": "Service Control Manager. Starts, stops, and manages all Windows services.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Many services starting simultaneously"],
    },
    "lsass.exe": {
        "description": "Local Security Authority. Handles authentication, password changes, and security tokens.",
        "category": "Windows Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Active Directory lookups", "Multiple login attempts", "Security policy updates"],
    },

    # === Windows Services (svchost) ===
    "svchost.exe": {
        "description": "Service Host — runs multiple Windows services inside a shared process. Each instance hosts different services (Windows Update, BITS, Audio, Network, etc.).",
        "category": "Windows Services",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": [
            "Windows Update downloading/installing (BITS service)",
            "DCOM/RPC processing",
            "DNS caching",
            "Event logging",
            "Background Intelligent Transfer (BITS)",
            "Check which service inside: use 'tasklist /svc /fi \"pid eq <PID>\"'",
        ],
    },

    # === Windows Update & Maintenance ===
    "tiworker.exe": {
        "description": "Windows Modules Installer Worker. Installs, modifies, and removes Windows updates and optional components.",
        "category": "Windows Update",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": [
            "Installing Windows updates (very disk-heavy)",
            "Checking for updates",
            "Runs during idle periods by design",
        ],
    },
    "trustedinstaller.exe": {
        "description": "Windows Modules Installer. Handles installation of Windows updates and system component changes.",
        "category": "Windows Update",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": ["Installing system updates", "Component store maintenance"],
    },
    "musnotification.exe": {
        "description": "Windows Update notification handler. Displays update notifications and manages update UI.",
        "category": "Windows Update",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Checking update status"],
    },
    "wuauserv": {
        "description": "Windows Update service. Manages automatic Windows Update detection and download.",
        "category": "Windows Update",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": ["Scanning for updates", "Downloading update packages"],
    },

    # === Security ===
    "msmpeng.exe": {
        "description": "Windows Defender Antimalware Service Executable. Real-time virus/malware scanning engine.",
        "category": "Security",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": [
            "Scheduled full scan (very heavy disk I/O + CPU)",
            "Real-time scanning of file access",
            "Definition update processing",
            "Scanning large files or archives",
            "Commonly triggers during idle — by design",
        ],
    },
    "msseces.exe": {
        "description": "Microsoft Security Essentials UI component.",
        "category": "Security",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["UI rendering during scan progress"],
    },
    "smartscreen.exe": {
        "description": "Windows SmartScreen. Checks downloaded files and apps against Microsoft's reputation database.",
        "category": "Security",
        "reliability": RECOMMENDED,
        "safe_to_kill": True,
        "spike_reasons": ["Checking file reputation after download"],
    },

    # === Search & Indexing ===
    "searchindexer.exe": {
        "description": "Windows Search Indexer. Builds and maintains the file search index for fast file/content search.",
        "category": "Search",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Rebuilding search index (heavy disk I/O)",
            "Indexing new/changed files",
            "Initial index build after install",
            "Triggers during idle periods",
        ],
    },
    "searchprotocolhost.exe": {
        "description": "Windows Search Protocol Host. Helper for SearchIndexer — handles reading file contents.",
        "category": "Search",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Active file content parsing during indexing"],
    },
    "searchfilterhost.exe": {
        "description": "Windows Search Filter Host. Parses specific file types for indexing (PDF, Office docs, etc.).",
        "category": "Search",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Processing complex file types"],
    },

    # === Cloud & Sync ===
    "onedrive.exe": {
        "description": "Microsoft OneDrive cloud storage client. Syncs files between local disk and OneDrive cloud.",
        "category": "Cloud Sync",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Bulk file sync (upload/download)",
            "Initial sync after login",
            "Detecting and processing file changes",
            "Often syncs during idle periods",
        ],
    },
    "dropbox.exe": {
        "description": "Dropbox cloud storage client. Syncs files to Dropbox cloud.",
        "category": "Cloud Sync",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["File sync", "Indexing local files", "LAN sync discovery"],
    },
    "googledrivesync.exe": {
        "description": "Google Drive sync client. Syncs files to Google Drive.",
        "category": "Cloud Sync",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["File sync", "Photo upload processing"],
    },

    # === Browsers ===
    "chrome.exe": {
        "description": "Google Chrome browser. Each tab, extension, and plugin runs as a separate process.",
        "category": "Browser",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "JavaScript-heavy websites",
            "Memory leak from long-running tabs",
            "Extensions consuming resources",
            "Auto-update in background",
            "Media playback (video/audio)",
        ],
    },
    "msedge.exe": {
        "description": "Microsoft Edge browser (Chromium-based). Same multi-process architecture as Chrome.",
        "category": "Browser",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Same as Chrome (Chromium engine)",
            "Background tabs with active content",
            "Extensions",
        ],
    },
    "firefox.exe": {
        "description": "Mozilla Firefox browser. Uses multi-process for content, GPU, and extensions.",
        "category": "Browser",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Active web content", "Extensions", "Memory usage grows over time"],
    },

    # === Communication ===
    "teams.exe": {
        "description": "Microsoft Teams. Chat, video conferencing, and collaboration platform (Electron app).",
        "category": "Communication",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Electron framework — multiple processes, high base memory",
            "Video calls (CPU-heavy)",
            "Chat/notification processing",
            "Indexing chat history",
        ],
    },
    "slack.exe": {
        "description": "Slack messaging app (Electron-based). Workplace communication tool.",
        "category": "Communication",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Electron overhead", "Message sync", "Media processing"],
    },
    "discord.exe": {
        "description": "Discord voice/text chat app (Electron-based). Gaming and community communication.",
        "category": "Communication",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Voice processing", "Overlay rendering", "Electron memory usage"],
    },

    # === Development ===
    "code.exe": {
        "description": "Visual Studio Code editor (Electron-based). Source code editor with extensions.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Extensions (TypeScript server, linters, formatters)",
            "File watching on large repositories",
            "Integrated terminal processes",
            "Search indexing workspace",
        ],
    },
    "node.exe": {
        "description": "Node.js runtime. Executes JavaScript outside the browser. Used by many dev tools.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Build processes", "Dev servers", "Package installation", "Linting"],
    },
    "python.exe": {
        "description": "Python interpreter. Runs Python scripts and applications.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Script execution", "Package build", "Data processing"],
    },
    "pythonw.exe": {
        "description": "Python interpreter (windowless). Runs Python scripts without a console window.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Background Python scripts", "GUI applications"],
    },

    # === System Utilities ===
    "explorer.exe": {
        "description": "Windows Explorer. Manages the desktop, taskbar, Start menu, and file browser windows.",
        "category": "Windows Shell",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": [
            "Thumbnail generation for folders with many images/videos",
            "Shell extensions from third-party software",
            "Context menu handlers",
        ],
    },
    "dwm.exe": {
        "description": "Desktop Window Manager. Renders all Windows visual effects — transparency, animations, thumbnails.",
        "category": "Windows Display",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["GPU-intensive desktop effects", "Multiple monitors", "High-DPI scaling"],
    },
    "taskhostw.exe": {
        "description": "Task Host Window. Runs scheduled tasks and background work items registered with Windows.",
        "category": "Windows Services",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Scheduled tasks executing", "Maintenance tasks during idle"],
    },
    "runtimebroker.exe": {
        "description": "Runtime Broker. Manages permissions for UWP (Microsoft Store) apps.",
        "category": "Windows Services",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["UWP apps requesting permissions", "Memory leak (known Windows bug)"],
    },
    "ctfmon.exe": {
        "description": "CTF Loader. Manages text input services — language bar, speech recognition, handwriting.",
        "category": "Windows Input",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Input method switching", "Speech recognition active"],
    },
    "spoolsv.exe": {
        "description": "Print Spooler. Manages print jobs and printer communication.",
        "category": "Windows Services",
        "reliability": RECOMMENDED,
        "safe_to_kill": True,
        "spike_reasons": ["Large print jobs", "Printer driver issues"],
    },
    "audiodg.exe": {
        "description": "Windows Audio Device Graph Isolation. Processes audio effects and enhancements.",
        "category": "Windows Audio",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Audio enhancement processing", "Multiple audio streams"],
    },

    # === Maintenance ===
    "defrag.exe": {
        "description": "Windows Disk Defragmenter/Optimizer. Defragments HDDs or optimizes (TRIM) SSDs.",
        "category": "Maintenance",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Scheduled disk optimization (heavy disk I/O)",
            "Defragmenting HDD — can take hours and kill disk performance",
        ],
    },
    "compattelrunner.exe": {
        "description": "Microsoft Compatibility Telemetry. Collects system data and sends to Microsoft for compatibility analysis.",
        "category": "Telemetry",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Scanning installed applications",
            "Collecting system diagnostics",
            "Known to cause high disk usage for extended periods",
        ],
    },
    "dismhost.exe": {
        "description": "DISM Host Servicing Process. Used for Windows image servicing (update cleanup, component store).",
        "category": "Maintenance",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Component store cleanup", "Update cleanup after patches"],
    },

    # === GPU & Graphics ===
    "nvcontainer.exe": {
        "description": "NVIDIA Container. Hosts various NVIDIA services — telemetry, updates, overlay features.",
        "category": "GPU",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["NVIDIA telemetry collection", "Driver update checks"],
    },
    "nvdisplay.container.exe": {
        "description": "NVIDIA Display Container. Manages NVIDIA display driver services.",
        "category": "GPU",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": ["Display driver operations", "Monitor configuration"],
    },

    # === Startup/Updaters ===
    "steamwebhelper.exe": {
        "description": "Steam built-in browser (Chromium-based). Powers Steam's UI, store, and overlay.",
        "category": "Gaming",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Steam store rendering", "Multiple embedded browser instances", "Game overlay"],
    },
    "steam.exe": {
        "description": "Steam gaming platform client. Game library, downloads, and social features.",
        "category": "Gaming",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Game updates downloading", "Library scan", "Shader pre-caching"],
    },
    "spotify.exe": {
        "description": "Spotify music streaming client.",
        "category": "Media",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Music streaming", "Offline download sync", "Chromium embedded browser"],
    },

    # =========================================================================
    # macOS Core Processes
    # =========================================================================
    "kernel_task": {
        "description": "macOS kernel process. Manages core OS operations, thermal management, and hardware abstraction.",
        "category": "macOS Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": [
            "Thermal throttling management (CPU is overheating)",
            "Heavy I/O operations mediated by the kernel",
            "Memory compression and virtual memory management",
        ],
    },
    "launchd": {
        "description": "macOS init system (PID 1). Starts and manages all system services, daemons, and agents.",
        "category": "macOS Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Many services starting simultaneously", "System boot"],
    },
    "windowserver": {
        "description": "macOS window compositor. Renders all screen content, manages displays, and handles input events.",
        "category": "macOS Display",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": [
            "Multiple monitors or high-resolution displays",
            "GPU-intensive desktop effects and animations",
            "Many windows open simultaneously",
        ],
    },
    "finder": {
        "description": "macOS file manager. Manages the desktop, file browser, and Dock integration.",
        "category": "macOS Shell",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": [
            "Generating thumbnails/previews for large folders",
            "Spotlight metadata queries",
            "Network share browsing",
        ],
    },
    "dock": {
        "description": "macOS Dock. Manages the application dock, Mission Control, and Spaces.",
        "category": "macOS Shell",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Mission Control animations", "Many running apps"],
    },
    "loginwindow": {
        "description": "macOS login window manager. Handles login, logout, fast user switching, and screen lock.",
        "category": "macOS Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Login/logout processing", "Screen lock activation"],
    },
    "mds": {
        "description": "Metadata Server. Core Spotlight indexing daemon that manages the search index.",
        "category": "macOS Search",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": [
            "Rebuilding Spotlight index (heavy disk I/O)",
            "Indexing new files after bulk copy",
            "Initial index build after OS update",
        ],
    },
    "mds_stores": {
        "description": "Spotlight index store manager. Reads file contents and metadata for Spotlight search.",
        "category": "macOS Search",
        "reliability": RECOMMENDED,
        "safe_to_kill": True,
        "spike_reasons": ["Active file content indexing", "Processing complex file types"],
    },
    "mdworker": {
        "description": "Spotlight index worker. Parses file contents for the Spotlight search index.",
        "category": "macOS Search",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Parsing documents for indexing", "Large file batch processing"],
    },
    "mdworker_shared": {
        "description": "Shared Spotlight index worker. Processes files for search indexing.",
        "category": "macOS Search",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Indexing new/changed files"],
    },
    "coreaudiod": {
        "description": "macOS Core Audio daemon. Manages all audio input/output and audio routing.",
        "category": "macOS Audio",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Multiple audio streams", "Audio device switching"],
    },
    "softwareupdated": {
        "description": "macOS Software Update daemon. Checks for and downloads system updates.",
        "category": "macOS Update",
        "reliability": RECOMMENDED,
        "safe_to_kill": True,
        "spike_reasons": ["Downloading updates", "Checking for updates", "Preparing update installation"],
    },
    "installd": {
        "description": "macOS package installer daemon. Handles app installations and updates.",
        "category": "macOS Update",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": ["Installing apps or updates"],
    },
    "xpcproxy": {
        "description": "XPC Services proxy. Launches and manages XPC helper services for sandboxed apps.",
        "category": "macOS Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Many services launching simultaneously"],
    },
    "cfprefsd": {
        "description": "macOS preferences daemon. Manages application and system preference storage.",
        "category": "macOS Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Heavy preference file reads/writes"],
    },
    "nsurlsessiond": {
        "description": "macOS URL session daemon. Handles background network downloads and uploads for apps.",
        "category": "macOS Network",
        "reliability": RECOMMENDED,
        "safe_to_kill": True,
        "spike_reasons": ["Background app downloads", "iCloud sync", "App update downloads"],
    },
    "cloudd": {
        "description": "iCloud sync daemon. Manages iCloud Drive file synchronization.",
        "category": "Cloud Sync",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Bulk file sync", "Photo library sync", "Initial iCloud setup"],
    },
    "bird": {
        "description": "iCloud Documents daemon. Handles iCloud document synchronization.",
        "category": "Cloud Sync",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Document sync", "Large file uploads"],
    },
    "xprotectservice": {
        "description": "macOS XProtect malware scanner. Built-in antimalware protection.",
        "category": "Security",
        "reliability": RECOMMENDED,
        "safe_to_kill": False,
        "spike_reasons": ["Scanning downloaded files", "Background malware definition updates"],
    },
    "amfid": {
        "description": "Apple Mobile File Integrity daemon. Validates code signatures and entitlements.",
        "category": "Security",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Verifying app signatures on launch"],
    },
    "distnoted": {
        "description": "Distributed notification daemon. Routes inter-process notifications.",
        "category": "macOS Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["Heavy notification traffic between apps"],
    },
    "logd": {
        "description": "macOS unified logging daemon. Manages the system log infrastructure.",
        "category": "macOS Core",
        "reliability": ESSENTIAL,
        "safe_to_kill": False,
        "spike_reasons": ["High log volume from apps or system events"],
    },
    "backupd": {
        "description": "Time Machine backup daemon. Manages automatic backups to Time Machine volumes.",
        "category": "Maintenance",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": [
            "Running a backup (heavy disk I/O)",
            "Initial backup of large volume",
            "Comparing file changes since last backup",
        ],
    },
    "photolibraryd": {
        "description": "Photos library daemon. Manages the Photos library, face detection, and sync.",
        "category": "macOS Apps",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Face/scene analysis on new photos", "iCloud Photo Library sync"],
    },
    "Google Chrome Helper": {
        "description": "Chrome renderer/plugin process. Runs tab content, extensions, and plugins.",
        "category": "Browser",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["JavaScript-heavy pages", "Extensions", "Media playback"],
    },
    "Safari": {
        "description": "Apple Safari web browser. Uses WebKit engine with per-tab process isolation.",
        "category": "Browser",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Active web content", "Extensions", "Tab memory accumulation"],
    },
    "com.apple.WebKit.WebContent": {
        "description": "Safari/WebKit content process. Renders web page content in a sandboxed process.",
        "category": "Browser",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["JavaScript execution", "Media playback", "Complex page rendering"],
    },
    "Spotify": {
        "description": "Spotify music streaming client.",
        "category": "Media",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Music streaming", "Offline download sync"],
    },
    "Slack": {
        "description": "Slack messaging app (Electron-based). Workplace communication tool.",
        "category": "Communication",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Electron overhead", "Message sync", "Media processing"],
    },
    "Discord": {
        "description": "Discord voice/text chat app (Electron-based).",
        "category": "Communication",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Voice processing", "Overlay rendering", "Electron memory usage"],
    },
    "Steam Helper": {
        "description": "Steam helper process (Chromium-based). Powers Steam UI and overlay.",
        "category": "Gaming",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Steam store rendering", "Game overlay"],
    },
    "Python": {
        "description": "Python interpreter. Runs Python scripts and applications.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Script execution", "Data processing", "Package builds"],
    },
    "node": {
        "description": "Node.js runtime. Executes JavaScript outside the browser.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Build processes", "Dev servers", "Package installation"],
    },
    "Electron": {
        "description": "Electron framework process. Used by VS Code, Slack, Discord, and many desktop apps.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Chromium rendering", "Extensions", "Background processing"],
    },
    "Code Helper": {
        "description": "Visual Studio Code helper process. Runs extensions and language servers.",
        "category": "Development",
        "reliability": OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Extensions", "File watching", "Search indexing"],
    },
}


def lookup_process(name: str) -> dict:
    """Look up a process by name. Returns info dict or None."""
    key = name.lower().strip()
    if key in KNOWN_PROCESSES:
        return KNOWN_PROCESSES[key]
    return None


def check_exe_signature(exe_path: str) -> dict:
    """Check if an executable is digitally signed."""
    result = {"signed": False, "publisher": "Unknown", "verified": False}
    if not exe_path or not os.path.exists(exe_path):
        return result

    if sys.platform == "win32":
        try:
            creation_flags = {"creationflags": subprocess.CREATE_NO_WINDOW}
            ps_cmd = f"""
            $sig = Get-AuthenticodeSignature '{exe_path}'
            @{{
                Status = $sig.Status.ToString()
                Publisher = if ($sig.SignerCertificate) {{ $sig.SignerCertificate.Subject }} else {{ 'Unknown' }}
            }} | ConvertTo-Json
            """
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True, text=True, timeout=10,
                **creation_flags,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                import json
                data = json.loads(proc.stdout.strip())
                result["signed"] = data.get("Status") == "Valid"
                result["verified"] = data.get("Status") == "Valid"
                result["publisher"] = data.get("Publisher", "Unknown")
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["codesign", "-dv", "--verbose=2", exe_path],
                capture_output=True, text=True, timeout=10)
            output = proc.stderr  # codesign outputs to stderr
            if "valid on disk" in output or "Authority=" in output:
                result["signed"] = True
                result["verified"] = True
                for line in output.splitlines():
                    if line.startswith("Authority="):
                        result["publisher"] = line.split("=", 1)[1]
                        break
        except Exception:
            pass

    return result


def get_process_info(name: str, exe_path: str = None) -> dict:
    """Get full info for a process — from KB or via signature check."""
    info = lookup_process(name)
    if info:
        return {
            "known": True,
            **info,
        }

    sig = check_exe_signature(exe_path) if exe_path else {}
    return {
        "known": False,
        "description": f"Unknown process. Exe: {exe_path or 'N/A'}",
        "category": "Unknown",
        "reliability": SUSPICIOUS if not sig.get("signed") else OPTIONAL,
        "safe_to_kill": True,
        "spike_reasons": ["Unknown — investigate manually"],
        "signature": sig,
    }
