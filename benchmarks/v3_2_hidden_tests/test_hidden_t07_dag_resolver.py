# benchmarks/v3_2_hidden_tests/test_hidden_t07_dag_resolver.py
"""Hidden Independent Invariant Tests for T07 DAGResolver."""

import pytest

try:
    from dag_resolver import DAGResolver
except ImportError:
    pass


def test_hidden_dag_linear_dependencies():
    dag = DAGResolver()
    # "compile" depends on "fetch", "package" depends on "compile"
    dag.add_dependency("compile", "fetch")
    dag.add_dependency("package", "compile")

    order = dag.resolve_order()
    assert order.index("fetch") < order.index("compile")
    assert order.index("compile") < order.index("package")


def test_hidden_dag_diamond_dependencies():
    dag = DAGResolver()
    # D depends on B and C; B and C depend on A
    dag.add_dependency("B", "A")
    dag.add_dependency("C", "A")
    dag.add_dependency("D", "B")
    dag.add_dependency("D", "C")

    order = dag.resolve_order()
    assert order.index("A") < order.index("B")
    assert order.index("A") < order.index("C")
    assert order.index("B") < order.index("D")
    assert order.index("C") < order.index("D")


def test_hidden_dag_cycle_detection():
    dag = DAGResolver()
    dag.add_dependency("A", "B")
    dag.add_dependency("B", "C")
    dag.add_dependency("C", "A")

    with pytest.raises((ValueError, Exception)):
        dag.resolve_order()


def test_hidden_dag_upstream_downstream_queries():
    dag = DAGResolver()
    dag.add_dependency("child", "parent")
    dag.add_dependency("grandchild", "child")

    assert "parent" in dag.get_upstream_dependencies("child")
    assert "grandchild" in dag.get_downstream_dependents("child")
