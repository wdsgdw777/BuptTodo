# 北邮待办 · BuptTodo

常驻 macOS 桌面的待办卡片：自动同步北邮教学云平台的作业截止时间，也能自己加待办和跨天活动（竞赛、实习等），带倒计时和紧急度分级。

> 非官方工具，与北京邮电大学无任何隶属关系。仅供个人学习使用。

## 功能

- **平台作业自动同步**：作业、问卷待办、测验，按截止时间倒计时，超期标红
- **自定义待办**：点 `+` 新建，支持跨天的活动（竞赛、实习、考试）
- **通知公告**：抓取信息门户的学生通知，按日期和关键词打分排序
- **登录态自动续**：token 约 2 小时过期，刷新时用钥匙串里的密码静默重登
- **数据本地化**：所有待办和账号信息只存在本机，不上传任何服务器

## 给同学：直接安装

去 [Releases](../../releases) 下载 `BuptTodo-macOS.zip`，解压后**双击 `install.command`**，按提示输入学号和统一身份认证密码即可。

- 密码只存进你本机的 macOS 钥匙串（服务名 `bupt-ucloud`），程序不会存明文
- 首次双击被系统拦截时：右键 `install.command` → 「打开」→ 再点「打开」
- 需要 macOS 12+ 和 `python3`（没有的话先在终端跑 `xcode-select --install`）

详细步骤见 [`widget/package/README.md`](widget/package/README.md)。如果想让 AI 助手帮你部署，把 [`widget/package/DEPLOY-FOR-AI.md`](widget/package/DEPLOY-FOR-AI.md) 丢给它。

## 从源码构建

只需要 Xcode Command Line Tools，不需要 Xcode 工程文件和开发者账号（用 ad-hoc 签名）。

```bash
xcode-select --install        # 若未安装
git clone git@github.com:wdsgdw777/BuptTodo.git
cd BuptTodo

./widget/build.sh             # 编译到 widget/build/BuptTodo.app
./widget/build.sh --install   # 编译并安装到 /Applications
./widget/package.sh           # 编译并打分发 zip 到 dist/
```

`build.sh` 做的事：`swiftc` 分别编译 arm64 与 x86_64，`lipo` 合成通用二进制，把 `core/` 与 `probe/` 的 Python 脚本塞进 `Contents/Resources/scripts/`，最后 `codesign --sign -`。

## 目录结构

```
BuptTodo/
├── widget/                     # 桌面卡片本体（SwiftUI，单文件）
│   ├── Sources/main.swift      # 全部 UI 与进程调用逻辑
│   ├── build.sh                # swiftc 编译 + 组装 .app + ad-hoc 签名
│   ├── package.sh              # 打分发包
│   ├── make_icon.swift         # 生成 AppIcon.icns
│   ├── Resources/Info.plist
│   ├── Assets/AppIcon.icns
│   └── package/                # 分发包里的东西（安装脚本 + 用户文档）
├── core/                       # 数据与采集逻辑（Python，仅标准库）
│   ├── fetch.py                # 拉平台作业/问卷/测验 → data/platform.json
│   ├── portal.py               # 抓信息门户通知 → data/notices.json
│   ├── store.py                # 三文件合并、紧急度分级、快照生成
│   └── credentials.py          # 学号密码的钥匙串读写
└── probe/                      # 登录与接口探测（运行时也会用到）
    ├── cas_login.py            # 统一身份认证 CAS 登录，换教学云 token
    ├── login.py                # 密码模式登录（实测无效，留作参考）
    ├── discover.py             # 接口探测脚本
    └── cdp_capture.py          # 用 Chrome CDP 抓请求，逆向接口用
```

## 数据怎么流转

```
统一身份认证 (CAS)  ──登录──► 教学云 token ──► fetch.py ──► data/platform.json
                                        └──► portal.py ──► data/notices.json
用户操作（勾选/新建/归档） ──────────────► data/manual.json
                                        └──► data/overrides.json

store.py merge → data/snapshot.json → main.swift 读快照刷新 UI
```

采集器只写 `platform.json`，手动待办写 `manual.json`，完成/隐藏状态写 `overrides.json`，三者互不覆盖——平台重抓不会冲掉你手动的勾选。

## 隐私与安全

- 学号和密码只进本机钥匙串，源码里没有任何硬编码凭据
- 待办数据在 `~/Library/Application Support/BuptTodo/data/`，不会被上传
- 仓库里**不包含**任何个人数据（`data/` 已在 `.gitignore` 中）

如果你 fork 后二次开发，注意别把 `data/`、`config.json`、`~/.config/bupt-ucloud/session.json` 提交上去。

## 已知限制

- 需要 macOS 12 及以上；Apple 芯片与 Intel 都能跑
- 只能查看作业和截止时间，不能在卡片里提交作业
- 登录态约 2 小时，过期后刷新会用钥匙串密码自动重登
- 学校平台改版可能导致接口失效，需要更新 `probe/` 里的接口路径

## 免责声明

本项目通过模拟浏览器访问学校平台的公开接口实现，不破解、不绕过任何鉴权。使用风险自负：因使用本工具导致的账号异常、成绩问题或违反学校规定的后果，作者不承担责任。

## 许可

[MIT](LICENSE)
