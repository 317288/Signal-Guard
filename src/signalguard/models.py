"""Typed contracts shared by every SignalGuard pipeline stage."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SourceType(str, Enum):
    APP_STORE = "app_store"
    SUPPORT = "support"
    SOCIAL = "social"
    ANNOUNCEMENT = "announcement"
    RSS = "rss"
    PASTED = "pasted"
    OTHER = "other"


class Severity(str, Enum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class EventType(str, Enum):
    BUG = "bug"
    OUTAGE = "outage"
    PERFORMANCE = "performance"
    SECURITY = "security"
    PRIVACY = "privacy"
    DATA_LOSS = "data_loss"
    COMPLAINT = "complaint"
    FEATURE_CHANGE = "feature_change"
    PRODUCT_RELEASE = "product_release"
    POLICY_CHANGE = "policy_change"
    PRICE_CHANGE = "price_change"
    PROMOTION = "promotion"
    COMPETITOR_FEATURE = "competitor_feature"
    COMPETITOR_RELEASE = "competitor_release"
    COMPETITOR_PRICING = "competitor_pricing"
    OTHER = "other"


class ImpactType(str, Enum):
    TRANSACTION_BLOCKED = "transaction_blocked"
    LOGIN_UNAVAILABLE = "login_unavailable"
    SERVICE_UNAVAILABLE = "service_unavailable"
    DEGRADED_PERFORMANCE = "degraded_performance"
    DATA_EXPOSED = "data_exposed"
    DATA_LOST = "data_lost"
    FINANCIAL_RISK = "financial_risk"
    FEATURE_GAP = "feature_gap"
    USER_DISSATISFACTION = "user_dissatisfaction"
    NONE = "none"
    UNKNOWN = "unknown"


class FeatureType(str, Enum):
    """Canonical product areas used by Map output and deterministic Reduce keys."""

    PAYMENT = "支付"
    LOGIN = "登录"
    DATA = "数据"
    PRIVACY = "隐私"
    PERFORMANCE = "性能"
    MESSAGING = "消息"
    SEARCH = "搜索"
    ACCOUNT = "账号"
    UI = "界面"
    MEMBERSHIP = "会员"
    COLLABORATION = "协作"
    AI_ASSISTANT = "AI助手"
    PRICING = "定价"
    PRODUCT_EXPERIENCE = "产品体验"
    WALLPAPER_LOADING = "壁纸加载"
    RUNTIME_STABILITY = "运行稳定性"
    RESOURCE_USAGE = "资源占用"
    MULTI_MONITOR = "多显示器"
    WORKSHOP = "创意工坊"
    OTHER = "其他"


class SymptomType(str, Enum):
    """Canonical symptoms; aliases such as 付款/支付 and 卡死/卡顿 collapse here."""

    CRASH = "闪退"
    UNAVAILABLE = "不可用"
    DATA_LOSS = "数据丢失"
    EXPOSURE_RISK = "泄露风险"
    LAG = "卡顿"
    ABNORMAL_CHARGE = "异常收费"
    FEATURE_UPDATE = "功能更新"
    VISUAL_ISSUE = "视觉问题"
    NOTIFICATION_DELAY = "延迟"
    SEARCH_INACCURATE = "结果不准确"
    USER_FEEDBACK = "用户反馈"
    OTHER = "其他"


FEATURE_ALIASES: dict[str, FeatureType] = {
    "支付": FeatureType.PAYMENT,
    "付款": FeatureType.PAYMENT,
    "收银台": FeatureType.PAYMENT,
    "payment": FeatureType.PAYMENT,
    "checkout": FeatureType.PAYMENT,
    "登录": FeatureType.LOGIN,
    "登陆": FeatureType.LOGIN,
    "验证码": FeatureType.LOGIN,
    "login": FeatureType.LOGIN,
    "sign in": FeatureType.LOGIN,
    "数据": FeatureType.DATA,
    "隐私": FeatureType.PRIVACY,
    "privacy": FeatureType.PRIVACY,
    "性能": FeatureType.PERFORMANCE,
    "消息": FeatureType.MESSAGING,
    "通知": FeatureType.MESSAGING,
    "推送": FeatureType.MESSAGING,
    "搜索": FeatureType.SEARCH,
    "检索": FeatureType.SEARCH,
    "账号": FeatureType.ACCOUNT,
    "账户": FeatureType.ACCOUNT,
    "界面": FeatureType.UI,
    "ui": FeatureType.UI,
    "图标": FeatureType.UI,
    "颜色": FeatureType.UI,
    "字体": FeatureType.UI,
    "会员": FeatureType.MEMBERSHIP,
    "协作": FeatureType.COLLABORATION,
    "ai助手": FeatureType.AI_ASSISTANT,
    "ai客服": FeatureType.AI_ASSISTANT,
    "定价": FeatureType.PRICING,
    "价格": FeatureType.PRICING,
    "产品体验": FeatureType.PRODUCT_EXPERIENCE,
    "其他": FeatureType.OTHER,
}

SYMPTOM_ALIASES: dict[str, SymptomType] = {
    "闪退": SymptomType.CRASH,
    "崩溃": SymptomType.CRASH,
    "崩了": SymptomType.CRASH,
    "秒退": SymptomType.CRASH,
    "crash": SymptomType.CRASH,
    "不可用": SymptomType.UNAVAILABLE,
    "打不开": SymptomType.UNAVAILABLE,
    "无法使用": SymptomType.UNAVAILABLE,
    "失败": SymptomType.UNAVAILABLE,
    "失效": SymptomType.UNAVAILABLE,
    "down": SymptomType.UNAVAILABLE,
    "数据丢失": SymptomType.DATA_LOSS,
    "记录丢失": SymptomType.DATA_LOSS,
    "泄露风险": SymptomType.EXPOSURE_RISK,
    "泄露": SymptomType.EXPOSURE_RISK,
    "暴露": SymptomType.EXPOSURE_RISK,
    "越权": SymptomType.EXPOSURE_RISK,
    "卡顿": SymptomType.LAG,
    "卡死": SymptomType.LAG,
    "很慢": SymptomType.LAG,
    "无响应": SymptomType.LAG,
    "lag": SymptomType.LAG,
    "slow": SymptomType.LAG,
    "异常收费": SymptomType.ABNORMAL_CHARGE,
    "扣费": SymptomType.ABNORMAL_CHARGE,
    "退款": SymptomType.ABNORMAL_CHARGE,
    "功能更新": SymptomType.FEATURE_UPDATE,
    "功能上线": SymptomType.FEATURE_UPDATE,
    "发布": SymptomType.FEATURE_UPDATE,
    "新增": SymptomType.FEATURE_UPDATE,
    "视觉问题": SymptomType.VISUAL_ISSUE,
    "颜色不好看": SymptomType.VISUAL_ISSUE,
    "图标不好看": SymptomType.VISUAL_ISSUE,
    "延迟": SymptomType.NOTIFICATION_DELAY,
    "通知延迟": SymptomType.NOTIFICATION_DELAY,
    "结果不准确": SymptomType.SEARCH_INACCURATE,
    "不准确": SymptomType.SEARCH_INACCURATE,
    "用户反馈": SymptomType.USER_FEEDBACK,
    "其他": SymptomType.OTHER,
}


def _canonical_enum(value: object, aliases: dict[str, Enum]) -> object:
    if not isinstance(value, str):
        return value
    normalized = " ".join(value.strip().lower().split())
    if normalized in aliases:
        return aliases[normalized]
    # Prefer the longest contained alias so "支付页面" does not remain a new key.
    matches = [
        (alias, member)
        for alias, member in aliases.items()
        if len(alias) >= 2 and alias in normalized
    ]
    return max(matches, key=lambda item: len(item[0]))[1] if matches else value


class AgentName(str, Enum):
    SYSTEM = "system"
    TRIAGE = "triage"
    EVIDENCE = "evidence"
    DECISION = "decision"
    OUTPUT = "output"


class MessageType(str, Enum):
    TRIAGE_REQUEST = "triage_request"
    TRIAGE_RESULT = "triage_result"
    EVIDENCE_REQUEST = "evidence_request"
    EVIDENCE_RESULT = "evidence_result"
    DECISION_REQUEST = "decision_request"
    DECISION_RESULT = "decision_result"
    DECISION_FAILURE = "decision_failure"
    ERROR = "error"


class RunState(str, Enum):
    CREATED = "created"
    INGESTED = "ingested"
    CHUNKED = "chunked"
    TRIAGING = "triaging"
    EVIDENCE_SEARCHING = "evidence_searching"
    DECIDING = "deciding"
    GUARDING = "guarding"
    DISPATCHING = "dispatching"
    WAITING_REVIEW = "waiting_review"
    COMPLETED = "completed"
    RETRY_WAIT = "retry_wait"
    FAILED = "failed"


class IncidentState(str, Enum):
    DISCOVERED = "discovered"
    EVIDENCE_PENDING = "evidence_pending"
    EVIDENCE_READY = "evidence_ready"
    DECISION_PENDING = "decision_pending"
    DECIDED = "decided"
    SUPPRESSED = "suppressed"
    ALERT_PENDING = "alert_pending"
    HUMAN_REVIEW = "human_review"
    ALERTED = "alerted"
    RESOLVED = "resolved"


class MemoryKind(str, Enum):
    WORKING = "working"
    SHORT_TERM = "short_term"
    LONG_TERM = "long_term"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"


class VerificationState(str, Enum):
    UNVERIFIED = "unverified"
    INFERRED = "inferred"
    VERIFIED = "verified"
    REJECTED = "rejected"
    EXPIRED = "expired"


SEVERITY_RANK = {
    Severity.P0: 0,
    Severity.P1: 1,
    Severity.P2: 2,
    Severity.P3: 3,
}


class RawItem(BaseModel):
    id: str = Field(min_length=1)
    product: str = Field(min_length=1)
    source: SourceType = SourceType.OTHER
    created_at: datetime
    version: str = ""
    rating: float | None = Field(default=None, ge=0, le=5)
    text: str = Field(min_length=1)
    url: str = ""
    is_competitor: bool = False
    platform: str = "csv"
    source_product_id: str = ""
    source_record_id: str = ""
    revision_id: str = ""
    author_id: str | None = None
    collected_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime | None = None
    recommended: bool | None = None

    @field_validator("text")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text cannot be blank")
        return value


class SemanticChunk(BaseModel):
    chunk_id: str
    raw_item_ids: list[str] = Field(min_length=1)
    product: str
    source: SourceType
    text: str
    token_count: int = Field(ge=1)
    created_at: datetime
    version: str = ""
    is_competitor: bool = False
    start_offset: int = Field(default=0, ge=0)
    end_offset: int = Field(default=0, ge=0)
    content_hash: str = ""


class ChunkInsightDraft(BaseModel):
    chunk_id: str
    evidence_ids: list[str] = Field(min_length=1)
    event_type: EventType
    feature: FeatureType
    symptom: SymptomType
    impact: ImpactType = ImpactType.UNKNOWN
    sentiment: Literal["negative", "neutral", "positive", "mixed"]
    sentiment_confidence: float = Field(default=0.5, ge=0, le=1)
    is_sarcastic: bool = False
    confidence: float = Field(ge=0, le=1)
    extracted_fact: str
    observation: Literal["abnormal", "normal", "opinion", "uncertain"] = "uncertain"
    fact_quote: str = Field(default="", description="Verbatim source span supporting the observation; never a translation")


class ChunkInsightDraftBatch(BaseModel):
    insights: list[ChunkInsightDraft]
    empty_reason: str = ""


class GroundedChunkInsightDraft(ChunkInsightDraft):
    """Live generation requires grounding; legacy stored records remain readable."""
    observation: Literal["abnormal", "normal", "opinion", "uncertain"]
    fact_quote: str = Field(min_length=1, description="Copy the exact source span, not a translation")


class GroundedChunkInsightDraftBatch(ChunkInsightDraftBatch):
    insights: list[GroundedChunkInsightDraft]


class SentenceObservation(BaseModel):
    index: int
    state: Literal["abnormal", "normal", "opinion", "instruction", "uncertain"]
    fact: str = Field(max_length=180)


class SentenceObservationBatch(BaseModel):
    observations: list[SentenceObservation]


class SentenceClassification(BaseModel):
    index: int
    event_type: EventType
    feature: FeatureType
    symptom: SymptomType
    sentiment: Literal["negative", "neutral", "positive", "mixed"]
    is_sarcastic: bool


class SentenceClassificationBatch(BaseModel):
    classifications: list[SentenceClassification]


class ChunkInsight(BaseModel):
    chunk_id: str
    evidence_ids: list[str] = Field(min_length=1)
    product: str
    event_type: EventType
    feature: FeatureType
    symptom: SymptomType
    impact: ImpactType = ImpactType.UNKNOWN
    sentiment: Literal["negative", "neutral", "positive", "mixed"]
    sentiment_confidence: float = Field(default=0.5, ge=0, le=1)
    is_sarcastic: bool = False
    confidence: float = Field(ge=0, le=1)
    extracted_fact: str
    observation: Literal["abnormal", "normal", "opinion", "uncertain"] = "uncertain"
    fact_quote: str = ""
    normalization_audit: list[dict[str, str]] = Field(default_factory=list)
    review_reason: str = ""
    created_at: datetime
    version: str = ""

    @field_validator("feature", mode="before")
    @classmethod
    def canonicalize_feature(cls, value: object) -> object:
        return _canonical_enum(value, FEATURE_ALIASES)

    @field_validator("symptom", mode="before")
    @classmethod
    def canonicalize_symptom(cls, value: object) -> object:
        return _canonical_enum(value, SYMPTOM_ALIASES)


class ChunkInsightBatch(BaseModel):
    insights: list[ChunkInsight]


class ChunkBatch(BaseModel):
    chunks: list[SemanticChunk]


class IncidentCandidate(BaseModel):
    review_reasons: list[str] = Field(default_factory=list)
    independent_count: int | None = Field(default=None, ge=0)
    candidate_id: str
    product: str
    category: EventType
    feature: FeatureType
    symptom: SymptomType
    impact: ImpactType = ImpactType.UNKNOWN
    sentiment: Literal["negative", "neutral", "positive", "mixed"]
    sentiment_confidence: float = Field(default=0.5, ge=0, le=1)
    is_sarcastic: bool = False
    confidence: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(min_length=1)
    occurrence_count: int = Field(ge=1)
    first_seen: datetime
    last_seen: datetime
    version: str = ""
    summary: str
    insights: list[ChunkInsight] = Field(default_factory=list)
    sentiment_distribution: dict[str, int] = Field(default_factory=dict)
    sarcastic_evidence_ids: list[str] = Field(default_factory=list)
    impacts: list[ImpactType] = Field(default_factory=list)

    @field_validator("feature", mode="before")
    @classmethod
    def canonicalize_feature(cls, value: object) -> object:
        return _canonical_enum(value, FEATURE_ALIASES)

    @field_validator("symptom", mode="before")
    @classmethod
    def canonicalize_symptom(cls, value: object) -> object:
        return _canonical_enum(value, SYMPTOM_ALIASES)


class CandidateBatch(BaseModel):
    candidates: list[IncidentCandidate]
    input_insight_count: int = Field(default=0, ge=0)
    filtered_candidate_count: int = Field(default=0, ge=0)
    gate_reasons: dict[str, int] = Field(default_factory=dict)
    gate_audit: list[dict[str, str]] = Field(default_factory=list)


class MemoryHit(BaseModel):
    document_id: str
    document_type: Literal["raw_item", "incident", "knowledge"]
    product: str
    text: str
    score: float = Field(ge=0, le=1)
    vector_score: float = Field(ge=0, le=1)
    keyword_score: float = Field(ge=0, le=1)
    recency_score: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    memory_kind: MemoryKind = MemoryKind.SHORT_TERM
    verification_state: VerificationState = VerificationState.UNVERIFIED


class ConflictPair(BaseModel):
    left_id: str
    right_id: str
    conditions: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class EvidencePack(BaseModel):
    source_state_ledger: list[dict] = Field(default_factory=list)
    window_complete: bool | None = None
    as_of: datetime | None = None
    candidate: IncidentCandidate
    raw_evidence: list[RawItem]
    historical_hits: list[MemoryHit]
    duplicate_probability: float = Field(ge=0, le=1)
    source_count: int = Field(ge=0)
    has_conflict: bool = False
    conflict_pairs: list[ConflictPair] = Field(default_factory=list)
    conflict_uncertain: bool = False
    sufficient: bool = False
    retrieval_strategy: Literal["local_shallow", "local_deep", "cloud_or_manual"]
    notes: str = ""
    trace_id: str = ""
    batch_id: str = ""
    tool_call_ids: list[str] = Field(default_factory=list)
    used_evidence_ids: list[str] = Field(default_factory=list)
    used_memory_ids: list[str] = Field(default_factory=list)
    context_incomplete: bool = False


class EvidenceRequest(BaseModel):
    candidate: IncidentCandidate
    strategy: Literal["local_shallow", "local_deep", "cloud_or_manual"]
    as_of: datetime | None = None
    trace_id: str = ""
    batch_id: str = ""


class AlertDecision(BaseModel):
    decision_id: str
    candidate_id: str
    product: str
    severity: Severity
    should_alert: bool
    requires_human_review: bool = False
    reason: str
    suggested_action: str
    evidence_ids: list[str]
    confidence: float = Field(ge=0, le=1)
    fingerprint: str = ""
    strategy: str = "local_shallow"
    policy_features: list[float] = Field(default_factory=list)
    invocation_id: str = ""
    run_trace_id: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class DecisionFailure(BaseModel):
    candidate_id: str
    reason: str
    attempts: int = Field(ge=1)
    last_output: str = ""
    traceback_text: str = ""
    requires_human_review: bool = True


class AgentError(BaseModel):
    error_type: str
    message: str
    traceback_text: str = ""


AgentPayload = (
    ChunkBatch
    | CandidateBatch
    | IncidentCandidate
    | EvidenceRequest
    | EvidencePack
    | AlertDecision
    | DecisionFailure
    | AgentError
)


class AgentMessage(BaseModel):
    message_id: str
    correlation_id: str | None = None
    trace_id: str
    batch_id: str
    sender: AgentName
    recipient: AgentName
    message_type: MessageType
    payload: AgentPayload
    attempt: int = Field(default=0, ge=0)
    created_at: datetime = Field(default_factory=utc_now)
    deadline_at: datetime | None = None
    metadata: dict[str, str] = Field(default_factory=dict)


class ToolSpec(BaseModel):
    name: str
    description: str
    version: str = "1.0.0"
    timeout_seconds: float = Field(default=10.0, gt=0)
    max_retries: int = Field(default=0, ge=0, le=5)
    side_effect: bool = False
    execution_mode: Literal["cooperative", "process"] = "cooperative"
    required_permission: str
    allowed_agents: list[AgentName]


class ToolCall(BaseModel):
    tool_call_id: str
    trace_id: str
    batch_id: str = ""
    agent: AgentName
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class ToolResult(BaseModel):
    tool_call_id: str
    tool_name: str
    status: Literal["success", "timeout", "denied", "failed"]
    output: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = Field(ge=0)
    attempts: int = Field(default=1, ge=1)
    error: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class SkillSpec(BaseModel):
    name: str
    version: str
    agent: AgentName
    goal: str
    allowed_tools: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    stop_conditions: list[str] = Field(default_factory=list)
    output_model: str
    failure_action: Literal["retry", "human_review", "fail"] = "human_review"


class ContextSectionUsage(BaseModel):
    name: str
    priority: int
    included: bool
    token_count: int = Field(default=0, ge=0)
    max_tokens: int = Field(default=0, ge=0)
    reason: str = ""
    included_ids: list[str] = Field(default_factory=list)
    excluded_ids: list[str] = Field(default_factory=list)


class ContextManifest(BaseModel):
    trace_id: str = ""
    invocation_id: str = ""
    run_trace_id: str = ""
    message_id: str = ""
    batch_id: str = ""
    candidate_id: str = ""
    agent: AgentName = AgentName.DECISION
    model: str = ""
    context_window: int
    input_budget: int
    output_reserve: int
    sections: list[ContextSectionUsage]
    included_evidence_ids: list[str] = Field(default_factory=list)
    excluded_evidence_ids: list[str] = Field(default_factory=list)
    included_memory_ids: list[str] = Field(default_factory=list)
    excluded_memory_ids: list[str] = Field(default_factory=list)
    product_knowledge_ids: list[str] = Field(default_factory=list)
    tool_call_ids: list[str] = Field(default_factory=list)
    truncation_reason: str = ""
    estimated_tokens: int = Field(ge=0)
    prompt_version: str = ""
    skill_name: str = ""
    skill_version: str = ""
    system_prompt: str = ""
    attempt_id: str = ""
    request_hash: str = ""
    token_count_method: str = "estimated-conservative"
    evidence_spans: list[dict[str, Any]] = Field(default_factory=list)
    knowledge_states: dict[str, str] = Field(default_factory=dict)
    excluded_knowledge: list[dict[str, str]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class RetrievalSnapshot(BaseModel):
    snapshot_id: str
    trace_id: str = ""
    batch_id: str = ""
    query: str
    product: str
    top_k: int
    as_of: datetime | None = None
    vector_ranking: list[str] = Field(default_factory=list)
    keyword_ranking: list[str] = Field(default_factory=list)
    fused_ranking: list[str] = Field(default_factory=list)
    selected_ids: list[str] = Field(default_factory=list)
    filters: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class OutboxEvent(BaseModel):
    event_id: str
    event_type: Literal["feishu_alert", "http_ticket"]
    aggregate_id: str
    idempotency_key: str
    payload: dict[str, Any]
    status: Literal[
        "pending",
        "processing",
        "sent",
        "retry_wait",
        "failed",
        "preview",
        "unknown_delivery",
    ] = "pending"
    attempts: int = Field(default=0, ge=0)
    last_error: str = ""
    available_at: datetime = Field(default_factory=utc_now)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class FeedbackLabel(str, Enum):
    VALID = "valid"
    FALSE_POSITIVE = "false_positive"
    SEVERITY_TOO_HIGH = "severity_too_high"
    SEVERITY_TOO_LOW = "severity_too_low"
    DUPLICATE = "duplicate"
    RESOLVED = "resolved"
    MISSED_P0 = "missed_p0"


class FeedbackEvent(BaseModel):
    feedback_id: str
    decision_id: str
    label: FeedbackLabel
    reward: float
    comment: str = ""
    strategy: str = ""
    policy_features: list[float] = Field(default_factory=list)
    supersedes_feedback_id: str = ""
    revision: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=utc_now)


class TraceEvent(BaseModel):
    trace_id: str
    stage: str
    status: Literal["started", "completed", "failed", "fallback"]
    input_summary: str = ""
    output_json: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = Field(ge=0)
    model: str = ""
    error: str = ""
    batch_id: str = ""
    message_id: str = ""
    run_trace_id: str = ""
    queue_wait_ms: float = Field(default=0, ge=0)
    llm_wait_ms: float = Field(default=0, ge=0)
    reflection_attempts: int = Field(default=0, ge=0)
    prompt_version: str = ""
    skill_name: str = ""
    skill_version: str = ""
    tool_call_ids: list[str] = Field(default_factory=list)
    context_manifest: dict[str, Any] = Field(default_factory=dict)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    created_at: datetime = Field(default_factory=utc_now)


class ProductConfig(BaseModel):
    own_product: str = "星河App"
    competitors: list[str] = Field(default_factory=list)
    competitor_urls: list[str] = Field(default_factory=list)

    @field_validator("competitors")
    @classmethod
    def exactly_two_competitors(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item.strip()]
        if len(cleaned) > 2 or len(set(cleaned)) != len(cleaned):
            raise ValueError("at most two distinct competitors are allowed")
        return cleaned


class RunReport(BaseModel):
    monitoring: dict[str, Any] = Field(default_factory=dict)
    batch_id: str
    imported_count: int
    deduplicated_count: int
    chunk_count: int
    candidates: list[IncidentCandidate]
    evidence_packs: list[EvidencePack]
    decisions: list[AlertDecision]
    traces: list[TraceEvent]
    elapsed_seconds: float
    alert_previews: list[dict[str, Any]] = Field(default_factory=list)
    final_state: RunState = RunState.COMPLETED


class EvaluationResult(BaseModel):
    suite: str = "golden20"
    mode: str = "rules"
    total_cases: int
    structured_success_rate: float
    p01_recall: float
    severity_macro_f1: float
    duplicate_block_rate: float
    evidence_trace_rate: float
    detection_accuracy: float = 0.0
    category_accuracy: float = 0.0
    alert_precision: float = 0.0
    alert_recall: float = 0.0
    alert_f1: float = 0.0
    impact_accuracy: float = 0.0
    sentiment_accuracy: float = 0.0
    sarcasm_accuracy: float = 0.0
    conflict_accuracy: float = 0.0
    agent_metrics: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    elapsed_seconds: float
    details: list[dict[str, Any]] = Field(default_factory=list)


class TicketRequest(BaseModel):
    trace_id: str
    decision: AlertDecision


class TicketResponse(BaseModel):
    ticket_id: str
    status: Literal["created", "rejected"]
    received_at: datetime = Field(default_factory=utc_now)
