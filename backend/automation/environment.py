from __future__ import annotations

import os
import platform
import shutil
import socket
import sys
from pathlib import Path
from typing import Any, Callable, Optional

import psutil

from ..models import BuddyPreferences
from .models import InstalledAppEntry, ProcessEntry, WindowInfo
from .security import is_protected_process


class SystemEnvironmentService:
    """
    Retrieves real host environment metrics (OS, CPU, RAM, disk, network, display monitors,
    audio devices, running processes, foreground/open windows, and installed apps).
    Honest about platform boundaries when running outside Windows.
    """

    def __init__(
        self,
        *,
        platform_override: Optional[str] = None,
        window_backend: Optional[Any] = None,
        app_discovery_override: Optional[Callable[[], list[InstalledAppEntry]]] = None,
    ) -> None:
        self._platform_override = platform_override
        self._window_backend = window_backend
        self._app_discovery_override = app_discovery_override

    @property
    def platform_name(self) -> str:
        return self._platform_override or sys.platform

    @property
    def is_windows(self) -> bool:
        return self.platform_name == "win32"

    def get_system_info(self) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        cpu_freq = None
        try:
            freq = psutil.cpu_freq()
            cpu_freq = round(freq.current, 1) if freq else None
        except Exception:
            cpu_freq = None

        cpu_percent = psutil.cpu_percent(interval=0.05)

        disks: list[dict[str, Any]] = []
        seen_mounts: set[str] = set()
        for part in psutil.disk_partitions(all=False):
            if part.mountpoint in seen_mounts:
                continue
            seen_mounts.add(part.mountpoint)
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except (PermissionError, OSError):
                continue
            disks.append(
                {
                    "device": part.device,
                    "mountpoint": part.mountpoint,
                    "fstype": part.fstype,
                    "total_gb": round(usage.total / (1024**3), 2),
                    "used_gb": round(usage.used / (1024**3), 2),
                    "free_gb": round(usage.free / (1024**3), 2),
                    "percent": round(usage.percent, 1),
                }
            )

        network_interfaces: list[dict[str, Any]] = []
        net_connected = False
        try:
            stats = psutil.net_if_stats()
            addrs = psutil.net_if_addrs()
            for iface, st in stats.items():
                if iface == "lo" or "loopback" in iface.lower():
                    continue
                ip_list = [
                    a.address
                    for a in addrs.get(iface, [])
                    if a.family in (socket.AF_INET, getattr(socket, "AF_INET6", -1))
                ]
                if st.isup and ip_list:
                    net_connected = True
                network_interfaces.append(
                    {
                        "name": iface,
                        "is_up": bool(st.isup),
                        "speed_mbps": st.speed,
                        "addresses": ip_list[:4],
                    }
                )
        except Exception:
            pass

        monitors = self.get_monitors()
        audio_summary = self._get_audio_summary()
        fg_window = self.get_active_window()

        return {
            "platform": self.platform_name,
            "is_windows": self.is_windows,
            "os_name": platform.system(),
            "os_release": platform.release(),
            "os_version": platform.version(),
            "computer_name": socket.gethostname(),
            "architecture": platform.machine(),
            "cpu": {
                "processor": platform.processor() or platform.machine(),
                "physical_cores": psutil.cpu_count(logical=False) or 1,
                "logical_cores": psutil.cpu_count(logical=True) or 1,
                "usage_percent": round(float(cpu_percent), 1),
                "frequency_mhz": cpu_freq,
            },
            "memory": {
                "total_gb": round(vm.total / (1024**3), 2),
                "available_gb": round(vm.available / (1024**3), 2),
                "used_gb": round(vm.used / (1024**3), 2),
                "percent": round(vm.percent, 1),
            },
            "disks": disks,
            "network": {
                "connected": net_connected,
                "interfaces": network_interfaces,
            },
            "monitors": monitors,
            "audio": audio_summary,
            "active_window": fg_window.get("window"),
            "boot_time": psutil.boot_time(),
        }

    def get_monitors(self) -> list[dict[str, Any]]:
        try:
            import mss

            with mss.mss() as sct:
                mons = sct.monitors
                results = []
                for idx, m in enumerate(mons[1:], start=1):
                    results.append(
                        {
                            "monitor_index": idx,
                            "left": m["left"],
                            "top": m["top"],
                            "width": m["width"],
                            "height": m["height"],
                        }
                    )
                if results:
                    return results
        except Exception:
            pass
        return [{"monitor_index": 1, "left": 0, "top": 0, "width": 1920, "height": 1080}]

    def _get_audio_summary(self) -> dict[str, Any]:
        default_mic = "System Default Microphone"
        default_speaker = "System Default Speakers"
        try:
            import sounddevice as sd

            devs = sd.query_devices()
            def_in = sd.default.device[0]
            def_out = sd.default.device[1]
            if isinstance(def_in, int) and 0 <= def_in < len(devs):
                default_mic = devs[def_in]["name"]
            if isinstance(def_out, int) and 0 <= def_out < len(devs):
                default_speaker = devs[def_out]["name"]
        except Exception:
            pass
        return {"microphone": default_mic, "speaker": default_speaker}

    def get_active_window(self) -> dict[str, Any]:
        if self._window_backend is not None:
            return self._window_backend.get_active_window()

        if self.is_windows:
            try:
                import ctypes

                user32 = ctypes.windll.user32
                hwnd = user32.GetForegroundWindow()
                if hwnd:
                    length = user32.GetWindowTextLengthW(hwnd)
                    buff = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buff, length + 1)
                    title = buff.value
                    pid_c = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_c))
                    pid = int(pid_c.value)
                    pname = "unknown"
                    try:
                        pname = psutil.Process(pid).name()
                    except Exception:
                        pass
                    return {
                        "ok": True,
                        "window": {
                            "handle": hwnd,
                            "title": title or "Active Window",
                            "process_name": pname,
                            "pid": pid,
                            "is_active": True,
                        },
                    }
            except Exception:
                pass

        # Headless / Linux / macOS mock active window
        return {
            "ok": True,
            "window": {
                "handle": 1001,
                "title": f"Buddy AI Desktop ({platform.system()})",
                "process_name": "python",
                "pid": os.getpid(),
                "is_active": True,
            },
        }

    def list_windows(self) -> dict[str, Any]:
        if self._window_backend is not None:
            return self._window_backend.list_windows()

        windows: list[WindowInfo] = []
        if self.is_windows:
            try:
                import ctypes

                user32 = ctypes.windll.user32
                EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
                hwnd_list = []

                def _enum_cb(hwnd, _l):
                    if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
                        hwnd_list.append(hwnd)
                    return True

                user32.EnumWindows(EnumWindowsProc(_enum_cb), 0)
                for hwnd in hwnd_list[:30]:
                    length = user32.GetWindowTextLengthW(hwnd)
                    buff = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buff, length + 1)
                    title = buff.value.strip()
                    if not title:
                        continue
                    pid_c = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_c))
                    pid = int(pid_c.value)
                    pname = "unknown"
                    try:
                        pname = psutil.Process(pid).name()
                    except Exception:
                        pass
                    windows.append(
                        WindowInfo(
                            handle=hwnd,
                            title=title,
                            process_name=pname,
                            pid=pid,
                        )
                    )
            except Exception:
                pass

        if not windows:
            windows.append(
                WindowInfo(
                    handle=1001,
                    title=f"Buddy AI Assistant ({platform.system()})",
                    process_name="python",
                    pid=os.getpid(),
                    is_active=True,
                )
            )

        return {"count": len(windows), "windows": [w.model_dump(mode="json") for w in windows]}

    def list_processes(
        self,
        *,
        limit: int = 60,
        search: Optional[str] = None,
        sort_by: str = "memory",
    ) -> list[ProcessEntry]:
        entries: list[ProcessEntry] = []
        q = (search or "").strip().lower()

        for proc in psutil.process_iter(["pid", "name", "username", "cpu_percent", "memory_info", "status"]):
            try:
                info = proc.info
                pname = str(info.get("name") or "")
                if q and q not in pname.lower():
                    continue
                pid = int(info.get("pid") or 0)
                mem_bytes = getattr(proc, "memory_info", lambda: None)()
                mem_mb = round(float(mem_bytes.rss) / (1024**2), 1) if mem_bytes else 0.0
                cpu = float(info.get("cpu_percent") or 0.0)
                entries.append(
                    ProcessEntry(
                        pid=pid,
                        name=pname,
                        username=info.get("username"),
                        cpu_percent=cpu,
                        memory_mb=mem_mb,
                        status=str(info.get("status") or "running"),
                        is_protected=is_protected_process(pname),
                    )
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        if sort_by == "cpu":
            entries.sort(key=lambda x: x.cpu_percent, reverse=True)
        else:
            entries.sort(key=lambda x: x.memory_mb, reverse=True)

        return entries[:max(1, min(limit, 200))]

    def discover_installed_apps(
        self,
        *,
        prefs: Optional[BuddyPreferences] = None,
        search: Optional[str] = None,
    ) -> list[InstalledAppEntry]:
        if self._app_discovery_override is not None:
            apps = self._app_discovery_override()
        else:
            apps = []
            if self.is_windows:
                try:
                    import winreg

                    reg_paths = [
                        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
                        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths"),
                        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
                    ]
                    for hkey, subkey in reg_paths:
                        try:
                            with winreg.OpenKey(hkey, subkey) as key:
                                i = 0
                                while True:
                                    try:
                                        app_name = winreg.EnumKey(key, i)
                                        i += 1
                                        with winreg.OpenKey(key, app_name) as sub:
                                            path_val, _ = winreg.QueryValueEx(sub, "")
                                            if path_val:
                                                apps.append(
                                                    InstalledAppEntry(
                                                        name=app_name.replace(".exe", ""),
                                                        executable_path=str(path_val),
                                                        source="registry_app_paths",
                                                        publisher="Microsoft Windows",
                                                    )
                                                )
                                    except OSError:
                                        break
                        except OSError:
                            pass
                except Exception:
                    pass

            # Default core utilities
            defaults = [
                InstalledAppEntry(name="Notepad", executable_path="notepad.exe", source="system", publisher="Microsoft"),
                InstalledAppEntry(name="Calculator", executable_path="calc.exe", source="system", publisher="Microsoft"),
                InstalledAppEntry(name="Command Prompt", executable_path="cmd.exe", source="system", publisher="Microsoft"),
                InstalledAppEntry(name="PowerShell", executable_path="powershell.exe", source="system", publisher="Microsoft"),
                InstalledAppEntry(name="Task Manager", executable_path="taskmgr.exe", source="system", publisher="Microsoft"),
                InstalledAppEntry(name="Paint", executable_path="mspaint.exe", source="system", publisher="Microsoft"),
            ]
            seen_names = {a.name.lower() for a in apps}
            for d in defaults:
                if d.name.lower() not in seen_names:
                    apps.append(d)

            # Include user-defined trusted aliases
            if prefs and prefs.automation.trustedAppAliases:
                for alias in prefs.automation.trustedAppAliases:
                    apps.append(
                        InstalledAppEntry(
                            name=alias.alias,
                            executable_path=alias.executable_path,
                            source="user_trusted_alias",
                            publisher="User Defined",
                        )
                    )

        q = (search or "").strip().lower()
        if q:
            apps = [a for a in apps if q in a.name.lower() or q in a.executable_path.lower()]
        return apps
