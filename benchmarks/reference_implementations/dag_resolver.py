# benchmarks/reference_implementations/dag_resolver.py
"""Reference Implementation for T07 DAGResolver."""

from __future__ import annotations
from typing import Dict, List, Set


class DAGResolver:
    def __init__(self) -> None:
        # node -> set of nodes it directly depends on (upstream)
        self._dependencies: Dict[str, Set[str]] = {}
        # node -> set of nodes that depend on it (downstream)
        self._dependents: Dict[str, Set[str]] = {}

    def _ensure_node(self, node: str) -> None:
        if node not in self._dependencies:
            self._dependencies[node] = set()
        if node not in self._dependents:
            self._dependents[node] = set()

    def add_dependency(self, node: str, depends_on: str) -> None:
        """Declares that `node` depends on `depends_on` (depends_on must execute before node)."""
        self._ensure_node(node)
        self._ensure_node(depends_on)
        self._dependencies[node].add(depends_on)
        self._dependents[depends_on].add(node)

    def resolve_order(self) -> List[str]:
        # Kahn's algorithm for topological sort
        in_degree = {n: len(deps) for n, deps in self._dependencies.items()}
        queue = [n for n, deg in in_degree.items() if deg == 0]
        queue.sort()  # Deterministic order
        order: List[str] = []

        while queue:
            curr = queue.pop(0)
            order.append(curr)
            for downstream in sorted(self._dependents.get(curr, set())):
                in_degree[downstream] -= 1
                if in_degree[downstream] == 0:
                    queue.append(downstream)

        if len(order) < len(self._dependencies):
            raise ValueError("Cycle detected in dependency graph")

        return order

    def get_upstream_dependencies(self, node: str) -> Set[str]:
        """Returns all transitive upstream dependencies of node."""
        visited: Set[str] = set()

        def _dfs(curr: str) -> None:
            for dep in self._dependencies.get(curr, set()):
                if dep not in visited:
                    visited.add(dep)
                    _dfs(dep)

        _dfs(node)
        return visited

    def get_downstream_dependents(self, node: str) -> Set[str]:
        """Returns all transitive downstream dependents of node."""
        visited: Set[str] = set()

        def _dfs(curr: str) -> None:
            for dep in self._dependents.get(curr, set()):
                if dep not in visited:
                    visited.add(dep)
                    _dfs(dep)

        _dfs(node)
        return visited
