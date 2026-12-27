# 佳明 Garmin MCP

## 能力边界

- `SKILL.md` 是训练判断说明，不会自动连接 Garmin。只有当前 AI 客户端实际加载了 Garmin MCP 工具，并成功读取所选账号，才算接通。
- 当前路径有两条，不要混用。读自己的活动、睡眠、心率：中国区用官方 Personal API，手机浏览器就能建 Key。写课表、改日历、下 FIT：仍用本机 `dsh-plugin-garmin-connect` MCP，Personal API 做不到这些写操作。
- 本参考涉及的 `dsh-plugin-garmin-connect` 是社区维护软件包，不是 Garmin 官方软件。Garmin Connect App/网页能显示数据，不代表 AI 客户端已经读到。

## 接入前：先确认账号与授权

1. 先问用户要使用哪个 AI 客户端、Garmin 地区（`cn` 或 `global`）和哪个本人账号。**不得从另一个客户端的配置文件、旧对话或会话缓存推断目标邮箱/账号。**本地配置只能提示“可能已有连接”，不能代替本人确认。
2. 对本包做有限的来源检查：核对当前 npm 版本和 `dist.integrity`，下载 tarball 时用 `--ignore-scripts`，查看 `package.json` 生命周期脚本、来源仓库、依赖及认证/网络代码。此流程是风险筛查，不是完整安全审计；`npm audit` 或 maintainer 邮箱域名都不能单独证明代码可信。
3. 在实际操作前，分别取得用户对以下动作的明确同意：下载/运行第三方包、修改目标客户端配置、打开 Garmin 登录授权并在本机写入会话文件。不要把“读取训练数据”的授权扩大解释为这些安装或配置授权。
4. 不在对话、Skill、截图、日志或公共仓库中索取/保存 Garmin 密码、验证码、完整会话令牌或真实训练档案。账号所有者只在受支持的 Garmin 登录表单中自行输入凭据。

示例的只读包元数据检查：

```bash
npm view dsh-plugin-garmin-connect version dist.integrity --json
```

只有用户同意下载后，才获取不执行安装脚本的 tarball 检查：

```bash
npm pack dsh-plugin-garmin-connect --ignore-scripts
```

不做全局安装来绕过客户端隔离。按目标客户端支持的方式配置 MCP；下面的 JSON **仅示意 Cursor 配置结构**，不能原样复制到 WorkBuddy、Codex 或其他客户端。

## Cursor 本机配置示意

包名 `dsh-plugin-garmin-connect`，入口命令以当前已审查的软件包为准。所有路径换成这台授权电脑上的真实绝对路径；账号别名和会话文件按客户端隔离：

```json
"garmin-connect": {
  "command": "/absolute/path/to/node",
  "args": ["/absolute/path/to/dsh-plugin-garmin-connect/lib/mcp.js"],
  "env": {
    "GARMIN_USERNAME": "<USER_CONFIRMED_GARMIN_EMAIL>",
    "GARMIN_REGION": "cn",
    "GARMIN_ACCOUNT": "local-cn",
    "GARMIN_SESSION_TOKEN_FILE": "/absolute/private/path/local-cn.session.json",
    "GARMIN_FIT_DOWNLOAD_DIR": "/absolute/path/to/garmin-fit-parent"
  }
}
```

不要复制其它客户端的账号、会话文件或配置项。会话目录应仅当前用户可读写；不要把配置中的邮箱展示到报告里，除非核对账号确实需要。`GARMIN_FIT_DOWNLOAD_DIR` 仅在用户要下载 FIT 时需要。

## 本机授权与失败处理

