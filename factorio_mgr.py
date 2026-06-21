import os
import json
import secrets
import socket
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, date
from typing import List, Optional

import config
import models
from rcon import RconClient, RconError


class FactorioManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._process: Optional[subprocess.Popen] = None
        self._rcon_port: int = 0
        self._rcon_password: str = ""
        self._rcon_client: Optional[RconClient] = None
        self._save_name: str = ""
        self._owner: Optional[dict] = None
        self._started_at: Optional[float] = None
        self._paused: bool = False
        self._session_start: float = 0.0
        self._total_paused_seconds: float = 0.0
        self._pause_start: Optional[float] = None
        self._reported_minutes: int = 0
        self._logs: deque = deque(maxlen=500)
        self._reader_thread: Optional[threading.Thread] = None
        self._timer_thread: Optional[threading.Thread] = None
        self._stop_timer = threading.Event()
        self._status_message: str = "就绪"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _find_free_port(self) -> int:
        for port in range(config.RCON_PORT_START, config.RCON_PORT_END + 1):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", port)) != 0:
                    return port
        raise RuntimeError("没有可用的 RCON 端口")

    def _log_line(self, line: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self._logs.append(f"[{ts}] {line}")

    def _reader_loop(self):
        try:
            for line in iter(self._process.stdout.readline, b""):
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                self._log_line(text)
        except Exception as e:
            self._log_line(f"日志读取异常: {e}")
        finally:
            try:
                self._process.stdout.close()
            except Exception:
                pass

    def _time_tracker(self):
        """仅负责在 Factorio 运行期间监控剩余时长，耗尽时自动关停（非管理员）。"""
        while not self._stop_timer.wait(config.TIME_CHECK_INTERVAL):
            with self._lock:
                if not self.is_running() or self._paused or not self._owner:
                    continue
                if self._owner.get("role") == "admin":
                    continue
                row = models.get_user_by_id(self._owner["id"])
                if not row:
                    continue
                remaining = models.remaining_minutes(row)
                if remaining <= 0:
                    self._log_line("可用时长已耗尽，正在保存并关闭服务器...")
                    try:
                        self.stop(save=True)
                    except Exception as e:
                        self._log_line(f"自动关闭失败: {e}")

    def _wait_for_rcon(self, timeout: float = 60.0) -> RconClient:
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            try:
                client = RconClient("127.0.0.1", self._rcon_port, self._rcon_password, timeout=3.0)
                client.connect()
                return client
            except Exception as e:
                last_err = e
                time.sleep(0.5)
        raise RuntimeError(f"RCON 连接失败: {last_err}")

    def _write_mod_list(self, enabled_mods=None):
        # enabled_mods 为 None 时保留现有启用状态；为列表时按列表设置
        explicit = None
        if enabled_mods is not None:
            explicit = set(enabled_mods)
            explicit.add("base")

        existing = []
        if os.path.exists(config.MOD_LIST):
            try:
                existing = json.load(open(config.MOD_LIST, "r", encoding="utf-8")).get("mods", [])
            except Exception:
                existing = []

        existing_by_name = {entry.get("name"): entry for entry in existing}

        # 扫描 mods 目录，把所有 zip 包加进去
        if os.path.isdir(config.MODS_DIR):
            for fname in os.listdir(config.MODS_DIR):
                if not fname.endswith(".zip"):
                    continue
                stem = fname[:-4]
                name = stem.split("_")[0] if "_" in stem else stem
                if name not in existing_by_name and name != "base":
                    existing_by_name[name] = {"name": name, "enabled": False}

        mods_out = [{"name": "base", "enabled": True}]
        for name in sorted(existing_by_name.keys()):
            if name == "base":
                continue
            entry = existing_by_name[name]
            enabled = name in explicit if explicit else bool(entry.get("enabled", False))
            mods_out.append({"name": name, "enabled": enabled})

        os.makedirs(config.MODS_DIR, exist_ok=True)
        with open(config.MOD_LIST, "w", encoding="utf-8") as f:
            json.dump({"mods": mods_out}, f, indent=2, ensure_ascii=False)

    def _remove_mod_from_list(self, mod_name: str):
        if not os.path.exists(config.MOD_LIST):
            return
        try:
            data = json.load(open(config.MOD_LIST, "r", encoding="utf-8"))
            data["mods"] = [m for m in data.get("mods", []) if m.get("name") != mod_name]
            with open(config.MOD_LIST, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def is_running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    def start(self, save_name: str, enabled_mods: List[str], user: dict) -> dict:
        with self._lock:
            if self.is_running():
                raise RuntimeError("Factorio 服务器已经在运行")

            save_path = os.path.join(config.SAVES_DIR, save_name)
            if not os.path.isfile(save_path):
                raise FileNotFoundError(f"存档不存在: {save_name}")

            row = models.get_user_by_id(user["id"])
            remaining = models.remaining_minutes(row)
            if remaining <= 0 and user["role"] != "admin":
                raise RuntimeError("可用时长已用完，无法启动服务器")

            self._rcon_port = self._find_free_port()
            self._rcon_password = secrets.token_urlsafe(16)
            self._write_mod_list(enabled_mods)

            cmd = [
                config.FACTORIO_BIN,
                "--start-server", save_path,
                "--server-settings", config.SERVER_SETTINGS,
                "--rcon-port", str(self._rcon_port),
                "--rcon-password", self._rcon_password,
            ]

            self._process = subprocess.Popen(
                cmd,
                cwd=config.FACTORIO_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
            self._save_name = save_name
            self._owner = dict(user)
            self._started_at = time.time()
            self._session_start = time.time()
            self._paused = False
            self._total_paused_seconds = 0.0
            self._pause_start = None
            self._reported_minutes = 0
            self._logs.clear()
            self._stop_timer.clear()

            self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._reader_thread.start()

            try:
                self._rcon_client = self._wait_for_rcon(timeout=90.0)
            except Exception as e:
                # 启动失败，清理
                self._process.kill()
                self._process.wait()
                self._cleanup_after_stop()
                raise RuntimeError(f"服务器启动失败，无法连接 RCON: {e}")

            self._timer_thread = threading.Thread(target=self._time_tracker, daemon=True)
            self._timer_thread.start()

            self._status_message = "运行中"
            models.log_action(
                user["username"], "启动服务器", f"存档={save_name}, mods={enabled_mods}, rcon_port={self._rcon_port}"
            )
            return self.status()

    def pause(self, user: dict) -> dict:
        with self._lock:
            if not self.is_running():
                raise RuntimeError("服务器未运行")
            if self._paused:
                return self.status()
            try:
                self._rcon_client.command("/pause")
                self._paused = True
                self._pause_start = time.time()
                models.log_action(user["username"], "暂停服务器", f"存档={self._save_name}")
                self._status_message = "已暂停"
            except Exception as e:
                raise RuntimeError(f"暂停失败: {e}")
        return self.status()

    def resume(self, user: dict) -> dict:
        with self._lock:
            if not self.is_running():
                raise RuntimeError("服务器未运行")
            if not self._paused:
                return self.status()
            try:
                self._rcon_client.command("/resume")
                if self._pause_start is not None:
                    self._total_paused_seconds += time.time() - self._pause_start
                    self._pause_start = None
                self._paused = False
                models.log_action(user["username"], "恢复服务器", f"存档={self._save_name}")
                self._status_message = "运行中"
            except Exception as e:
                raise RuntimeError(f"恢复失败: {e}")
        return self.status()

    def stop(self, save: bool = True, user: Optional[dict] = None, reason: str = "手动停止") -> dict:
        with self._lock:
            if not self.is_running():
                return self.status()
            try:
                if save:
                    self._rcon_client.command("/save")
                    time.sleep(1.0)
                self._rcon_client.command("/quit")
            except Exception as e:
                self._log_line(f"RCON 停止命令发送失败: {e}")
            try:
                self._process.wait(timeout=15.0)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()

            self._cleanup_after_stop()

            username = user["username"] if user else (self._owner["username"] if self._owner else "system")
            models.log_action(username, "停止服务器", f"存档={self._save_name}, 原因={reason}")
            return self.status()

    def _cleanup_after_stop(self):
        self._stop_timer.set()
        if self._rcon_client:
            try:
                self._rcon_client.close()
            except Exception:
                pass
        self._rcon_client = None
        self._process = None
        self._rcon_port = 0
        self._rcon_password = ""
        self._save_name = ""
        self._owner = None
        self._started_at = None
        self._paused = False
        self._session_start = 0.0
        self._total_paused_seconds = 0.0
        self._pause_start = None
        self._reported_minutes = 0
        self._status_message = "就绪"

    def status(self) -> dict:
        with self._lock:
            running = self.is_running()
            elapsed = 0
            remaining = 0
            owner_name = None
            if running and self._started_at and self._owner:
                elapsed = int(time.time() - self._started_at)
                row = models.get_user_by_id(self._owner["id"])
                if row:
                    remaining = models.remaining_minutes(row)
                owner_name = self._owner["username"]
            return {
                "running": running,
                "paused": self._paused if running else False,
                "save": self._save_name if running else "",
                "owner": owner_name,
                "started_at": self._started_at,
                "elapsed_seconds": elapsed,
                "remaining_minutes": remaining,
                "status_message": self._status_message,
                "logs": list(self._logs),
                "rcon_port": self._rcon_port if running else 0,
            }

    def force_kill(self, user: dict) -> dict:
        with self._lock:
            if not self.is_running():
                return self.status()
            try:
                self._process.kill()
                self._process.wait(timeout=5.0)
            except Exception as e:
                self._log_line(f"强制结束失败: {e}")
            self._cleanup_after_stop()
        models.log_action(user["username"], "强制结束服务器", "")
        return self.status()

    def list_saves(self) -> List[str]:
        if not os.path.isdir(config.SAVES_DIR):
            return []
        return sorted([f for f in os.listdir(config.SAVES_DIR) if f.endswith(".zip")])

    def list_mods(self) -> List[dict]:
        entries = []
        if os.path.exists(config.MOD_LIST):
            try:
                data = json.load(open(config.MOD_LIST, "r", encoding="utf-8"))
                entries = data.get("mods", [])
            except Exception:
                entries = []

        # 扫描文件，补齐未列出的 mod
        listed_names = {e.get("name") for e in entries}
        if os.path.isdir(config.MODS_DIR):
            for fname in sorted(os.listdir(config.MODS_DIR)):
                if not fname.endswith(".zip"):
                    continue
                stem = fname[:-4]
                name = stem.split("_")[0] if "_" in stem else stem
                if name not in listed_names:
                    entries.append({"name": name, "enabled": False})

        uploads = {e["mod_name"]: dict(e) for e in self._mod_upload_records()}
        result = []
        for e in entries:
            name = e.get("name")
            rec = uploads.get(name)
            result.append({
                "name": name,
                "enabled": bool(e.get("enabled", False)),
                "filename": rec.get("filename") if rec else None,
                "uploaded_by": rec.get("uploaded_by") if rec else None,
            })
        return result

    def _mod_upload_records(self):
        with models._lock, models.get_db() as conn:
            rows = conn.execute("SELECT * FROM mod_uploads").fetchall()
            return [dict(r) for r in rows]

    def upload_mod(self, file_storage, username: str) -> dict:
        filename = file_storage.filename
        if not filename.endswith(".zip"):
            raise ValueError("只能上传 .zip 格式的 mod")
        stem = filename[:-4]
        mod_name = stem.split("_")[0] if "_" in stem else stem
        if not mod_name:
            raise ValueError("无法识别 mod 名称")

        save_path = os.path.join(config.MODS_DIR, filename)
        file_storage.save(save_path)

        # 更新 mod-list.json，默认不启用，保留已有启用状态
        self._write_mod_list()
        models.record_mod_upload(filename, mod_name, username)
        models.log_action(username, "上传 mod", filename)
        return {"name": mod_name, "filename": filename}

    def delete_mod(self, mod_name: str, user: dict) -> dict:
        if mod_name == "base":
            raise ValueError("不能删除 base mod")

        # 找到对应的文件
        target_file = None
        if os.path.isdir(config.MODS_DIR):
            for fname in os.listdir(config.MODS_DIR):
                if not fname.endswith(".zip"):
                    continue
                stem = fname[:-4]
                name = stem.split("_")[0] if "_" in stem else stem
                if name == mod_name:
                    target_file = fname
                    break

        if not target_file:
            raise FileNotFoundError(f"未找到 mod 文件: {mod_name}")

        # 权限检查：管理员或上传者
        rec = models.get_mod_upload_record(target_file)
        if user["role"] != "admin" and (not rec or rec["uploaded_by"] != user["username"]):
            raise PermissionError("只有管理员或上传者可以删除该 mod")

        os.remove(os.path.join(config.MODS_DIR, target_file))
        models.delete_mod_upload_record(target_file)
        self._remove_mod_from_list(mod_name)
        models.log_action(user["username"], "删除 mod", target_file)
        return {"deleted": target_file}

    def upload_save(self, file_storage, username: str) -> dict:
        filename = file_storage.filename
        if not filename.endswith(".zip"):
            raise ValueError("只能上传 .zip 格式的存档")
        save_path = os.path.join(config.SAVES_DIR, filename)
        file_storage.save(save_path)
        models.log_action(username, "上传存档", filename)
        return {"filename": filename}


manager = FactorioManager()
