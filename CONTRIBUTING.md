# 参与 ChatGPT-Plan-to-API

感谢你愿意一起改进这个项目。纠正文档、报告兼容性问题、补充一个小示例，都能帮到下一位使用者。

## 报告问题

请提供操作系统、Python 版本、使用的入口（Web、CLI 或 Python）、最小复现步骤、预期结果和实际结果。如果问题与特定模型有关，请附上模型标识及错误码。

请先移除邮箱、授权链接、回调地址、令牌和私有输入。不要上传账号配置文件。图片问题尽量用可公开分享的测试图片复现。

## 在本地开发

在仓库根目录运行以下命令。测试使用临时目录、本地回调和模拟响应，无需真实账号。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,vision]'
ruff check plan_api vlm_gateway tests examples
python -m pytest -q
python -m build
```

## 提交改动

一次提交尽量聚焦一个问题。请在 Pull Request 中说明改动的使用场景、验证方式和兼容性影响。修复缺陷时，尽可能附上能复现问题的测试。修改控制台时，可以补充已脱敏的截图。

通用的账号管理、请求发送和统计逻辑放在 `vlm_gateway/`，具体场景放在 `examples/`。新示例请说明所需输入、可选依赖和运行方式，方便读者把它移植到自己的项目里。