- 认证必须由账号所有者在 MCP 所在的可信本机完成。使用该客户端/软件包当前文档规定的本机终端流程；登录页若在本机回环地址，用本机 **Google Chrome** 打开，禁止 Cursor 内置窗口 / Simple Browser / 浏览器 MCP。凭据只输入受支持的 Garmin 表单，不在 AI 沙箱或对话中输入。
- 登录前再次核对用户确认的账号和地区。成功后先调用 `get_garmin_profile`，与用户选定账号核对；不一致就停止，不能继续读取活动或睡眠。
- 本地回环授权地址、带 `state` 的链接和一次性 callback 都视为短时凭据：只在预期授权流程中使用一次；禁止用 `curl`/`wget`/健康检查访问、复制到手机、转发、记录日志或重复打开。若已被探测、打开或结果不明，废弃该流程；不要重用旧链接。
- 若助手控制的浏览器/进程第一次就出现超时、回调不可达、进程被宿主回收或 Node 环境注入错误，停止自动重试，说明具体卡点，并把当前客户端认可的终端命令交回用户在 MCP 所在电脑运行。不要改用 Playwright、进程钩子、跨设备浏览器或隧道“试试看”；不要全局清除 `NODE_OPTIONS`。若供应商文档要求进程级处理，也只在用户知情并同意后按该客户端文档操作。
- 用户自行完成终端授权后，重新加载 MCP 并开新会话，再验收工具。若认证过程要重新生成授权链接，必须从新的授权会话开始。

## 工具验收与空数据分流

按顺序核验，不以界面上单独的“Connected”标记判成功：

1. 当前会话能列出真实 Garmin 工具及其 schema；缺工具意味着目标客户端尚未加载 MCP，不是 Garmin 账号没有活动。
2. `get_garmin_profile` 能返回资料且匹配用户事先选定的账号/地区。若不匹配，停止并让用户确认目标账号，不读取个人数据。
3. 先用明确的短日期范围读取近期活动与最近完整睡眠，记录账号地区、时区、查询起止日、返回条数、最后活动日及缺失字段。
4. 分清工具未加载、认证错误、请求错误、成功查询但窗口内无记录。空结果只说明“本次账号/日期窗口没有返回记录”，不等于用户没训练、零跑量或恢复差。
5. 空结果时先核对账号、地区、日期格式/时区及 Garmin Connect 最近同步状态；再按当前工具 schema 检查日期范围和分页。工具若有限制就分段、逐页拉取并核对总条数；不要把单页上限当成全部历史。若仍无法确认，明说数据缺口，改用用户提供的最近训练、睡眠、恢复三行摘要；不要靠盲目扩大查询或猜工具名重试。

做历史训练诊断时，报告按四层分开：数据来源与覆盖范围；实际记录和缺失；厂商估算值；教练推断与训练建议。若记录覆盖不完整，不得从空档直接判定断训。常规排课只取最近必要记录；拉长时间范围、批量分页或下载 FIT 要与用户请求相符。

## 排课前读什么

已接通并验收后，在排课前拉取最近活动 + 睡眠（有则加 HRV/准备度）。睡眠、恢复和近期训练反馈相互核对；主观不适优先于厂商评分。数据读不到就标注未读取，回到手动三行，不得伪造。

| 用途 | 工具 |
|---|---|
| 核对账号 | `get_garmin_profile` |
| 最近训练 | `get_garmin_activities`（默认 `detail=full`；用户要短摘要用 `compact`。`full` 可能含路线，不复述精确坐标） |
| 睡眠 | `get_garmin_sleep` |
| 步数 / 心率 / 体重 | `get_garmin_steps` / `get_garmin_heart_rate` / `get_garmin_weight` |
| 课表库模板 | `get_garmin_workouts`（不是已完成训练） |
| 日历排期 | `get_garmin_scheduled_workouts`（最多31天，含首尾） |
| HRV / 压力 / Body Battery / 准备度 / 负荷 / VO2 / 预测 | 见 [Garmin 恢复指标](garmin-recovery.md) |

相对日期换成 `YYYY-MM-DD`。睡眠按 Garmin 工具说明使用醒来日。活动与恢复工具按各自 schema 分批查询，不一次拉全库。

