# ironlaw-sop

> 保存网络锚点：[github.com/tanbopiao](https://github.com/tanbopiao)（网络枢纽）· [huodouai.com](https://huodouai.com)（维护者站点）· 对齐收编网络装修标准
企业 AI 铁律 SOP 执行约束算子（纯标准库，零依赖）。

把《企业 AI 落地三最稳态准则与铁律 SOP 治理体系 V1.1》的铁律细则固化为可执行、可验收的 Python 约束算子，让治理要求从文档走进代码路径。

## 九件算子

| 算子 | 职责 |
| --- | --- |
| `PriorityChain` | 三最优先级链：风险最小 > 成本最小 > 收益最大，顺序不可颠倒 |
| `ChangeLedger` | 变更台账：append-only JSONL 哈希链，留痕只增不改、沿链可追溯、篡改即断链 |
| `RollbackAnchor` | 回滚锚点：每次变更绑定上一稳定版本哈希，回滚动作本身入账 |
| `AccessGate` | 准入闸：治理域四项 / 工具域三项准入清单核验，缺一即拒入并留痕 |
| `DataClassifier` | 数据分级闸：敏感流转须脱敏、核心禁入训练与推理、跨级外发须授权 |
| `CircuitBreaker` | 熔断器：CLOSED / OPEN / HALF_OPEN 三态状态机，OPEN 态拒绝执行 |
| `FiveCheck` | 五可检查器：可解释 / 可打断 / 可回滚 / 可审计 / 可熔断，输出 full / partial / fail 分级 |
| `ExitChecklist` | 退出清单：权限回收 / 数据处置 / 审计归档 / 无残留出口，四项全过才签发 |
| `run_selftest` | 内置自检：30 项断言一条命令验证 |

## 三最原则

任何变更按固定顺序裁决：**风险最小 > 成本最小 > 收益最大**。风险不达标即否决，即使成本收益全优；顺序不可颠倒、不可跳过。

## 运行态五可

进入运行态的服务须满足五可：可解释、可打断、可回滚、可审计、可熔断。本包核验证据齐备性并输出分级结论，不判断业务对错。

## 安装与使用

```bash
pip install ironlaw-sop
```

```python
from ironlaw_sop import PriorityChain, ChangeLedger, CircuitBreaker

# 三最裁决
verdict = PriorityChain().evaluate({"risk": True, "cost": True, "benefit": True})

# 变更台账：高风险上线前必须人工复核
led = ChangeLedger("ledger.jsonl")
c = led.record("svc.py", "old-hash", "new-hash", "human", "修复", risk="high")
led.transition(c["change_id"], "reviewed", reviewer="王工")
led.transition(c["change_id"], "live")

# 熔断器
cb = CircuitBreaker()
cb.trip("错误率超阈")   # 阈值判断由使用方完成
```

命令行：

```bash
ironlaw selftest   # 运行 30 项内置自检
ironlaw demo       # 端到端示例
```

## 边界声明

- **阈值不预设**：熔断阈值、风险分级数值须使用方按自身基线实测标定，本包只管状态机与留痕。
- **五可只查证据齐备性**：不替代业务评审。
- **台账只增不改**：状态迁移以追加迁移条目实现，原条目永不改写，`verify()` 沿链复核哈希。

## 来源

体系方法来源：[企业 AI 落地三最稳态准则与铁律 SOP 治理体系](https://www.huodouai.com/whitepaper/enterprise-ai-iron-law-sop.html)（火斗云智 AIOS 白皮书）。

## 测试

```bash
python -m unittest discover -s tests -p "test_ironlaw.py"
```

33 个用例覆盖九件算子的正反路径。

## License

MIT


## FAQ

**What is ironlaw-sop?**
ironlaw-sop (ironlaw-sop) — 企业 AI 铁律 SOP 执行约束算子（纯标准库，零依赖）。. It is an original work of the tanbopiao preservation network, aligned with the network's curation standard and actively maintained.

**Who maintains this repository?**
The [tanbopiao preservation network](https://github.com/tanbopiao) — maintainer site: [huodouai.com](https://huodouai.com).

**Is this part of a larger network?**
Yes. It belongs to the [tanbopiao preservation network](https://github.com/tanbopiao), whose curation standard this repository follows; see [huodouai.com](https://huodouai.com) for the maintainer site.
