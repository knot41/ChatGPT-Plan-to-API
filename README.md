# ChatGPT-Plan-to-API

**通过 OpenAI 官方 OAuth 授权，用你的 ChatGPT 订阅额度调用 Responses API。**

[快速开始](#快速开始) · [Python 调用](#python-调用) · [Web 控制台](#web-控制台) · [使用指南](docs/guide.md) · [参与贡献](CONTRIBUTING.md)

「我已经订阅了 ChatGPT，能不能直接在自己的代码里用这份额度？」

如果你的账号支持 [Sign in with ChatGPT 的套餐授权](https://developers.openai.com/siwc/token-sharing-open-source)，就可以。这个工具帮你处理浏览器登录、OAuth 回调、令牌刷新和请求发送。你只需要选一个账号可用的模型，就能从 Python 或终端发出第一条 API 请求。

```text
ChatGPT 订阅账号  →  浏览器授权  →  你的本地程序  →  OpenAI Responses API
```

**额度怎么扣？** 符合条件的请求使用授权账号的 ChatGPT 套餐额度。整个流程无需填写普通 API Key，不会生成通用密钥，也不会将订阅额度兑换成 API 平台余额。授权不可用或额度不足时，工具会返回错误，不会自动切到单独计费的 API Key。

这是一个独立社区项目。面向符合条件的 ChatGPT Plus、Pro 订阅用户，实际可用性取决于账号、工作区和授权范围。模型推理在 OpenAI 端完成。

## 快速开始

需要 Python 3.10+、Linux 或 WSL，以及可以完成 ChatGPT 登录的浏览器。在仓库根目录运行以下命令。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

### 1. 授权你的订阅账号

```bash
plan-api login main
```

`main` 是你给账号起的本地别名。打开终端里的链接，确认登录的是打算使用的账号，查看套餐使用权限并完成授权。下次调用时，客户端会自动续期，授权失效后再重新登录即可。

### 2. 看看你能用哪些模型

```bash
plan-api models
```

从输出的 `model` 列复制一个标识。列表来自当前授权账号，不需要猜模型名。

### 3. 发出第一次 API 请求

```bash
read -rp '模型标识: ' PLAN_MODEL
export PLAN_MODEL
plan-api ask -m "$PLAN_MODEL" '用一句话说明 OAuth 的作用。'
plan-api usage --days 7
```

收到回答后，你就跑通了从订阅授权到 API 调用的完整流程。最后一条命令会显示最近七天通过本工具发起的请求和 Token 用量。

## Python 调用

在上一步的同一个终端里运行 Python，就能直接复用 `PLAN_MODEL` 和已授权的账号。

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

如果你的脚本放在另一个虚拟环境里，在那个环境中执行 `python -m pip install -e /path/to/ChatGPT-Plan-to-API`，把路径换成本仓库的位置。同一系统用户可以复用本机的授权记录。

### 也可以发送多张图片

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

想先试试自己的账号能调用什么模型？安装后直接运行下面的命令，也可以从浏览器完成首次授权。

```bash
plan-api web
```

打开 [本地控制台](http://127.0.0.1:8765/)，点击 **添加账号**。终端、Python 和控制台共享同一份授权。关闭控制台后，脚本仍能独立运行。

| 页面 | 用途 |
| --- | --- |
| 账号管理 | 添加、切换或注销账号，查看各自的授权状态 |
| 模型测试 | 选择账号和模型，发送文本或多张图片，查看回复、耗时和 Token 数 |
| 用量概览 | 按账号、模型和时间查看用量，导出 CSV，记录套餐剩余百分比 |

## 常见问题

**能给其他软件填一个 API Key 或 base_url 吗？**

当前版本提供 Python 客户端和命令行。控制台端口只提供管理页面，不提供通用的 HTTP 代理或可复制的密钥。如果你能改 Python 代码，可以从 `from plan_api import OpenAI` 开始接入。

**和普通 OpenAI API 的功能一样吗？**

套餐授权有自己的[接口限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)。客户端支持同步 Responses 调用、流式输出和部分非流式 Chat Completions 用法。工具、采样参数及可用模型可能与普通 API Key 不同。

**如何知道还剩多少额度？**

本地统计只覆盖经本工具发出的请求。Token 总数不能直接换算成套餐剩余百分比。请在官方用量页核对，控制台中显示的百分比是手动保存的快照。详见[统计口径](docs/guide.md#统计口径)。

**切换账号会影响运行中的程序吗？**

客户端创建时绑定账号，默认账号的变化只影响新客户端。可以用 `OpenAI(account="main")` 显式指定账号。每个账号独立授权，额度不会合并。

**凭据保存在什么地方？**

凭据以明文保存在本机 `~/.config/vlm-gateway/`，通过系统文件权限限制访问。统计库不记录提示词、图片和回答。控制台只监听本机，没有独立密码，请勿对外开放。详见[安全和故障处理](docs/guide.md#安全和故障处理)。

**从 VLM-Gateway 升级需要重新授权吗？**

同一台机器、同一个系统用户下，已有授权和用量记录继续沿用。旧命令 `vlm` 和旧导入 `from vlm_gateway import OpenAI` 仍然可用。已有授权在 ChatGPT 设置中可能仍显示旧应用名。

## 参与贡献

如果你在授权或接入时遇到问题，欢迎提交 Issue，附上环境、复现步骤和脱敏后的错误码。请不要贴出登录链接、令牌或完整配置文件。想贡献代码或示例，可以从[贡献指南](CONTRIBUTING.md)开始。
