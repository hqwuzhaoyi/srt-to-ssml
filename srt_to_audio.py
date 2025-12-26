#!/usr/bin/env python3
# coding=utf-8
"""
SRT 转音频工具

将 SRT 字幕文件转换为精确匹配时间轴的音频文件，��于视频配音场景。
使用阿里云 CosyVoice TTS API 生成语音。
"""

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import List, Optional, Tuple

import dashscope
from dashscope.audio.tts_v2 import SpeechSynthesizer
from pydub import AudioSegment


# ============================================================================
# 数据结构
# ============================================================================

@dataclass
class Subtitle:
    """字幕条目"""
    index: int          # 字幕序号
    start_ms: int       # 开始时间（毫秒）
    end_ms: int         # 结束时间（毫秒）
    text: str           # 字幕文本

    @property
    def duration_ms(self) -> int:
        """时间窗口时长（毫秒）"""
        return self.end_ms - self.start_ms


# ============================================================================
# SRT 解析模块
# ============================================================================

def parse_time(time_str: str) -> int:
    """
    解析 SRT 时间格式为毫秒
    格式: HH:MM:SS,mmm (如 00:01:23,456)
    """
    match = re.match(r'(\d{2}):(\d{2}):(\d{2}),(\d{3})', time_str.strip())
    if not match:
        raise ValueError(f"无效的时间格式: {time_str}")

    hours, minutes, seconds, millis = map(int, match.groups())
    return hours * 3600000 + minutes * 60000 + seconds * 1000 + millis


def parse_srt(file_path: str) -> List[Subtitle]:
    """
    解析 SRT 文件

    SRT 格式:
    1
    00:00:04,000 --> 00:00:08,000
    字幕文本

    (空行分隔)
    """
    subtitles = []

    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 按空行分割条目
    blocks = re.split(r'\n\s*\n', content.strip())

    for block in blocks:
        lines = block.strip().split('\n')
        if len(lines) < 3:
            continue

        # 第一行：序号
        try:
            index = int(lines[0].strip())
        except ValueError:
            continue

        # 第二行：时间轴
        time_match = re.match(
            r'(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})',
            lines[1].strip()
        )
        if not time_match:
            continue

        start_ms = parse_time(time_match.group(1))
        end_ms = parse_time(time_match.group(2))

        # 第三行及之后：字幕文本（多行合并）
        text = ' '.join(lines[2:]).strip()

        subtitles.append(Subtitle(
            index=index,
            start_ms=start_ms,
            end_ms=end_ms,
            text=text
        ))

    return subtitles


# ============================================================================
# 缓存模块
# ============================================================================

class AudioCache:
    """音频缓存管理"""

    def __init__(self, cache_dir: str = ".cache"):
        self.cache_dir = Path(cache_dir)
        self.audio_dir = self.cache_dir / "audio"
        self.index_file = self.cache_dir / "index.json"
        self.index = {}

        self._init_cache()

    def _init_cache(self):
        """初始化缓存目录和索引"""
        self.audio_dir.mkdir(parents=True, exist_ok=True)

        if self.index_file.exists():
            with open(self.index_file, 'r', encoding='utf-8') as f:
                self.index = json.load(f)

    def _save_index(self):
        """保存索引文件"""
        with open(self.index_file, 'w', encoding='utf-8') as f:
            json.dump(self.index, f, ensure_ascii=False, indent=2)

    @staticmethod
    def get_cache_key(text: str, voice: str, model: str, rate: float) -> str:
        """生成缓存 key"""
        content = f"{text}|{voice}|{model}|{rate:.2f}"
        return hashlib.md5(content.encode()).hexdigest()

    def get(self, key: str) -> Optional[AudioSegment]:
        """从缓存获取音频"""
        if key not in self.index:
            return None

        audio_path = self.audio_dir / self.index[key]
        if not audio_path.exists():
            del self.index[key]
            self._save_index()
            return None

        return AudioSegment.from_mp3(audio_path)

    def set(self, key: str, audio: AudioSegment):
        """保存音频到缓存"""
        filename = f"{key}.mp3"
        audio_path = self.audio_dir / filename

        audio.export(audio_path, format="mp3")
        self.index[key] = filename
        self._save_index()

    def clear(self):
        """清空缓存"""
        import shutil
        if self.cache_dir.exists():
            shutil.rmtree(self.cache_dir)
        self._init_cache()


