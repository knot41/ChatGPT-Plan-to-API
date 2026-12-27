# VLM-Gateway

在 Linux 或 WSL 上用 ChatGPT 登录，给 Python Agent 发送文本和多张图片。适合在本地使用符合条件的 Plus、Pro 套餐做视觉导航实验。项目独立于 OpenAI，使用官方 [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source) 和 Responses API。可用模型、视觉能力及授权资格以实际账号为准。

项目包含 Python 库、命令行工具和可选的本地 Web 控制台。无需普通 API Key，也不读取 Codex 的登录文件。

## Web 控制台

安装后在项目虚拟环境执行 `vlm web`，浏览器打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。可用 `vlm web --port 8800` 换端口。按 Ctrl+C 停止服务。请在可信的个人电脑使用，不要转发端口或暴露给其他用户。页面校验请求来源，但没有独立登录密码，本机其他进程能访问服务。

1. 在「账号管理」添加本地别名，点击「继续使用 ChatGPT」完成授权。若新窗口被拦截，使用弹窗中的授权链接。网页和 CLI 使用同一份账号和统计数据。
2. 在「用量概览」筛选账号和时间段。统计每 30 秒刷新，明细支持 CSV 导出。全部时间视图下，趋势图只绘制最近 30 天。
3. 「套餐剩余额度」是带时间戳的手动快照。请先在官方用量页核对浏览器登录的账号，再填写对应的剩余百分比。留空清除记录。当前公开授权接口没有提供可核实的实时余额查询方式。
4. 「模型测试」可单独指定已登录账号，选择模型并依次添加最多 8 张图片（共 20 MB）。点击运行后使用该账号额度，返回文本、耗时和 Token 数。服务不保存提示词和图片到统计库。

## 首次使用

需要 Python 3.10+。克隆仓库后进入项目目录，在 Linux 文件系统中运行以下命令。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[vision]'
vlm login lab
vlm accounts
vlm models
```

在本机浏览器打开终端给出的链接，检查应用名 VLM-Gateway 和套餐使用权限，在五分钟内完成授权。浏览器回调之后回到终端查看结果。WSL 需要 Windows 浏览器能访问 WSL 的回环端口。旧版测试程序没有保存可续期凭据，需要在这里重新登录一次。

从模型列表选择支持图片的型号，把它的 model 列填到下面的环境变量，替换图片路径后运行。图片会发送到 OpenAI。请使用有权上传的数据。

```bash
export VLM_MODEL='替换为实际模型标识'
vlm ask -m "$VLM_MODEL" -i first.png -i second.png '按时间顺序描述视角变化'
vlm usage --days 7
```

## 管理账号

| 操作 | 命令 |
| --- | --- |
| 添加第二个账号并选中 | `vlm login personal` |
| 列出本地授权记录、邮箱、当前账号和会话状态 | `vlm accounts` |
| 切换后续客户端的默认账号 | `vlm switch lab` |
| 临时指定账号 | `vlm models -a personal` |
| 用同一账号重新授权 | `vlm login lab` |
| 注销会话并保留注册映射 | `vlm logout personal` |
| 导出最近 30 天的用量汇总 | `vlm usage -a lab --days 30 --json > usage.json` |

每个账号使用独立别名。星号标记默认账号。saved 表示本地有凭据，refresh on use 表示下次使用前会刷新。列表不会联网检查撤销状态，可用 `vlm models -a lab` 检查实际访问。切换只影响新建客户端，运行中的实验继续绑定原账号。每个用户应在自己的操作系统账户下授权，项目不提供额度池或自动切号。

## 在科研代码中使用

在科研虚拟环境里运行 `python -m pip install -e /path/to/VLM-Gateway`。只用文件或 PNG/JPEG/WebP 编码字节时无需安装 vision 扩展。以下示例沿用 VLM_MODEL 和 lab 别名。

```python
import os
from vlm_gateway import OpenAI, report

