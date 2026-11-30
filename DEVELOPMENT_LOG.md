# 开发日志

## 2026-11-30 首次开源发布（v0.1）

**目标**：把源码传到 GitHub，让同学能自己安装使用。

**仓库结构**：保持 `widget/` `core/` `probe/` 原样搬迁，没有重排目录。
理由：`build.sh` 与 `package.sh` 里写死了 `$ROOT/widget/...`、`$ROOT/core`、`$ROOT/probe` 的相对路径，
重排一次要连带改三个脚本，收益只是好看，不值当。

**发布前审计结论**：

- 源码里**没有**硬编码凭据，密码只进钥匙串（`security add-generic-password`，服务名 `bupt-ucloud`）
- `data/`（真实姓名、学号、课程作业）与 `.workbuddy/memory/`（含学号 2025212474 与本机路径）**必须排除**，已进 `.gitignore`
- `probe/login.py` 里的 `portal:portal_secret` 是学校前端 JS 里公开的客户端凭据，不是个人密钥，可保留

**踩过的坑**：

1. **可执行位丢失**：从工作目录 rsync 过来时 `install.command`、`setup.sh` 变成 644，
   同学 clone 后双击没反应。已 `git update-index --chmod=+x` 修正为 755。
2. **本机网络分流**：`github.com` 直连超时（000），但 `api.github.com` 直连正常；
   走本地代理 `http://127.0.0.1:7890`（iKuuuVPN）可访问 `github.com`。SSH 推送不需要代理。
3. **设备码授权的令牌权限不足**：用 GitHub CLI 的 client_id 走 device flow，
   拿到的 token `x-oauth-scopes` 为空 —— 能读公开仓库，但**不能建仓、不能发 Release**
   （报 `Resource not accessible by integration`，`/user/installations` 返回 0）。
   结论：以后需要写操作时直接用 classic PAT（勾 `repo`），别绕设备码。
4. **Python 3.13 缺根证书**：python.org 版解释器不读系统证书链，
   调 GitHub API 报 `CERTIFICATE_VERIFY_FAILED`。修法：`SSL_CERT_FILE=/etc/ssl/cert.pem`
   （项目自己的 `core/fetch.py` 里也有同样处理）。
5. **GitHub Actions 不开跑**：推 tag 两次触发 `build-and-release`，运行结果都是 `cancelled`
   且**一个 step 都没执行**，说明是账号级 Actions 策略/账单限制，不是 workflow 写法问题。
   `.github/workflows/release.yml` 保留着，等 Actions 可用后推 tag 就能自动出包。

**发布结果**：

- 源码：`https://github.com/wdsgdw777/BuptTodo`（public，MIT）
- Release：`v0.1`，附件 `BuptTodo-macOS.zip` 725,322 字节
- 该 zip 为本地构建，已下载回来比对 SHA-256（`b828c7778bae4ec0…a7c2`）与本地一致，且包内无 `data/`

**下一步**：

- 学校平台接口变更时更新 `probe/cas_login.py` 与 `core/fetch.py` 里的路径
- 若以后要发新版本：本地 `./widget/package.sh` 后手动传 Release，或修好 Actions 后推 tag
