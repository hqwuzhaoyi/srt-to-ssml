# SRT 转音频工具设计方案

## 概述

将 SRT 字幕文件转换为精确匹配时间轴的音频文件，用于视频配音场景。

## 需求总结

| 项目 | 决定 |
|------|------|
| 场景 | 视频配音，精确匹配时间轴 |
| 时长不足 | 静音填充 |
| 时长超出 | 自动加速（SSML rate，上限 2x） |
| 输出 | 单个 MP3 文件 |
| 使用方式 | CLI 工具 |
| SSML | 自动处理，用户无需关心 |
| 缓存 | 相同文本+参数复用缓存 |
| 音色 | CLI 参数全局指定 |

## 整体架构

```
┌─────────────────────────────────────────────────────────────────┐
│                         CLI 入口                                │
│   srt-to-audio input.srt -o output.mp3 --voice longanyang      │
└──────────────────────────────────────��──────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                      SRT 解析模块                               │
│   解析 .srt → List[Subtitle(index, start_ms, end_ms, text)]    │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                      TTS 合成模块                               │
│   - 检查缓存 → 命中则跳过                                       │
│   - 调用阿里云 CosyVoice API                                    │
│   - 获取音频时长，判断是否需要加速                               │
│   - 需要加速 → 计算 rate，用 SSML 重新生成                      │
│   - 保存到缓存                                                  │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                      音频处理模块                               │
│   - 加载每段音频                                                │
│   - 计算需要的静音时长                                          │
│   - 拼接：前导静音 + 语音 + 填充静音                            │
│   - 合并所有片段 → 导出 MP3                                     │
└─────────────────────────────────────────────────────────────────┘
```

## 数据结构

```python
@dataclass
class Subtitle:
    index: int          # 字幕序号
    start_ms: int       # 开始时间（毫秒）
    end_ms: int         # 结束时间（毫秒）
    text: str           # 字幕文本

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms
```

## 核心流程

```python
def main(srt_path, output_path, voice, model):
    # 1. 解析 SRT
    subtitles = parse_srt(srt_path)

    # 2. 为每条字幕生成音频
    audio_segments = []
    for sub in subtitles:
        # 生成语音（带缓存 + 自动加速）
        audio = generate_audio(sub.text, voice, model, sub.duration_ms)
        audio_segments.append((sub.start_ms, audio))

    # 3. 按时间轴拼接
    final_audio = assemble_timeline(audio_segments, subtitles)

    # 4. 导出
    final_audio.export(output_path, format="mp3")
```

## TTS 合成模块（带自动加速）

```python
def generate_audio(text: str, voice: str, model: str,
                   target_duration_ms: int) -> AudioSegment:

    # 1. 检查缓存
    cache_key = hash(text + voice + model + str(rate))
    if cache_exists(cache_key):
        return load_from_cache(cache_key)

    # 2. 首次生成（默认语速 rate=1）
    audio = call_tts_api(text, voice, model, rate=1.0)
    actual_duration = len(audio)  # pydub 单位：毫秒

    # 3. 判断是否需要加速
    if actual_duration > target_duration_ms:
        # 计算需要的语速：rate = 实际时长 / 目标时长
        # 限制在 [1.0, 2.0] 范围内（API 限制）
        rate = min(2.0, actual_duration / target_duration_ms)
        audio = call_tts_api(text, voice, model, rate=rate)

    # 4. 保存缓存
    save_to_cache(cache_key, audio)
    return audio
```

**语速计算示例：**
- 目标时长 4s，实际语音 6s → rate = 6/4 = 1.5
- 目标时长 4s，实际语音 10s → rate = min(2.0, 2.5) = 2.0（达到上限）

## 音频拼接模块

```python
def assemble_timeline(audio_segments: List[Tuple[int, AudioSegment]],
                      subtitles: List[Subtitle]) -> AudioSegment:
    """按时间轴拼接所有音频片段"""
    # 计算总时长（最后一条字幕的结束时间）
    total_duration_ms = subtitles[-1].end_ms

    # 创建静音底板
    final = AudioSegment.silent(duration=total_duration_ms)

    # 叠加每段语音到对应时间点
    for (start_ms, audio), sub in zip(audio_segments, subtitles):
        max_duration = sub.duration_ms
        if len(audio) > max_duration:
            audio = audio[:max_duration]

        final = final.overlay(audio, position=start_ms)

    return final
```

## 缓存机制

```
.cache/
├── index.json          # 缓存索引：key → 文件名映射
└── audio/
    ├── a1b2c3d4.mp3    # 缓存的音频文件
    └── ...
```

**缓存 key 生成：**
```python
def get_cache_key(text: str, voice: str, model: str, rate: float) -> str:
    content = f"{text}|{voice}|{model}|{rate}"
    return hashlib.md5(content.encode()).hexdigest()
```

## CLI 接口

```bash
srt-to-audio input.srt [options]

必需参数:
  input.srt              输入的 SRT 文件路径

可选参数:
  -o, --output FILE      输出文件路径 (默认: input_audio.mp3)
  -v, --voice VOICE      音色名称 (默认: longanyang)
  -m, --model MODEL      模型名称 (默认: cosyvoice-v3-flash)
  --no-cache             禁用缓存
  --clear-cache          清空缓存后运行
  --dry-run              仅解析 SRT，不调用 API（用于调试）
```

**使用示例：**
```bash
# 基础用法
python srt_to_audio.py demo.srt

# 指定输出和音色
python srt_to_audio.py demo.srt -o tutorial.mp3 -v longxiaochun

# 调试模式
python srt_to_audio.py demo.srt --dry-run
```

## 错误处理

| 错误场景 | 处理方式 |
|---------|---------|
| SRT 文件不存在 | 报错退出，提示文件路径 |
| SRT 格式错误 | 报错并指出行号 |
| API Key 未配置 | 提示设置 `DASHSCOPE_API_KEY` 环境变量 |
| API 调用失败 | 重试 3 次，仍失败则报错并显示已完成进度 |
| 语速 2x 仍超时 | 警告提示，继续处理（截断） |

## 进度显示

```
[1/20] 生成: 进入系统 ✓ (1.2s)
[2/20] 生成: 点击需求预审 ✓ (缓存命中)
[3/20] 生成: 复制链接，回车 ✓ (1.8s, rate=1.3)
...
✓ 完成! 输出: tutorial.mp3 (总时长: 01:26)
```

## 依赖

**Python 依赖：**
- `dashscope` — 阿里云 TTS API
- `pydub` — 音频处理

**系统依赖：**
- `ffmpeg` — pydub 底层依赖，用于 MP3 编解码

## 项目结构

```
srt-to-ssml/
├── srt_to_audio.py       # 主脚本（约 200-250 行）
├── requirements.txt      # Python 依赖
├── .cache/               # 缓存目录（自动创建）
│   ├── index.json
│   └── audio/
├── demo.srt              # 示例文件
└── README.md             # 使用说明
```
