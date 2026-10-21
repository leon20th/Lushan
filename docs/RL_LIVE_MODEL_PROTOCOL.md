# 实盘 RL 模型接入协议（Live RL Model Protocol）

> 目的：定义外接实盘（RL / PPO）模型必须遵循的**调用参数**与**返回值**契约，
> 使第三方 RL 模型可以像现有 PPO 后端一样插入实盘 tab，无需改动 UI 与 DataLoader。
>
> 参考实现（本协议即由它们归纳而来）：
> - `PPOFramework/kline_model/kline_ppo_model/predict_ppo.py` → `LoaderPPO`（当前唯一线，g6）：
>   rollout 完全复用 trainer `_eval_days` 决策内核，数据/state 全经 `build_train_and_val_dataloaders` 统一出口
>   （原 `predict_ppo_loader.py` 已于 2026-09-13 删除）
> - （旧 v1/v2 `PredictPPO` 已下架；ndays / `NDaysPPO` 随 ndays 实验 2026-09-13 归档至
>   `deprecated/ndays_experiment_20260913/`，注册表不再上架）
>
> 调用链：`pipelines/predict.run_live_prediction` → `MachineAssistant.predict_batch` →
> `PredictPPOGeneral`（按 `backend` 分发）→ 具体后端 `.predict()`。

---

## 0. 一句话协议

一个实盘 RL 模型 = 一个实现了 **`predict(batch, deterministic, initial_states, step_fraction_denominator) -> dict`**
的对象，接收 DataLoader 批次、逐决策日 rollout 账户状态，返回**每日操作记录 + 终态 + 汇总**三类列表（均按 batch 维度对齐）。
账户 / 净值 / 仓位语义由模型内部维护，UI 只读取本协议约定的字段。

---

## 1. 注册与分发（模型如何被 UI 发现）

注册表：`PPOFramework/kline_model/predict_registry.py::PPO_MODEL_SPECS`（`model_key -> spec`）。

```python
PPO_MODEL_SPECS = {
    "<model_key>": {
        "label":   "<UI 显示名>",
        "backend": "loader",   # 决定 PredictPPOGeneral 走哪个适配器（ndays 后端已随实验归档）
        "model_dir": "<ckpt 所在目录>",
    },
}
```

- `model_key` 命名 = `<短名>:<ckpt>`（如 `g10v18b:best` / `g10v18b:ep5`；短名对齐 `predict_ppo.MODELS` 配置，ckpt ∈ best/latest/epN，省略默认 best）；`normalize_ppo_model_key` 会校验（注册表 + 模型目录内 ckpt 文件存在），非法直接报错。默认模型 = **g10v18b:best**（单股票策略：state 无 cross-attn ⇒ 行级独立，实盘/回合只加载请求的股票；横截面模型仍加载全市场）。
- `backend`：新增第三方模型时，在 `PredictPPOGeneral.__init__` 里加一个分支，
  `import` 并实例化后端对象即可；`model_dir` / 其它构造参数由后端自行约定。
- 后端实例**必须**暴露 §3 的 `predict` 方法；其余属性可选。

UI 侧相关入口（无需为第三方模型改动）：
- `available_machine_model_keys()` → 枚举可选 `model_key`。
- `MachineAssistant.get_predictor(model_key, device)` → 懒加载 + 按 `(model_key, device)` 缓存 predictor。

---

## 2. 构造契约（后端 `__init__`）

由 `PredictPPOGeneral` 调用，最小签名：

```python
class SomeRLBackend:
    def __init__(self, model_dir: str, device: str | torch.device | None = None): ...
```

约定：
- 允许后端**额外**接受可选参数（如 `policy_ckpt_path`、`state_model_ckpt_path`），但 `model_dir` + `device` 是通用透传项。
- 构造应**惰性**加载重依赖（torch、ckpt）：`PredictPPOGeneral` 本身在 UI 启动时会被廉价 import，
  真正的模型权重加载发生在 predictor 实例化时。
