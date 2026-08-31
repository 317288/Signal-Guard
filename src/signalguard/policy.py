"""Small contextual-bandit policy for retrieval and verification routing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .memory import MemoryStore
from .models import EvidencePack, FeatureType, FeedbackLabel, IncidentCandidate


ACTIONS = ("local_shallow", "local_deep", "cloud_or_manual")


@dataclass
class PolicyChoice:
    action: str
    action_index: int
    features: list[float]
    scores: list[float]


class FixedRoutingPolicy:
    """Day-6-safe baseline: always use deep local retrieval, never cloud."""

    enabled = False

    def __init__(self, store: MemoryStore):
        self.store = store
        self.counts = [0, 0, 0]

    def select(
        self, candidate: IncidentCandidate, preliminary_pack: EvidencePack
    ) -> PolicyChoice:
        features = LinUCBPolicy.features(candidate, preliminary_pack)
        return PolicyChoice(
            action="local_deep",
            action_index=1,
            features=features,
            scores=[0.0, 1.0, 0.0],
        )

    def update(self, action: str, features: list[float], reward: float) -> None:
        return

    def replace_feedback(self, previous: object | None, current: object) -> None:
        return

    @staticmethod
    def reward_for(label: FeedbackLabel, strategy: str) -> float:
        return LinUCBPolicy.reward_for(label, strategy)

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "mode": "fixed",
            "strategy": "local_deep",
            "note": "LinUCB是可选增强；当前固定使用8条本地记忆。",
        }


class LinUCBPolicy:
    def __init__(
        self,
        store: MemoryStore,
        *,
        name: str = "retrieval_router",
        dimension: int = 7,
        alpha: float = 0.65,
        enabled: bool = True,
    ):
        self.store = store
        self.name = name
        self.dimension = dimension
        self.alpha = alpha
        self.enabled = enabled
        self.A = [np.eye(dimension, dtype=float) for _ in ACTIONS]
        self.b = [np.zeros(dimension, dtype=float) for _ in ACTIONS]
        self.counts = [0 for _ in ACTIONS]
        self._load()
        self._rebuild_from_current_feedback()

    def _load(self) -> None:
        payload = self.store.load_policy_state(self.name)
        if not payload:
            return
        try:
            self.A = [np.asarray(item, dtype=float) for item in payload["A"]]
            self.b = [np.asarray(item, dtype=float) for item in payload["b"]]
            self.counts = [int(value) for value in payload.get("counts", self.counts)]
        except (KeyError, ValueError, TypeError):
            self.A = [np.eye(self.dimension, dtype=float) for _ in ACTIONS]
            self.b = [np.zeros(self.dimension, dtype=float) for _ in ACTIONS]

    def _save(self) -> None:
        self.store.save_policy_state(
            self.name,
            {
                "A": [matrix.tolist() for matrix in self.A],
                "b": [vector.tolist() for vector in self.b],
                "counts": self.counts,
                "alpha": self.alpha,
                "actions": list(ACTIONS),
            },
        )

    def _rebuild_from_current_feedback(self) -> None:
        """Repair legacy double-counting and make current annotations canonical."""
        active = self.store.list_current_feedback()
        if not active:
            return
        self.A = [np.eye(self.dimension, dtype=float) for _ in ACTIONS]
        self.b = [np.zeros(self.dimension, dtype=float) for _ in ACTIONS]
        self.counts = [0 for _ in ACTIONS]
        for feedback in active:
            action = feedback.strategy
            features = feedback.policy_features
            if action not in ACTIONS or len(features) != self.dimension:
                decision = self.store.get_decision(feedback.decision_id)
                if decision is None:
                    continue
                action = decision.strategy
                features = decision.policy_features
            if action not in ACTIONS or len(features) != self.dimension:
                continue
            index = ACTIONS.index(action)
            x = np.asarray(features, dtype=float)
            self.A[index] += np.outer(x, x)
            self.b[index] += feedback.reward * x
            self.counts[index] += 1
        self._save()

    @staticmethod
    def features(
        candidate: IncidentCandidate, pack: EvidencePack
    ) -> list[float]:
        negative = 1.0 if candidate.sentiment == "negative" else 0.5 if candidate.sentiment == "mixed" else 0.0
        volume = min(1.0, candidate.occurrence_count / 10.0)
        source_diversity = min(1.0, pack.source_count / 3.0)
        similarity = pack.duplicate_probability
        conflict = 1.0 if pack.has_conflict else 0.0
        confidence = candidate.confidence
        core = 1.0 if candidate.feature in {
            FeatureType.PAYMENT,
            FeatureType.LOGIN,
            FeatureType.DATA,
            FeatureType.PRIVACY,
        } else 0.0
        return [
            negative,
            volume,
            source_diversity,
            similarity,
            conflict,
            confidence,
            core,
        ]

    def select(
        self, candidate: IncidentCandidate, preliminary_pack: EvidencePack
    ) -> PolicyChoice:
        x = np.asarray(self.features(candidate, preliminary_pack), dtype=float)
        if not self.enabled:
            return PolicyChoice(
                action="local_shallow",
                action_index=0,
                features=x.tolist(),
                scores=[0.0, 0.0, 0.0],
            )
        scores: list[float] = []
        for A, b in zip(self.A, self.b):
            inverse = np.linalg.inv(A)
            theta = inverse @ b
            uncertainty = float(np.sqrt(x @ inverse @ x))
            scores.append(float(theta @ x + self.alpha * uncertainty))
        index = int(np.argmax(scores))
        return PolicyChoice(
            action=ACTIONS[index],
            action_index=index,
            features=x.tolist(),
            scores=scores,
        )

    def update(self, action: str, features: list[float], reward: float) -> None:
        if action not in ACTIONS or len(features) != self.dimension:
            return
        index = ACTIONS.index(action)
        x = np.asarray(features, dtype=float)
        self.A[index] += np.outer(x, x)
        self.b[index] += reward * x
        self.counts[index] += 1
        self._save()

    def retract(self, action: str, features: list[float], reward: float) -> None:
        """Remove one previously applied observation from the sufficient stats."""
        if action not in ACTIONS or len(features) != self.dimension:
            return
        index = ACTIONS.index(action)
        if self.counts[index] <= 0:
            return
        x = np.asarray(features, dtype=float)
        self.A[index] -= np.outer(x, x)
        self.b[index] -= reward * x
        self.counts[index] -= 1
        self._save()

    def replace_feedback(self, previous: object | None, current: object) -> None:
        """Make policy learning reflect only the current feedback revision."""
        if previous is not None:
            self.retract(
                getattr(previous, "strategy", ""),
                getattr(previous, "policy_features", []),
                getattr(previous, "reward", 0.0),
            )
        self.update(
            getattr(current, "strategy", ""),
            getattr(current, "policy_features", []),
            getattr(current, "reward", 0.0),
        )

    @staticmethod
    def reward_for(label: FeedbackLabel, strategy: str) -> float:
        reward_map = {
            FeedbackLabel.VALID: 2.0,
            FeedbackLabel.FALSE_POSITIVE: -3.0,
            FeedbackLabel.SEVERITY_TOO_HIGH: -1.0,
            FeedbackLabel.SEVERITY_TOO_LOW: -1.0,
            FeedbackLabel.DUPLICATE: -1.5,
            FeedbackLabel.RESOLVED: 0.5,
            FeedbackLabel.MISSED_P0: -5.0,
        }
        reward = reward_map[label]
        if strategy == "cloud_or_manual":
            reward -= 0.2
        elif label == FeedbackLabel.VALID and strategy == "local_shallow":
            reward += 0.2
        return reward

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "actions": list(ACTIONS),
            "counts": self.counts,
            "alpha": self.alpha,
        }
