# ChatGPT-Plan-to-API

**通过 OpenAI 官方 OAuth 授权，使用 ChatGPT 订阅额度调用 Responses API。**

[快速开始](#快速开始) · [Python 调用](#python-调用) · [Web 控制台](#web-控制台) · [使用指南](docs/guide.md)

ChatGPT-Plan-to-API 是一个面向 ChatGPT Plus 和 Pro 订阅用户的独立社区项目。符合条件的账号通过 [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source) 授权后，即可从 Python、命令行或本地 Web 控制台调用模型，无需另行配置 API Key。

客户端在本机处理 OAuth 回调、令牌刷新、账号切换和用量统计。模型推理在 OpenAI 端完成，可用模型和功能取决于账号、工作区及授权范围。

```text
ChatGPT 订阅账号  →  浏览器授权  →  本地客户端  →  OpenAI Responses API
```

> 符合条件的请求消耗授权账号的 ChatGPT 套餐额度。授权不会生成通用 API Key，也不会将订阅额度兑换成 API 平台余额。授权失效或额度不足时，客户端会返回错误，不会自动切换到按量计费的 API Key。

## 快速开始

需要 Python 3.10+、Linux 或 WSL，以及可以完成 ChatGPT 登录的浏览器。在仓库根目录运行以下命令。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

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

更多示例见 [流式输出与 Chat Completions](docs/guide.md#openai-python-sdk-兼容范围) 和 [用图片决定下一步动作](docs/vln.md)。

## Web 控制台

Web 控制台提供账号管理、模型测试和用量统计，支持直接在浏览器中完成首次授权。

```bash
plan-api web
```

打开 [本地控制台](http://127.0.0.1:8765/)，点击 **添加账号**。终端、Python 和控制台共享同一份授权。关闭控制台后，脚本仍能独立运行。

| 页面 | 用途 |
| --- | --- |
| 账号管理 | 添加、切换或注销账号，查看各自的授权状态 |
| 模型测试 | 选择账号和模型，发送文本或多张图片，查看回复、耗时和 Token 数 |
| 用量概览 | 按账号、模型和时间查看用量，导出 CSV，记录套餐剩余百分比 |

## 接口与使用限制

### 接口兼容性

Python 客户端支持同步 Responses 调用、流式输出和部分非流式 Chat Completions 用法。可用工具和采样参数受[套餐授权接口限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)。Web 控制台端口仅供管理页面使用。需要接入现有 OpenAI SDK 客户端时，可单独启动 [本地 Chat Completions 接口](docs/guide.md#本地-http-接口)。

### 用量统计

本地统计只覆盖通过本项目发出的请求。Token 总数无法直接换算成套餐剩余百分比。控制台默认使用手动记录，实时额度以官方用量页为准。详见[统计口径](docs/guide.md#统计口径)。

### 可选扩展 · Cockpit Tools 和 Windows 连接面板

已有 [Cockpit Tools](https://github.com/jlcodes99/cockpit-tools) 的环境可以用 `plan-api web --cockpit` 开启额度同步入口。配套的 Windows 程序按唯一邮箱匹配已选账号，展示 Codex 的 5 小时和每周剩余额度、重置时间及采样时间。应用授权可能另有限制。

Windows 连接面板也可以单独管理 SSH 隧道。离开目标网络后，仍可在本机查看重试状态、暂停连接或立即重连。登录启动默认关闭。配置步骤见[可选组件指南](docs/cockpit.md)。

### 多账号管理

默认在创建客户端时绑定账号。可选的 Cockpit 自动切号会让未固定账号的客户端在请求前重新检查默认账号和额度。可以用 `OpenAI(account="main")` 显式指定账号。每个账号独立授权，额度不会合并。

### 本地数据与安全

客户端以明文保存本机授权凭据，通过系统文件权限限制访问。统计库不记录提示词、图片或模型回复。控制台仅监听本机，没有独立密码，请勿对外开放。存储位置与注销流程详见[安全和故障处理](docs/guide.md#安全和故障处理)。

## 开源许可

本项目采用 [MIT 许可证](LICENSE)。