# ============================================================================
# TTS 合成模块
# ============================================================================

def escape_xml(text: str) -> str:
    """转义 XML 特殊字符"""
    return (text
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&apos;'))


def is_qwen_tts_model(model: str) -> bool:
    """判断是否为 qwen-tts 系列模型"""
    return model.startswith('qwen') and 'tts' in model.lower()


def call_qwen_tts_api(text: str, voice: str, model: str) -> AudioSegment:
    """
    调用 qwen-tts 系列 API

    注意：qwen-tts 不支持 SSML rate 参数，语速调整需要通过音频后处理
    """
    import requests

    # 设置北京地域 API
    dashscope.base_http_api_url = 'https://dashscope.aliyuncs.com/api/v1'

    response = dashscope.MultiModalConversation.call(
        model=model,
        api_key=dashscope.api_key,
        text=text,
        voice=voice,
        language_type="Chinese"
    )

    if response.status_code != 200:
        raise RuntimeError(f"qwen-tts API 错误: {response.message}")

    audio_url = response.output.get('audio', {}).get('url')
    if not audio_url:
        raise RuntimeError(f"qwen-tts API 未返回音频 URL: {text[:20]}...")

    # 下载音频
    audio_response = requests.get(audio_url)
    if audio_response.status_code != 200:
        raise RuntimeError(f"下载音频失败: {audio_url}")

    # WAV 格式
    return AudioSegment.from_wav(BytesIO(audio_response.content))


def call_cosyvoice_api(text: str, voice: str, model: str, rate: float = 1.0) -> AudioSegment:
    """
    调用 CosyVoice 系列 API（支持 SSML rate）
    """
    synthesizer = SpeechSynthesizer(model=model, voice=voice)

    # 使用 SSML 控制语速
    ssml_text = f'<speak rate="{rate:.2f}">{escape_xml(text)}</speak>'

    audio_data = synthesizer.call(ssml_text)

    if not audio_data:
        raise RuntimeError(f"TTS API 返回空数据: {text[:20]}...")

    return AudioSegment.from_mp3(BytesIO(audio_data))


def call_tts_api(text: str, voice: str, model: str, rate: float = 1.0) -> AudioSegment:
    """
    调用阿里云 TTS API 生成语音

    Args:
        text: 要合成的文本
        voice: 音色名称
        model: 模型名称
        rate: 语速 [0.5, 2.0]（仅 CosyVoice 支持）

    Returns:
        AudioSegment 音频对象
    """
    if is_qwen_tts_model(model):
        audio = call_qwen_tts_api(text, voice, model)
        # qwen-tts 不支持 SSML rate，通过音频后处理加速
        if rate != 1.0:
            # 使用 pydub 的 speedup（会改变音调）或 ffmpeg 的 atempo
            audio = audio.speedup(playback_speed=rate)
        return audio
    else:
        return call_cosyvoice_api(text, voice, model, rate)


def generate_audio(
    text: str,
    voice: str,
    model: str,
    target_duration_ms: int,
    cache: Optional[AudioCache] = None,
    max_retries: int = 3
) -> Tuple[AudioSegment, dict]:
    """
    生成音频，自动处理加速和缓存

    Returns:
        (audio, info) - 音频对象和生成信息
    """
    info = {
        "cached": False,
        "rate": 1.0,
        "duration_ms": 0,
        "accelerated": False,
        "truncated": False
    }

    # 1. 首先尝试从缓存获取（默认语速）
    if cache:
        cache_key = cache.get_cache_key(text, voice, model, 1.0)
        cached_audio = cache.get(cache_key)
        if cached_audio:
            actual_duration = len(cached_audio)
            # 如果缓存的音频时长符合要求，直接返回
            if actual_duration <= target_duration_ms:
                info["cached"] = True
                info["duration_ms"] = actual_duration
                return cached_audio, info

    # 2. 生成默认语速的音频
    last_error = None
    for attempt in range(max_retries):
        try:
            audio = call_tts_api(text, voice, model, rate=1.0)
            break
        except Exception as e:
            last_error = e
            if attempt < max_retries - 1:
                import time
                time.sleep(2 ** attempt)  # 指数退避: 1s, 2s, 4s
                continue
            raise RuntimeError(f"TTS API 调用失败 ({max_retries} 次重试后): {e}")

    actual_duration = len(audio)
    info["duration_ms"] = actual_duration

    # 3. 判断是否需要加速
    if actual_duration > target_duration_ms:
        # 计算需要的语速
        rate = actual_duration / target_duration_ms
        rate = min(2.0, rate)  # API 限制最大 2x
        info["rate"] = rate
        info["accelerated"] = True

        # 检查加速版本的缓存
        if cache:
            cache_key_acc = cache.get_cache_key(text, voice, model, rate)
            cached_audio = cache.get(cache_key_acc)
            if cached_audio:
                info["cached"] = True
                info["duration_ms"] = len(cached_audio)
                if len(cached_audio) > target_duration_ms:
                    info["truncated"] = True
                return cached_audio, info

        # 重新生成加速版本
        for attempt in range(max_retries):
            try:
                audio = call_tts_api(text, voice, model, rate=rate)
                break
            except Exception as e:
                last_error = e
                if attempt < max_retries - 1:
                    import time
                    time.sleep(2 ** attempt)  # 指数退避
                    continue
                raise RuntimeError(f"TTS API 调用失败 ({max_retries} 次重试后): {e}")

        info["duration_ms"] = len(audio)

        # 如果加速到 2x 仍然超时，标记截断
        if len(audio) > target_duration_ms:
            info["truncated"] = True

        # 保存加速版本到缓存
        if cache:
            cache.set(cache_key_acc, audio)
    else:
        # 保存默认语速版本到缓存
        if cache:
            cache_key = cache.get_cache_key(text, voice, model, 1.0)
            cache.set(cache_key, audio)

    return audio, info


# ============================================================================
# 音频处理模块
# ============================================================================

def assemble_timeline(
    audio_segments: List[Tuple[int, AudioSegment, dict]],
    subtitles: List[Subtitle]
) -> AudioSegment:
    """
    按时间轴拼接所有音频片段

    Args:
        audio_segments: [(start_ms, audio, info), ...]
        subtitles: 字幕列表

    Returns:
        拼接后的完整音频
    """
    # 计算总时长
    total_duration_ms = subtitles[-1].end_ms

    # 创建静音底板
    final = AudioSegment.silent(duration=total_duration_ms)

    # 叠加每段语音
    for (start_ms, audio, info), sub in zip(audio_segments, subtitles):
        max_duration = sub.duration_ms

        # 如果语音超过时间窗口，截断
        if len(audio) > max_duration:
            audio = audio[:max_duration]

        # 叠加到对应位置
        final = final.overlay(audio, position=start_ms)

    return final


def format_time(ms: int) -> str:
    """格式化毫秒为 MM:SS 格式"""
    seconds = ms // 1000
    minutes = seconds // 60
    seconds = seconds % 60
    return f"{minutes:02d}:{seconds:02d}"


# ============================================================================
# CLI 入口
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="将 SRT 字幕文件转换为音频文件",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s demo.srt
  %(prog)s demo.srt -o output.mp3 -v longxiaochun
  %(prog)s demo.srt --dry-run
        """
    )

    parser.add_argument("input", help="输入的 SRT 文件路径")
    parser.add_argument("-o", "--output", help="输出文件路径 (默认: <input>_audio.mp3)")
    parser.add_argument("-v", "--voice", default="longanyang", help="音色名称 (默认: longanyang)")
    parser.add_argument("-m", "--model", default="cosyvoice-v3-flash", help="模型名称 (默认: cosyvoice-v3-flash)")
    parser.add_argument("--no-cache", action="store_true", help="禁用缓存")
    parser.add_argument("--clear-cache", action="store_true", help="清空缓存后运行")
    parser.add_argument("--dry-run", action="store_true", help="仅解析 SRT，不调用 API")

    args = parser.parse_args()

    # 检查输入文件
    if not os.path.exists(args.input):
        print(f"错误: 文件不存在: {args.input}", file=sys.stderr)
        sys.exit(1)

    # 设置输出路径
    if args.output:
        output_path = args.output
    else:
        input_name = os.path.splitext(os.path.basename(args.input))[0]
        output_path = f"{input_name}_audio.mp3"

    # 解析 SRT
    print(f"解析 SRT 文件: {args.input}")
    try:
        subtitles = parse_srt(args.input)
    except Exception as e:
        print(f"错误: SRT 解析失败: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"共 {len(subtitles)} 条字幕，总时长: {format_time(subtitles[-1].end_ms)}")

    # 干运行模式
    if args.dry_run:
        print("\n[干运行模式] 字幕预览:")
        for sub in subtitles:
            print(f"  [{sub.index}] {format_time(sub.start_ms)} -> {format_time(sub.end_ms)} ({sub.duration_ms}ms)")
            print(f"      {sub.text[:50]}{'...' if len(sub.text) > 50 else ''}")
        sys.exit(0)

    # 检查 API Key（dry-run 模式跳过）
    if not os.environ.get('DASHSCOPE_API_KEY'):
        print("错误: 未设置 DASHSCOPE_API_KEY 环境变量", file=sys.stderr)
        print("请运行: export DASHSCOPE_API_KEY='your-api-key'", file=sys.stderr)
        sys.exit(1)

    dashscope.api_key = os.environ.get('DASHSCOPE_API_KEY')

    # 初始化缓存
    cache = None
    if not args.no_cache:
        cache = AudioCache()
        if args.clear_cache:
            print("清空缓存...")
            cache.clear()

    # 生成音频
    print(f"\n使用音色: {args.voice}, 模型: {args.model}\n")
    audio_segments = []

    # qwen-tts 模型有速率限制，需要添加请求间隔
    request_interval = 1.0 if is_qwen_tts_model(args.model) else 0

    for i, sub in enumerate(subtitles):
        prefix = f"[{i+1}/{len(subtitles)}]"

        try:
            audio, info = generate_audio(
                text=sub.text,
                voice=args.voice,
                model=args.model,
                target_duration_ms=sub.duration_ms,
                cache=cache
            )

            # 构建状态信息
            status_parts = []
            if info["cached"]:
                status_parts.append("缓存命中")
            else:
                status_parts.append(f"{info['duration_ms']/1000:.1f}s")
                # 非缓存命中时添加请求间隔
                if request_interval > 0:
                    import time
                    time.sleep(request_interval)

            if info["accelerated"]:
                status_parts.append(f"rate={info['rate']:.2f}")

            if info["truncated"]:
                status_parts.append("截断")

            status = ", ".join(status_parts)
            text_preview = sub.text[:20] + ('...' if len(sub.text) > 20 else '')
            print(f"{prefix} 生成: {text_preview} ({status})")

            audio_segments.append((sub.start_ms, audio, info))

        except Exception as e:
            print(f"{prefix} 错误: {e}", file=sys.stderr)
            print(f"已完成 {i}/{len(subtitles)} 条", file=sys.stderr)
            sys.exit(1)

    # 拼接音频
    print("\n拼接音频...")
    final_audio = assemble_timeline(audio_segments, subtitles)

    # 导出
    print(f"导出: {output_path}")
    final_audio.export(output_path, format="mp3")

    print(f"\n完成! 输出: {output_path} (时长: {format_time(len(final_audio))})")


if __name__ == "__main__":
    main()
