# 第三方声明（THIRD_PARTY_NOTICES）

本项目（IgnotusAssistant）在实现「视觉」功能时，**画面变化分**与**图像 token 估算**两处算法
移植自开源项目 **dsh-see-now**：

- 项目：`SAOS-3624/dsh-see-now`（https://github.com/SAOS-3624/dsh-see-now）
- 版本：0.4.2（提交 `8764896`，2026-12-15）
- 许可：**Apache License 2.0**（https://www.apache.org/licenses/LICENSE-2.0）
- 版权：Copyright 2026 SAOS-3624

## 移植范围

| dsh-see-now 源文件 | 本项目落点（`app/vision.py`） | 说明 |
|---|---|---|
| `src/tokens.js` | `image_tokens()` / `fit_canvas()` / `canvas_for()` | 图片 token 估算与按预算选画布（14px patch 对齐、3:1 降采样、42×42 token 格、行数×(列数+1)+2、544×544 计费地板、1024 token 上限） |
| `src/cuts.js` | `change_score()` / `_rgb_to_hsv()` | 64×36 网格的 HSV 加权变化分（色相环形差、低饱和格降低色相权重，0–255） |

本项目用 Python + numpy / Pillow 重新实现了上述算法，并按本项目的交互重新设计了采集、
实时循环、自动停止、提示词与界面；没有复制 dsh-see-now 的源码文件或其依赖（未使用 ffmpeg）。

```
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```
