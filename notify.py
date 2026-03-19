#!/usr/bin/env python3
"""Codex CLI 的 macOS 通知桥接脚本。

功能：
1. 把 Codex `notify` 传入的 JSON 负载转成桌面通知。
2. 按事件类型播放不同的人声提示：
   - 优先播放预生成的语音文件
   - 缺少语音文件时回退到 macOS `say`
3. 可选触发企业微信消息推送 webhook。

配置方式：
- Codex CLI 自己的 `notify = [...]` 仍然放在 `~/.codex/config.toml`
- 本脚本自身需要的配置统一读取同级目录下的 `config.toml`
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().with_name("config.toml")
SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULT_APP = "com.googlecode.iterm2"
DEFAULT_SAY_VOICE = "Tingting"
DEFAULT_SAY_RATE = 210
DEFAULT_WECOM_TIMEOUT = 5.0

SUPPORTED_TYPES = {
    "agent-turn-complete",
    "agent_turn_complete",
    "task_complete",
    "turn_aborted",
    "turn-aborted",
    "session_start",
    "session-start",
    "stopped",
    "blocked",
    "error",
    "warning",
    "shutdown_complete",
    "shutdown-complete",
}

EVENT_RULES = {
    "complete": {
        "labels": {"agent-turn-complete", "agent_turn_complete", "task_complete"},
        "speak": "完成啦~",
        "wecom_tag": "完成",
    },
    "confirm": {
        "labels": {"blocked", "approval_required", "approval-required", "session_start", "session-start"},
        "speak": "需要你确认一下哦~",
        "wecom_tag": "待确认",
    },
    "warning": {
        "labels": {"warning"},
        "speak": "有个提醒，记得看一下哦~",
        "wecom_tag": "提醒",
    },
    "error": {
        "labels": {"error"},
        "speak": "出错了，快来看看我呀~",
        "wecom_tag": "错误",
    },
    "stopped": {
        "labels": {"stopped", "turn_aborted", "turn-aborted", "shutdown_complete", "shutdown-complete"},
        "speak": "已经停下来了哦~",
        "wecom_tag": "已停止",
    },
}


def load_config() -> dict:
    if not CONFIG_PATH.is_file():
        return {}

    try:
        data = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as exc:
        print(f"读取 config.toml 失败: {exc}", file=sys.stderr)
        return {}

    return data if isinstance(data, dict) else {}


def config_section(config: dict, name: str) -> dict:
    value = config.get(name, {})
    return value if isinstance(value, dict) else {}


def config_value(config: dict, section: str, key: str, default=None):
    return config_section(config, section).get(key, default)


def config_bool(config: dict, section: str, key: str, default: bool) -> bool:
    value = config_value(config, section, key, default)
    if isinstance(value, bool):
        return value
    return default


def config_float(config: dict, section: str, key: str, default: float) -> float:
    value = config_value(config, section, key, default)
    if isinstance(value, (int, float)):
        return float(value)
    return default


def config_int(config: dict, section: str, key: str, default: int) -> int:
    value = config_value(config, section, key, default)
    if isinstance(value, int):
        return value
    return default


def config_str(config: dict, section: str, key: str, default: str = "") -> str:
    value = config_value(config, section, key, default)
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def resolve_path(raw: str) -> Path | None:
    if not raw:
        return None

    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = SCRIPT_DIR / path
    return path


def first_present(payload: dict, *keys: str):
    for key in keys:
        if key in payload and payload[key] not in (None, ""):
            return payload[key]
    return None


def escape_applescript(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def compact_text(value: str, limit: int) -> str:
    value = " ".join(value.split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def append_log(log_path: Path, payload: dict) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


def normalize_event_type(payload: dict) -> str:
    event_type = first_present(payload, "type", "event", "event_type", "eventType")
    if event_type:
        return str(event_type).strip()
    return ""


def extract_assistant_message(payload: dict) -> str:
    return compact_text(
        str(
            first_present(
                payload,
                "last-assistant-message",
                "last_assistant_message",
                "lastAssistantMessage",
                "last-agent-message",
                "last_agent_message",
                "lastAgentMessage",
                "message",
                "status_message",
                "statusMessage",
            )
            or "任务有新进展。"
        ),
        160,
    )


def extract_last_prompt(payload: dict) -> str:
    inputs = first_present(payload, "input-messages", "input_messages", "inputMessages") or []
    if not inputs:
        return ""
    return compact_text(str(inputs[-1]), 120)


def classify_event(payload: dict) -> str:
    event_type = normalize_event_type(payload).lower()
    for category, rule in EVENT_RULES.items():
        if event_type in rule["labels"]:
            return category

    assistant = extract_assistant_message(payload).lower()
    if any(token in assistant for token in {"error", "failed", "异常", "出错", "失败"}):
        return "error"
    if any(token in assistant for token in {"confirm", "approve", "确认", "审批"}):
        return "confirm"
    if any(token in assistant for token in {"stop", "aborted", "停止", "中断"}):
        return "stopped"
    if any(token in assistant for token in {"warn", "注意", "提醒"}):
        return "warning"
    return "complete"


def build_title(payload: dict, category: str) -> str:
    cwd = first_present(payload, "cwd", "working_directory", "workingDirectory") or "."
    cwd_name = Path(str(cwd)).name or "workspace"
    tag = EVENT_RULES[category]["wecom_tag"]
    return f"Codex · {tag} · {cwd_name}"


def build_message(payload: dict) -> str:
    assistant = extract_assistant_message(payload)
    prompt = extract_last_prompt(payload)
    if not prompt:
        return assistant
    return f"{assistant}\n\nPrompt: {prompt}"


def notify_terminal_notifier(title: str, message: str, payload: dict, config: dict) -> int:
    thread_id = first_present(payload, "thread-id", "thread_id", "threadId") or "default"
    command = [
        "terminal-notifier",
        "-title",
        title,
        "-message",
        message,
        "-group",
        "codex-" + str(thread_id),
    ]

    app = config_str(config, "desktop", "app", DEFAULT_APP)
    if app:
        command.extend(["-activate", app])

    return subprocess.run(command, check=False).returncode


def notify_osascript(title: str, message: str) -> int:
    script = (
        f'display notification "{escape_applescript(message)}" '
        f'with title "{escape_applescript(title)}"'
    )
    return subprocess.run(["osascript", "-e", script], check=False).returncode


def find_sound_file(category: str, config: dict) -> Path | None:
    sounds_dir = resolve_path(config_str(config, "voice", "sounds_dir", "sounds"))
    if sounds_dir is None:
        return None

    for suffix in (".wav", ".aiff", ".m4a", ".mp3"):
        candidate = sounds_dir / f"{category}{suffix}"
        if candidate.is_file():
            return candidate

    return None


def play_voice_file(path: Path) -> None:
    subprocess.Popen(
        ["afplay", str(path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def speak_with_say(text: str, config: dict) -> None:
    voice = config_str(config, "voice", "say_voice", DEFAULT_SAY_VOICE) or DEFAULT_SAY_VOICE
    rate = str(config_int(config, "voice", "say_rate", DEFAULT_SAY_RATE))
    subprocess.Popen(
        ["say", "-v", voice, "-r", rate, text],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def play_voice(category: str, config: dict) -> None:
    if not config_bool(config, "voice", "enabled", True):
        return

    sound_file = find_sound_file(category, config)
    if sound_file is not None and shutil.which("afplay"):
        play_voice_file(sound_file)
        return

    if shutil.which("say"):
        speak_with_say(EVENT_RULES[category]["speak"], config)


def build_wecom_payload(title: str, payload: dict, category: str, config: dict) -> dict:
    event_type = normalize_event_type(payload) or "unknown"
    cwd = first_present(payload, "cwd", "working_directory", "workingDirectory") or "."
    turn_id = first_present(payload, "turn-id", "turn_id", "turnId") or "-"
    thread_id = first_present(payload, "thread-id", "thread_id", "threadId") or "-"
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    prompt = extract_last_prompt(payload) or "-"
    assistant = extract_assistant_message(payload)

    msgtype = config_str(config, "wecom", "msgtype", "markdown").lower() or "markdown"
    if msgtype == "text":
        content = (
            f"{title}\n"
            f"时间：{now_text}\n"
            f"事件：{event_type}\n"
            f"分类：{EVENT_RULES[category]['wecom_tag']}\n"
            f"目录：{cwd}\n"
            f"线程：{thread_id}\n"
            f"回合：{turn_id}\n"
            f"用户输入：{prompt}\n"
            f"助手消息：{assistant}"
        )
        return {"msgtype": "text", "text": {"content": content[:2048]}}

    content = "\n".join(
        [
            f"# {title}",
            f"> 时间：`{now_text}`",
            f"> 事件：`{event_type}`",
            f"> 分类：`{EVENT_RULES[category]['wecom_tag']}`",
            f"> 目录：`{cwd}`",
            f"> 线程：`{thread_id}`",
            f"> 回合：`{turn_id}`",
            "",
            f"**用户输入**：{prompt}",
            "",
            f"**助手消息**：{assistant}",
        ]
    )
    return {"msgtype": "markdown", "markdown": {"content": content[:4096]}}


def send_wecom(title: str, payload: dict, category: str, config: dict) -> None:
    webhook = config_str(config, "wecom", "webhook", "")
    if not webhook:
        return

    body = json.dumps(
        build_wecom_payload(title, payload, category, config),
        ensure_ascii=False,
    ).encode("utf-8")
    timeout = config_float(config, "wecom", "timeout", DEFAULT_WECOM_TIMEOUT)
    request = urllib.request.Request(
        webhook,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        print(f"企微 webhook 发送失败: {exc}", file=sys.stderr)


def main() -> int:
    if len(sys.argv) != 2:
        print("用法: notify.py '<json-payload>'", file=sys.stderr)
        return 2

    try:
        payload = json.loads(sys.argv[1])
    except json.JSONDecodeError as exc:
        print(f"无效的 JSON 负载: {exc}", file=sys.stderr)
        return 2

    if not isinstance(payload, dict):
        print("负载必须是 JSON 对象", file=sys.stderr)
        return 2

    config = load_config()

    event_type = normalize_event_type(payload)
    if event_type and event_type not in SUPPORTED_TYPES:
        return 0

    log_path = resolve_path(config_str(config, "logging", "payload_log", ""))
    if log_path is not None:
        append_log(log_path, payload)

    category = classify_event(payload)
    title = build_title(payload, category)
    message = build_message(payload)

    if shutil.which("terminal-notifier"):
        code = notify_terminal_notifier(title, message, payload, config)
    else:
        code = notify_osascript(title, message)

    play_voice(category, config)
    send_wecom(title, payload, category, config)

    return code


if __name__ == "__main__":
    raise SystemExit(main())
