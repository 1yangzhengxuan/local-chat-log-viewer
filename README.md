# 本地聊天记录查看器

一个**离线、只读**的本地聊天记录管理与浏览工具。包含两个能力：

1. **导出**：从本机聊天软件的本地数据库中，把自己账号的聊天记录导出为 Markdown
2. **查看**：离线浏览这些记录——会话列表、搜索、气泡视图、图片放大、引用显示、明文定位

程序不联网、不上传任何数据。所有处理都在你的电脑本地完成。

> 本项目名称中的"聊天记录查看器"为通用描述，与任何公司或品牌无关联。

## 功能

- 三栏界面：会话列表 / 聊天阅读区 / 概览统计
- Canvas 自绘气泡、头像、引用块、图片，支持高 DPI
- 图片点击查看放大（滚轮缩放、拖拽、适应窗口）
- 右键菜单：多选、打开此条消息所在明文位置
- 多选模式：底部全选 / 打开明文记录，在原 TXT 中自动定位
- 增量导出：再次导出只更新有新消息的会话
- 自动探测聊天软件数据目录，也可用环境变量覆盖

## 快速开始

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 启动（需 Python 3.10+）
python dashboard_gui.py
```

在电脑上登录你自己的聊天软件后，点击界面右上角的「导出」按钮，等待完成即可看到会话列表。也可以把已导出的 Markdown 放到 `data/聊天记录/` 直接查看。

### 数据目录

程序首次运行会自动在项目同级创建 `data/`：

```
data/
├── 聊天记录/          # 导出的 Markdown（数据源）
│   └── _媒体文件/     # 图片、语音等媒体
├── 头像/              # 可选，以会话名/ID 命名的头像图片
├── 明文聊天记录/       # 可选，供"打开明文记录"使用
└── recall/            # 可选，防撤回镜像库（仅只读查看）
```

Markdown 格式示例：

```markdown
# 会话标题
账号/ID：`会话ID`

`[2026-12-06 20:01:00]` **张三**：你好
`[2026-12-06 20:02:10]` **我**：在
```

### 可选环境变量

| 变量 | 说明 |
|---|---|
| `CHATVIEW_DATA_DIR` | 数据根目录（默认 `./data`） |
| `CHATVIEW_EXPORT_ROOT` | 聊天记录 Markdown 目录 |
| `CHATVIEW_WECHAT_DIR` | 聊天软件数据目录（自动探测失败时手动指定） |
| `CHATVIEW_LOG_DIR` | 日志目录（默认程序所在目录，写 `app.log`；verify.py 用它把日志隔离到临时目录） |

## 测试

改完代码先跑本地自检（编译 + 静态约束 + 异常路径冒烟 + 单元测试，CI 也运行它）：

```bash
python verify.py
```

也可以只跑单元测试：

```bash
python -m unittest discover -s tests -v
```

## 项目结构

```
aa.py / theme.py / widgets.py / animations.py   渲染与设计系统
chat_view.py / contact_list.py / image_viewer.py  界面组件
data_core.py / plain_export.py / exporter.py      数据层与导出
dashboard_gui.py                                 主程序入口
wechatauto/                                      数据库读取依赖（第三方，见声明）
tests/                                           回归测试
```

## 第三方声明

本项目使用 `fanyuantaier/wechatauto-replica`（Apache-2.0）作为数据库读取依赖，仅保留 `db.py`、`media.py`、`logger.py`、`param.py` 四个必要文件。完整声明见：

- `THIRD_PARTY_NOTICES.txt` — 来源、许可证与修改说明
- `wechatauto_LICENSE.txt` — Apache-2.0 原文

其余第三方依赖（Pillow、cryptography、colorama、imageio-ffmpeg）见 `THIRD_PARTY_NOTICES.txt`。

**注意**：本仓库不包含任何聊天软件的表情贴图或美术素材。表情以文字形式显示。如你合法持有相关素材，可自行放到 `assets/wechat_emoji_sprite.png` 启用图片渲染。

## 技术原理与用途披露

导出功能（依赖 `wechatauto-replica`）会读取微信 4.x 的本地 SQLCipher 加密数据库：
- 从本机 `Weixin.exe` 进程内存中只读扫描数据库密钥；
- 密钥缓存经 Windows DPAPI 加密后写入本机，不上传；
- 解密本地数据库并导出为自己可读的 Markdown 文件。

此过程需要聊天软件处于登录状态，仅用于读取**你自己账号、你自己设备**上的本地数据。
本程序不联网、不上传、不发送任何数据，也不修改聊天软件数据库。请仅在合法授权范围内使用。

## 隐私与免责

- 仅在本地运行，不联网、不上传任何数据。
- 导出功能读取你自己电脑上、你自己账号的本地数据；请确保你有权访问和处理这些数据。
- 请尊重他人隐私与个人信息权益，不要用于非法用途或泄露他人信息。
- 本软件按"现状"提供，不附带任何明示或暗示保证。
- 本项目为技术学习用途，与任何公司或品牌无关联，不使用其商标进行宣传。

## 许可证

本项目代码采用 **Apache License 2.0**，详见 `LICENSE`。这与我们依赖的 `wechatauto-replica` 保持一致。第三方组件按其各自许可证分发，见 `THIRD_PARTY_NOTICES.txt`。
