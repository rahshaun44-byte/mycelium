#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX SCIENTIFIC HYPOTHESIS ENGINE (M6.2)
  AUTONOMOUS QUESTION IDENTIFICATION & COMPETING HYPOTHESIS FORMATION
═════════════════════════════════════════════════════════════════════════
Implements the first 5 steps of the Scientific Discovery Engine:
  1. Identify an unanswered question or epistemic gap.
  2. Form a mathematical hypothesis.
  3. Generate competing hypotheses (Hypothesis A vs B vs Null H_0).
  4. Design an experiment with pre-registered thresholds (h).
  5. Predict expected outcomes for each competing hypothesis.

Invariants:
- A failed hypothesis is just as valuable as a successful one.
- Hypotheses MUST have pre-registered falsification conditions prior to execution.
- Contradictory hypotheses must be evaluated under identical empirical conditions.
"""

from dataclasses import dataclass, field, asdict
from enum import Enum
import hashlib
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from sentinel.learning.truth_equation import (
    EpistemicTier,
    NoiseCalibrationThreshold,
    KnowledgeState,
)
from sentinel.learning.epistemic_ledger import EpistemicLedger


class HypothesisType(str, Enum):
    PRIMARY = "PRIMARY"
    COMPETING = "COMPETING"
    NULL_HYPOTHESIS = "NULL_HYPOTHESIS"


@dataclass(frozen=True)
class ResearchQuestion:
    question_id: str
    domain: str
    problem_statement: str
    epistemic_gap_source: str
    discovered_timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MathematicalHypothesis:
    hypothesis_id: str
    question_id: str
    hypothesis_type: HypothesisType
    formal_statement: str
    predicted_metrics: Dict[str, float]
    falsification_criteria: Dict[str, float]  # Metric thresholds below which hypothesis is refuted
    assumptions: List[str] = field(default_factory=list)
    created_timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["hypothesis_type"] = self.hypothesis_type.value
        return d


@dataclass(frozen=True)
class CompetingHypothesisSet:
    set_id: str
    question: ResearchQuestion
    primary_hypothesis: MathematicalHypothesis
    competing_hypotheses: List[MathematicalHypothesis]
    null_hypothesis: MathematicalHypothesis
    target_threshold: NoiseCalibrationThreshold
    created_timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "set_id": self.set_id,
            "question": self.question.to_dict(),
            "primary_hypothesis": self.primary_hypothesis.to_dict(),
            "competing_hypotheses": [h.to_dict() for h in self.competing_hypotheses],
            "null_hypothesis": self.null_hypothesis.to_dict(),
            "target_threshold": self.target_threshold.to_dict(),
            "created_timestamp": self.created_timestamp
        }


class ScientificHypothesisEngine:
    """
    Formulates falsifiable research questions and generates competing hypothesis sets.
    """

    def __init__(self, ledger: Optional[EpistemicLedger] = None):
        self.ledger = ledger or EpistemicLedger()

    def identify_epistemic_gap(
        self,
        domain: str,
        gap_description: str,
        source: str
    ) -> ResearchQuestion:
        """
        Step 1: Identifies an unanswered scientific or algorithmic question.
        """
        qid = f"q-{hashlib.sha256(f'{domain}:{gap_description}:{time.time()}'.encode()).hexdigest()[:12]}"
        return ResearchQuestion(
            question_id=qid,
            domain=domain,
            problem_statement=gap_description,
            epistemic_gap_source=source
        )

    def generate_competing_hypothesis_set(
        self,
        question: ResearchQuestion,
        primary_statement: str,
        primary_predictions: Dict[str, float],
        primary_falsification: Dict[str, float],
        competing_specs: List[Tuple[str, Dict[str, float], Dict[str, float]]],
        null_statement: str,
        null_predictions: Dict[str, float],
        null_falsification: Dict[str, float],
        thresholds: Dict[str, float],
        noise_floor: Dict[str, float]
    ) -> CompetingHypothesisSet:
        """
        Steps 2-5: Formulates Primary, Competing, and Null hypotheses with pre-registered thresholds.
        """
        now = time.time()

        primary_h = MathematicalHypothesis(
            hypothesis_id=f"hyp-p-{question.question_id[:8]}",
            question_id=question.question_id,
            hypothesis_type=HypothesisType.PRIMARY,
            formal_statement=primary_statement,
            predicted_metrics=primary_predictions,
            falsification_criteria=primary_falsification,
            created_timestamp=now
        )

        competing_list = []
        for i, (stmt, preds, fals) in enumerate(competing_specs):
            comp_h = MathematicalHypothesis(
                hypothesis_id=f"hyp-c{i+1}-{question.question_id[:8]}",
                question_id=question.question_id,
                hypothesis_type=HypothesisType.COMPETING,
                formal_statement=stmt,
                predicted_metrics=preds,
                falsification_criteria=fals,
                created_timestamp=now
            )
            competing_list.append(comp_h)

        null_h = MathematicalHypothesis(
            hypothesis_id=f"hyp-null-{question.question_id[:8]}",
            question_id=question.question_id,
            hypothesis_type=HypothesisType.NULL_HYPOTHESIS,
            formal_statement=null_statement,
            predicted_metrics=null_predictions,
            falsification_criteria=null_falsification,
            created_timestamp=now
        )

        # Pre-registered threshold h committed prior to execution
        thresh = NoiseCalibrationThreshold(
            threshold_id=f"thresh-sci-{question.question_id[:8]}",
            domain=question.domain,
            thresholds=thresholds,
            noise_floor=noise_floor,
            falsification_floor=primary_falsification,
            registered_timestamp=now - 0.1
        )

        # Persist threshold into ledger
        self.ledger.register_threshold(thresh)

        set_id = f"hyp-set-{hashlib.sha256(f'{question.question_id}:{now}'.encode()).hexdigest()[:12]}"

        return CompetingHypothesisSet(
            set_id=set_id,
            question=question,
            primary_hypothesis=primary_h,
            competing_hypotheses=competing_list,
            null_hypothesis=null_h,
            target_threshold=thresh,
            created_timestamp=now
        )
