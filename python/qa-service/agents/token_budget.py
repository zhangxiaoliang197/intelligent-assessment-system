# agents/token_budget.py
# ============================================================================
# 定位：LLM token 预算估算与上下文窗口管理模块。
# 作用：
#   1. 无 tiktoken 依赖的字符启发式 token 估算（内网部署可用）
#   2. 从 admin-service LLM 配置 + model 名兜底获取 context_window 上限
#   3. 每次 LLM 调用后用真实 usage 校准估算系数（Phase 2）
#   4. 预算分配：system / query / response_reserve / memory 各档占比
#
# 设计原则：
#   - 估算与运行时分离：启动时估算 ±20% 误差可接受，运行时校准后 ±5%
#   - 所有估算结果 +10% 安全垫，避免卡红线
#   - 失败降级：admin-service 不可用时退化为 model 名猜测 → 8192 兜底
# ============================================================================

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 1. TokenUsage —— 统一结构，所有 LLM 调用点都返回这个
# ---------------------------------------------------------------------------

@dataclass
class TokenUsage:
    """OpenAI 风格响应里的 usage 结构。"""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def __bool__(self) -> bool:
        return self.total_tokens > 0

    @classmethod
    def from_openai_response(cls, data: dict) -> "TokenUsage":
        """从 OpenAI / DeepSeek / vLLM 兼容响应体里抽取 usage。"""
        u = (data or {}).get("usage") or {}
        return cls(
            prompt_tokens=int(u.get("prompt_tokens", 0) or 0),
            completion_tokens=int(u.get("completion_tokens", 0) or 0),
            total_tokens=int(u.get("total_tokens", 0) or 0),
        )

    @classmethod
    def empty(cls) -> "TokenUsage":
        return cls()


