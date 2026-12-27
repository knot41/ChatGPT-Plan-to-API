# VLM-Gateway

**用 ChatGPT 登录，在浏览器里试模型，在 Python 里复用同一份授权。**

[快速开始](#快速开始) · [接入 Python](#接入-python) · [使用指南](docs/guide.md) · [参与贡献](CONTRIBUTING.md)

假设你想让模型比较两版网页截图，找出改版后消失的按钮。第一次，你可能只想拖进两张图，换几个问法，看看结果。等问法确定了，你又希望每次发布前都能自动跑一遍。

VLM-Gateway 把这两步连在一起。你可以先在 **Web 控制台**里试出合适的提示词，再用 **Python 客户端**把同样的请求写进脚本。只想在终端里问一句？还有 `vlm` 命令。三个入口共用本机的账号、授权和用量记录。

项目负责登录、刷新令牌、发送文本和图片，以及记录每次调用的用量。至于输入来自哪里、如何组织上下文、拿到结果后做什么，都由你的程序决定。

> VLM-Gateway 是独立社区项目，使用 OpenAI 的 [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source) 和 Responses API。符合条件的 ChatGPT Plus、Pro 用户可授权应用使用套餐额度，无需另填 API Key。可用模型和权限以账号实际返回为准。客户端运行在本机，推理时会把你提交的内容发送给 OpenAI。

## 快速开始

准备好 **Python 3.10+** 和 **Linux 或 WSL**。克隆或下载仓库后，在项目根目录运行以下命令。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

下面两条路径任选一条。完成授权后，随时可以换到另一个入口。

### 从浏览器开始

```bash
vlm web
```

打开 [本地控制台](http://127.0.0.1:8765/)，点击 **添加账号**，给账号起个别名，例如 `main`，然后在浏览器里完成授权。

| 页面 | 你可以做什么 |
| --- | --- |
| 账号管理 | 添加账号、切换默认账号，或为已有账号重新授权 |
| 模型测试 | 选择账号和模型，拖入多张图片，查看回复、耗时和 Token 用量 |
| 用量概览 | 按账号、模型和时间查看调用记录，比较输入与输出趋势，导出 CSV |

第一次测试可以只发一句话。如果想试试多图输入，选一个支持视觉的模型，按顺序上传改版前后的截图，然后问「第一张图里有哪些按钮在第二张图里找不到了？」

### 从终端开始

```bash
vlm login main
vlm models
```

按终端提示完成浏览器授权。从 `vlm models` 输出的 `model` 列复制一个模型标识，运行下面的命令。

```bash
read -rp '模型标识: ' VLM_MODEL
export VLM_MODEL
vlm ask -m "$VLM_MODEL" '用一句话解释 OAuth。'
vlm usage --days 7
```

## 接入 Python

如果你已经在浏览器里登录过，可以直接使用默认账号。在运行 Python 的终端里设置 `VLM_MODEL`，值取自 `vlm models`。下面的例子需要一个支持图片输入的模型，以及当前目录下的两张截图。

```python
import os

from vlm_gateway import OpenAI

with OpenAI() as client:
    result = client.generate(
        "第一张图里有哪些按钮在第二张图里找不到了？请按页面区域列出。",
        model=os.environ["VLM_MODEL"],
        images=["before.png", "after.png"],
    )
    print(result.output_text)
    print(result.usage)
```

处理纯文本时，省略 `images` 即可。图片也可以是内存中的 PNG、JPEG 或 WebP 编码字节。Python 和 CLI 都可以独立运行，关闭控制台不会影响它们。

如果你的项目已经用上 OpenAI Python SDK，可以从熟悉的 `client.responses.create()` 开始。下面的例子逐段输出模型回复。

```python
import os

from vlm_gateway import OpenAI

with OpenAI() as client:
    events = client.responses.create(
        model=os.environ["VLM_MODEL"],
        input="为一个支持多图比较的工具写三条测试用例。",
        stream=True,
    )
    for event in events:
        if event.type == "response.output_text.delta":
            print(event.delta, end="", flush=True)
```

想把它接进已有项目？在那个项目的虚拟环境里运行 `python -m pip install -e /path/to/VLM-Gateway`，将路径换成本仓库的位置。若想看看一个程序如何根据图片选择下一步动作，可以读读 [视觉语言导航示例](docs/vln.md)。

## 常见问题

**能把控制台地址填进其他工具的 `base_url` 吗？**

控制台端口只为管理页面服务。Python 客户端通过官方 SDK 直接调用 Responses API，支持同步请求、流式响应和部分非流式 Chat Completions 用法。具体参数和限制见 [SDK 兼容范围](docs/guide.md#openai-python-sdk-兼容范围)。

**切换账号会影响正在运行的任务吗？**

每个客户端创建时就绑定了账号。切换默认账号只影响之后创建的客户端。需要固定账号时，可以显式使用 `OpenAI(account="main")`。

**控制台里的 Token 数能告诉我套餐还剩多少吗？**

本地统计只覆盖经 VLM-Gateway 发出的请求。套餐剩余百分比以官方页面为准，控制台可以保存带时间戳的手动记录。详见 [统计口径](docs/guide.md#统计口径)。

**我的数据保存在哪里？**

账号凭据以明文保存在 `~/.config/vlm-gateway/`，通过系统文件权限限制访问。本地用量账本不保存提示词、图片或模型回复。Web 控制台只监听本机，没有独立密码，请勿对外开放端口。详见 [安全和故障处理](docs/guide.md#安全和故障处理)。

## 参与贡献

如果你把 VLM-Gateway 用在了别的场景，欢迎分享一个能独立运行的小例子。比如，你的脚本从哪里拿到输入，又怎样用模型的回答决定下一步？这样的例子能帮下一位读者更快地接入自己的项目。

发现问题、想改进文档或提交代码，都可以从 [贡献指南](CONTRIBUTING.md) 开始。
