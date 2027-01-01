# ChatGPT-Plan-to-API 使用指南

[返回首页](../README.md) · [安装或升级](../README.md#安装) · [本地 HTTP 接口](#本地-http-接口) · [图片传输](#图片传输)

## Web 控制台

安装后在虚拟环境执行 `plan-api web`，浏览器打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。可用 `plan-api web --port 8800` 换端口。按 Ctrl+C 停止服务。页面校验请求来源，但没有独立登录密码，本机其他进程能访问服务。仅在可信的单用户环境中运行。远程访问可按[连接指南](cockpit.md)通过 SSH 转发到本机回环地址，保持两端端口一致，勿对外开放。

1. 在「账号管理」添加本地别名，点击「继续使用 ChatGPT」完成授权。若新窗口被拦截，使用弹窗中的授权链接。不同别名可在多个浏览器窗口同时授权，同名重开会替换旧任务。关闭授权对话框会取消等待，链接最长有效 5 分钟。网页和 CLI 使用同一份账号和统计数据。
2. 在「用量概览」筛选账号、模型和时间段。概览页可见且未打开对话框时，每 30 秒刷新统计。这个间隔与 Cockpit Tools 的额度采样间隔相互独立。图表、明细和 CSV 使用相同筛选条件。可查看近 24 小时、7 天、30 天、90 天或全部时间。全历史趋势最多分为 90 段，悬停可查看起止时间和各模型用量。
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

每个账号使用独立别名。星号标记默认账号。`saved` 表示本地有凭据，`refresh on use` 表示下次使用前会刷新。列表不会联网检查撤销状态，可用 `plan-api models -a lab` 检查实际访问。默认情况下，切换只影响新建客户端。开启[额度自动切号](cockpit.md)后，未固定账号的客户端会在每次请求前检查默认账号。账号和用量保持独立。

## OpenAI Python SDK 兼容范围

先在当前终端设置 `PLAN_MODEL`，并准备一张名为 `screenshot.jpg` 的图片。模型标识可通过 `plan-api models` 查询。

将导入替换为 `from plan_api import OpenAI`。同步 Responses 请求由官方 openai 包发送，默认返回 SDK Response 对象。以下两段调用各使用一次套餐推理。

```python
import os
from plan_api import OpenAI, image_part

model = os.environ["PLAN_MODEL"]
with OpenAI() as client:
    events = client.responses.create(
        model=model,
        stream=True,
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "Describe the layout of this page."},
                    image_part("screenshot.jpg"),
                ],
            }
        ],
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
- Chat Completions 仅适配同步、非流式文本和 image_url 消息。工具调用请用 Responses 接口。模型列表返回字典列表。包内没有 AsyncOpenAI。需要通过 HTTP 接入时见下文。
- 预览接口限制部分采样参数和工具，例如 temperature、max_output_tokens。详见[官方限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)。遇到额度不足时停止运行，按官方提示等待恢复。

## 统计口径

`plan-api usage` 按本地别名和请求模型汇总，默认所有记录，--days 为滚动天数。calls 包括失败请求，failed 表示失败或中断，unmetered 表示未收到总 Token 数。input 和 output 包含各自的 cached 和 reasoning 子项，请勿重复相加。total 直接取服务端报告，缺失时显示短横线。avg_ms 包含令牌刷新和流读取耗时。登录、模型列表和其他客户端的消耗不在统计内。

本地 Token 计数无法换算成套餐剩余百分比。应用使用同一账号的套餐限额，不能增加订阅额度。查看 ChatGPT 设置中的用量和应用授权。参阅[账户与会话](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)。

### 账本备份与可选费用估算

控制台每天首次读取用量时备份 SQLite 账本，按运行主机的本地日期判断。备份存放在 `~/.config/vlm-gateway/usage-backups/`，按星期轮换，最多七份。备份只包含用量账本，含账号别名和模型标识，请与账本一同保管。备份失败时页面会提示，仍可查询用量。仅运行命令行或 Python 客户端不会触发备份。

费用估算默认关闭。如需比较用量，可在运行网关的主机上创建 `~/.config/vlm-gateway/prices.json`。键为模型标识，三个数字依次为每百万普通输入、缓存输入和输出 Token 的美元单价。以下仅为虚构示例。

```json
{"example-model": [1, 0.5, 5]}
```

刷新概览后，估算会从输入中扣除缓存部分，再按缓存单价计算。推理已包含在输出中。同一账号和模型在所选时段内若有未计量请求，或缺少单价，该行不计入估算。页面显示覆盖的调用次数。估算使用当前配置的固定单价，未处理阶梯价格、工具费或折扣，不代表实际账单或套餐扣款。

### 账号管理

当前源码支持在「账号管理」调整卡片顺序，v0.3.0 安装包不含此功能。默认按可用状态分组，已触限的账号靠后，已注销或授权失效的账号排在最后。状态依据本地记录判断，排在前面不保证请求一定成功。

拖动卡片左上角的手柄，或用 Tab 选中手柄后按方向键逐位移动。拖动中按 Esc 可取消。自定义顺序保存在运行控制台的主机上，同一配置下的浏览器刷新后可见。新账号追加到末尾，点击「恢复可用优先」可清除自定义顺序。多个页面同时编辑时，较旧的页面会重新读取已保存的顺序。排序仅影响卡片展示，不改变默认账号、自动切号策略或模型测试的账号选择。

账号页显示最近一次全局调用的账号、模型、结果及时间，以及最近一次默认账号变化的来源（授权、手动或自动）。固定账号请求可能使用与默认账号不同的账号。凭据已保存只反映本地状态。授权异常需重新登录，额度快照过期或同步失败时请查看同步端。账号和用量页均不展示令牌。

## 安全和故障处理

- 凭据位于 `~/.config/vlm-gateway/accounts.json`，以明文保存，目录权限 0700，凭据文件 0600。SQLite 账本只写时间、别名、请求模型、成功标记、耗时和 Token 数量。不要分享配置目录、登录链接或带邮箱的终端截图。
- 使用 OAuth PKCE、state、nonce 和签名验证。过期前 90 秒按需刷新，通过文件锁和原子替换保存轮换后的令牌。HTTP 401 仅重试一次。刷新授权失效时执行 `plan-api login 原别名`。不会切换到付费 API Key。
- 注销时先尝试撤销远端会话，失败也会清除本地凭据。若远端未确认，在 ChatGPT 设置里断开连接。保留的邮箱、身份标识和客户端 ID 用于再次登录。
- 仅在可信的个人 Linux 环境使用。不要将用户配置目录提交到 GitHub，不要在多人共用的系统账号下保存个人令牌。


## 本地 HTTP 接口

先按[快速开始](../README.md#快速开始)授权账号。仅在可信的单用户主机上运行。以下命令生成临时本地密钥（至少 24 个 ASCII 字母或数字），用于客户端访问本机服务。请在同一终端启动 Python 程序以继承环境变量。不要将密钥提交到仓库。

```bash
export PLAN_PROXY_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
plan-api proxy --port 8767 --workers 4 &
proxy_pid=$!
```

```python
import os
from openai import OpenAI

with OpenAI(
    base_url="http://127.0.0.1:8767/v1",
    api_key=os.environ["PLAN_PROXY_KEY"],
    max_retries=0,
) as client:
    print(client.models.list())
```

- **接口** 仅支持 `GET /v1/models` 和非流式 `POST /v1/chat/completions`，可发送文本和图片，支持 `reasoning_effort`。未实现流式 Chat、工具调用或 HTTP Responses 接口。仅监听 IPv4 回环地址，拒绝带 Origin 的网页请求。
- **并发** 默认同时处理 4 个请求，可选 1 至 16。并发槽用完时返回 503，套餐或速率限制返回 429。上游可用并发量取决于服务端。不会因限额错误自动重放请求。
- **账号** 服务为每次请求创建客户端，因此切换默认账号后，下一次请求会使用新账号。启动时加上 `--account lab` 可固定账号。

结束测试后，在启动服务的终端运行以下命令。

```bash
kill "$proxy_pid"
unset PLAN_PROXY_KEY proxy_pid
```

## 图片传输

普通图片输入可直接使用。需要无损 WebP 转换或 RGB 数组编码时，在 Wheel 下载目录安装 `vision` 扩展。

```bash
python -m pip install './chatgpt_plan_to_api-0.3.0-py3-none-any.whl[vision]'
```

源码安装可在仓库根目录执行 `python -m pip install -e '.[vision]'`。调用 `client.generate(..., images=paths, lossless_webp=True)` 可尝试将小型 RGB 或 RGBA PNG 转为 WebP。只在解码后像素一致且文件变小时采用。默认保留原图。此选项只影响上传数据量，不保证节省 Token。
