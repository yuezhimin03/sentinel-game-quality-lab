# Sentinel Game Quality Lab

面向多人游戏协议的**确定性模型化测试实验室**。项目把游戏大厅、商店、战斗状态机与
UDP 风格的不可靠传输组合起来，在丢包、重复、乱序和抖动下逐事件比对参考模型与独立
候选端实现；发现回归后自动生成可审计 JSON 回放，并用 delta debugging 缩减到最小
反例。

## 为什么它不只是随机测试

- **双实现差分**：reference model 与 candidate endpoint 不继承、不委托状态转移，
  仅共享不可变协议值类型与缓冲上限，避免把实现自比较误当成验证。
- **语义状态机**：覆盖玩家加入/准备、房主鉴权、购买、开局、攻击、回血、结算，
  同时维护 per-player sequence、有界乱序缓冲与 exactly-once 语义。
- **故障注入可复现**：所有调度由显式 seed 决定，支持丢包率、重复率和最大延迟；
  同一个 seed 在本地与 CI 会产生相同到达序列。
- **逐步判定**：每次 delivery 后检查安全性质，并与 reference model 的规范化快照
  差分，定位第一处偏离而非最终症状。
- **自动缩减与回放**：ddmin 删除无关 delivery，输出自包含 `sentinel.replay/v1`
  artifact；回放会复核 reason / expected / actual，拒绝与执行不一致的陈旧或篡改快照。
- **mutation proof**：内置 duplicate-apply、gap-apply、missing-auth 三类真实协议
  回归测试缝，用来证明测试体系确实能捕获缺陷。

纯 Python 标准库实现，运行时零第三方依赖；需要 Python 3.11+。

## 30 秒上手

```bash
# 正确实现：批量状态机 + 网络故障验证
python -m sentinel_lab verify --cases 300 --steps 60 --seed 20260729

# 搜索“重复包二次扣费/加道具”回归，缩减并落盘
python -m sentinel_lab hunt --mutant duplicate-apply \
  --cases 100 --steps 60 --duplicate 0.35 \
  --output build/duplicate-charge.replay.json

# 在任何机器上确定性复现最小反例
python -m sentinel_lab replay build/duplicate-charge.replay.json

# 吞吐基准
python -m sentinel_lab benchmark --cases 1000 --steps 80
```

Windows PowerShell 可将反斜杠续行改为一行。也可安装 CLI：

```bash
python -m pip install -e .
sentinel-lab verify
```

## 验证

```bash
python -m unittest discover -s tests -v
```

测试包含 seed matrix、有界乱序缓冲、畸形参数、exactly-once、副本/丢包边界、鉴权、
突变检出、ddmin 一最小性及 artifact 完整性。基准结果会因机器变化；仓库内只记录
实际执行过的命令与结果，不宣称生产容量。

### 已复现实测（2026-07-30）

环境：Python 3.12.3，Intel Core i7-4600U。

| 验证项 | 实际结果 |
|---|---:|
| `unittest` | 19/19 passed，0.272 s |
| `verify --cases 300 --steps 60` | 21,124 deliveries，0 divergence，1.798 s |
| duplicate-apply hunt | 第 1 个 case 检出 |
| ddmin | 77 → 4 deliveries，缩减 94.81%，回放成功 |
| `benchmark --cases 1000 --steps 80` | 88,483 deliveries / 4.609 s |
| 探索吞吐 | 216.97 cases/s，19,198.31 deliveries/s |

上述吞吐用于本项目相对回归基线，不等同于线上服务器 QPS。最小回放保留了
`join → ready → buy → duplicate buy`，可直接观察金币从规范值 60 错扣为 20。
同一轮验证还分别捕获了 gap-apply（第 1 个 case）与 missing-auth（第 4 个 case）
突变，并缩减为 1 条和 6 条 delivery 的稳定反例。

## 目录

```text
sentinel_lab/
  model.py       参考协议、游戏状态机与 mutation seams
  candidate.py   与 oracle 分离的候选端状态转移实现
  network.py     确定性丢包/重复/抖动/乱序注入
  runner.py      trace 生成、差分执行、hunt、artifact 与 benchmark
  shrink.py      通用 ddmin 最小化器
  cli.py         verify / hunt / replay / benchmark
tests/           标准库 unittest 测试矩阵
docs/            架构与扩展说明
examples/        可复现故障配置示例
```

## 工程取舍

本项目没有把“随机”当作不可控因素：随机只用于生成覆盖面，失败交付物存储具体
delivery。模型与候选端既不共享可变状态，也不共享状态转移实现。当前为进程内 adapter，
若接真实服务器，只需将 candidate 的 `receive/observable` 边界替换为 RPC，故障调度、
判定、缩减和 artifact 格式均无需改变。

## 信任边界

- `actor` 被视为上游已认证的会话身份；接真实网络时仍需在 adapter 层做鉴权与限流。
- 单 actor 的乱序缓冲上限为 1,024 包；生产接入还应配置会话总量、超时与重传策略。
- 回放校验保证 artifact 内部自洽，不等同于数字签名；跨信任域流转时应由 CI 保存
  artifact 哈希或签名。

## License

MIT
