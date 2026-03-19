# Codex 通知脚本

这个目录放的是 Codex CLI 自定义通知脚本。

当前 Codex CLI 官方明确支持的是 `notify` 配置项。
它会执行一个外部程序，并把 JSON 负载作为参数传给它。
这里的实现基于这层能力扩展了三件事：

- macOS 桌面通知
- 不同类型事件的人声播报
- 企业微信 webhook 消息推送

## 文件说明

- `notify.py`：主通知脚本
- `generate_voice_assets.py`：生成可爱女声音频素材
- `config.toml`：本地通知配置文件
- `config.example.toml`：`~/.codex/config.toml` 的最小配置片段
- `sounds/`：语音素材目录

## 两个配置文件

这里有两个不同作用的配置文件，不要混在一起：

1. `~/.codex/config.toml`

这个是 Codex CLI 自己的全局配置。
这里只需要加一行，让 Codex 调用当前目录下的通知脚本：

```toml
notify = ["python3", "codex_hooks/notify.py"]
```

2. `codex_hooks/config.toml`

这个是 `notify.py` 自己读取的本地配置文件。
桌面通知、人声播报、企微 webhook 都在这个文件里配，不再要求通过环境变量配置。

## 使用方式

1. 给脚本加执行权限：

```bash
chmod +x codex_hooks/notify.py
chmod +x codex_hooks/generate_voice_assets.py
```

2. 把 `config.example.toml` 里的 `notify = [...]` 那一行复制到
   `~/.codex/config.toml`。

3. 把 [config.example.toml](codex_hooks/config.example.toml)
   复制成同级目录下的 [config.toml](codex_hooks/config.toml)：

```bash
cp codex_hooks/config.example.toml \
   codex_hooks/config.toml
```

4. 编辑同级目录下的 [config.toml](codex_hooks/config.toml)。

5. 重启 Codex CLI。

## 本地配置模板

[config.example.toml](codex_hooks/config.example.toml)
就是本地配置模板，复制成 `config.toml` 后直接改值即可。

复制后的 [config.toml](codex_hooks/config.toml) 结构如下：

```toml
[desktop]
app = "com.googlecode.iterm2"

[voice]
enabled = true
sounds_dir = "sounds"
say_voice = "Tingting"
say_rate = 210

[wecom]
webhook = ""
msgtype = "markdown"
timeout = 5

[logging]
payload_log = ""
```

说明：

- `desktop.app`
  使用 `terminal-notifier` 时激活的应用。

- `voice.enabled`
  是否开启人声通知。

- `voice.sounds_dir`
  语音素材目录。相对路径会按 `codex_hooks/` 目录解析。

- `voice.say_voice`
  缺少语音素材时，回退到 macOS `say` 使用的声音名称。

- `voice.say_rate`
  `say` 的语速。

- `wecom.webhook`
  企业微信消息推送 webhook 地址。

- `wecom.msgtype`
  企微消息类型，支持 `markdown` 和 `text`。

- `wecom.timeout`
  企微 webhook 超时时间，单位秒。

- `logging.payload_log`
  可选。原始通知负载日志文件路径。

## 人声播报

脚本会先按事件分类选择一种人声通知：

- `complete`：完成
- `confirm`：待确认
- `warning`：提醒
- `error`：错误
- `stopped`：停止/中断

播放优先级如下：

1. 先找 `voice.sounds_dir` 里的同名音频文件
2. 如果找不到，就回退到 macOS `say`

### 直接使用系统中文女声

默认配置已经可以直接使用系统自带的 `say`：

```toml
[voice]
enabled = true
sounds_dir = "sounds"
say_voice = "Tingting"
say_rate = 210
```

### 生成可爱女声音频素材

如果你希望声音更像“可爱女声”，建议先生成固定音频素材：

```bash
pip install edge-tts miniaudio
python3 codex_hooks/generate_voice_assets.py
```

如果系统安装了 `ffmpeg`，脚本会优先使用 `ffmpeg` 转换音频。

生成完成后，`notify.py` 会优先播放：

- `complete.wav`
- `confirm.wav`
- `warning.wav`
- `error.wav`
- `stopped.wav`

## 企业微信 webhook

把 webhook 直接填到 [config.toml](codex_hooks/config.toml)：

```toml
[wecom]
webhook = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key"
msgtype = "markdown"
timeout = 5
```

支持两种消息格式：

- `markdown`
- `text`

默认使用 `markdown`，因为可读性更好。

推送内容会包含：

- 事件分类
- 当前目录
- 线程 ID
- 回合 ID
- 用户最近一条输入
- 助手最近一条消息摘要

## 可选项

- 安装 `terminal-notifier`，桌面通知体验会更好，且支持分组：

```bash
brew install terminal-notifier
```

- 如果没有安装 `terminal-notifier`，脚本会自动回退到 `osascript`。

## 负载字段

根据当前 Codex 官方文档，这个脚本接收一个 JSON 参数。
当前实现主要会读取这些字段：

- `type`
- `thread-id`
- `turn-id`
- `cwd`
- `input-messages`
- `last-assistant-message`
