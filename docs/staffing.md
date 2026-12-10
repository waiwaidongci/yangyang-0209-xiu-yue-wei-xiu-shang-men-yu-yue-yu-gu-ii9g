# 短信预约封样 · 上门班备工对账

维修站把短信渠道的预约归因样本封样后，给同区的上门班次确定备工户数。
观察期为一分钟（`window=60`），封样时钟取请求里的 `at`（题面场景为短信发出后
120 秒，即两分钟封样）。

## 业务规则

1. 一班 32 户同时收到短信，全部在 60 秒观察期内点开并预订一次洗衣机维修。
2. 归因样本按事件时间落窗：退约发生在第 59 秒（`offset<=60`）时，窗口内样本
   计 16 单；退约在第 61 秒时，原始窗口样本仍计 32 单——这是窗口边界造成的
   漂移，不是真实备工口径。
3. 封样时拿样本逐单与两类凭据对账：**退约回执**（`has_receipt`/回执列表）和
   **班表销位**（`schedule_cleared`/销约列表）。两者齐备才是确认退约，无论退约
   落在第 59 秒还是第 61 秒，该班都按剩余 16 户备工。
4. 若 16 张退约回执中有一张在班表上仍占着位，封样必须认出这张**分歧预约单**
   （`divergent_order`），并按分歧策略定下户数：
   - `policy="schedule_first"`（默认）：以班表现位为准，多留一份工，按 **17 户**
     备工，师傅照班表上门；决策记为 `divergent_keep`。
   - `policy="receipt_first"`：以退约回执为准，腾出这份工，按 **16 户**备工，
     决策记为 `divergent_release`。
5. 分歧班在封样后才收到班表晚到的销约记录时，下一次封样（新请求、新样本号）
   该班按 16 户备工；原封样样本不可变，用原请求重试不新增样本，凭样本号仍可
   查到当时的分歧单号和定下的户数（默认 17）。

## 命令

| 命令 | 角色 | 说明 |
| --- | --- | --- |
| `seal-staffing`（别名 `freeze-staffing`、`staffing-seal`、`seal-shift-staffing`、`reconcile-staffing` 等） | operator/admin | 受理一个区的整批封样，逐班对账并落库 |
| `staffing-cut`（别名 `staffing-sample`、`seal-staffing-result`、`staffing-result`） | 全部角色 | 按 `sample`（样本号）回查不可变封样结果；`{"sample":N,"detailed":true}` 附逐单明细 |
| `record-cancellation-receipt` | operator/admin | 登记一张退约回执（也可由封样请求内联给出） |
| `record-schedule-void`（别名 `record-shift-void`、`mark-schedule-cleared`） | operator/admin | 登记班表晚到的销约记录 |
| `record-staffing-order` | operator/admin | 登记预约单事实（回执/销位可后续追加） |
| `staffing-orders` | 全部角色 | 查询登记表中的预约单 |

封样请求的规范形态（字段名同时接受 `district/region`、`shifts/batches/items`、
`order/order_ref/booking_ref`、`cancel_offset/cancelled_at`、
`receipts`、`schedule_cleared/cleared/voided` 等别名）：

```json
{
  "district": "east",
  "at": 1800000120,
  "window": 60,
  "policy": "schedule_first",
  "batch": "DISTRICT-EAST-1",
  "shifts": [
    {
      "shift": "E01",
      "sent_at": 1800000000,
      "window": 60,
      "orders": [
        {"order": "E01-O001", "booked_at": 1800000031},
        {"order": "E01-O017", "cancel_offset": 61, "has_receipt": true,
         "receipt_ref": "RC-E01-O017", "schedule_cleared": true}
      ]
    }
  ]
}
```

返回中每班给出 `cohort`、`raw_count`（窗口原始样本数，59 秒为 16、61 秒为 32）、
`staffing`（定下的备工户数）、`decision`、`divergent_order` 与 `divergent_orders`；
顶层 `sample` 即样本号，`staffing`/`counts` 是各班备工户数数组。

## 幂等与内存

- 封样按请求体的规范 JSON 摘要去重：同一原请求重试返回同一 `sample`、同一决策，
  不新增 `staffing_seals`/明细行（响应带 `"replayed": true`）。
- 对账引擎是单遍有界归约：每班只保留标量计数与必须输出的分歧单，逐单分类在持久化
  时走第二遍流式写入；八班 × 32 户（256 单）的封样额外内存在 96 KiB 预算内
  （纯归约峰值约 10 KiB，整命令经 SQLite/传输约 80 KiB 量级，见
  `tests/test_staffing.py` 的内存断言）。

## 存储

迁移 `domain/migrations/050_staffing.sql` 新增 `staffing_seals`（样本与请求摘要唯一）、
`staffing_shift_results`（每班决策）、`staffing_order_findings`（逐单对账状态）和
`staffing_orders`（回执/班表销位登记）。原样本只追加、不修改；晚到销约通过新封样
体现。