- 建议暴露 `base_dim` / `state_dim`（模型输入 state 维度）供调试，但 UI 不强依赖。

---

## 3. 调用契约（`predict` 入参）—— 核心

```python
def predict(
    self,
    batch: Dict[str, Any],
    deterministic: bool = True,
    initial_states: Optional[Sequence[Optional[Dict[str, Any]]]] = None,
    step_fraction_denominator: Optional[float] = None,
) -> Dict[str, Any]: ...
```

| 参数 | 类型 | 语义 | 后端是否必须支持 |
|---|---|---|---|
| `batch` | dict | DataLoader 批次，键见 §3.1 | ✅ 必须 |
| `deterministic` | bool | `True`=贪心 argmax 动作；`False`=按分布采样 | ✅ 必须 |
| `initial_states` | `list[dict \| None]`，长度 = B | 每只股票的**续跑账户状态**（增量更新的入口），`None`/缺键 = 空仓起步 | ✅ 必须 |
| `step_fraction_denominator` | float \| None | `step_frac`（进度特征）归一化分母；`None` 时后端自定默认（现约定 `max(1, W-1)`） | ⬜ 可选（无进度特征可忽略） |

### 3.1 `batch` 必备键（DataLoader 提供，模型只读）

来源：`build_predict_next_trade_date_dataloader(config=KlineDataConfig(seq_len=...), last_date=..., batch_size=..., ...)`。
所有张量在调用前已由 `MachineAssistant.predict_batch` 转到目标 device。

| 键 | shape | dtype | 含义 |
|---|---|---|---|
| `code` | `(B,)` | str / list[str] | 股票代码（**输出对齐用**，务必原样回填） |
| `input_date` | `(B, T)` | 数值（int/float） | 每列决策日 `YYYYMMDD`。⚠️ float32 无法精确表示 8 位日期，必须**先 `np.rint` 再转 int64**，否则静默错一日 |
| `input_ohlc_price` | `(B, T, 4)` | float | O/H/L/C；**close = `[..., 3]`**（成交价与终值都取它） |
| `input_volume` | `(B, T)` | float | 成交量；`>0` 视为可成交 |
| `is_uplimit` | `(B, T)` | float | 是否涨停（`>0.5`）→ 买不可 / 卖可 |
| `is_downlimit` | `(B, T)` | float | 是否跌停（`>0.5`）→ 卖不可 / 买可 |

- `T` = 序列总长；`SEQ_LEN = 60` 为**滑动窗口**（现约定，可被后端覆写）。
- **决策步数** `W = max(1, T - SEQ_LEN + 1)`：第 `w` 步对应列 `e = SEQ_LEN - 1 + w`，即从第 60 根 K 线起每天做一次动作。
- 后端可读 `batch` 里的**额外任意键**（如特征张量），但**不得要求**上表 6 个键之外的必备项。

### 3.2 `initial_states[i]` 键（账户续跑状态）

- 缺省 / `None` / 缺某键 → 空仓起步：`position=0, nav=1.0, peak_nav=1.0, entry_price=0, holding_age=0, step_index=0`。
- 数值防御：`nav` 非有限或 `<=0` → 回落 `1.0`；`position>0` 归一为持仓 1。

| 键 | 类型 | 含义 |
|---|---|---|
| `position` | int (0/1) | 当前是否持仓（满仓 0/1，无部分仓位） |
| `nav` | float | 当前净值（1.0 = 起点） |
| `peak_nav` | float | 历史峰值净值（回撤用） |
| `step_index` | int | 已推进的步数（跨 predict 续跑累计） |
| `entry_price` | float | 建仓价（可选，回撤/止损类特征用） |
| `holding_age` | int | 持仓天数（可选，最短持有期类约束用） |

> **兼容要求**：后端必须**忽略多余键**、并对**缺失的可选键取默认**——因为 `pipelines/predict`
> 会把 `final_states` 原样回存为下一次 `initial_states`，字段集合在演进（旧 v7 已下架、
> ndays 已归档，均忽略 `holding_age`；loader 线用到它）。新增账户字段只能"加"不能"改语义"。

