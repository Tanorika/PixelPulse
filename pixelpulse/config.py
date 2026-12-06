"""Validated, atomic settings with one-way migration to the PixelPulse bridge."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import tempfile


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    schema_version: int = 2
    device_name: str = ""
    device_address: str = ""
    osc_host: str = "127.0.0.1"
    osc_port: int = 9000
    publish_interval: float = 0.5
    stale_timeout: float = 6.0
    reconnect_delay: float = 3.0
    scan_timeout: float = 8.0
    parameter_prefix: str = "PixelPulse"

    def validate(self, *, require_device: bool = True) -> Config:
        if self.schema_version != 2:
            raise ConfigError("配置版本不受支持，请在设置中重新保存。")
        if not isinstance(self.device_name, str) or not isinstance(self.device_address, str):
            raise ConfigError("设备名称和地址必须是文本。")
        if require_device and not (self.device_address.strip() or self.device_name.strip()):
            raise ConfigError("请先选择设备，或填写设备名称。")
        if not isinstance(self.osc_host, str):
            raise ConfigError("OSC 地址必须是 IP 地址。")
        try:
            ipaddress.ip_address(self.osc_host)
        except ValueError as exc:
            raise ConfigError("OSC 地址格式不正确，例如 127.0.0.1。") from exc
        if type(self.osc_port) is not int or not 1 <= self.osc_port <= 65535:
            raise ConfigError("OSC 端口必须是 1–65535 的整数。")
        for key, low, high, label in (
            ("publish_interval", 0.1, 5.0, "发送间隔"),
            ("stale_timeout", 2.0, 30.0, "数据超时"),
            ("reconnect_delay", 1.0, 60.0, "重连间隔"),
            ("scan_timeout", 2.0, 30.0, "扫描时长"),
        ):
            value = getattr(self, key)
            if type(value) not in (int, float) or not low <= value <= high:
                raise ConfigError(f"{label}必须在 {low:g}–{high:g} 秒之间。")
        if self.stale_timeout <= self.publish_interval:
            raise ConfigError("数据超时必须大于发送间隔。")
        if not isinstance(self.parameter_prefix, str) or not re.fullmatch(
            r"[A-Za-z0-9_][A-Za-z0-9_/-]{0,79}", self.parameter_prefix
        ) or self.parameter_prefix.endswith("/"):
            raise ConfigError("参数前缀只能包含字母、数字、下划线、短横线和斜线。")
        return self

    @classmethod
    def from_dict(cls, data: dict, *, require_device: bool = True) -> Config:
        if not isinstance(data, dict):
            raise ConfigError("配置文件必须是 JSON 对象。")
        if "osc_ip" in data and "osc_host" not in data:
            data = {**data, "osc_host": data["osc_ip"]}
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names}).validate(require_device=require_device)


def application_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_config_path(portable: bool = False) -> Path:
    folder = application_dir()
    if portable or (folder / ".portable").exists():
        return folder / "pixelpulse_config.json"
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / ".config") / "PixelPulse" / "config.json"


class ConfigStore:
    def __init__(self, path: Path, legacy_path: Path | None = None):
        self.path = Path(path)
        self.legacy_path = legacy_path
        self.config = Config()
        self.has_config = False
        self.error = ""
        self.migrated = False

    def load(self) -> Config:
        source = self.path
        legacy = False
        if not source.exists() and self.legacy_path and self.legacy_path.exists():
            source = self.legacy_path
            legacy = True
        if not source.exists():
            return self.config
        try:
            data = json.loads(source.read_text(encoding="utf-8-sig"))
            self.config = Config.from_dict(data, require_device=False)
            self.has_config = bool(self.config.device_name.strip() or self.config.device_address.strip())
            if legacy or any(key in data for key in (
                "protocol", "legacy_hr", "legacy_speed", "legacy_active", "osc_ip",
                "osc_address_hr", "osc_address_multiplier", "osc_address_bool", "update_interval",
            )):
                self.save(self.config, require_device=False)
                self.migrated = True
        except (ValueError, TypeError, OSError) as exc:
            self.error = f"配置读取失败：{exc}"
            self.has_config = False
        return self.config

    def save(self, config: Config, *, require_device: bool = True) -> None:
        config.validate(require_device=require_device)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=self.path.name + ".", suffix=".tmp", delete=False
            ) as stream:
                temporary = stream.name
                json.dump(asdict(config), stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
        self.config = config
        self.has_config = bool(config.device_name.strip() or config.device_address.strip())
        self.error = ""

    def reset(self) -> Config:
        defaults = Config()
        # Keep a canonical defaults file so the historical import cannot
        # restore the cleared device when the application starts again.
        self.save(defaults, require_device=False)
        self.migrated = False
        return defaults
