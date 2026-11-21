import hashlib

class MerkleTree:
    def __init__(self, leaves: list[str] = None):
        if leaves is None:
            leaves = []
        self.leaves = [hashlib.sha256(leaf.encode()).hexdigest() for leaf in leaves]
        self._tree = []
        self._build_tree()

    def _build_tree(self):
        if len(self.leaves) % 2 != 0 and len(self.leaves) > 1:
            self.leaves.append(self.leaves[-1])
        self._tree = self.leaves[:]
        while len(self._tree) > 1:
            new_level = []
            for i in range(0, len(self._tree), 2):
                combined_hash = hashlib.sha256((self._tree[i] + self._tree[i + 1]).encode()).hexdigest()
                new_level.append(combined_hash)
            self._tree = new_level

    def add_leaf(self, leaf: str) -> None:
        leaf_hash = hashlib.sha256(leaf.encode()).hexdigest()
        self.leaves.append(leaf_hash)
        if len(self.leaves) % 2 != 0 and len(self.leaves) > 1:
            self.leaves.append(self.leaves[-1])
        self._tree = self.leaves[:]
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
                sibling_hash = self._tree[current_index - 2]
                proof.append(('right', sibling_hash))
            current_index //= 2
        return proof

    @classmethod
    def verify_proof(cls, leaf: str, proof: list[tuple[str, str]], root_hash: str) -> bool:
        leaf_hash = hashlib.sha256(leaf.encode()).hexdigest()
        current_hash = leaf_hash
        for direction, sibling_hash in reversed(proof):
            if direction == 'left':
                combined_hash = hashlib.sha256((current_hash + sibling_hash).encode()).hexdigest()
            else:
                combined_hash = hashlib.sha256((sibling_hash + current_hash).encode()).hexdigest()
            current_hash = combined_hash
        return current_hash == root_hash