---

## 4. 返回契约（`predict` 出参）

返回 dict。**UI 只消费三类"按 batch 对齐的列表"**：`operation_records`、`final_states`、`summary`。
其余键为调试/兼容字段，可选。

### 4.1 必备顶层键

| 键 | 结构 | 消费方 |
|---|---|---|
| `operation_records` | `list[B]` of `list[dict]`（每日一条，见 §4.2） | 明细图标记、`last_action`、history 重建 |
| `final_states` | `list[B]` of `dict`（终态，见 §4.3） | 表格列 + 回存为下次 `initial_states` |
| `summary` | `list[B]` of `dict`（区间汇总，见 §4.4） | 表格列（收益率、交易次数） |

顺序必须与 `batch["code"]` 逐元素对齐（`stock_records[code] = ...` 按下标取）。

### 4.2 `operation_records[i][k]`（单只股票、单个决策日的操作）

UI 直接读取的字段：

| 键 | 类型 | 含义 |
|---|---|---|
| `date` | int `YYYYMMDD` | 该决策日（用于回填 history 的 `date_int`） |
| `action` | str | `"buy"｜"sell"｜"hold"｜"observe"` 之一（动作名，见 §5） |
| `position_after` | int (0/1) | 该步执行后仓位 |
| `nav` | float | 该步后净值 |
| `step_return` | float | 该步收益（`last_step_return` 列取最后一步） |
| `action_probabilities` | `dict[str,float]` | 各动作概率（`last_action_probs` 列）；键为动作名，值求和≈1 |
| `nav_before` | float | 执行前净值（`_compute_last_trade_return` 用 buy 时的 nav_before 定位买入成本） |

推荐附带（调试，非必备）：`step`, `action_id`, `action_mask`, `position_before`,
`peak_nav_before`, `tradeable`, `is_uplimit`, `is_downlimit`。

### 4.3 `final_states[i]`（终态 → 回存为下次 `initial_states`）

必备：

| 键 | 类型 | 含义 |
|---|---|---|
| `position` | int (0/1) | 区间结束后仓位 |
| `nav` | float | 区间结束净值 |
| `peak_nav` | float | 区间峰值净值 |
| `step_index` | int | 累计推进步数（= 起步 `step_index` + `W`） |

可选但强烈建议（跨 predict 续跑一致性）：`entry_price`, `holding_age`, `last_close`。

> 这几个键**必须与 §3.2 的 `initial_states` 键集合相容**——`final_states` 会被 `pipelines/predict`
> 抽出成新的 `carry_state` 再喂回 `predict`，形成一个闭环。

### 4.4 `summary[i]`（区间汇总）

UI 直接读取：

| 键 | 类型 | 含义 |
|---|---|---|
| `terminal_return` | float | 区间总收益率（`nav_end - 1`）——排序主键 |
| `trade_count` | int | 本区间买入+卖出次数（表格累加） |

推荐附带：`terminal_nav`, `max_drawdown`, `buy_count`, `sell_count`, `hold_days`, `win`, `sample_idx`。

### 4.5 可选顶层调试键（现实现有，第三方可省略）

`mode`（成交口径，如 `"close"`）、`deterministic`、`batch_size`、`seq_len`、`steps`、
`best_actions`(Tensor `(B,W)`)、`best_action_names`、`action_probabilities`(Tensor/list)、
`terminal_nav`、`terminal_return`、`metrics`（`mean_terminal_return` / `win_rate` 等）。

---

## 5. 动作空间约定

```
ACTION_OBSERVE = 0   # 观望
ACTION_SELL    = 1   # 卖出
ACTION_BUY     = 2   # 买入
ACTION_HOLD    = 3   # 持股
ACTION_DIM     = 4
```

