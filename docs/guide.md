# ChatGPT-Plan-to-API 使用指南

[返回首页](../README.md)

## Web 控制台

安装后在项目虚拟环境执行 `plan-api web`，浏览器打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。可用 `plan-api web --port 8800` 换端口。按 Ctrl+C 停止服务。请在可信的个人电脑使用，不要转发端口或暴露给其他用户。页面校验请求来源，但没有独立登录密码，本机其他进程能访问服务。

1. 在「账号管理」添加本地别名，点击「继续使用 ChatGPT」完成授权。若新窗口被拦截，使用弹窗中的授权链接。网页和 CLI 使用同一份账号和统计数据。
2. 在「用量概览」筛选账号和时间段。统计每 30 秒刷新，明细支持 CSV 导出。全部时间视图下，趋势图只绘制最近 30 天。
3. 「套餐剩余额度」默认显示手动记录。先在官方用量页核对账号，再填写剩余百分比，留空清除记录。也可通过[可选的 Cockpit Tools 组件](cockpit.md)按账号同步 Codex 快照。
4. 「模型测试」可单独指定已登录账号，选择模型并依次添加最多 8 张图片（共 20 MB）。点击运行后使用该账号额度，返回文本、耗时和 Token 数。服务不保存提示词和图片到统计库。

## 管理账号

下面用 `lab` 和 `personal` 代表两个本地别名。首次执行 `plan-api login lab` 时，在浏览器中打开终端给出的链接，在五分钟内完成授权。使用 WSL 时，请确保浏览器能访问本机回环端口。

| 操作 | 命令 |
| --- | --- |
| 添加第二个账号并选中 | `plan-api login personal` |
| 列出本地授权记录、邮箱、当前账号和会话状态 | `plan-api accounts` |
| 切换后续客户端的默认账号 | `plan-api switch lab` |
| 临时指定账号 | `plan-api models -a personal` |
| 用同一账号重新授权 | `plan-api login lab` |
| 注销会话并保留注册映射 | `plan-api logout personal` |
| 导出最近 30 天的用量汇总 | `plan-api usage -a lab --days 30 --json > usage.json` |

每个账号使用独立别名。星号标记默认账号。`saved` 表示本地有凭据，`refresh on use` 表示下次使用前会刷新。列表不会联网检查撤销状态，可用 `plan-api models -a lab` 检查实际访问。切换只影响新建客户端，运行中的任务继续绑定原账号。每个用户应在自己的操作系统账户下授权，项目不提供额度池或自动切号。

## OpenAI Python SDK 兼容范围

先在当前终端设置 `PLAN_MODEL`，并准备一张名为 `screenshot.jpg` 的图片。模型标识可通过 `plan-api models` 查询。

将导入替换为 `from plan_api import OpenAI`。同步 Responses 请求由官方 openai 包发送，默认返回 SDK Response 对象。以下两段调用各使用一次套餐推理。

```python
import os
from plan_api import OpenAI, image_part

model = os.environ["PLAN_MODEL"]
with OpenAI() as client:
    events = client.responses.create(
        model=model, stream=True,
        input=[{"role": "user", "content": [
            {"type": "input_text", "text": "Describe the layout of this page."},
            image_part("screenshot.jpg"),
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

`plan-api usage` 按本地别名和请求模型汇总，默认所有记录，--days 为滚动天数。calls 包括失败请求，failed 表示失败或中断，unmetered 表示未收到总 Token 数。input 和 output 包含各自的 cached 和 reasoning 子项，请勿重复相加。total 直接取服务端报告，缺失时显示短横线。avg_ms 包含令牌刷新和流读取耗时。登录、模型列表和其他客户端的消耗不在统计内。

本地 Token 计数无法换算成套餐剩余百分比。应用使用同一账号的套餐限额，不能增加订阅额度。查看 ChatGPT 设置中的用量和应用授权。参阅[账户与会话](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)。

## 安全和故障处理

- 凭据位于 `~/.config/vlm-gateway/accounts.json`，以明文保存，目录权限 0700，凭据文件 0600。SQLite 账本只写时间、别名、请求模型、成功标记、耗时和 Token 数量。不要分享配置目录、登录链接或带邮箱的终端截图。
- 使用 OAuth PKCE、state、nonce 和签名验证。过期前 90 秒按需刷新，通过文件锁和原子替换保存轮换后的令牌。HTTP 401 仅重试一次。刷新授权失效时执行 `plan-api login 原别名`。不会切换到付费 API Key。
- 注销时先尝试撤销远端会话，失败也会清除本地凭据。若远端未确认，在 ChatGPT 设置里断开连接。保留的邮箱、身份标识和客户端 ID 用于再次登录。
- 仅在可信的个人 Linux 环境使用。不要将用户配置目录提交到 GitHub，不要在多人共用的系统账号下保存个人令牌。
