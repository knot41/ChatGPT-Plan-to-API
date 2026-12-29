# 用图片决定下一步动作

[视觉语言导航示例](../examples/vln.py) 展示了如何在客户端之外编写任务逻辑。程序将导航指令、最近的动作和按时间排列的图片交给模型，再检查回答是否属于允许的动作。模型返回意外文本时，程序会抛出异常，避免直接执行无效指令。

先按[快速开始](../README.md#快速开始)完成授权，将环境变量 `PLAN_MODEL` 设为支持图片输入的模型标识。示例脚本随[完整源码 ZIP](https://github.com/knot41/ChatGPT-Plan-to-API/archive/refs/tags/v0.3.0.zip)提供。准备两帧图片，最后一张代表当前视角。在仓库根目录执行以下命令。

```bash
python examples/vln.py --model "$PLAN_MODEL" \
  'Walk past the table and stop by the window.' previous.png current.png
```

如果图片来自仿真器，可以安装 `python -m pip install -e '.[vision]'`，将形状为 H×W×3 的 uint8 RGB 数组传给 `encode_rgb(rgb)`，再把得到的 PNG 字节放进 `frames` 列表。相机朝向、步长和动作映射由仿真器决定。
