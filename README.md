# suuntoium

**面向中国区颂拓（Suunto CN）账号的 AI Agent 运动与健康数据基座（CLI + MCP Server）。**

*An agent-ready, zero-dependency CLI and MCP server for Suunto China (`suunto.cn`) and Global accounts — providing raw `.fit`, `.sml`, and 24/7 health telemetry.*

---

## 为什么选择 suuntoium？

相比官方托管 MCP 仅返回经过裁剪的摘要信息，`suuntoium` 直接为你的 AI Agent 和本地分析管线提供**完整、底层的原始运动与健康元数据**：

- **原始运动元数据**：逐秒传感器与 GPS 二进制 **`.fit`** 文件（单条 / 最新 / 按时间范围增量批量导出），以及完整 **`.sml`** 原始 JSON 数据流
- **24/7 全天候健康数据流**：**睡眠（`sleep`）**、**日常活动（`activity`）**、**恢复与资源（`recovery`）**、**睡眠分期（`sleepstages`）**（自动 gzip 解压为 NDJSON）
- **原生中国区支持**：支持 **中国大陆手机号 + 短信验证码登录**（自动补全 `+86`，本地持久化长效 Session，免重复登录），同时兼容国际区（`--region global`）邮箱密码登录
- **零第三方依赖**：仅使用 Python 3.10+ 标准库，内置标准 stdio **MCP Server**（暴露 11 个工具），开箱即用

---

## 安装

环境要求：**Python 3.10+**（无需安装任何第三方依赖包）。

```bash
git clone https://github.com/<your-username>/suuntoium.git
cd suuntoium

# 推荐：可编辑安装，安装后可在任意目录直接运行 `suuntoium`
pip install -e . --no-build-isolation
```

> 不安装也可直接运行：在项目根目录设置 `PYTHONPATH=src` 后使用 `python -m suuntoium ...`。

---

## 快速开始

### 1. 登录中国区账号（手机号 + 短信验证码）

```bash
suuntoium login --phone 13800138000
```

- 11 位中国大陆手机号会自动补全 `+86`。
- 登录成功后会话自动持久化到 `~/.config/suuntoium/session.json`，后续 CLI 与 MCP 调用均无需重复登录。
- 国际区账号可通过 `--region global` 登录：`suuntoium --region global login --email you@example.com`。

验证登录状态：

```bash
suuntoium whoami
```

### 2. 运动记录与原始 FIT / SML 导出

```bash
# 查看最近 20 条运动（含运动类型、距离、时长、爬升、Key）
suuntoium workouts list

# 查看最近 30 天全部运动并输出 JSON
suuntoium workouts list --since 30d --all --json

# 查看单条运动完整元数据 JSON
suuntoium workouts get <workout_key>

# 一键导出最近一次运动的原始 .fit 文件
suuntoium workouts fit --latest -o latest.fit

# 按 Key 导出指定运动的 .fit 或 .sml
suuntoium workouts fit <workout_key> -o run.fit
suuntoium workouts sml <workout_key> -o run_sml.json

# 增量批量导出最近 90 天的全部 .fit 文件（已存在自动跳过，加 --force 覆盖）
suuntoium workouts export-all --since 90d --out ./exports/fits

# 查看生涯运动汇总统计
suuntoium workouts stats
```

### 3. 24/7 全天候健康数据导出

```bash
# 单独导出某类数据流（sleep / activity / recovery / sleepstages）
suuntoium health sleep --since 30d -o sleep.ndjson

# 一键导出全部 4 类健康数据到目录（health 也可使用别名 wellness）
suuntoium health export-all --since 30d --out ./exports/health
```

> `--since` 支持：`7d` / `30d` / `24h` / `4w`、`today` / `yesterday` / `last-week` / `last-month` / `last-year`、`YYYY-MM-DD`、ISO 时间戳或 Unix 时间戳。

---

## 接入 AI Agent（MCP Server）

在 Claude Desktop / Cursor / Antigravity 等支持 stdio MCP 的客户端配置中加入：

**方式 A：已通过 `pip install -e .` 安装（推荐）**

