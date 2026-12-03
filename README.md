# suuntoium

**面向中国区颂拓（Suunto CN）账号的 AI Agent 运动与健康数据基座（CLI + MCP Server）。**

相比官方托管 MCP 仅返回经过裁剪的摘要信息，`suuntoium` 为你的 AI Agent 和本地分析管线提供**更完整、底层的原始运动与健康元数据**：
- 原始运动轨迹与逐秒传感器二进制 **`.fit`** 文件（单条 / 最新 / 按时间范围增量批量导出）
- 完整运动 **`.sml`** 原始 JSON 数据流与扩展指标
- 24/7 全天候健康数据流：**睡眠（`sleep`）**、**日常活动（`activity`）**、**恢复（`recovery`）**、**睡眠分期（`sleepstages`）**
- 原生支持 **中国区手机号 + 短信验证码登录**（一次登录、本地持久化 Session，也兼容国际区账号）
- **零第三方依赖**，仅需 Python 3.10+ 标准库即可直接运行，内置标准 stdio **MCP Server**

---

## 安装与快速开始

### 0. 安装（推荐可编辑模式）

```powershell
pip install -e . --no-build-isolation
```

安装后可直接在任意目录运行 `suuntoium` 命令；如不安装，也可在项目根目录设置 `PYTHONPATH=src` 后运行 `python -m suuntoium`。

### 1. 登录中国区账号（手机号 + 短信验证码）

```powershell
python -m suuntoium login --phone 13800138000
```

> 11 位中国大陆手机号会自动补全 `+86`。登录成功后会话保存在 `~/.config/suuntoium/session.json`，后续无需重复登录。

验证登录状态：

```powershell
python -m suuntoium whoami
```

### 2. 运动记录与原始 FIT / SML 导出

```powershell
# 查看最近 20 条运动（含运动类型、距离、时长、爬升、Key）
python -m suuntoium workouts list

# 查看最近 30 天全部运动（JSON 输出，便于脚本处理）
python -m suuntoium workouts list --since 30d --all --json

# 一键导出最近一次运动的原始 .fit 文件
python -m suuntoium workouts fit --latest -o latest.fit

# 按 Key 导出指定运动的 .fit 或 .sml
python -m suuntoium workouts fit <workout_key> -o run.fit
python -m suuntoium workouts sml <workout_key> -o run_sml.json

# 增量批量导出最近 90 天的全部 .fit 文件（已存在自动跳过）
python -m suuntoium workouts export-all --since 90d --out .\exports\fits

# 查看生涯汇总统计
python -m suuntoium workouts stats
```

### 3. 24/7 全天候健康数据导出

```powershell
# 单独导出某类数据流（sleep / activity / recovery / sleepstages）
python -m suuntoium health sleep --since 30d -o sleep.ndjson

# 一键导出全部 4 类健康数据到目录
python -m suuntoium health export-all --since 30d --out .\exports\health
```

### 4. 作为 MCP Server 接入 AI Agent

在 Claude Desktop / Cursor / Antigravity 等 MCP 客户端配置中加入：

```json
{
  "mcpServers": {
    "suuntoium": {
      "command": "python",
      "args": ["-m", "suuntoium", "mcp"],
      "env": {
        "PYTHONPATH": "D:/codes/suuntoium/src"
      }
    }
  }
}
```

> 若已执行 `pip install -e .`，也可直接将 `"command"` 设为 `"suuntoium"`、`"args"` 设为 `["mcp"]`（无需配置 `PYTHONPATH`）。

### 5. 国际区账号支持

通过 `--region global` 即可切换到国际区：

```powershell
python -m suuntoium --region global login --email you@example.com
```

---

## 免责声明

`suuntoium` 为个人开源的非官方数据互操作工具，与 Suunto / Amer Sports / Sports Tracker 无任何隶属或官方合作关系。请仅用于导出和分析**本人账号**的运动与健康数据，请勿用于商业用途或高频批量抓取。
