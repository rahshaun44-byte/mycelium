import sys
from pathlib import Path
_src_dir = str((Path(__file__).parent.parent / 'src').resolve())
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)
from interval_set import *

def test_initialization_and_boundaries():
    iset = IntervalSet()
    assert iset.get_intervals() == []
    assert iset.total_length() == 0.0

def test_normal_operations():
    iset = IntervalSet()
    iset.add_interval(1.0, 3.0)
    assert iset.get_intervals() == [(1.0, 3.0)]
    assert iset.total_length() == 2.0
    iset.add_interval(2.0, 4.0)
    assert iset.get_intervals() == [(1.0, 4.0)]
    assert iset.total_length() == 3.0
    iset.remove_interval(1.5, 2.5)
    assert iset.get_intervals() == [(1.0, 1.5), (2.5, 4.0)]
    assert iset.total_length() == 2.0
    assert iset.contains(1.2) == True

def test_multi_step_invariants():
    iset = IntervalSet()
    iset.add_interval(1.0, 5.0)
    iset.add_interval(3.0, 7.0)
    assert iset.get_intervals() == [(1.0, 7.0)]
    assert iset.total_length() == 6.0
    iset.remove_interval(2.0, 6.0)
    assert iset.get_intervals() == [(1.0, 2.0), (6.0, 7.0)]
    assert iset.total_length() == 2.0
    iset.add_interval(0.0, 1.0)
    iset.add_interval(6.0, 8.0)

def test_contract_negative_path_contains():
    obj = IntervalSet()
    assert obj.contains(999999) is False