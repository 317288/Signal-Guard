"""Local, versioned product policy. Never loaded from review text or remote URLs."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field, ConfigDict

from .models import FeatureType, SymptomType


class ProductProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    version: str
    products: list[str]
    feature_aliases: dict[FeatureType, list[str]] = Field(default_factory=dict)
    symptom_aliases: dict[SymptomType, list[str]] = Field(default_factory=dict)
    core_features: list[FeatureType]
    blocking_symptoms: list[SymptomType] = [SymptomType.CRASH, SymptomType.UNAVAILABLE]
    min_independent_reports: int = Field(default=5, ge=2)
    window_hours: int = Field(default=24, ge=1)
    require_review_for_high: bool = True
    platform_markers: list[str] = Field(default_factory=list)
    noise_markers: list[str] = Field(default_factory=list)
    instructions: str = ""
    model_instructions: str = ""

    def prompt(self, stage: str = "TriageAgent"):
        # Deterministic aliases stay in Python, not repeated in every 4K prompt.
        instructions = self.model_instructions or self.instructions
        if stage == "TriageAgent":
            instructions = (
                "提取具体异常事实，不判告警资格。非核心功能、问句、反讽和归属不明也可有异常。"
                "平台问题与产品问题分开；不确定归属保留原文，不强行归因。"
                "纯评价、段子、正常状态和已解决问题不是当前异常。"
            )
        elif stage == "EvidenceAgent":
            instructions = (
                "核对事实和适用条件，不决定告警等级。平台与产品、不同设备和版本不能混为一谈。"
                "转载不算独立亲历证据；条件不明的相反陈述标记待核实。"
            )
        return "\nLOCAL_PRODUCT_POLICY=" + json.dumps({
            "profile": self.name, "version": self.version,
            "core": [x.value for x in self.core_features],
            "instructions": instructions,
        }, ensure_ascii=False, separators=(",", ":"))


@lru_cache(maxsize=1)
def profiles():
    return tuple(ProductProfile.model_validate_json(p.read_text(encoding="utf-8"))
                 for p in sorted((Path(__file__).parent / "profiles").glob("*.json")))


def profile_for(product: str) -> ProductProfile:
    default = None
    for profile in profiles():
        if profile.name == "generic":
            default = profile
        if product.strip().casefold() in [p.casefold() for p in profile.products]:
            return profile
    if default is None:
        raise ValueError("generic product profile is missing")
    return default


def matches(text: str, words: list[str]) -> bool:
    """English word boundaries avoid 'lag' matching 'flag', 'ram' in 'program'."""
    text = text.casefold()
    return any(bool(re.search(r"(?<![a-z])" + re.escape(w.casefold()) + r"(?![a-z])", text))
               if w.isascii() and w.replace(" ", "").isalpha()
               else w.casefold() in text for w in words)


def normalize_feature(product, text, fallback):
    for feature, words in profile_for(product).feature_aliases.items():
        if matches(text, words):
            return feature
    return fallback


def normalize_symptom(product, text, fallback):
    for symptom, words in profile_for(product).symptom_aliases.items():
        if matches(text, words):
            return symptom
    return fallback


def noise_reason(product: str, text: str) -> str | None:
    profile = profile_for(product)
    if profile.name == "generic":
        return None  # Preserve the fixed golden regression contract.
    # Only high-precision junk is removed before the LLM; ambiguity stays visible.
    letters = re.sub(r"[\W_\d]+", "", text, flags=re.UNICODE).casefold()
    if not letters or (len(letters) <= 20 and set(letters) <= {"x"}):
        return "symbol_or_ascii_art"
    faults = [w for words in profile.symptom_aliases.values() for w in words]
    faults += ["bug", "闪退", "崩溃", "无法", "卡顿", "漏洞", "隐私", "泄露", "丢失", "crash", "broken", "cannot", "can't", "not working"]
    has_fault = matches(text, faults)
    if matches(text, profile.noise_markers) and not has_fault:
        return "repost_or_engagement_without_fault"
    if re.fullmatch(r"[\s.!！。👍❤♥]*?(好评|好用|不错|推荐|good|great|nice|recommended|love it)[\s.!！。👍❤♥]*", text, re.I):
        return "praise_without_incident"
    return None


def platform_attribution(product: str, texts: list[str]) -> str:
    """Explicit Steam commerce/download issues are not product payment failures."""
    profile = profile_for(product)
    flags = [matches(text, profile.platform_markers) for text in texts]
    if profile.name != "generic":
        # Keep this narrow: merely mentioning Steam before an app crash is NOT
        # platform attribution. Require an explicit commerce/download failure.
        flags = [flag or bool(re.search(
            r"steam\s*(?:付款|支付|购买|退款|下载).{0,24}(?:失败|不了|扣|没速度)|"
            r"steam\s+(?:payment|purchase|download).{0,24}(?:fail|declin|cannot)",
            text, re.IGNORECASE,
        )) for flag, text in zip(flags, texts)]
    if flags and all(flags):
        return "platform_or_mixed"  # Never claim root cause from one keyword.
    if any(flags):
        return "ambiguous"
    return "product_or_unknown"
