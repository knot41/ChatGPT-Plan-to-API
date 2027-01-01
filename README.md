# ChatGPT-Plan-to-API

**通过 OpenAI 官方 OAuth 授权，使用 ChatGPT 订阅额度调用 Responses API。**

[最新 Release](https://github.com/knot41/ChatGPT-Plan-to-API/releases/latest) · [安装](#安装) · [快速开始](#快速开始) · [Python 调用](#python-调用) · [Web 控制台](#web-控制台) · [使用指南](docs/guide.md)

ChatGPT-Plan-to-API 是一个面向 ChatGPT Plus 和 Pro 订阅用户的独立社区项目。符合条件的账号通过 [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source) 授权后，即可从 Python、命令行或本地 Web 控制台调用模型，无需另行配置 API Key。

客户端在本机处理 OAuth 回调、令牌刷新、账号切换和用量统计。模型推理在 OpenAI 端完成，可用模型和功能取决于账号、工作区及授权范围。

```text
ChatGPT 订阅账号  →  浏览器授权  →  本地客户端  →  OpenAI Responses API
```

> 符合条件的请求消耗授权账号的 ChatGPT 套餐额度。授权不会生成通用 API Key，也不会将订阅额度兑换成 API 平台余额。授权失效或额度不足时，客户端会返回错误，不会自动切换到按量计费的 API Key。

## v0.4.0 新功能

- **账号管理**　拖动卡片或用方向键调整显示顺序，刷新后仍会保留。排序不改变默认账号和调用顺序。
- **用量分析**　按账号、模型和时段筛选完整历史，导出明细。控制台每天首次读取账本时自动备份，也可按[自定义费率](docs/guide.md#账本备份与可选费用估算)估算费用。
- **授权与额度**　使用 `plan-api web --cockpit` 可查看授权检查历史、预估重置时间，选择自动切号策略并预约一次模型测试。定期授权检查和自动验证默认关闭。预约测试与模型验证会消耗套餐额度。

## 安装

**[v0.4.0 更新说明](https://github.com/knot41/ChatGPT-Plan-to-API/releases/tag/v0.4.0)** · [下载 Wheel 安装包](https://github.com/knot41/ChatGPT-Plan-to-API/releases/download/v0.4.0/chatgpt_plan_to_api-0.4.0-py3-none-any.whl) · [下载完整源码 ZIP](https://github.com/knot41/ChatGPT-Plan-to-API/archive/refs/tags/v0.4.0.zip)

在 Linux 或 WSL 中使用 Python 3.10+。首次授权需要浏览器。以下命令创建虚拟环境并直接从 GitHub 安装 v0.4.0，无需克隆仓库。升级已有环境时，激活该环境后执行最后一行即可。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade https://github.com/knot41/ChatGPT-Plan-to-API/releases/download/v0.4.0/chatgpt_plan_to_api-0.4.0-py3-none-any.whl
```

已手动下载 Wheel 时，在下载目录执行 `python -m pip install --upgrade ./chatgpt_plan_to_api-0.4.0-py3-none-any.whl`。安装后运行 `plan-api --help` 检查命令是否可用。

需要修改代码、运行示例或使用 Windows 辅助程序时，解压完整源码 ZIP。进入含 `pyproject.toml` 的目录，在已激活的虚拟环境中执行 `python -m pip install -e .` 即可以源码方式安装。使用 Cockpit Tools 同步额度时，请一并更新源码中的 [Windows 同步端](docs/cockpit.md)。

> **从 v0.3.0 升级**　更新安装包后，重启正在运行的控制台、HTTP 服务和 Python 客户端。使用 Windows 连接面板时，请保留本机配置并更新完整源码中的 `tools/windows`。

## 快速开始

以下命令在已激活的虚拟环境中执行。也可以直接启动 [Web 控制台](#web-控制台)完成授权和模型测试。

### 1. 授权订阅账号

```bash
plan-api login main
```

`main` 是自定义的本地账号别名。在浏览器中打开终端输出的链接，核对登录账号和套餐使用权限后完成授权。客户端会在访问令牌临近过期时自动刷新。

### 2. 查询可用模型

```bash
plan-api models
```

该命令列出当前账号可用的模型。下一步使用输出中 `model` 列的模型标识。

### 3. 发出第一次 API 请求

```bash
read -rp '模型标识: ' PLAN_MODEL
export PLAN_MODEL
plan-api ask -m "$PLAN_MODEL" '用一句话说明 OAuth 的作用。'
plan-api usage --days 7
```

`plan-api ask` 返回模型回复，`plan-api usage --days 7` 汇总最近七天的请求次数和 Token 用量。

## Python 调用

Python 客户端默认使用当前授权账号。以下示例从环境变量 `PLAN_MODEL` 读取上一步选定的模型标识。

```python
import os
from plan_api import OpenAI

with OpenAI() as client:
    response = client.responses.create(
        model=os.environ["PLAN_MODEL"],
        input="把这条反馈归类为功能建议或故障报告：导出表格时页面卡住了。",
    )
    print(response.output_text)
    print(response.usage)
```

其他 Python 虚拟环境可通过 `python -m pip install -e /path/to/ChatGPT-Plan-to-API` 安装本项目，路径替换为仓库的实际位置。同一系统用户下的多个虚拟环境可共享本机授权记录。

### 多图输入

选择支持视觉输入的模型，准备两张截图。把文件路径或编码后的图片字节传给 `images` 即可。

```python
import os
from plan_api import OpenAI

with OpenAI(account="main") as client:
    result = client.generate(
        "比较改版前后的截图，列出位置发生变化的按钮。",
        model=os.environ["PLAN_MODEL"],
        images=["before.png", "after.png"],
    )
    print(result.output_text)
```

普通图片输入无需额外依赖。安装 [vision 扩展](docs/guide.md#图片传输)后，可用 `lossless_webp=True` 尝试无损压缩 PNG。更多示例见 [流式输出与 Chat Completions](docs/guide.md#openai-python-sdk-兼容范围) 和 [用图片决定下一步动作](docs/vln.md)。

## Web 控制台

Web 控制台提供账号管理、模型测试和用量统计，支持直接在浏览器中完成首次授权。

```bash
plan-api web
```

打开 [本地控制台](http://127.0.0.1:8765/)，点击 **添加账号**。终端、Python 和控制台共享同一份授权。关闭控制台后，脚本仍能独立运行。

| 页面 | 用途 |
| --- | --- |
| 账号管理 | 添加、切换或注销账号，拖动卡片排序，查看授权与同步状态、最近一次调用和默认账号切换记录 |
| 模型测试 | 选择账号和模型，发送文本或多张图片，查看回复、耗时和 Token 数。启用 `--cockpit` 后可预约简短测试 |
| 用量概览 | 按账号、模型和时段筛选趋势及明细，导出 CSV，可选按本地费率估算费用 |
| 系统设置（`--cockpit`） | 配置授权检查、额度同步、切号顺序和窗口验证 |

## 接口与使用限制

### 接口兼容性

| 接入方式 | 适用场景 |
| --- | --- |
| [Python 客户端](#python-调用) · `from plan_api import OpenAI` | 直接调用 Responses、读取流式输出或发送非流式 Chat Completions 请求，无需启动本地服务 |
| [本地 HTTP 接口](docs/guide.md#本地-http-接口) · `plan-api proxy` | 保留现有 `from openai import OpenAI`，设置本地密钥和 `base_url="http://127.0.0.1:8767/v1"`。仅支持模型列表和非流式 Chat Completions（文本、多图） |
| [Web 控制台](#web-控制台) · `plan-api web` | 默认端口 8765，仅供浏览器管理和测试 |

HTTP 服务默认允许 4 个并发请求，可用 `--workers` 调整为 1 至 16。实际可用并发量取决于上游服务。可用工具和采样参数受[套餐授权接口限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)。

### 用量统计

本地统计只覆盖通过本项目发出的请求。Token 总数无法直接换算成套餐剩余百分比。控制台默认使用手动记录，实时额度以官方用量页为准。详见[统计口径](docs/guide.md#统计口径)。

### 可选扩展 · Cockpit Tools 和 Windows 连接面板

已有 [Cockpit Tools](https://github.com/jlcodes99/cockpit-tools) 的环境可以用 `plan-api web --cockpit` 开启额度同步入口。配套的 Windows 程序按唯一邮箱匹配已选账号，展示 Codex 的 5 小时和每周剩余额度、重置时间及采样时间。应用授权可能另有限制。

Windows 连接面板也可以单独管理 SSH 隧道。离开目标网络后，仍可在本机查看重试状态、暂停连接或立即重连。登录启动默认关闭。配置步骤见[可选组件指南](docs/cockpit.md)。

### 多账号管理

Python 客户端默认在创建时绑定账号。HTTP 服务每次请求都会新建客户端，可用 `plan-api proxy --account main` 固定账号。每个账号独立授权，额度不会合并。

[自动切号与等待](docs/cockpit.md#自动切号与等待)默认关闭。开启自动切号后，未固定账号的客户端会在请求前检查额度快照。没有可用候选时，可在 Python 中设置 `wait_for_quota=True` 等待新快照或成功验证。上游返回限额错误时不会跨账号重试。

[备用账号验证](docs/cockpit.md#备用账号验证)默认关闭。设置验证模型后，可以手动验证，也可选择在预计重置后自动验证。**每次验证都会发出真实模型请求并消耗套餐额度**。验证成功只能说明该次调用可用，无法推断剩余百分比。

使用 `plan-api web --cockpit` 时，可在「模型测试」预约一次简短调用，在「系统设置」开启定期授权检查，或改用较早重置的账号。Windows 连接面板断线时可显示最近一次用量摘要。详见[预约与授权检查](docs/cockpit.md#预约与授权检查)。

### 本地数据与安全

客户端以明文保存本机授权凭据，通过系统文件权限限制访问。统计库不记录提示词、图片或模型回复。控制台仅监听本机，没有独立密码，请勿对外开放。存储位置与注销流程详见[安全和故障处理](docs/guide.md#安全和故障处理)。

## 开源许可

本项目采用 [MIT 许可证](LICENSE)。
