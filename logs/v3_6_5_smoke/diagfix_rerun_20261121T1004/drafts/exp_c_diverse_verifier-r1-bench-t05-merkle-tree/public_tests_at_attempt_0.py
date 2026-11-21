import sys
from pathlib import Path
_src_dir = str((Path(__file__).parent.parent / 'src').resolve())
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)
from merkle_tree import *
import pytest

def test_normal_operations():
    mt = MerkleTree()
    mt.add_leaf('a')
    mt.add_leaf('b')
    proof = mt.get_proof(0)
    assert mt.verify_proof('a', proof, mt.get_root_hash())

def test_multi_step_invariants():
    mt = MerkleTree()
    mt.add_leaf('a')
    mt.add_leaf('b')
    mt.add_leaf('c')
    proof = mt.get_proof(1)
    assert mt.verify_proof('b', proof, mt.get_root_hash())

def test_contract_negative_path_verify_proof():
    obj = MerkleTree(['a', 'b'])
    assert obj.verify_proof('__missing__', [], '') is False