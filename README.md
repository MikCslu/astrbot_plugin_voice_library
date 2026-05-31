# astrbot_plugin_voice_library

**语音库插件 — LLM Tool 模式**

让 AstrBot 通过自然语言理解「唱歌」请求，播放本地音频文件。主 LLM 自主决策是否唱歌、唱哪首、如何回应。插件仅作为工具提供者，不拦截消息、不生成文本。

## 核心特性

- 🎤 **LLM 自主决策** — 主 LLM 判断是否唱歌、选歌、生成缓冲语，插件只负责播放音频
- 🧩 **Tool 架构** — 通过 `@filter.llm_tool()` 暴露 `sing_local_song` / `list_local_songs` 两个工具
- 📋 **歌单查询** — 无指定歌名时 LLM 自动查歌单并询问用户
- 🔇 **纯音频播放** — 不发送文字，所有文本（播前告知、播后回应）由 LLM 自主生成
- 🧠 **记忆自适应** — 成功播歌后自动/手动写入长期记忆，后续不再说「不会唱歌」
- 🎵 **多格式支持** — mp3/wav/ogg/flac/aac/m4a
- ⏱️ **分段开关** — QQ VIP 用户可关闭分段，整首直发（支持 5 分钟）

## 工作原理

```
用户: "丽，唱首歌"
  → 主 LLM 收到消息
  → LLM 判断：唱或不唱？
     ├─ 不唱 → LLM 生成拒绝文本（如「…今天不想唱。」）→ 结束
     └─ 唱   → LLM 生成前置缓冲语
              ├─ 消息含歌名 → sing_local_song(歌名) → 播放音频
              └─ 无歌名     → list_local_songs() → 展示歌单 → 等用户选歌
```

## 安装

### 方式一：AstrBot 插件市场（待上架）

在 AstrBot WebUI 插件市场搜索 `voice_library` 一键安装。

### 方式二：手动安装

```bash
cd AstrBot/data/plugins/
git clone https://github.com/mikcslu/astrbot_plugin_voice_library.git
docker restart astrbot  # 或重启你的 AstrBot 容器
```

### 方式三：源码部署

将 `main.py` 放到 `AstrBot/data/plugins/astrbot_plugin_voice_library/` 目录，重启 AstrBot。

## 配置

在 AstrBot WebUI → 插件配置 → `astrbot_plugin_voice_library` 中设置：

| 配置项 | 类型 | 默认 | 说明 |
|--------|------|------|------|
| `max_voice_sec` | int | 55 | 单段最长秒数，仅启用分段时生效 |
| `enable_segmentation` | bool | false | 是否启用音频分段。`false`=整首直发 |

> **`enable_segmentation` 说明**：普通 QQ 用户语音限制约 60 秒，建议 `true`。QQ VIP 用户支持 5 分钟语音，可设为 `false` 避免切分。

## 使用方法

### 自然语言交互（推荐）

直接 @bot 说：

```
丽，唱首歌
丽，唱首不可幸力
唱一个君的文字
来个歌单看看
```

### 命令

| 命令 | 别名 | 说明 |
|------|------|------|
| `/唱 <歌名>` | `/sing` | 直接播放本地音频 |
| `/声音列表` | `/voices` `/歌单` `/歌曲列表` | 列出所有已上传音频 |
| `/上传音频 <URL> [名称]` | `/upload` | 从 URL 下载音频到库 |
| `/删除声音 <歌名>` | `/delete` `/del` | 删除指定音频（仅管理员） |
| `/删除所有声音` | `/clear all` | 清空音频库（仅管理员） |
| `/播放 <歌名>` | `/play` `/放` | 在线搜索播放（预留接口） |

### 上传音频

**方法一：URL 上传**

```
/上传音频 https://example.com/song.mp3 歌名
```

**方法二：文件直接上传**

通过 SSH 或 WebUI 文件管理将音频文件放入：
```
AstrBot/data/plugins/astrbot_plugin_voice_library/audio_files/
```
然后在群里发送 `/唱 歌名` 或自然语言「唱首歌名」。

## 技术架构

```
@filter.llm_tool()           →  注册为主 LLM 可调用的工具
@filter.command()            →  传统命令路由
_event.send()                →  纯播放音频，不发文本
_ensure_segments()           →  ffmpeg 音频分段
_inject_playback_history()   →  已移除，由 LLM 缓冲语自然留存
_session_waiter / 概率系统    →  已移除，决策都归主 LLM
```

## 依赖

- **运行时**：无额外 Python 依赖（仅需 AstrBot 内置）
- **系统工具**：`ffmpeg` / `ffprobe`（用于非 MP3 格式转换和音频分段）

```bash
# Ubuntu/Debian
apt install ffmpeg

# Alpine (Docker)
apk add ffmpeg
```

## 插件开发参考

### 注册 LLM 工具

```python
@filter.llm_tool(name="sing_local_song")
async def sing_local_song(self, event: AstrMessageEvent, song_name: str) -> str:
    """播放本地语音库中的歌曲。

    使用建议（给 LLM 的决策规则）：
    - 当用户请求唱歌时，使用此工具。
    - 缓冲语中的歌名必须与传入的 song_name 一致。
    ...
    """
```

### Tool docstring 格式

工具描述需包含：
1. 工具功能说明
2. `使用建议（给 LLM 的决策规则）`：明确什么场景必须用、什么场景不用
3. `Args:` 参数说明（自动解析为工具参数）

参考 `aiimg_generate` 插件的 docstring 模式。

## 许可

MIT License

Copyright (c) 2026 mikcslu