- `operation_records[*]["action"]` 与 `action_probabilities` 的键**必须**用上述小写英文名。
- `app/live/common.ACTION_DISPLAY` 按 `buy/sell/hold/observe` 渲染；引入第 5 种动作需同步改 UI。
- 仓位模型固定为 **0/1 满仓单标的**（无资金分配比例）。

---

## 6. 交易约束语义（后端应遵守，否则回测/实盘不一致）

`pipelines/predict` 依赖这些语义保证增量续跑正确，第三方模型至少需实现同等约束：
- **涨停**（`is_uplimit`）不可买入；**跌停**（`is_downlimit`）不可卖出。
- 不可成交日（`close<=0` 或 `volume<=0`）动作降级为不操作（净值不变）。
- `deterministic=True` 时对 `action_probabilities` 取 argmax（贪心）。
- 买入 = `position 0→1`，卖出 = `position 1→0`；`hold`/`observe` 不改仓位。
- 用 `build_action_mask` 类逻辑屏蔽不可行动作再归一化分布（现有实现）。

---

## 7. 第三方模型最小骨架

```python
class MyRLBackend:
    def __init__(self, model_dir: str, device=None):
        self.device = ...            # 惰性加载权重
        # 记录 SEQ_LEN（默认 60）等

    def predict(self, batch, deterministic=True, initial_states=None,
                step_fraction_denominator=None):
        codes = [str(c) for c in batch["code"]]
        B = len(codes)
        dates  = np.rint(np.asarray(batch["input_date"])).astype(np.int64)   # B,T
        close  = np.asarray(batch["input_ohlc_price"])[..., 3]               # B,T
        volume = np.asarray(batch["input_volume"])
        up     = np.asarray(batch["is_uplimit"])
        dn     = np.asarray(batch["is_downlimit"])
        T = close.shape[1]
        W = max(1, T - 60 + 1)

        # 从 initial_states 起账户：position/nav/peak_nav/entry/age/step_index
        # 逐 w 决策：读第 e=59+w 列 → 动作 → 按 §6 约束更新账户 → 记录 op
        ops_all, final_states, summary = [], [], []
        ...
        return {
            "operation_records": ops_all,     # list[B] of list[op dict]
            "final_states":      final_states,# list[B] of dict (兼容 initial_states)
            "summary":           summary,     # list[B] of dict
        }
```

注册：在 `PPO_MODEL_SPECS` 加 `"<短名>:<ckpt>": {"label":..., "backend":"mine", "model_dir":...}`，
并在 `PredictPPOGeneral.__init__` 增 `if spec.get("backend") == "mine": self._predictor = MyRLBackend(...)`。

---

## 8. 增量续跑不变量（务必保持）

`pipelines/predict.run_live_prediction` 的关键约定，接入新模型时**不要破坏**：
1. `seq_len = 60 + max(0, gap_days - 1)`，`gap_days` = `[start,end]` 交易日数 → 保证每区间恰好 `W = gap_days` 个决策步。
2. `carry_state` 取自 `start_date` **前一交易日**的历史终态（`_carry_from_history`），
   使 PPO 起步仓位与历史上下文一致。
3. `step_fraction_denominator = max(1, gap_days)`，让进度特征在区间内 0→1。
4. `final_states` → `carry_state` → 下次 `initial_states` 的**字段闭环**（§3.2 ⇄ §4.3）。

---

## 附：字段速查（UI 表格列 ← 返回字段）

| 表格列 | 来源 |
|---|---|
| 收益率 / `terminal_return` | `summary[i].terminal_return` |
| 净值 / `nav` | `final_states[i].nav` |
| 交易次数 / `trade_count` | `summary[i].trade_count`（累加历史） |
| 最新动作 / `last_action` | `operation_records[i][-1].action` |
| π买/卖/持/观 / `last_action_probs` | `operation_records[i][-1].action_probabilities` |
| 仓位 / `position` | `final_states[i].position` |
| history 明细 | 由 `operation_records[i]` 逐条展平重建 |
