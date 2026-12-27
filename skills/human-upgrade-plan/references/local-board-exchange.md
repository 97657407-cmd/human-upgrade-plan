# 本地训练看板与 Skill 双向文件交换（v1）

适用于可运行 Python 3.10+ 的本机。完整看板与启动说明：[本地看板](../tools/endurance-board/README.md)。不需要模型 API 或手表授权；手机宽度适配并不代表可从另一部手机访问本机。

## 排课给看板

- 先按 Skill 原有建档、设备/反馈读取、训练决策和安全流程确认本次需求，使用用户的实际日期与时区。用户未确认训练负荷时先确认；不根据示例推断能力，不知道重量/次数则填 null 或待确认，不编造实际数据。
- 用户明确要文件时，在用户授权的私人位置生成 UTF-8 JSON，顶层仅 `schema_version: 1`、`kind: "endurance-board-plan"`、`mode: "personal"`（演示用 demo）、`timezone`（如 Asia/Shanghai）、`plans`。不要把档案、姓名、设备凭据或活动实际反馈塞进计划。
- 每堂课以匿名稳定 id 识别。同日可多课，每课不同 id。新课 revision=1；已有课仅从用户提供的可信当前 ID/版本继续 +1，说明 change_reason。没有实际版本就请求用户核对，不猜测。不得用计划文件改过去或已有反馈的计划。
- 课字段：id、revision、date（YYYY-MM-DD）、time（HH:MM 或 null）、type（strength/run/cross/rest）、title、purpose、minutes、change_reason、blocks。非休息课必须有 main 分段；每段 part（warmup/main/cooldown）、minutes、notes、exercises。所有分段时长总和不超过课时。休息课 minutes=0、time=null、blocks=[]。
- 力量动作只在 main 内；name、sets、reps、kg、load_mode（per_side/total）、rir、rest_sec、notes；可选数值未知填 null。跑步分段配速/体感、热身与放松要求写入 notes。按原 Skill 的训练方案解释与证据规则在对话里答复，不在 JSON 添加任意字段。
- 单文件 1–200 课。看板不能自动写计划：数据管理 → 导入训练计划 JSON → 展开前后对比 → 本人确认。冲突、过期或记录改变时重做预览，不绕过界面。参考 [虚构计划](../tools/endurance-board/samples/plan-demo-v1.json)。

## 反馈给 Skill

1. 训练后在看板录入实际完成、时长、RPE、热身及选填动作/备注。查看周复盘，选择该周任意日期导出周摘要。
2. 用户主动提供 `kind: "endurance-board-week-summary"`、schema_version=1 的 JSON。读取 mode、timezone、start/end/as_of、fields、totals、data_quality，再按所选字段读取 sessions、activities、checkins、sources。核对重复与缺失；计划和实际不可混用，未反馈不算完成；未记录量不要填成零。
3. completion_pct 为整周已完成非休息计划 / 全部非休息计划；due_completed / due_total 是截止 as_of 的另一口径；partial、cancelled、unconfirmed 单独报告；actual_minutes 只包含完成/部分完成的训练（含加练），无实际记录时 null。
4. 默认 training 包含计划标识、日期、状态、实际时长/距离、RPE、热身反馈。strength、checkins、notes、sources 由用户主动选择才出现。sources 是导出时的来源状态，不是该周的设备逐点数据。资料缺失时说明局限，必要时再询问本人。不将缺少自评解释成健康、恢复良好。
5. 周摘要用于下一周的证据和调整建议，不是全量恢复备份。只在授权的私人目录处理；不给公开仓库上传个人课表、周摘要、SQLite、快照或凭据。不自动调用或上传至第三方。参考 [虚构周摘要](../tools/endurance-board/samples/week-summary-demo-v1.json)。

本阶段没有设备自动接入、AI 自动排课和写表、跨设备同步、医学诊断或恢复分数。设备读取仍遵循原 Skill 的可选设备授权流程。