## 写回（必须用户确认）

只给建议 ≠ 写入。创建、删除模板、取消排期、下载 FIT 都要先预览再确认。`confirmationId` 一次性、约10分钟；失败不自动重放。

1. 创建：`create_garmin_workout` 先 `confirmed` 省略或 false → 展示名称和步骤 → 用户确认后同一内容 + `confirmed: true` + `confirmationId`。只进训练库，不自动排到某天、不自动推表。
2. 删模板：`get_garmin_workouts` 拿 `workoutId` → `delete_garmin_workout`。不是删已完成活动。
3. 取消某天排期：`get_garmin_scheduled_workouts` 拿 `scheduleId` → `unschedule_garmin_workout`（保留模板）。不要用模板 ID 代替排期 ID。
4. 下载 FIT：用户明确要某次活动；先核 `activityId`；需已设 `GARMIN_FIT_DOWNLOAD_DIR`；不覆盖已有文件。不要把 FIT 二进制塞进对话。

课表怎么练仍由本 Skill 排。不要用跑步壳冒充力量。

## 手机建 Key（中国区官方 Personal API）

电脑打开密钥页若出现 429，改用手机浏览器、手机网络。登录后落到「个人 API 令牌」设置页。国际区账号不要用中国区 Key，反过来也不行。

手机打开（未登录会先到佳明登录，登录后进入密钥页）：

```text
https://sso.garmin.cn/portal/sso/zh-CN/sign-in?clientId=GarminConnect&service=https://connect.garmin.cn/app/settings/personalApiToken
```

已经登录时直接开：

```text
https://connect.garmin.cn/app/settings/personalApiToken
```

用户自己点创建。有效期四档里选 **1 年**，这是佳明给个人 Key 的最长一档。这一年不用再打开登录页。完整 Key 只显示一次。助手不代填密码、不代点创建、不把 Key 写进对话、截图、Skill 或 GitHub。

长期登录态就是本机这一行 Key，Windows 路径：

```text
%USERPROFILE%\.config\garmin\connect-personal-api-key
```

文件里只有 Key 一行。也可用环境变量 `GARMIN_PERSONAL_API_KEY`，二者都有时以环境变量为准。Key 还在，就视为已登录。

排课前若这把一年 Key 已在，直接跑脚本读最近活动、睡眠和心率区间。脚本只打印条数和是否成功，不打印 Key 或令牌：

```text
python skills/human-upgrade-plan/scripts/garmin_personal_read.py
```

佳明每次发出的 access token 最长 24 小时，且没有 refresh token。脚本把令牌缓存在同一目录的 `connect-personal-api-bearer-token.json`。剩余不足 1 小时，或读数返回 401，就用这一年的 Key 再换一次，用户不用重新登录。换令牌的地址固定为中国区：

```text
POST https://personal.connectapi.garmin.cn/personalapitoken-service/personal-api/personal-api-key/token
Authorization: ApiKey <本机 Key>
```

读数用 `Authorization: Bearer <token>`，主机仍是 `personal.connectapi.garmin.cn`。Key 到期、被删，或换令牌不再返回 200，才需要重新进设置页建一把新的一年 Key。脚本当前读取（路径与 Garmin 官方 Python 客户端一致）：

- 最近活动：`/activitylist-service/activities/search/activities`
- 近 7 天睡眠摘要：`/sleep-service/sleep/dailySleepSummariesByDate`
- 心率区间：`/biometric-service/heartRateZones/v2`

区间接口返回了数字，才把 bpm 写进私人档案。没返回、404 或空，仍走口述 / 截图 / 体感三选一，不编区间。某一条返回 404 或空列表，就停在这一条，改口说这次没读到，不要改路径重试，也不要当成用户没训练。佳明给出的 VO2max、准备度、预测成绩仍是厂商估算，不写成实测。

不用了：在同一设置页删除 Key，并删掉本机那一行文件。

