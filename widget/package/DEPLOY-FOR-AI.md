# 部署手册（给 AI 助手）

这份文档是写给**帮用户部署的 AI 助手**看的。用户拿到的是一个压缩包，里面是已经编译好的 macOS 应用。你的任务是把它装到用户的电脑上、配置好账号、确认能正常同步。

> 请严格按下面步骤执行。**不要**自行修改系统设置、不要关闭 SIP、不要安装额外依赖。

---

## 一、目标状态

完成后用户电脑上应有：

| 路径 | 内容 |
|---|---|
| `/Applications/BuptTodo.app` | 应用本体（通用二进制，Apple 芯片与 Intel 都能跑） |
| `~/Library/Application Support/BuptTodo/core/` | Python 采集与数据逻辑 |
| `~/Library/Application Support/BuptTodo/probe/` | 登录相关脚本 |
| `~/Library/Application Support/BuptTodo/data/` | 待办数据（JSON） |
| `~/Library/Application Support/BuptTodo/config.json` | `{"account": "<学号>"}` |
| 钥匙串条目 | 服务 `bupt-ucloud`，账号为学号，值为统一身份认证密码 |

---

## 二、环境前提

依次检查，不满足就先解决再继续：

```bash
sw_vers -productVersion          # 需要 12.0 或更高
uname -m                         # arm64 或 x86_64 都支持
command -v python3               # 必须存在
python3 -c 'import sys; print(sys.version)'
```

- **系统低于 macOS 12**：应用无法运行，直接告知用户不支持（M1 机器请确认是不是还停在 Big Sur）。
- **没有 python3**：让用户执行 `xcode-select --install`（会弹图形界面，装完再继续）。这一步必须由用户确认，不要用其他方式绕过。

Python 版本要求 **3.9 及以上**即可，脚本只用标准库，无需 pip 安装任何东西。

---

## 三、目录结构

解压后应该是这样：

```
BuptTodo/
├── BuptTodo.app          # 应用
├── install.command          # 双击安装
├── setup.sh              # 安装逻辑（install.command 会调用它）
├── README.md             # 给用户看的说明
└── DEPLOY-FOR-AI.md      # 本文档
```

---

## 四、执行安装

### 首选：让用户双击 `install.command`

这是最省事的路径。它会自动完成全部四步，并在中途弹出两个系统对话框（学号、密码）。

**注意**：这两个对话框是 Python 通过 `osascript` 弹出的，属于用户交互，你无法代填。所以要么让用户自己双击，要么你在终端执行 `bash setup.sh` 后请用户在弹出的窗口里输入。

### 备选：手动执行（你在终端里跑）

```bash
cd "<解压后的目录>"
bash ./setup.sh
```

`setup.sh` 内部等价于以下四步，如果脚本失败，可以逐步排查：

```bash
# 1. 安装应用
sudo rm -rf "/Applications/BuptTodo.app"
sudo cp -R "./BuptTodo.app" "/Applications/BuptTodo.app"
xattr -dr com.apple.quarantine "/Applications/BuptTodo.app"

# 2. 铺运行目录（脚本从 app 内部复制，app 自带一份副本）
SUPPORT="$HOME/Library/Application Support/BuptTodo"
mkdir -p "$SUPPORT/data"
rm -rf "$SUPPORT/core" "$SUPPORT/probe"
cp -R "/Applications/BuptTodo.app/Contents/Resources/scripts/core"  "$SUPPORT/core"
cp -R "/Applications/BuptTodo.app/Contents/Resources/scripts/probe" "$SUPPORT/probe"

# 3. 配置账号（会弹窗，请用户输入学号和密码）
cd "$SUPPORT" && python3 core/credentials.py setup

# 4. 首次同步
cd "$SUPPORT" && python3 core/fetch.py
```

第 4 步成功时应看到类似输出：

```
课程 18 门，抓到待办 17 条
已写入 ~/Library/Application Support/BuptTodo/data/platform.json
```

门数和条数因人而异，只要是两位数且没有报错即可。

---

## 五、验证

按顺序检查，全部通过才算完成：

```bash
# 进程在跑
pgrep -f "/Applications/BuptTodo.app/Contents/MacOS/BuptTodo"

# 目录齐全
ls "$HOME/Library/Application Support/BuptTodo"
# 期望看到：core  data  probe  config.json

# 学号写对了
cat "$HOME/Library/Application Support/BuptTodo/config.json"

# 钥匙串里有密码
security find-generic-password -s bupt-ucloud -w >/dev/null && echo "密码已保存"

# 数据已同步
python3 - <<'EOF'
import json, pathlib
p = pathlib.Path.home()/"Library/Application Support/BuptTodo/data/snapshot.json"
d = json.loads(p.read_text())
print("待办", len(d["items"]), "| 活动", len(d.get("events") or []))
EOF
```

最后让用户看一眼屏幕右上角：应该有一张半透明卡片，列出作业和倒计时。

---

## 六、故障排查

| 症状 | 原因 | 处理 |
|---|---|---|
| 双击安装脚本提示「无法打开，因为来自身份不明的开发者」 | 网络下载带隔离标记 | 右键脚本 → 打开 → 再点「打开」；或 `xattr -dr com.apple.quarantine <解压目录>` |
| 应用图标显示禁止符号 / 闪一下就退 | 同上，或系统版本过低 | 清隔离标记；确认 `sw_vers` ≥ 14 |
| 提示 `command not found: python3` | 没装命令行工具 | 用户执行 `xcode-select --install` |
| 卡片出现但显示「读不到数据」 | 还没同步过 | 进入 Support 目录跑 `python3 core/fetch.py` |
| 点刷新后底部显示「还没有配置学号」 | 第 3 步没完成 | `cd "$SUPPORT" && python3 core/credentials.py setup` |
| 刷新报 SSL 证书错误 | 用了 python.org 版解释器 | 正常情况下脚本已自动指定 `/etc/ssl/cert.pem`；若仍报错，`export SSL_CERT_FILE=/etc/ssl/cert.pem` 后重试 |
| 刷新报「课程列表失败 HTTP 401/403」 | 密码错或账号被锁 | 确认学号正确后重新 `setup`。**平台有失败次数限制，最多重试一次**，避免锁号 |
| 钥匙串反复弹权限框 | 条目创建时限制了访问程序 | `security delete-generic-password -s bupt-ucloud` 后重新 `setup`（新版本创建时会加 `-A`，不再弹框） |
| 卡片被其他窗口盖住 / 全屏时看不到 | 有意设计：窗口在普通层，不置顶 | 正常行为，无需处理 |

---

## 七、注意事项

- **不要**把用户的密码写进任何文件、日志或对话记录。配置流程只通过系统对话框取值，直接写进钥匙串。
- **不要**用 `sudo` 做上面步骤以外的操作。
- 学号一旦配错，`setup` 只会新增条目；如需纠正，先 `security delete-generic-password -s bupt-ucloud` 再重跑。
- 登录态有效期约 2 小时。过期后应用刷新时会自动用钥匙串里的密码重新登录，用户无感知。
- 这是个人使用的工具，**仅在本机运行**，不上传任何数据；数据文件都在用户自己的 Application Support 目录里。

---

## 八、卸载

```bash
rm -rf "/Applications/BuptTodo.app"
rm -rf "$HOME/Library/Application Support/BuptTodo"
security delete-generic-password -s bupt-ucloud
```

三行分别对应：应用、数据、钥匙串密码。
