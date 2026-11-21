import hashlib

class MerkleTree:
    def __init__(self, leaves: list[str] = None):
        if leaves is None:
            leaves = []
        self.leaves = [hashlib.sha256(leaf.encode()).hexdigest() for leaf in leaves]
        if len(self.leaves) % 2 != 0 and len(self.leaves) > 1:
            self.leaves.append(self.leaves[-1])
        self._build_tree()

    def _build_tree(self):
        if not self.leaves:
            self.tree = []
        else:
            self.tree = self.leaves[:]
            while len(self.tree) > 1:
                new_level = []
                for i in range(0, len(self.tree), 2):
                    combined_hash = hashlib.sha256((self.tree[i] + self.tree[i + 1]).encode()).hexdigest()
                    new_level.append(combined_hash)
                self.tree = new_level

    def add_leaf(self, leaf: str) -> None:
        new_leaf_hash = hashlib.sha256(leaf.encode()).hexdigest()
        self.leaves.append(new_leaf_hash)
        if len(self.leaves) % 2 != 0 and len(self.leaves) > 1:
            self.leaves.append(new_leaf_hash)
        self._build_tree()

    def get_root_hash(self) -> str:
        return self.tree[0] if self.tree else ''

    def get_proof(self, index: int) -> list[tuple[str, str]]:
        if index < 0 or index >= len(self.leaves):
            raise IndexError("Invalid leaf index")
        proof = []
        leaf_hash = self.leaves[index]
        current_index = index
        while len(self.tree) > 1:
            parent_index = (current_index // 2) * 2 + (1 if current_index % 2 == 1 else 0)
            sibling_index = parent_index + (1 if current_index % 2 == 0 else -1)
            sibling_hash = self.leaves[sibling_index]
            proof.append((sibling_hash, self.tree[parent_index]))
            current_index = parent_index
        return proof

    @staticmethod
    def verify_proof(leaf: str, proof: list[tuple[str, str]], root_hash: str) -> bool:
        if not proof:
            return False
        leaf_hash = hashlib.sha256(leaf.encode()).hexdigest()
        current_hash = leaf_hash
        for sibling_hash, parent_hash in proof:
            if current_hash < parent_hash:
                combined_hash = hashlib.sha256((current_hash + sibling_hash).encode()).hexdigest()
            else:
                combined_hash = hashlib.sha256((sibling_hash + current_hash).encode()).hexdigest()
            current_hash = combined_hash
        return current_hash == root_hash