model = os.environ["VLM_MODEL"]
with OpenAI(account="lab") as client:
    result = client.generate(
        "Where should the agent turn?",
        model=model,
        images=["previous.png", "current.png"],
    )
    print(result.output_text, result.usage)
print(report(account="lab", days=7))
```

[VLN 示例](examples/vln.py) 提供动作白名单和内存编码。将仿真器的 H×W×3 uint8 RGB 数组传给 `encode_rgb(rgb)`，把返回的 bytes 放入 frames 列表，无需写临时图片。示例只输出一个离散动作，具体相机朝向、步长和动作映射由仿真器决定。

```bash
python examples/vln.py --model "$VLM_MODEL" --account lab \
  'Walk past the table and stop by the window.' previous.png current.png
```

### OpenAI Python SDK 兼容范围

将导入替换为 `from vlm_gateway import OpenAI`。同步 Responses 请求由官方 openai 包发送，默认返回 SDK Response 对象。以下两段调用各使用一次套餐推理。

```python
import os
from vlm_gateway import OpenAI, image_part

model = os.environ["VLM_MODEL"]
with OpenAI() as client:
    events = client.responses.create(
        model=model, stream=True,
        input=[{"role": "user", "content": [
            {"type": "input_text", "text": "Describe the landmark."},
            image_part("current.jpg"),
        ]}],
    )
    for event in events:
        if event.type == "response.output_text.delta":
            print(event.delta, end="", flush=True)

    completion = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": "Say hello."}],
    )
    print(completion.choices[0].message.content)
```

- Responses 在网络上使用 `store=False` 和 `stream=True`，默认聚合到 response.completed。流式调用请遍历到结束。中断、失败或不完整响应会报错。历史上下文需要自行传入。
- Chat Completions 仅适配同步、非流式文本和 image_url 消息。工具调用请用 Responses 接口。模型列表返回字典列表。没有 AsyncOpenAI、全套 SDK 端点或 HTTP 代理。
- 预览接口限制部分采样参数和工具，例如 temperature、max_output_tokens。详见[官方限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)。遇到额度不足时停止运行，按官方提示等待恢复。

## 统计口径

`vlm usage` 按本地别名和请求模型汇总，默认所有记录，--days 为滚动天数。calls 包括失败请求，failed 表示失败或中断，unmetered 表示未收到总 Token 数。input 和 output 包含各自的 cached 和 reasoning 子项，请勿重复相加。total 直接取服务端报告，缺失时显示短横线。avg_ms 包含令牌刷新和流读取耗时。登录、模型列表和其他客户端的消耗不在统计内。

本地 Token 计数无法换算成套餐剩余百分比。应用使用同一账号的套餐限额，不能增加订阅额度。查看 ChatGPT 设置中的用量和应用授权。参阅[账户与会话](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)。

## 安全和故障处理

- 凭据位于 `~/.config/vlm-gateway/accounts.json`，以明文保存，目录权限 0700，凭据文件 0600。SQLite 账本只写时间、别名、请求模型、成功标记、耗时和 Token 数量。不要分享配置目录、登录链接或带邮箱的终端截图。
- 使用 OAuth PKCE、state、nonce 和签名验证。过期前 90 秒按需刷新，通过文件锁和原子替换保存轮换后的令牌。HTTP 401 仅重试一次。刷新授权失效时执行 `vlm login 原别名`。不会切换到付费 API Key。
- 注销时先尝试撤销远端会话，失败也会清除本地凭据。若远端未确认，在 ChatGPT 设置里断开连接。保留的邮箱、身份标识和客户端 ID 用于再次登录。
- 仅在可信的个人 Linux 环境使用。不要将用户配置目录提交到 GitHub，不要在多人共用的系统账号下保存个人令牌。

## 开发

```bash
python -m pip install -e '.[dev,vision]'
ruff check vlm_gateway tests examples
python -m pytest -q
python -m build
```

测试仅使用临时账户、本地回调及模拟传输，无需真实密钥。若要复核线上流程，请依次执行登录、列模型、一次双图请求和用量查询。
