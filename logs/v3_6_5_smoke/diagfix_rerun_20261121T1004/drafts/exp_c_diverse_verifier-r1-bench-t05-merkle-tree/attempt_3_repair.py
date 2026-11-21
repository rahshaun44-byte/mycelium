import hashlib

class MerkleTree:
    def __init__(self, leaves: list[str] = None):
        self.leaves = []
        self.nodes = []
        if leaves:
            self.leaves = [hashlib.sha256(leaf.encode()).hexdigest() for leaf in leaves]
            self._build_tree()

    def _build_tree(self):
        if len(self.leaves) % 2 != 0 and len(self.leaves) > 1:
            self.leaves.append(self.leaves[-1])
        self.nodes = self.leaves[:]
        while len(self.nodes) > 1:
            new_level = []
            for i in range(0, len(self.nodes), 2):
                parent_hash = hashlib.sha256((self.nodes[i] + self.nodes[i + 1]).encode()).hexdigest()
                new_level.append(parent_hash)
            self.nodes = new_level

    def add_leaf(self, leaf: str) -> None:
        self.leaves.append(hashlib.sha256(leaf.encode()).hexdigest())
        self._build_tree()

    def get_root_hash(self) -> str:
        return self.nodes[0] if self.nodes else ""

    def get_proof(self, index: int) -> list[tuple[str, str]]:
        if index < 0 or index >= len(self.leaves):
            raise IndexError("Invalid leaf index")
        proof = []
        target_hash = self.leaves[index]
        current_hash = target_hash
        current_index = index
        while current_index < len(self.nodes) - 1:
            if current_index % 2 == 0:
                sibling_index = current_index + 1
                sibling_hash = self.nodes[sibling_index]
                proof.append((sibling_hash, sibling_index))
            else:
                sibling_index = current_index - 1
                sibling_hash = self.nodes[sibling_index]
                proof.append((sibling_hash, sibling_index))
            current_index = (current_index - len(self.leaves)) // 2
        return proof

    @staticmethod
    def verify_proof(leaf: str, proof: list[tuple[str, str]], root_hash: str) -> bool:
        leaf_hash = hashlib.sha256(leaf.encode()).hexdigest()
        current_hash = leaf_hash
        for sibling_hash, sibling_index in proof:
            if sibling_index % 2 == 0:
                current_hash = hashlib.sha256((current_hash + sibling_hash).encode()).hexdigest()
            else:
                current_hash = hashlib.sha256((sibling_hash + current_hash).encode()).hexdigest()
        return current_hash == root_hash