import hashlib

class MerkleTree:
    def __init__(self, leaves: list[str] = None):
        if leaves is None:
            leaves = []
        self.leaves = [hashlib.sha256(leaf.encode()).hexdigest() for leaf in leaves]
        self._build_tree()

    def _build_tree(self):
        if len(self.leaves) % 2 == 1 and len(self.leaves) > 1:
            self.leaves.append(self.leaves[-1])
        self._tree = self.leaves[:]
        while len(self._tree) > 1:
            self._tree = [hashlib.sha256((left + right).encode()).hexdigest() for left, right in zip(self._tree[::2], self._tree[1::2])]

    def add_leaf(self, leaf: str) -> None:
        leaf_hash = hashlib.sha256(leaf.encode()).hexdigest()
        self.leaves.append(leaf_hash)
        if len(self.leaves) % 2 == 1 and len(self.leaves) > 1:
            self.leaves.append(leaf_hash)
        self._build_tree()

    def get_root_hash(self) -> str:
        return self._tree[0] if self._tree else ''

    def get_proof(self, index: int) -> list[tuple[str, str]]:
        if index < 0 or index >= len(self.leaves):
            raise IndexError("Invalid leaf index")
        proof = []
        leaf_hash = self.leaves[index]
        current_index = index + len(self.leaves)
        while current_index > 1:
            if current_index % 2 == 0:
                sibling_hash = self._tree[current_index - 1]
                proof.append(('left', sibling_hash))
            else:
                sibling_hash = self._tree[current_index + 1]
                proof.append(('right', sibling_hash))
            current_index //= 2
        return proof

    @staticmethod
    def verify_proof(leaf: str, proof: list[tuple[str, str]], root_hash: str) -> bool:
        leaf_hash = hashlib.sha256(leaf.encode()).hexdigest()
        current_hash = leaf_hash
        for direction, sibling_hash in proof:
            if direction == 'left':
                current_hash = hashlib.sha256((current_hash + sibling_hash).encode()).hexdigest()
            else:
                current_hash = hashlib.sha256((sibling_hash + current_hash).encode()).hexdigest()
        return current_hash == root_hash