```json
{
  "mcpServers": {
    "suuntoium": {
      "command": "suuntoium",
      "args": ["mcp"]
    }
  }
}
```

**方式 B：未安装，直接从源码运行**

```json
{
  "mcpServers": {
    "suuntoium": {
      "command": "python",
      "args": ["-m", "suuntoium", "mcp"],
      "env": {
        "PYTHONPATH": "/path/to/suuntoium/src"
      }
    }
  }
}
```

### 内置 MCP 工具清单（11 个）

| 分类 | 工具名 | 功能说明 |
| :--- | :--- | :--- |
| 认证与账号 | `suuntoium_send_sms` | 向中国区手机号发送登录短信验证码 |
| 认证与账号 | `suuntoium_login_phone` | 校验短信验证码并持久化本地会话 |
| 认证与账号 | `suuntoium_whoami` | 获取当前已登录用户资料与所在区域 |
| 运动元数据 | `suuntoium_list_workouts` | 分页/按时间范围查询运动列表摘要 |
| 运动元数据 | `suuntoium_get_workout` | 获取单条运动的完整元数据 JSON |
| 运动元数据 | `suuntoium_workout_stats` | 获取按运动类型汇总的生涯统计 |
| 运动元数据 | `suuntoium_export_fit` | 导出指定或最新（`latest=true`）运动的原始 `.fit` 文件 |
| 运动元数据 | `suuntoium_export_sml` | 导出指定运动的完整 `.sml` 原始 JSON 流 |
| 运动元数据 | `suuntoium_export_all_fits` | 增量批量导出指定时间范围内的全部 `.fit` 文件 |
| 24/7 健康 | `suuntoium_get_health` | 拉取单类健康流（`sleep`/`activity`/`recovery`/`sleepstages`），解析为 JSON 返回并可选落盘 |
| 24/7 健康 | `suuntoium_export_all_health` | 一键导出全部 4 类健康数据 NDJSON 文件到指定目录 |

---

## 环境变量（可选）

| 变量名 | 说明 |
| :--- | :--- |
| `SUUNTOIUM_REGION` | 默认区域：`cn`（默认）或 `global` |
| `SUUNTOIUM_SESSION_FILE` | 自定义本地会话文件路径（默认 `~/.config/suuntoium/session.json`） |
| `SUUNTOIUM_API_BASE` | 覆盖主 API 地址 |
| `SUUNTOIUM_TELEMETRY_BASE` | 覆盖 24/7 健康数据 API 地址 |
| `SUUNTOIUM_OTP_MASTER` | 覆盖 TOTP 主密钥 |
| `SUUNTOIUM_SIGN_SECRET` | 覆盖登录签名密钥 |

---

## 项目结构与开发测试

```text
suuntoium/
├── pyproject.toml
├── src/suuntoium/
│   ├── cli.py          # 命令行入口
│   ├── config.py       # 区域与环境变量配置
│   ├── credentials.py  # 本地会话持久化
│   ├── crypto.py       # TOTP、登录签名与手机号标准化
│   ├── mcp.py          # 零依赖 stdio MCP Server
│   ├── services.py     # 认证、运动与 24/7 健康流接口
│   ├── timeutil.py     # 时间窗口解析
│   └── transport.py    # HTTP 传输与 gzip 解压
└── tests/
    └── test_suuntoium.py
```

运行单元测试：

```bash
# PowerShell
$env:PYTHONPATH = "src"; python -m unittest discover -s tests -v

# Bash / macOS / Linux
PYTHONPATH=src python -m unittest discover -s tests -v
```

---

## Disclaimer / 免责声明

`suuntoium` is an unofficial, independent open-source interoperability tool and is **not** affiliated with, endorsed by, or supported by Suunto, Amer Sports, or Sports Tracker. Please use it only to export and analyze **your own personal account data**, and do not use it for commercial purposes or high-frequency scraping.

`suuntoium` 为个人开源的非官方数据互操作工具，与 Suunto / Amer Sports / Sports Tracker 无任何隶属或官方合作关系。请仅用于导出和分析**本人账号**的运动与健康数据，请勿用于商业用途或高频批量抓取。

## License

MIT License. See [LICENSE](LICENSE).
