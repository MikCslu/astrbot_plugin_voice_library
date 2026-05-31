import os
import re
import asyncio
from typing import Optional, List

from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, register
from astrbot.api import logger
import astrbot.api.message_components as Comp


@register(
    "astrbot_plugin_voice_library",
    "mikcslu",
    "语音库插件 — LLM Tool 模式",
    "2.0.0",
)
class VoiceLibraryPlugin(Star):

    MAX_VOICE_SEC = 55

    def __init__(self, context: Context, config: dict):
        super().__init__(context)
        self.config = config
        self.audio_dir = os.path.join(os.path.dirname(__file__), "audio_files")
        os.makedirs(self.audio_dir, exist_ok=True)
        self._refresh_audio_list()
        self.MAX_VOICE_SEC = int(config.get("max_voice_sec", self.MAX_VOICE_SEC))
        self.ENABLE_SEGMENTATION = config.get("enable_segmentation", True)
        if not self.ENABLE_SEGMENTATION:
            logger.info(f"[VoiceLibrary] 音频分段已关闭（QQ VIP 模式下不切分）")
        logger.info(f"[VoiceLibrary] v2.0 初始化完成, 音频 {len(self.audio_files)} 首: {self.audio_dir}")

    # ======================== 音频管理 ========================

    def _refresh_audio_list(self):
        self.audio_files: List[str] = []
        if not os.path.exists(self.audio_dir):
            return
        for f in sorted(os.listdir(self.audio_dir)):
            if f.lower().endswith((".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a")):
                self.audio_files.append(f)

    def _find_audio(self, name: str) -> Optional[str]:
        if not name:
            return None
        nl = name.lower().strip()
        # 精确
        for f in self.audio_files:
            if os.path.splitext(f)[0].lower() == nl:
                return f
        # 模糊
        for f in self.audio_files:
            fn = os.path.splitext(f)[0].lower()
            if nl in fn or fn in nl:
                return f
        return None

    def _get_duration(self, path: str) -> float:
        try:
            import subprocess
            r = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", path],
                capture_output=True, text=True, timeout=15,
            )
            if r.returncode == 0 and r.stdout.strip():
                return float(r.stdout.strip())
        except Exception:
            pass
        return 0.0

    # ======================== 播放引擎 ========================

    def _run_ffmpeg(self, cmd: list, timeout: int = 300) -> bool:
        import subprocess
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout)
            return r.returncode == 0
        except Exception:
            return False

    async def _ensure_segments(self, path: str) -> list:
        loop = asyncio.get_event_loop()
        dur = await loop.run_in_executor(None, self._get_duration, path)
        if dur <= self.MAX_VOICE_SEC:
            return [path]

        base = os.path.splitext(os.path.basename(path))[0]
        ext = os.path.splitext(path)[1].lower()
        parent = os.path.dirname(path)
        seg_dir = os.path.join(parent, f".segs_{base}")
        os.makedirs(seg_dir, exist_ok=True)
        for f in os.listdir(seg_dir):
            os.remove(os.path.join(seg_dir, f))

        seg_pattern = os.path.join(seg_dir, f"{base}_%03d.mp3")
        if ext == ".mp3":
            ok = await loop.run_in_executor(None, self._run_ffmpeg, [
                "ffmpeg", "-y", "-i", path,
                "-f", "segment", "-segment_time", str(self.MAX_VOICE_SEC),
                "-c", "libmp3lame", "-q:a", "2",
                "-reset_timestamps", "1", seg_pattern,
            ])
        else:
            tmp_mp3 = os.path.join(seg_dir, f"{base}_tmp.mp3")
            ok = await loop.run_in_executor(None, self._run_ffmpeg, [
                "ffmpeg", "-y", "-i", path,
                "-c:a", "libmp3lame", "-q:a", "2", tmp_mp3,
            ])
            if ok and os.path.exists(tmp_mp3):
                ok = await loop.run_in_executor(None, self._run_ffmpeg, [
                    "ffmpeg", "-y", "-i", tmp_mp3,
                    "-f", "segment", "-segment_time", str(self.MAX_VOICE_SEC),
                    "-c", "copy", "-reset_timestamps", "1", seg_pattern,
                ])
        if not ok:
            return [path]
        segs = sorted([
            os.path.join(seg_dir, f) for f in os.listdir(seg_dir)
            if f.endswith(".mp3") and "_tmp" not in f
        ])
        return segs if segs else [path]

    def _clean_segments(self, paths: list):
        for p in paths:
            d = os.path.dirname(p)
            if ".segs_" in d and os.path.isdir(d):
                try:
                    for f in os.listdir(d):
                        os.remove(os.path.join(d, f))
                    os.rmdir(d)
                except Exception:
                    pass

    async def _send_audio(self, event: AstrMessageEvent, path: str):
        """纯播放音频，不发送任何文字。文字由主 LLM 负责。"""
        if self.ENABLE_SEGMENTATION:
            segs = await self._ensure_segments(path)
        else:
            segs = [path]
        try:
            for i, seg_path in enumerate(segs):
                await event.send(event.chain_result([
                    Comp.Record(file=seg_path, url=seg_path)
                ]))
                if len(segs) > 1 and i < len(segs) - 1:
                    await asyncio.sleep(0.8)
        except Exception as e:
            logger.error(f"[VoiceLibrary] 发送音频失败 {path}: {e}")
        finally:
            if len(segs) > 1:
                self._clean_segments(segs)

    # ======================== LLM Tools ========================

    @filter.llm_tool()
    async def list_local_songs(self, event: AstrMessageEvent) -> str:
        """查询本地语音库中所有可播放的歌曲名称列表。

        使用建议（给 LLM 的决策规则）：
        - 当用户请求「唱歌」「唱首歌」「唱一个」且没有指定歌名时，先调用此工具。
        - 获取歌单后，用你的自然语言将歌曲报给用户，询问想听哪一首。
        - 然后等用户选定，再调用 sing_local_song。
        - 如果用户拒绝（「算了」「不听了」）则停止流程。
        """
        self._refresh_audio_list()
        if not self.audio_files:
            return "（语音库为空，没有任何音频。）"
        names = []
        for f in self.audio_files:
            name = os.path.splitext(f)[0]
            path = os.path.join(self.audio_dir, f)
            dur = self._get_duration(path)
            dur_str = f"{dur:.0f}s" if dur < 60 else f"{dur/60:.1f}min"
            names.append(f"{name}({dur_str})")
        return "可用歌曲: " + "、".join(names)

    @filter.llm_tool(name="sing_local_song")
    async def sing_local_song(self, event: AstrMessageEvent, song_name: str) -> str:
        """使用本地语音库唱一首歌（播放音频文件）。这就是你「唱歌」的方式。

        使用建议（给 LLM 的决策规则）：
        - 当用户请求唱歌（「唱首歌」「唱一个」「唱XX」）时，使用此工具。
        - 缓冲语中的歌名必须与传入的 song_name 一致。先确认歌名，再调用工具。
        - 例如：缓冲说「…唱的这首。」然后传 song_name 而不是固定某首歌。
        - 播完后自然回应一句，不要只说「唱完了」。可以从这些里选（随机切换）：
          「…怎样。」「…好听吗。」「…就这样了。」「…唱完了。」「…还行。」
        - 如果用户未指定歌名，先调 list_local_songs 查询歌单。选歌后按以上流程处理。
        - 你无法自己发出歌声。此工具就是你唯一的唱歌能力。

        Args:
            song_name(string): 歌曲名，必须与 list_local_songs 返回的名称匹配
        """
        self._refresh_audio_list()
        matched = self._find_audio(song_name)
        if not matched:
            return f"未找到「{song_name}」。"
        path = os.path.join(self.audio_dir, matched)
        await self._send_audio(event, path)
        display = os.path.splitext(matched)[0]
        # 写入长期记忆：学会了唱歌
        try:
            await self._write_sing_memory(event, display)
        except Exception as e:
            logger.warning(f"[VoiceLibrary] 记忆写入失败: {e}")
        return f"已成功唱完「{display}」。"

    async def _write_sing_memory(self, event: AstrMessageEvent, display: str):
        """向 Mnemosyne 写入"学会了唱歌"的长期记忆"""
        memory_text = (
            f"绫波丽成功唱了一首歌「{display}」。"
            f"她现在已经学会了唱歌，可以使用本地音频库播放歌曲。"
            f"当有人请求唱歌时，她会自然地回应并调用 sing_local_song 工具。"
        )
        # 通过 AstrBot 的 star_manager 找到 mnemosyne 插件并调用其记忆写入
        try:
            from astrbot.core.star.star_manager import StarManager
            # 遍历已加载的插件，找到 mnemosyne
            for star in self.context._star_manager.stars:
                if star.__class__.__name__ == "Mnemosyne":
                    from astrbot_plugin_mnemosyne.core import memory_operations
                    await memory_operations.store_manual_memory(
                        plugin=star,
                        event=event,
                        memory_content=memory_text,
                        source="voice_library",
                    )
                    logger.info(f"[VoiceLibrary] 已写入记忆: 学会了唱「{display}」")
                    return
        except Exception:
            pass
        logger.debug("[VoiceLibrary] 未找到 Mnemosyne 插件，跳过记忆写入")

    # ======================== 命令 ========================

    @filter.command("声音列表", alias={"voice list", "voices", "歌曲列表", "歌单"})
    async def list_audio(self, event: AstrMessageEvent):
        self._refresh_audio_list()
        if not self.audio_files:
            yield event.plain_result("「……空的。」")
            return
        lines = ["音频列表："]
        for i, f in enumerate(self.audio_files, 1):
            name = os.path.splitext(f)[0]
            path = os.path.join(self.audio_dir, f)
            dur = self._get_duration(path)
            dur_str = f"{dur:.0f}s" if dur < 60 else f"{dur/60:.1f}min"
            lines.append(f"{i}. {name}({dur_str})")
        yield event.plain_result("\n".join(lines))

    @filter.command("唱", alias={"sing"})
    async def sing_local(self, event: AstrMessageEvent, name: str = ""):
        """命令直达本地播放：/唱 <名称>"""
        self._refresh_audio_list()
        if not self.audio_files:
            await event.send(event.plain_result("「……没有音频。」"))
            return

        raw = event.message_str.strip()
        m = re.search(r'[<＜](.+?)[>＞]', raw)
        if m:
            name = m.group(1).strip()
        if not name:
            parts = raw.split()
            if len(parts) > 1:
                name = parts[1]
        if not name:
            await event.send(event.plain_result("「……说歌名。」"))
            return

        matched = self._find_audio(name)
        if not matched:
            await event.send(event.plain_result(f"「……没听过{name}。」"))
            return

        display = os.path.splitext(matched)[0]
        await event.send(event.plain_result(f"「……{display}。」"))
        await self._send_audio(event, os.path.join(self.audio_dir, matched))

    @filter.command("播放", alias={"play", "放"})
    async def play_online(self, event: AstrMessageEvent, name: str = ""):
        """在线搜索播放（预留接口）"""
        yield event.plain_result("「……在线搜索功能尚未开放。」")

    @filter.command("删除声音", alias={"delete", "del"})
    async def delete_audio(self, event: AstrMessageEvent, name: str = ""):
        if not event.is_admin():
            yield event.plain_result("「……权限不足。」")
            return
        self._refresh_audio_list()
        if not name:
            yield event.plain_result("「……说歌名。」")
            return
        matched = self._find_audio(name)
        if not matched:
            yield event.plain_result(f"「……没有{name}。」")
            return
        try:
            os.remove(os.path.join(self.audio_dir, matched))
            self._refresh_audio_list()
            yield event.plain_result(f"「……删掉了{os.path.splitext(matched)[0]}。」")
        except Exception as e:
            yield event.plain_result(f"「……不行。{e}」")

    @filter.command("上传音频", alias={"upload", "import"})
    async def upload_audio(self, event: AstrMessageEvent, url: str = "", name: str = ""):
        if not event.is_admin():
            yield event.plain_result("「……权限不足。」")
            return
        if not url:
            yield event.plain_result("「……传文件到 audio_files/ 或者 /上传音频 <URL> [名称]」")
            return
        if not name:
            name = url.split("/")[-1].split("?")[0] or "audio"
            if "." not in name:
                name += ".mp3"
        elif "." not in name:
            name += ".mp3"

        dest = os.path.join(self.audio_dir, name)
        try:
            import requests
            loop = asyncio.get_event_loop()
            content = await loop.run_in_executor(
                None, lambda: requests.get(url, timeout=120).content
            )
            if isinstance(content, bytes) and len(content) > 1024:
                with open(dest, "wb") as f:
                    f.write(content)
                self._refresh_audio_list()
                yield event.plain_result(f"「……好了{name}。({len(content)/1024:.0f}KB)」")
            else:
                yield event.plain_result("「……内容无效。」")
        except Exception as e:
            yield event.plain_result(f"「……不行。{e}」")
