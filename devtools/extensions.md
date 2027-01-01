# BeatBar 资源扩展包 v1

`.rbarpack` 是 UTF-8 JSON，文件上限 32 MiB，包含 1–100 项。`app` 固定为 `beatbar-pack`，`version` 为整数 1，`name` 为包名，`author` 为作者。`items` 每项有包内唯一的 `name` 和原始预设对象 `data`。示例：

```json
{
  "app": "beatbar-pack", "version": 1, "name": "Cold Light", "author": "Studio",
  "items": [{"name":"Pulse.rbarfx", "data":{
    "app":"rbar-effect", "version":2,
    "cues":[{"t":0,"specs":[{"kind":"burst","color":"#65e4ec","dur_ms":350,"intensity":0.75}]}]
  }}]
}
```

| `data.app` | 版本 | 启用入口 |
| --- | --- | --- |
| `rbar-style` | 1 | 资源扩展包 → 应用样式。图片必须内嵌。 |
| `rbar-effect` | 1、2 | 批量添加特效。组合最多 512 条，可使用现有特效、颜色和关键帧。 |
| `rbar-pattern` | 1 | 节奏模式库，按目标工程的 BPM 换算。 |

包名不区分大小写，同名安装须确认。安装的是配置目录 `extensions/` 下的独立副本。`enabled` 是安装副本的本机字段；分享文件不需要指定。工程中写入实际样式、音符与特效参数，不保存包路径。打开工程不安装扩展，也不依赖第三方代码。

## 后续接口边界（非 v1 功能）

- **图像处理**：如需新增滤镜，先在内置渲染器注册可枚举的运算和参数范围，再由清单组合。输入为当前帧及工程时间，输出为同尺寸预乘透明通道图像。v1 不支持上传着色器代码。
- **谱面交换**：后续可以单独定义带版本的列映射，注明时间单位、起点、长按和类型映射。读取先返回候选谱面，确认后整批提交；写入只接收工程快照和用户选择的目标。v1 不执行外部转换器。
