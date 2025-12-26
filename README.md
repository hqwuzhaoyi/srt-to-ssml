# SRT 转音频工具

将 SRT 字幕文件转换为精确匹配时间轴的音频文件，用于视频配音场景。

## 功能特点

- 精确匹配 SRT 时间轴，生成可直接用于视频配音的音轨
- 自动处理时长：语音不足时用静音填充，超出时自动加速
- 内置缓存机制，避免重复调用 API
- 支持多种 TTS 模型：CosyVoice 和 Qwen TTS

## 支持的模型

| 模型系列 | 模型名称 | 特点 |
|---------|---------|------|
| CosyVoice | `cosyvoice-v3-flash` (默认) | 支持 SSML 语速控制，响应快 |
| CosyVoice | `cosyvoice-v3-plus` | 更高质量 |
| Qwen TTS | `qwen3-tts-flash` | 多音色，自然度高 |

## 安装

### 1. 创建虚拟环境（推荐 Python 3.12）

```bash
python3.12 -m venv venv
source venv/bin/activate
```

> **注意**: Python 3.13+ 移除了 `audioop` 模块，pydub 不兼容，请使用 Python 3.12。

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

### 3. 安装 ffmpeg

macOS:
```bash
brew install ffmpeg
```

Ubuntu/Debian:
```bash
sudo apt install ffmpeg
```

### 4. 配置 API Key

```bash
export DASHSCOPE_API_KEY='your-api-key'
```

从 [阿里云百炼平台](https://bailian.console.aliyun.com/) 获取 API Key。

## 使用方法

### 基础用法

```bash
./venv/bin/python srt_to_audio.py demo.srt
```

输出文件默认为 `demo_audio.mp3`。

### 使用 CosyVoice 模型

```bash
# 默认音色 longanyang
./venv/bin/python srt_to_audio.py demo.srt

# 指定其他音色
./venv/bin/python srt_to_audio.py demo.srt -v longxiaochun
```

### 使用 Qwen TTS 模型

```bash
./venv/bin/python srt_to_audio.py demo.srt -v Cherry -m qwen3-tts-flash
```

> **注意**: Qwen TTS 有 API 速率限制，工具已自动添加请求间隔和重试机制。

### 调试模式

仅解析 SRT，不调用 API：

```bash
./venv/bin/python srt_to_audio.py demo.srt --dry-run
```

### 完整参数

```
必需参数:
  input                  输入的 SRT 文件路径

可选参数:
  -o, --output FILE      输出文件路径 (默认: <input>_audio.mp3)
  -v, --voice VOICE      音色名称 (默认: longanyang)
  -m, --model MODEL      模型名称 (默认: cosyvoice-v3-flash)
  --no-cache             禁用缓存
  --clear-cache          清空缓存后运行
  --dry-run              仅解析 SRT，不调用 API
```

## 支持的音色

### CosyVoice 音色

参考 [CosyVoice 音色列表](https://help.aliyun.com/zh/model-studio/cosyvoice-voice-list)

常用音色:
- `longanyang` - 龙安阳（默认）
- `longxiaochun` - 龙小淳
- `longlaotie` - 龙老铁
- `longshu` - 龙叔

### Qwen TTS 音色

常用音色:
- `Cherry` - 女声，自然亲切
- 更多音色参考阿里云文档

## 工作原理

1. **解析 SRT** - 提取每条字幕的时间戳和文本
2. **生成语音** - 调用阿里云 TTS API，自动判断是否需要加速
3. **时间对齐** - 语音不足用静音填充，超出则截断
4. **拼接导出** - 按时间轴拼接所有片段，导出为 MP3

### 语速调整

- **CosyVoice**: 使用 SSML `rate` 参数原生控制语速 (0.5x - 2.0x)
- **Qwen TTS**: 不支持 SSML，通过音频后处理加速

## 缓存机制

缓存保存在 `.cache/` 目录，相同文本+音色+语速的音频会复用缓存，避免重复调用 API。

清空缓存：
```bash
./venv/bin/python srt_to_audio.py demo.srt --clear-cache
```

## 许可证

MIT
