"""
QuantumFlex Scientific Discovery Engine (QFSDE) - Milestone 6
Step 1-10 Scientific Method Implementation.
"""

from sentinel.science.hypothesis_engine import (
    HypothesisType,
    ResearchQuestion,
    MathematicalHypothesis,
    CompetingHypothesisSet,
    ScientificHypothesisEngine,
)
from sentinel.science.experiment_orchestrator import (
    ScientificDiscoveryRecord,
    ScientificExperimentOrchestrator,
)
from sentinel.science.golden_ratio_research import (
    ResponseOperatorType,
    PhiComparisonRecord,
    GoldenRatioResearchEngine,
    phi_nonlinear_operator,
    standard_sigmoid_operator,
    linear_piecewise_operator,
)

__all__ = [
    "HypothesisType",
    "ResearchQuestion",
    "MathematicalHypothesis",
    "CompetingHypothesisSet",
    "ScientificHypothesisEngine",
    "ScientificDiscoveryRecord",
    "ScientificExperimentOrchestrator",
    "ResponseOperatorType",
    "PhiComparisonRecord",
    "GoldenRatioResearchEngine",
    "phi_nonlinear_operator",
    "standard_sigmoid_operator",
    "linear_piecewise_operator",
]