# ---------------------------------------------------------------------------
# 2. estimate_tokens —— 无 tiktoken 的字符启发式估算
# ---------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """估算一段文本的 token 数。

    估算规则：
      - 中文字符（CJK 统一表意字符 + 扩展 A/B）：1 字 ≈ 1.5 token（保守值）
      - 其余字符（英文、数字、标点、空白）：4 字 ≈ 1 token
      - JSON / 代码中的缩进、换行不计特殊开销
      - 最终 +10% 安全垫 +10 个 token 基础开销

    误差：首次估算 ±20% 可接受，运行时用校准系数修正。
    """
    if not text:
        return 0

    chinese_count = 0
    other_count = 0
    for c in text:
        cp = ord(c)
        if (0x4E00 <= cp <= 0x9FFF          # CJK 统一表意
                or 0x3400 <= cp <= 0x4DBF   # CJK 扩展 A
                or 0x20000 <= cp <= 0x2A6DF  # CJK 扩展 B
                or 0x2A700 <= cp <= 0x2B73F  # CJK 扩展 C
                or 0x2B740 <= cp <= 0x2B81F  # CJK 扩展 D
                or 0x2B820 <= cp <= 0x2CEAF  # CJK 扩展 E
                or 0xF900 <= cp <= 0xFAFF):  # CJK 兼容
            chinese_count += 1
        else:
            other_count += 1

    raw = int(chinese_count * 1.5 + other_count / 4)
    # +10% 安全垫 + 10 token 基础开销（role 标记、消息分隔等）
    padded = int(raw * 1.10) + 10
    return padded


def estimate_messages_tokens(messages: list[dict]) -> int:
    """估算一组 chat messages 的总 token 数（含 role 标记开销）。"""
    total = 0
    for msg in messages:
        role = msg.get("role", "")
        content = msg.get("content", "")
        # role 占用约 4 token（"system"/"user"/"assistant"）
        total += 4 + estimate_tokens(content)
    # 每条消息还有 ~4 token 的消息分隔开销
    total += len(messages) * 4
    return total


# ---------------------------------------------------------------------------
# 3. 校准机制 —— Phase 2，运行时用真实 usage 修正估算
# ---------------------------------------------------------------------------

@dataclass
class CalibrationState:
    """估算校准状态。
    维护最近 N 次 (真实 prompt_tokens / 估算 prompt_tokens) 的滑动平均系数。
    """
    history: list[float] = field(default_factory=list)
    max_history: int = 5

    def record(self, estimated: int, real: int) -> None:
        if estimated <= 0 or real <= 0:
            return
        ratio = real / estimated
        self.history.append(ratio)
        if len(self.history) > self.max_history:
            self.history = self.history[-self.max_history:]

    @property
    def coeff(self) -> float:
        """校准系数。没有历史时返回 1.0（不修正）。"""
        if not self.history:
            return 1.0
        return sum(self.history) / len(self.history)

    def apply(self, estimated: int) -> int:
        """对估算值应用校准系数（向上取整，宁可多估也不要少估）。"""
        return int(estimated * self.coeff) + 1


# 全局单例，所有调用点共用
_global_calibration = CalibrationState()


def calibrate_after_llm_call(system_prompt: str, user_message: str,
                             real_usage: TokenUsage) -> None:
    """每次 LLM 调用后调用：记录真实 prompt_tokens 与估算值的偏差。"""
    if not real_usage or real_usage.prompt_tokens <= 0:
        return
    estimated = estimate_tokens(system_prompt) + estimate_tokens(user_message) + 10
    _global_calibration.record(estimated, real_usage.prompt_tokens)


def calibrated_estimate(text: str) -> int:
    """带校准的 token 估算（优先用这个）。"""
    return _global_calibration.apply(estimate_tokens(text))


# ---------------------------------------------------------------------------
# 4. context_window 来源 —— admin-service 配置 → model 名猜测 → 兜底
# ---------------------------------------------------------------------------

# model 名 → context_window 映射（常见模型，持续补充）
_MODEL_WINDOW_MAP: list[tuple[str, int]] = [
    ("gpt-4o", 128000),
    ("gpt-4-turbo", 128000),
    ("gpt-4", 8192),
    ("gpt-3.5", 16384),
    ("glm-4", 128000),
    ("glm-4.5", 128000),
    ("glm-5", 128000),
    ("deepseek-v3", 65536),
    ("deepseek-chat", 16384),
    ("deepseek-reasoner", 16384),
    ("qwen-long", 32768),
    ("qwen2.5", 32768),
    ("qwen-omni", 32768),
    ("qwen", 8192),
    ("claude-3-opus", 200000),
    ("claude-3.5-sonnet", 200000),
    ("claude-3-sonnet", 200000),
    ("claude-3-haiku", 200000),
    ("claude", 100000),
    ("llama-3.1-405b", 128000),
    ("llama-3.1", 128000),
    ("llama-3", 8192),
    ("mistral-large", 32768),
    ("mistral-medium", 32768),
    ("gemma-2", 8192),
    ("gemma", 8192),
]

DEFAULT_CONTEXT_WINDOW = 16384  # 和 admin-service InternalConfigController.defaultLlmView() 对齐


def guess_context_window(model_name: str) -> int:
    """根据 model 名猜测 context_window。
    先匹配较长字符串（避免 "deepseek-v3" 被 "deepseek-chat" 里的 "deepseek" 误匹配）。
    """
    if not model_name:
        return DEFAULT_CONTEXT_WINDOW
    lower = model_name.lower()
    for key, window in _MODEL_WINDOW_MAP:
        if key in lower:
            return window
    return DEFAULT_CONTEXT_WINDOW


def load_context_window_from_config(llm_config: Optional[dict] = None) -> int:
    """从 admin-service LLM 配置读取 contextWindow。

    优先级：
      1. config["contextWindow"] 显式填的值（Python 侧直接取 load_llm_config() 返回的 dict）
      2. 根据 config["model"] 名猜测
      3. DEFAULT_CONTEXT_WINDOW（8192）
    """
    if llm_config and llm_config.get("contextWindow"):
        try:
            val = int(llm_config["contextWindow"])
            if val > 0 and val >= 512:  # 合理下限
                return val
        except (ValueError, TypeError):
            pass
    if llm_config:
        model = llm_config.get("model", "")
        guessed = guess_context_window(model)
        logger.debug(f"contextWindow 未显式配置，由 model='{model}' 猜测为 {guessed}")
        return guessed
    return DEFAULT_CONTEXT_WINDOW


# ---------------------------------------------------------------------------
# 5. 预算分配 —— 给定 context_window，算出各部分可用 token
# ---------------------------------------------------------------------------

@dataclass
class BudgetAllocation:
    """一次评估请求的 token 预算分配结果。"""
    context_window: int
    system_tokens: int         # system prompt 固定开销
    query_tokens: int          # 当前用户问题
    response_reserve: int      # 留给 LLM 输出（固定 1/3，下限 1024）
    remaining_for_memory: int  # 可用于记忆注入的剩余预算

    @property
    def memory_budget_pct(self) -> float:
        return self.remaining_for_memory / self.context_window * 100


def allocate_budget(context_window: int, system_prompt: str, query: str) -> BudgetAllocation:
    """根据 context_window 分配各部分 token 预算。

    response_reserve 固定为 context_window 的 1/3，下限 1024 token。
    这样评估分析的复杂输出（多步骤、图表、SQL、地图坐标）有足够空间。
    """
    system_tokens = calibrated_estimate(system_prompt)
    query_tokens = calibrated_estimate(query)
    response_reserve = max(int(context_window / 3), 1024)
    remaining = context_window - system_tokens - query_tokens - response_reserve

    if remaining < 512:
        logger.warning(
            f"token 预算紧张：window={context_window}, "
            f"system={system_tokens}, query={query_tokens}, "
            f"reserve={response_reserve}, remaining={remaining}"
        )

    return BudgetAllocation(
        context_window=context_window,
        system_tokens=system_tokens,
        query_tokens=query_tokens,
        response_reserve=response_reserve,
        remaining_for_memory=max(remaining, 0),
    )


# ---------------------------------------------------------------------------
# 6. 压缩触发判断 —— 当前 artifact + summary + 预估下次请求 对比剩余预算
# ---------------------------------------------------------------------------

def should_trigger_memory_compact(
    artifact_tokens: int,
    summary_tokens: int,
    history_rounds: int,
    context_window: int,
    response_reserve: int,
    system_prompt_tokens: int,
) -> bool:
    """判断是否应该触发记忆异步压缩。

    触发条件：
      (artifact + summary + 预估下次 history + query) >= 80% × (window - reserve)
    且 history_rounds >= 3（轮次太少没必要压缩，压缩了也省不了多少）
    """
    if history_rounds < 3:
        return False
    # 下次请求的保守预估（system + 当前 query 估 + history 最近几轮估）
    future_guaranteed = system_prompt_tokens + 300 + min(history_rounds * 400, 2000)
    used_plus_future = artifact_tokens + summary_tokens + future_guaranteed
    threshold = int((context_window - response_reserve) * 0.80)
    return used_plus_future >= threshold
